# SPDX-License-Identifier: GPL-3.0-or-later
"""MeshDSL v1: declarative JSON recipes over registered operations. No eval/exec.

Recipe::

    {"meshdsl": 1, "name": "enclosure", "seed": 7,
     "vars": {"w": 0.4, "h": 0.25},
     "steps": [
       {"id": "body", "op": "geometry.primitive", "params": {"type": "cube", "size": ["$w", 0.3, "$h"]}},
       {"id": "bev",  "op": "geometry.bevel", "params": {"object": "@body.objects.0.name", "width": 0.01}},
       {"op": "hard.vent", "repeat": {"var": "x", "values": [-0.1, 0, 0.1]},
        "params": {"object": "@body.objects.0.name", "offset": ["$x", 0, 0]}}
     ]}

* ``"$var"``  – whole-value substitution from ``vars`` or the active repeat variable.
* ``"@step.path.to.value"`` – value from an earlier step's result (dot path, list indices).
  Referencing a later or unknown step is rejected during validation.
* ``repeat`` – bounded expansion over explicit ``values`` (<= 64 values per repeat).
* Limit: <= 256 steps per recipe (MAX_STEPS), counted after repeat expansion; split larger builds into several
  recipes (objects persist between recipes and can be referenced by name).
* Strings starting with ``$$``/``@@`` are literal ``$``/``@``.
Validation happens for every step before any mutation; execution is atomic.

Result ``status``: ``ok`` (executed), ``valid`` (dry run / validate only: the recipe is well-formed and NOTHING
was executed), ``invalid`` (rejected before any mutation), ``failed`` / ``cancelled`` (rolled back). Every result
also carries the booleans ``valid`` and ``executed`` so that clients need not special-case the status string.
Every error names its step three ways: ``step`` (``steps[N]`` or ``steps[N]#J`` for repeats), ``index`` (N),
``id`` (step id, if the step has one) and ``op``; the same location is spelled out in ``message``.
"""
from __future__ import annotations

import copy
import re
import time

from . import registry, schema as S

MAX_STEPS = 256
MAX_REPEAT = 64
_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,40}")

RECIPE_SCHEMA = {
    "type": "object", "required": ["meshdsl", "steps"], "additionalProperties": False,
    "properties": {
        "meshdsl": {"const": 1}, "name": {"type": "string", "maxLength": 80},
        "description": {"type": "string", "maxLength": 2000},
        "seed": {"type": "integer", "default": 0},
        "verbose": {"type": "boolean", "default": False,
                    "description": "Return full step results (default: compact names/uuids/dimensions/metrics)."},
        "vars": {"type": "object"},
        "steps": {"type": "array", "minItems": 1, "maxItems": MAX_STEPS, "items": {
            "type": "object", "required": ["op"], "additionalProperties": False,
            "properties": {"id": {"type": "string", "pattern": _ID.pattern}, "op": {"type": "string"},
                           "params": {"type": "object", "default": {}},
                           "note": {"type": "string"},
                           "repeat": {"type": "object", "required": ["var", "values"], "additionalProperties": False,
                                      "properties": {"var": {"type": "string", "pattern": _ID.pattern},
                                                     "values": {"type": "array", "minItems": 1, "maxItems": MAX_REPEAT}}}}}},
    },
}

_STEP_REF = object()


def _subst(value, env: dict, refs: list, defined_ids: set, path: str):
    if isinstance(value, str):
        if value.startswith("$$") or value.startswith("@@"):
            return value[1:]
        if value.startswith("$"):
            k = value[1:]
            if k not in env:
                raise registry.OperationError(f"{path}: unknown variable '{k}'", "invalid_recipe")
            return copy.deepcopy(env[k])
        if value.startswith("@"):
            sid = value[1:].split(".", 1)[0]
            if sid not in defined_ids:
                raise registry.OperationError(f"{path}: reference to unknown or later step '{sid}'", "invalid_recipe")
            refs.append((path, value[1:]))
            return _STEP_REF
        return value
    if isinstance(value, list):
        return [_subst(v, env, refs, defined_ids, f"{path}[{i}]") for i, v in enumerate(value)]
    if isinstance(value, dict):
        return {k: _subst(v, env, refs, defined_ids, f"{path}.{k}") for k, v in value.items()}
    return value


