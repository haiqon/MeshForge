# SPDX-License-Identifier: GPL-3.0-or-later
"""Single command entry point: ``meshforge.command(name, args)``.

Every MeshForge capability — including the three migration branches (bridge/scripting, print-toolbox
mesh ops + USD export, jobs/measure/snapshot/retarget) — is an *operation* registered in ONE registry:
``meshforge.core.registry`` (decorator ``@operation``; schema = JSON-schema subset with
``type/properties/required/additionalProperties``). That file defines the command format and the
registration point; modules only add operations to it, they never change its shape.

``command`` is the in-process way to run any registered command. MCP tools, the N-panel and
recipes all end up in the same ``executor.run_steps`` path, so validation, transactions/rollback,
revisions and the append-only audit log (core/execlog.py) are identical for every caller.

Must be called on Blender's main thread (all bpy access does).
"""
from __future__ import annotations

from .core import executor, registry


def command(name: str, args: dict | None = None, **options) -> dict:
    """Run registered command ``name`` with ``args`` (validated against its schema first).

    options: ``dry_run`` (validate only), ``transaction`` (default True), ``seed``.
    Returns the standard envelope: ``{"status": "ok"|"failed"|"invalid"|..., "result"|"error", ...}``.
    """
    from . import runtime
    runtime.load_operations()
    return executor.execute(name, _jsonish(args or {}), **options)


def _jsonish(v):
    """Normalise Python call arguments to what an MCP (JSON) client would send: tuples -> lists,
    so in-process callers can pass (x, y, z) where schemas expect arrays."""
    if isinstance(v, dict):
        return {k: _jsonish(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonish(x) for x in v]
    return v


def commands() -> list[dict]:
    """Name, category, summary and parameter schema of every registered command."""
    from . import runtime
    runtime.load_operations()
    return [{"name": op.name, "category": op.category, "summary": op.summary,
             "params_schema": op.schema, "mutates": op.mutates} for op in registry.all_operations()]


def describe(name: str) -> dict:
    from . import runtime
    runtime.load_operations()
    return registry.get(name).describe()
