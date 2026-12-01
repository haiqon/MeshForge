# SPDX-License-Identifier: GPL-3.0-or-later
"""MCP tool provider: compact meshforge_* tools backed by the operation registry.

Network threads never touch bpy: every Blender-side call is a Job submitted to
the main-thread dispatcher. Tools whose backing operation is not registered are
not listed (no buttons without implementation).
"""
from __future__ import annotations

import copy
import os
import time

from ..core import registry
from ..core.meshdsl import MAX_REPEAT, MAX_STEPS
from ..core.dispatch import DISPATCHER
from ..core.jobs import JOBS, MAX_ATTEMPTS_LIMIT, TERMINAL, RetryPolicy
from .server import ToolResult

COMMON = {
    "wait_seconds": {"type": "number", "minimum": 0, "maximum": 600, "default": 120,
                     "description": "How long to wait for completion; afterwards a job_id is returned."},
    "idempotency_key": {"type": "string", "maxLength": 128,
                        "description": "Repeat-safe key: the same key returns the original job instead of re-running."},
    "retry": {"type": "object", "additionalProperties": False,
              "description": "Retry policy for TRANSIENT failures only (Blender main thread did not start the job "
                             "within start_timeout = main_thread_busy). Operation errors are never retried and a job "
                             "that started is never re-run. Without it a job waits for the main thread indefinitely. "
                             "Replies carry attempts / max_attempts / last_error / next_retry_at; cancelling the job "
                             "stops further attempts.",
              "properties": {
                  "max_attempts": {"type": "integer", "minimum": 1, "maximum": MAX_ATTEMPTS_LIMIT, "default": 1,
                                   "description": "Total attempts; 1 = no retry."},
                  "backoff_base": {"type": "number", "minimum": 0, "maximum": 60, "default": 1.0,
                                   "description": "Seconds; the wait after attempt n is backoff_base * 2**(n-1), max 60."},
                  "start_timeout": {"type": "number", "minimum": 0.05, "maximum": 600, "default": 30.0,
                                    "description": "Seconds one attempt waits for the main thread to start it."}}},
}

# tool -> (backing operation, description). Operation params become the tool input schema.
OP_TOOLS = {
    "meshforge_inspect_scene": ("scene.inspect", "List objects in the scene / MESHFORGE collection with UUIDs, revisions, dimensions, triangle counts."),
    "meshforge_inspect_object": ("scene.inspect_object", "Detailed info for one object: transforms, modifiers, materials, bounds, custom data."),
    "meshforge_inspect_mesh": ("topology.inspect", "Topology/quality metrics for a mesh: manifold, duplicates, degenerate faces, normals, poles, UV, triangles."),
    "meshforge_query_geometry": ("geometry.query", "Query geometry via selectors (region/normal/angle/attribute) without modifying it; returns counts, bounds, centroids."),
    "meshforge_render": ("render.contact_sheet", "Render real images (views, clay, wireframe, material, UV checker) and return them as images + file paths."),
    "meshforge_compare_reference": ("render.compare_reference", "Overlay/compare a render against a reference image; returns difference metrics and overlay image."),
    "meshforge_validate_asset": ("quality.validate", "Run QA gates (QUALITY_STANDARD) and write qa.json; PASS/FAIL/NOT_RUN per check with evidence."),
    "meshforge_repair_asset": ("topology.repair", "Selective repair: merge duplicates, remove degenerate/loose, recalc normals, fill holes; returns before/after metrics."),
    "meshforge_manage_assets": ("assets.manage", "Asset library: list/save/load components with provenance and previews."),
    "meshforge_create_checkpoint": ("system.checkpoint_create", "Persistently snapshot the MESHFORGE collection."),
    "meshforge_restore_checkpoint": ("system.checkpoint_restore", "Restore the MESHFORGE collection from a checkpoint: {checkpoint: id-or-label}. Without 'checkpoint' it only lists the checkpoints."),
    "meshforge_export_asset": ("export.asset", "Export to GLB/glTF/FBX/OBJ/STL/PLY with engine profile, optional re-import verification."),
    "meshforge_create_asset": ("asset.create", "Create an asset workspace (brief.json, output dir) for the production workflow."),
    "meshforge_execute_python": ("system.execute_python", "UNSAFE, opt-in, NOT a sandbox: run a Python script inside Blender with full bpy access "
                                 "(namespace: bpy, mathutils, bmesh, result dict) and return result + captured stdout/stderr. Refused with "
                                 "python_disabled unless the user enabled 'Allow Python execution (unsafe)' in the add-on preferences or set "
                                 "MESHFORGE_ALLOW_PYTHON=1. Rollback on failure covers only the MESHFORGE collection; the timeout is "
                                 "cooperative. Prefer the typed operations whenever one exists."),
}

