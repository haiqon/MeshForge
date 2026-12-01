# SPDX-License-Identifier: GPL-3.0-or-later
"""Operation registry.

Every modeling capability is an *operation*: a typed, documented, schema-validated
function executed on Blender's main thread. Operations are registered with the
``@operation`` decorator inside ``meshforge.ops.*`` modules.

Contract of an operation function::

    @operation(name="geometry.loft", category="surfaces", summary="...",
               params={...json schema properties...}, required=[...],
               side_effects="creates object", units="meters", limitations="...",
               examples=[{...}], mutates=True)
    def loft(ctx: OpContext, params: dict) -> dict:
        ...
        return {"objects": [ctx.describe(obj)], "metrics": {...}}

The returned dict is merged into the standard envelope by the executor
(status, revision, warnings, elapsed, artifacts).

COMMAND FORMAT (stable — modules ADD operations here, they do not change this shape):
name ``<module>.<verb>`` · category · summary · params (JSON-schema subset, object with
``additionalProperties: false``) · required · side_effects · units · limitations · examples ·
mutates · requires. Run any command in-process with ``meshforge.command(name, args)``
(see ``meshforge/command.py``); MCP tools route to the same executor path.
"""
from __future__ import annotations

import dataclasses
import threading
import time
from typing import Any, Callable

from . import schema as S


class OperationError(Exception):
    """Expected, user-facing failure (bad reference, impossible geometry...)."""

    def __init__(self, message: str, code: str = "operation_failed", details: Any = None):
        super().__init__(message)
        self.code = code
        self.details = details


class Cancelled(Exception):
    pass


@dataclasses.dataclass
class Operation:
    name: str
    fn: Callable[["OpContext", dict], dict]
    category: str
    summary: str
    schema: dict
    side_effects: str
    units: str
    limitations: str
    examples: list
    mutates: bool
    requires: tuple = ()   # capability names, e.g. ("cycles",)

    def describe(self) -> dict:
        return {
            "name": self.name, "category": self.category, "summary": self.summary,
            "params_schema": self.schema, "side_effects": self.side_effects,
            "units": self.units, "limitations": self.limitations,
            "examples": self.examples, "mutates": self.mutates,
            "requires": list(self.requires),
        }


_REGISTRY: dict[str, Operation] = {}
_LOCK = threading.Lock()


def operation(*, name: str, category: str, summary: str, params: dict | None = None,
              required: list | None = None, side_effects: str = "none",
              units: str = "meters, radians", limitations: str = "",
              examples: list | None = None, mutates: bool = True,
              requires: tuple = ()):
    if not name or "." not in name:
        raise ValueError("operation name must be '<module>.<verb>'")
    sch = {"type": "object", "properties": params or {}, "required": required or [],
           "additionalProperties": False}

    def deco(fn):
        op = Operation(name, fn, category, summary, sch, side_effects, units,
                       limitations, examples or [], mutates, tuple(requires))
        with _LOCK:
            if name in _REGISTRY and _REGISTRY[name].fn.__qualname__ != fn.__qualname__:
                raise ValueError(f"duplicate operation {name}")
            _REGISTRY[name] = op
        return fn
    return deco


def get(name: str) -> Operation:
    op = _REGISTRY.get(name)
    if op is None:
        import re as _re
        if not isinstance(name, str) or not _re.fullmatch(r"[a-z_]{1,24}\.[a-z0-9_]{1,48}", name):
            raise OperationError("unknown operation (invalid name)", "unknown_operation")  # never echo garbage
        raise OperationError(f"unknown operation '{name}'", "unknown_operation",
                             {"similar": [n for n in _REGISTRY if n.split(".")[-1] in name][:5]})
    return op


def all_operations() -> list[Operation]:
    return sorted(_REGISTRY.values(), key=lambda o: o.name)


def validate_params(name: str, params: dict) -> dict:
    op = get(name)
    try:
        return S.check(params if params is not None else {}, op.schema)
    except S.SchemaError as e:
        raise OperationError(f"invalid params for {name}: {e}", "invalid_params", e.errors)


class OpContext:
    """Per-call context handed to operation functions (main thread only)."""

    def __init__(self, job=None, artifact_dir: str | None = None, seed: int = 0):
        self.job = job
        self.warnings: list[str] = []
        self.artifacts: list[str] = []
        self.artifact_dir = artifact_dir
        self.seed = seed
        self.started = time.perf_counter()

    def warn(self, msg: str):
        self.warnings.append(str(msg))

    def artifact(self, path: str):
        self.artifacts.append(str(path))
        return path

    def check_cancel(self):
        if self.job is not None and self.job.cancel_requested:
            raise Cancelled("cancelled by request")

    def progress(self, fraction: float, message: str = ""):
        if self.job is not None:
            self.job.progress = max(0.0, min(1.0, float(fraction)))
            if message:
                self.job.message = message

    # convenience wrappers resolved lazily to keep this module bpy-free
    def resolve(self, ref: str, expect_type: str | None = None, managed: bool = False):
        """Resolve object; pass managed=True for any object the operation will modify."""
        from . import ids
        return ids.resolve(ref, expect_type, managed)

    def describe(self, obj) -> dict:
        from . import ids
        return ids.describe(obj)

    def new_object(self, name: str, data=None, collection=None):
        from . import ids
        return ids.new_object(name, data, collection)
