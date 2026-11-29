# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal, dependency-free JSON-Schema subset validator.

Supported keywords: type (string or list), properties, required,
additionalProperties (bool or schema), items, minItems, maxItems, enum, const,
minimum, maximum, exclusiveMinimum, exclusiveMaximum, minLength, maxLength,
pattern, default (applied by ``apply_defaults``), oneOf/anyOf (first match), description.
No eval/exec; no $ref.
"""
from __future__ import annotations

import math
import re
from typing import Any

_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "null": type(None),
}


class SchemaError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def _is_type(value: Any, t: str) -> bool:
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(float(value)))
    py = _TYPES.get(t)
    return py is not None and isinstance(value, py)


def validate(value: Any, schema: dict, path: str = "$", errors: list[str] | None = None) -> list[str]:
    errs = [] if errors is None else errors
    if not schema:
        return errs
    if "anyOf" in schema or "oneOf" in schema:
        options = schema.get("anyOf") or schema.get("oneOf")
        if not any(not validate(value, o, path, []) for o in options):
            errs.append(f"{path}: does not match any allowed form")
        return errs
    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if not any(_is_type(value, x) for x in types):
            errs.append(f"{path}: expected {'/'.join(types)}, got {type(value).__name__}")
            return errs
    if "const" in schema and value != schema["const"]:
        errs.append(f"{path}: must equal {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: must be one of {schema['enum']}")
    if _is_type(value, "number"):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: {value} > maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            errs.append(f"{path}: {value} <= exclusiveMinimum {schema['exclusiveMinimum']}")
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            errs.append(f"{path}: {value} >= exclusiveMaximum {schema['exclusiveMaximum']}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errs.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errs.append(f"{path}: longer than {schema['maxLength']}")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            errs.append(f"{path}: does not match pattern {schema['pattern']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errs.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errs.append(f"{path}: more than {schema['maxItems']} items")
        items = schema.get("items")
        if isinstance(items, dict):
            for i, v in enumerate(value):
                validate(v, items, f"{path}[{i}]", errs)
                if len(errs) > 50:
                    break
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for r in schema.get("required", []):
            if r not in value:
                errs.append(f"{path}: missing required '{r}'")
        addl = schema.get("additionalProperties", True)
        for k, v in value.items():
            if k in props:
                validate(v, props[k], f"{path}.{k}", errs)
            elif addl is False:
                errs.append(f"{path}: unknown property '{k}'")
            elif isinstance(addl, dict):
                validate(v, addl, f"{path}.{k}", errs)
    return errs


def apply_defaults(value: Any, schema: dict) -> Any:
    """Return a copy of *value* with object defaults filled recursively."""
    if isinstance(value, dict) and schema.get("type") in ("object", None):
        out = dict(value)
        for k, sub in schema.get("properties", {}).items():
            if k not in out and "default" in sub:
                d = sub["default"]
                out[k] = list(d) if isinstance(d, list) else (dict(d) if isinstance(d, dict) else d)
            if k in out:
                out[k] = apply_defaults(out[k], sub)
        return out
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [apply_defaults(v, schema["items"]) for v in value]
    return value


def check(value: Any, schema: dict) -> Any:
    """Validate and apply defaults; raise SchemaError on failure."""
    errs = validate(value, schema)
    if errs:
        raise SchemaError(errs)
    return apply_defaults(value, schema)


# Reusable schema fragments
VEC3 = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
VEC2 = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}
NAME = {"type": "string", "minLength": 1, "maxLength": 63, "pattern": r"[A-Za-z0-9_.\- ]+"}
OBJ_REF = {"type": "string", "minLength": 1, "maxLength": 128,
           "description": "Object reference: mf UUID or object name inside the MESH FORGE collection."}