RECIPE_LIMITS = (f"Limits: at most {MAX_STEPS} steps per recipe counted AFTER repeat expansion (a repeat over N "
                 f"values counts as N steps; max {MAX_REPEAT} values per repeat); larger builds must be split "
                 "into several recipes (objects persist between recipes; refer to them by name).")

EDIT_PREFIXES = {"geometry", "surface", "hard", "topology", "uv", "cad", "organic"}

INSTRUCTIONS = (
    "MESH FORGE: Blender modeling via typed operations. Start with meshforge_status and "
    "meshforge_list_capabilities; use meshforge_describe_operation before unfamiliar operations. "
    "All mutations happen inside the MESHFORGE collection, are schema-validated before execution "
    "and roll back on failure. Inspect real renders (meshforge_render) before claiming visual quality."
)


class Provider:
    def __init__(self, server_ref=None):
        self.server_ref = server_ref

    # ---------------------------------------------------------------- listing
    def _tool(self, name, description, props, required=()):
        return {"name": name, "description": description,
                "inputSchema": {"type": "object", "properties": props, "required": list(required),
                                "additionalProperties": False}}

    def list_tools(self) -> list[dict]:
        ops = {o.name: o for o in registry.all_operations()}
        tools = [
            self._tool("meshforge_ping", "Check that the MESH FORGE server and Blender main thread respond.", {}),
            self._tool("meshforge_status", "Blender version, file, managed objects, scene revision, pending jobs, capability availability.", {**COMMON}),
            self._tool("meshforge_list_capabilities", "List registered operations grouped by category (name + summary).",
                       {"category": {"type": "string"}}),
            self._tool("meshforge_describe_operation", "Full schema, units, side effects, limitations and examples of one operation.",
                       {"operation": {"type": "string"}}, ["operation"]),
            self._tool("meshforge_execute_operation", "Execute one registered operation (schema-validated, transactional, rollback on failure).",
                       {"operation": {"type": "string"}, "params": {"type": "object"},
                        "dry_run": {"type": "boolean", "default": False},
                        "seed": {"type": "integer", "default": 0}, **COMMON}, ["operation"]),
            self._tool("meshforge_edit_geometry", "Execute a geometry.*/surface.*/hard.* editing operation (same contract as execute_operation).",
                       {"operation": {"type": "string", "pattern": r"(geometry|surface|hard|topology|uv|cad|organic)\..+"},
                        "params": {"type": "object"}, **COMMON}, ["operation"]),
            self._tool("meshforge_execute_recipe", "Execute a MeshDSL recipe atomically (validated first; whole recipe rolls back on failure). "
                       "status: ok | invalid | failed | cancelled ('valid' with dry_run=true); errors name the step "
                       "(steps[N], id, op). " + RECIPE_LIMITS,
                       {"recipe": {"type": "object"}, "dry_run": {"type": "boolean", "default": False}, **COMMON}, ["recipe"]),
            self._tool("meshforge_validate_recipe", "Validate a MeshDSL recipe without executing anything. Returns status 'valid' (never 'ok': "
                       "nothing was executed) with valid=true and the expanded steps, or status 'invalid' with "
                       "valid=false and errors that name each step (steps[N], id, op). " + RECIPE_LIMITS,
                       {"recipe": {"type": "object"}, **COMMON}, ["recipe"]),
            self._tool("meshforge_get_job_status", "Status/result of a job.", {"job_id": {"type": "string"}}, ["job_id"]),
            self._tool("meshforge_cancel_job", "Request cancellation: queued jobs never run; running jobs stop at the next checkpoint and roll back.",
                       {"job_id": {"type": "string"}}, ["job_id"]),
        ]
        for tname, (opname, desc) in OP_TOOLS.items():
            op = ops.get(opname)
            if op is None:
                continue
            props = copy.deepcopy(op.schema["properties"])
            props.update(copy.deepcopy(COMMON))
            tools.append(self._tool(tname, f"{desc} (operation {opname})", props, op.schema.get("required", [])))
        return tools

    # ---------------------------------------------------------------- calls
    def call(self, name: str, args: dict, session_id: str) -> ToolResult:
        from ..core import schema as S
        tool = next((t for t in self.list_tools() if t["name"] == name), None)
        if tool is not None:
            errs = S.validate(args, tool["inputSchema"])
            if errs:  # rejected before any job is created: nothing can run
                return ToolResult({"status": "invalid", "error": {"code": "invalid_params",
                                                                  "message": "; ".join(errs[:10])}}, is_error=True)
        self._session = session_id
        if name == "meshforge_ping":
            age = time.time() - DISPATCHER.last_pump if DISPATCHER.last_pump else None
            return ToolResult({"status": "ok", "server": "meshforge", "time": time.time(),
                               "main_thread_last_pump_s": None if age is None else round(age, 3),
                               "main_thread_responsive": age is not None and age < 2.0,
                               "pending_main_thread_calls": DISPATCHER.pending()})
        if name == "meshforge_list_capabilities":
            cat = args.get("category")
            groups: dict[str, list] = {}
            for op in registry.all_operations():
                if cat and op.category != cat:
                    continue
                groups.setdefault(op.category, []).append({"name": op.name, "summary": op.summary, "mutates": op.mutates})
            return ToolResult({"status": "ok", "count": sum(len(v) for v in groups.values()), "categories": groups})
        if name == "meshforge_describe_operation":
            try:
                return ToolResult({"status": "ok", "operation": registry.get(args["operation"]).describe()})
            except registry.OperationError as e:
                return ToolResult({"status": "failed", "error": {"code": e.code, "message": str(e), "details": e.details}}, is_error=True)
        if name == "meshforge_get_job_status":
            j = JOBS.get(args.get("job_id", ""))
            if j is None:
                return ToolResult({"status": "failed", "error": {"code": "not_found", "message": "unknown job"}}, is_error=True)
            return self._result_from_job(j)
        if name == "meshforge_cancel_job":
            j = JOBS.cancel(args.get("job_id", ""))
            if j is None:
                return ToolResult({"status": "failed", "error": {"code": "not_found", "message": "unknown job"}}, is_error=True)
            return ToolResult({"status": "ok", "job": j.to_dict(with_result=False)})
        if name == "meshforge_status":
            return self._run_job("status", "status", lambda job: _status(), args)
        if name == "meshforge_validate_recipe":
            return self._run_job("recipe", "validate recipe", lambda job: _recipe(args["recipe"], job, dry_run=True), args)
        if name == "meshforge_execute_recipe":
            return self._run_job("recipe", "execute recipe",
                                 lambda job: _recipe(args["recipe"], job, dry_run=bool(args.get("dry_run"))), args)
        if name in ("meshforge_execute_operation", "meshforge_edit_geometry"):
            opname = args.get("operation", "")
            if name == "meshforge_edit_geometry" and not opname.split(".")[0] in EDIT_PREFIXES:
                return ToolResult({"status": "invalid", "error": {"code": "invalid_params", "message":
                                   f"meshforge_edit_geometry only runs {sorted(EDIT_PREFIXES)}.* operations; "
                                   "use meshforge_execute_operation"}}, is_error=True)
            params = args.get("params") or {}
            return self._run_job("operation", opname, lambda job: _execute(opname, params, job,
                                                                          dry_run=bool(args.get("dry_run")),
                                                                          seed=int(args.get("seed", 0))), args)
        if name in OP_TOOLS:
            opname = OP_TOOLS[name][0]
            params = {k: v for k, v in args.items() if k not in COMMON}
            return self._run_job("operation", opname, lambda job: _execute(opname, params, job), args)
        return ToolResult({"status": "failed", "error": {"code": "unknown_tool", "message": name}}, is_error=True)

    def _run_job(self, kind, summary, fn, args) -> ToolResult:
        import hashlib
        import json as _json
        key = args.get("idempotency_key")
        fp = None
        if key:
            body = {k: v for k, v in args.items() if k not in ("wait_seconds", "idempotency_key", "retry")}
            fp = hashlib.sha256((summary + _json.dumps(body, sort_keys=True, default=str)).encode()).hexdigest()
            key = f"{getattr(self, '_session', '')}:{key}"
        job, new = JOBS.create(kind, summary, key, fp)
        if job is None:
            return ToolResult({"status": "failed", "error": {"code": "idempotency_conflict", "message":
                               "idempotency_key was already used for a different request in this session"}},
                              is_error=True)
        retry = args.get("retry")
        if new and retry is not None:
            # retry policy requested: the job store drives the attempts (transient failures only)
            JOBS.start(job, fn, DISPATCHER, RetryPolicy(int(retry.get("max_attempts", 1)),
                                                        float(retry.get("backoff_base", 1.0)),
                                                        float(retry.get("start_timeout", 30.0))))
        elif new:
            def main():
                job.attempts = 1
                if job.cancel_requested:
                    job.status, job.error = "cancelled", {"code": "cancelled", "message": "cancelled before start"}
                else:
                    job.status, job.started = "running", time.time()
                    try:
                        job.result = fn(job)
                        st = job.result.get("status") if isinstance(job.result, dict) else "ok"
                        job.status = {"cancelled": "cancelled", "failed": "failed", "invalid": "failed"}.get(st, "done")
                    except Exception as e:  # noqa: BLE001
                        job.status, job.error = "failed", {"code": "internal_error", "message": f"{type(e).__name__}: {e}"}
                job.finished = time.time()
                job.done_event.set()
            job.call = DISPATCHER.submit(main)
        wait = min(600.0, max(0.0, float(args.get("wait_seconds", 120))))
        job.done_event.wait(wait)
        return self._result_from_job(job)

    def _result_from_job(self, job) -> ToolResult:
        if job.status not in TERMINAL:
            age = time.time() - DISPATCHER.last_pump if DISPATCHER.last_pump else None
            return ToolResult({"status": job.status, "job_id": job.id, "progress": job.progress,
                               "message": job.message or ("waiting for Blender main thread"
                                                          if job.status == "queued" else "running"),
                               "main_thread_last_pump_s": None if age is None else round(age, 2),
                               "attempts": job.attempts, "max_attempts": job.max_attempts,
                               "last_error": job.last_error, "next_retry_at": job.next_retry_at,
                               "hint": "poll meshforge_get_job_status or meshforge_cancel_job"})
        data = job.result if job.result is not None else {"status": job.status, "error": job.error}
        if isinstance(data, dict):
            data = dict(data)
            data["job_id"] = job.id
            data["attempts"] = getattr(job, "attempts", 1)
            if getattr(job, "max_attempts", 1) > 1:
                data["max_attempts"] = job.max_attempts
                data["last_error"] = job.last_error
        images = _collect_images(data)
        is_err = job.status in ("failed", "cancelled")
        return ToolResult(data, images, is_err)


