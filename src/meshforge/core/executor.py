# SPDX-License-Identifier: GPL-3.0-or-later
"""Execute registered operations on the main thread with transactions and a standard envelope."""
from __future__ import annotations

import time
import traceback

import bpy

from . import ids, jobs, registry, transactions
from .registry import Cancelled, OpContext, OperationError


def _envelope(status: str, **kw) -> dict:
    out = {"status": status}
    out.update(kw)
    return out


def _error_dict(e: BaseException) -> dict:
    if isinstance(e, OperationError):
        return {"code": e.code, "message": str(e), "details": e.details}
    if isinstance(e, Cancelled):
        return {"code": "cancelled", "message": str(e)}
    tb = getattr(e, "__mf_traceback__", None) or traceback.format_exc()
    return {"code": "internal_error", "message": f"{type(e).__name__}: {e}",
            "traceback": tb[-2000:]}


def _undo_push(msg: str):
    if bpy.app.background:
        return
    try:
        bpy.ops.ed.undo_push(message=f"MESH FORGE: {msg}"[:60])
    except Exception:
        pass


def run_steps(steps: list[tuple[str, dict]], *, job=None, transaction: bool = True,
              dry_run: bool = False, seed: int = 0, label: str = "op") -> dict:
    """Validate all steps first; then execute atomically (rollback on any failure).
    Every call is appended to the audit log (core/execlog.py) after it finishes."""
    t0 = time.perf_counter()
    env = _run_steps(steps, job=job, transaction=transaction, dry_run=dry_run, seed=seed, label=label)
    from . import execlog
    execlog.record(steps, env, time.perf_counter() - t0, job)
    return env


def _run_steps(steps: list[tuple[str, dict]], *, job=None, transaction: bool = True,
               dry_run: bool = False, seed: int = 0, label: str = "op") -> dict:
    t0 = time.perf_counter()
    validated = []
    errors = []
    for i, (name, params) in enumerate(steps):
        try:
            op = registry.get(name)
            validated.append((op, registry.validate_params(name, params)))
        except OperationError as e:
            errors.append({"step": i, "operation": name, **_error_dict(e)})
    if errors:
        return _envelope("invalid", errors=errors, elapsed=round(time.perf_counter() - t0, 4),
                         note="nothing executed (validation happens before any mutation)")
    if dry_run:
        return _envelope("valid", steps=[{"operation": op.name, "params": p, "mutates": op.mutates}
                                         for op, p in validated],
                         elapsed=round(time.perf_counter() - t0, 4))
    mutating = any(op.mutates for op, _ in validated)
    snap = transactions.snapshot(label) if (transaction and mutating) else None
    ctx = OpContext(job=job, seed=seed)
    results = []
    if job is not None:
        job.status = "running"
        job.started = time.time()
    try:
        for i, (op, params) in enumerate(validated):
            ctx.check_cancel()
            ctx.progress(i / max(1, len(validated)), op.name)
            t_step = time.perf_counter()
            r = op.fn(ctx, params) or {}
            jobs.DURATIONS.record(op.name, time.perf_counter() - t_step)   # successful runs only (system.estimate)
            results.append({"step": i, "operation": op.name, **r})
        ctx.progress(1.0, "done")
    except BaseException as e:  # noqa: BLE001 - must roll back on anything
        err = _error_dict(e)
        rb = None
        if snap is not None:
            try:
                rb = transactions.restore(snap)
            except Exception as re:  # rollback failure is critical and reported
                rb = {"rollback_failed": _error_dict(re)}
            finally:
                transactions.discard(snap)
        status = "cancelled" if isinstance(e, Cancelled) else "failed"
        return _envelope(status, error=err, failed_step=len(results), completed_steps=results,
                         rolled_back=snap is not None, rollback=rb, warnings=ctx.warnings,
                         scene_revision=ids.scene_rev(), elapsed=round(time.perf_counter() - t0, 4))
    if snap is not None:
        transactions.discard(snap)
    if mutating:
        _undo_push(label)
    return _envelope("ok", results=results, warnings=ctx.warnings, artifacts=ctx.artifacts,
                     scene_revision=ids.scene_rev(), elapsed=round(time.perf_counter() - t0, 4))


def execute(name: str, params: dict | None = None, **kw) -> dict:
    env = run_steps([(name, params or {})], label=name, **kw)
    if env["status"] == "ok":  # flatten single-step result for convenience
        r = env.pop("results")[0]
        r.pop("step", None)
        env["result"] = r
    return env