def _strip_refs(value):
    """Remove step-reference placeholders for static validation."""
    if isinstance(value, dict):
        return {k: _strip_refs(v) for k, v in value.items() if v is not _STEP_REF}
    if isinstance(value, list):
        return [_strip_refs(v) for v in value if v is not _STEP_REF]
    return value


def _has_ref(value) -> bool:
    if value is _STEP_REF:
        return True
    if isinstance(value, dict):
        return any(_has_ref(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_ref(v) for v in value)
    return False


def _where(label: str, op=None, sid=None) -> str:
    """Human-readable step location: ``steps[19] (op geometry.bevel, id 'bev')``.
    The op name is included only when it is a registered operation (never echo arbitrary client strings)."""
    bits = []
    if isinstance(op, str) and op in registry._REGISTRY:
        bits.append(f"op {op}")
    if sid:
        bits.append(f"id '{sid}'")
    return label + (f" ({', '.join(bits)})" if bits else "")


def expand(recipe: dict) -> tuple[list[dict], list[dict]]:
    """Return (expanded_steps, errors). Each expanded step: {id, op, raw_params, label}."""
    errs = S.validate(recipe, RECIPE_SCHEMA)
    if errs:
        return [], [{"code": "invalid_recipe", "message": e} for e in errs]
    recipe = S.apply_defaults(recipe, RECIPE_SCHEMA)
    env = dict(recipe.get("vars") or {})
    out, errors, ids = [], [], set()
    for i, st in enumerate(recipe["steps"]):
        values = st["repeat"]["values"] if "repeat" in st else [None]
        for j, v in enumerate(values):
            e = dict(env)
            if "repeat" in st:
                e[st["repeat"]["var"]] = v
            label = f"steps[{i}]" + (f"#{j}" if "repeat" in st else "")
            sid = st.get("id")
            if sid and "repeat" in st:
                sid = f"{sid}_{j}"
            try:
                registry.get(st["op"])
                refs: list = []
                params = _subst(st.get("params", {}), e, refs, ids, "params")
                op = registry.get(st["op"])
                if _has_ref(params):
                    sch = copy.deepcopy(op.schema)
                    sch["required"] = [r for r in sch.get("required", []) if params.get(r) is not _STEP_REF]
                    sch["properties"] = {k: v for k, v in sch["properties"].items() if not _has_ref(params.get(k))}
                    sch["additionalProperties"] = True  # partially-referenced fields re-validated at run time
                    perr = S.validate(_strip_refs(params), sch)
                else:
                    perr = S.validate(params, op.schema)
                if perr:
                    raise registry.OperationError("; ".join(perr), "invalid_params")
                out.append({"id": sid, "op": st["op"], "params": params, "raw": st.get("params", {}), "env": e, "label": label})
            except registry.OperationError as ex:
                errors.append({"step": label, "index": i, "id": sid, "op": st.get("op"), "code": ex.code,
                               "message": f"{_where(label, st.get('op'), sid)}: {ex}"})
        if st.get("id"):
            if st["id"] in ids:
                errors.append({"step": f"steps[{i}]", "index": i, "id": st["id"], "op": st.get("op"),
                               "code": "invalid_recipe",
                               "message": f"{_where(f'steps[{i}]', st.get('op'), st['id'])}: duplicate id {st['id']}"})
            ids.add(st["id"])
            if "repeat" in st:
                ids.update(f"{st['id']}_{j}" for j in range(len(values)))
        if len(out) > MAX_STEPS:
            errors.append({"code": "invalid_recipe", "limit": MAX_STEPS,
                           "message": f"more than {MAX_STEPS} expanded steps (limit counts repeat expansions); "
                                      "split the build into several recipes"})
            break
    return out, errors


def _lookup(results: dict, ref: str):
    parts = ref.split(".")
    cur = results.get(parts[0])
    for p in parts[1:]:
        if isinstance(cur, list) and p.lstrip("-").isdigit():
            cur = cur[int(p)]
        elif isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            raise registry.OperationError(f"reference '@{ref}' cannot be resolved at '{p}'", "bad_reference")
    return copy.deepcopy(cur)


def _resolve(raw, env, results, ids_set):
    def r(v):
        if isinstance(v, str):
            if v.startswith("$$") or v.startswith("@@"):
                return v[1:]
            if v.startswith("$"):
                return copy.deepcopy(env[v[1:]])
            if v.startswith("@"):
                return _lookup(results, v[1:])
            return v
        if isinstance(v, list):
            return [r(x) for x in v]
        if isinstance(v, dict):
            return {k: r(x) for k, x in v.items()}
        return v
    return r(raw)


def _compact(r: dict) -> dict:
    """Short per-step result (MCP responses must stay small): object identity/size + metrics."""
    out = {}
    if isinstance(r.get("objects"), list):
        out["objects"] = [{k: o.get(k) for k in ("name", "uuid", "revision", "dimensions")}
                          for o in r["objects"] if isinstance(o, dict)]
    for k in ("metrics", "images", "path", "paths", "warnings"):
        if k in r:
            out[k] = r[k]
    return out


def run(recipe: dict, job=None, dry_run: bool = False) -> dict:
    """Validate then (unless dry_run) execute the recipe atomically on the main thread."""
    from . import executor, ids, transactions
    from .registry import Cancelled, OpContext
    t0 = time.perf_counter()
    steps, errors = expand(recipe)
    if errors:
        return {"status": "invalid", "valid": False, "executed": False, "errors": errors, "note": "nothing executed"}
    if dry_run:
        return {"status": "valid", "valid": True, "executed": False, "expanded_steps": len(steps),
                "steps": [{"id": s["id"], "op": s["op"], "label": s["label"]} for s in steps],
                "note": "recipe is valid; nothing executed (dry run)"}
    seed = int(recipe.get("seed", 0))
    snap = transactions.snapshot("recipe")
    ctx = OpContext(job=job, seed=seed)
    results: dict = {}
    log = []
    params = None
    if job is not None:
        job.started = job.started or time.time()
    try:
        for n, s in enumerate(steps):
            ctx.check_cancel()
            ctx.progress(n / len(steps), s["label"])
            params = None
            params = _resolve(s["raw"], s["env"], results, None)
            params = registry.validate_params(s["op"], params)
            ctx.seed = seed + n
            ts = time.perf_counter()
            r = registry.get(s["op"]).fn(ctx, params) or {}
            if s["id"]:
                results[s["id"]] = r
            log.append({"label": s["label"], "id": s["id"], "op": s["op"], "elapsed": round(time.perf_counter() - ts, 4),
                        "objects": [o.get("name") for o in r.get("objects", []) if isinstance(o, dict)]})
    except BaseException as e:  # noqa: BLE001
        err = executor._error_dict(e)
        fs = steps[len(log)] if len(log) < len(steps) else None
        if fs is not None:
            # name the failing step in the error itself: label, id, op and the object it was working on
            raw_obj = params.get("object") if isinstance(params, dict) else None
            where = {"step": fs["label"], "index": len(log), "id": fs["id"], "op": fs["op"]}
            if isinstance(raw_obj, str):
                where["object"] = raw_obj
            err["step"] = where
            err["message"] = (f"{_where(fs['label'], fs['op'], fs['id'])}"
                              + (f" on object '{raw_obj}'" if isinstance(raw_obj, str) else "")
                              + f": {err.get('message', '')}")
        try:
            rb = transactions.restore(snap)
        except Exception as re_:
            rb = {"rollback_failed": executor._error_dict(re_)}
        transactions.discard(snap)
        return {"status": "cancelled" if isinstance(e, Cancelled) else "failed", "valid": True, "executed": False,
                "error": err,
                "failed_step": fs["label"] if fs else None,
                "failed_step_id": fs["id"] if fs else None, "failed_op": fs["op"] if fs else None,
                "completed": log, "rolled_back": True, "rollback": rb, "warnings": ctx.warnings,
                "elapsed": round(time.perf_counter() - t0, 4)}
    transactions.discard(snap)
    executor._undo_push(recipe.get("name", "recipe"))
    if not recipe.get("verbose"):
        results = {k: _compact(v) for k, v in results.items()}
    return {"status": "ok", "valid": True, "executed": True, "name": recipe.get("name"), "steps": log,
            "results": results,
            "warnings": ctx.warnings, "artifacts": ctx.artifacts, "scene_revision": ids.scene_rev(),
            "elapsed": round(time.perf_counter() - t0, 4)}
