# SPDX-License-Identifier: GPL-3.0-or-later
"""system.estimate: validate a request and predict how long it will take (no execution).

The prediction is the rolling average of the last successful runs of the same operation in this
Blender session (core.jobs.DURATIONS, fed by the executor). Nothing is persisted.
"""
from __future__ import annotations

from ..core import jobs, registry
from ..core.registry import operation

# TODO(assumption): the reference estimates a cost in vendor credits; MeshForge has no credits or
# paid services, so the estimate is time only (expected seconds), and only from local history.


@operation(name="system.estimate", category="system", mutates=False, side_effects="none",
           summary="Validate an operation request without running it and estimate its duration from past runs "
                   "(rolling average of this session) plus whether it mutates the scene.",
           params={"operation": {"type": "string", "minLength": 3, "maxLength": 80,
                                 "description": "Operation name, e.g. 'render.view'."},
                   "params": {"type": "object", "default": {},
                              "description": "Parameters that would be passed to the operation (validated against "
                                             "its schema; defaults are filled in the reply)."}},
           required=["operation"], units="seconds",
           limitations="Time only (no credits/costs). The estimate is the mean of at most the last 20 successful "
                       "runs of the same operation in this Blender session regardless of their parameters, so it is "
                       "rough for operations whose cost depends on mesh size or resolution; expected_seconds is null "
                       "until the operation has run once. Validation covers the schema only, not scene state "
                       "(missing objects are found at execution).",
           examples=[{"operation": "render.view", "params": {"view": "front", "resolution": 512}}])
def system_estimate(ctx, p):
    name = p["operation"]
    op = registry.get(name)                                   # unknown_operation
    validated = registry.validate_params(name, p["params"])   # invalid_params (nothing is executed)
    est = jobs.DURATIONS.estimate(name)
    out = {"operation": name, "valid": True, "mutates": op.mutates, "category": op.category,
           "requires": list(op.requires), "params": validated,
           "expected_seconds": None if est["expected_seconds"] is None else round(est["expected_seconds"], 4),
           "samples": est["samples"], "window": est["window"],
           "basis": "rolling_average" if est["samples"] else "no_history"}
    for k in ("min_seconds", "max_seconds", "last_seconds"):
        if k in est:
            out[k] = round(est[k], 4)
    if not est["samples"]:
        ctx.warn(f"no past runs of {name} in this session: expected_seconds is unknown")
    return out