def _collect_images(data, max_images: int = 8, max_bytes: int = 7_000_000):
    paths = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("images", "image") and isinstance(v, (list, str)):
                    for p in ([v] if isinstance(v, str) else v):
                        if isinstance(p, str) and p.lower().endswith((".png", ".jpg", ".jpeg")):
                            paths.append(p)
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(data)
    out, total = [], 0
    for p in paths[:max_images]:
        try:
            b = open(p, "rb").read()
        except OSError:
            continue
        if total + len(b) > max_bytes:
            break
        total += len(b)
        out.append((b, "image/png" if p.lower().endswith(".png") else "image/jpeg"))
    return out


# ---------------------------------------------------------------- main-thread bodies
def _execute(opname, params, job, dry_run=False, seed=0):
    from ..core import executor
    return executor.execute(opname, params, job=job, dry_run=dry_run, seed=seed)


def _recipe(recipe, job, dry_run=False):
    from ..core import meshdsl
    return meshdsl.run(recipe, job=job, dry_run=dry_run)


def _status():
    import bpy
    from ..core import ids
    col = bpy.data.collections.get(ids.COLLECTION)
    from ..core import capabilities
    return {"status": "ok", "blender": bpy.app.version_string, "background": bpy.app.background,
            "file": bpy.data.filepath or None, "scene": bpy.context.scene.name,
            "managed_objects": [o.name for o in col.all_objects] if col else [],
            "scene_revision": ids.scene_rev(), "operations": len(registry.all_operations()),
            "capabilities": capabilities.report(), "recent_jobs": JOBS.recent(5)}
