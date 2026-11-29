# SPDX-License-Identifier: GPL-3.0-or-later
"""Local asset library: each asset is a folder under <user data>/library/<name>/ holding
``<name>.blend`` (written with bpy.data.libraries.write), ``meta.json`` and an optional preview PNG."""
from __future__ import annotations

import datetime
import json
import pathlib
import shutil

import bpy
from mathutils import Vector

from ..core import ids, paths
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF, VEC3

_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
META = "meta.json"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def library_root() -> pathlib.Path:
    return paths.sub("library").resolve()


def _asset_dir(name: str) -> pathlib.Path:
    """Validated asset folder; rejects traversal and names unsafe on Windows."""
    if (not isinstance(name, str) or not name or name != name.strip(" .") or ".." in name
            or any(c in name for c in '/\\:*?"<>|') or name.split(".")[0].upper() in _RESERVED):
        raise OperationError(f"invalid asset name '{name}'", "invalid_name")
    root = library_root()
    d = (root / name).resolve()
    if d.parent != root:
        raise OperationError(f"invalid asset name '{name}'", "invalid_name")
    return d


def _read_meta(d: pathlib.Path) -> dict:
    try:
        return json.loads((d / META).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise OperationError(f"asset metadata unreadable in '{d.name}': {e}", "asset_corrupt")


def _existing(name: str) -> tuple[pathlib.Path, dict]:
    d = _asset_dir(name)
    if not (d / META).is_file():
        raise OperationError(f"asset '{name}' not found in library", "not_found",
                             {"assets": [m["name"] for m in _list()][:64]})
    return d, _read_meta(d)


def _list() -> list:
    out = []
    for d in sorted(library_root().iterdir()):
        if d.is_dir() and (d / META).is_file():
            try:
                out.append(json.loads((d / META).read_text(encoding="utf-8")))
            except (OSError, ValueError):
                out.append({"name": d.name, "error": "metadata unreadable"})
    return out


def _summary(m: dict) -> dict:
    keys = ("name", "version", "license", "description", "triangles", "created", "tags", "error")
    return {k: m[k] for k in keys if k in m}


def _with_paths(d: pathlib.Path, m: dict) -> dict:
    out = dict(m)
    out["blend_path"] = str(d / m["blend"]) if m.get("blend") else None
    out["preview_path"] = str(d / m["preview"]) if m.get("preview") else None
    return out


def _save(ctx, p) -> dict:
    for k in ("name", "objects", "license"):
        if k not in p:
            raise OperationError(f"save requires '{k}'", "invalid_params")
    d = _asset_dir(p["name"])
    if (d / META).exists() and not p["overwrite"]:
        raise OperationError(f"asset '{p['name']}' already exists (pass overwrite=true)", "already_exists")
    objs = []
    for ref in p["objects"]:
        o = ctx.resolve(ref)
        if o not in objs:
            objs.append(o)
    preview_src = None
    if "preview" in p:
        preview_src = paths.check_output_path(p["preview"], must_exist_parent=False)
        if not preview_src.is_file() or preview_src.suffix.lower() != ".png":
            raise OperationError(f"preview '{preview_src}' is not an existing PNG file", "not_found")
        with open(preview_src, "rb") as fh:
            if fh.read(8) != PNG_MAGIC:
                raise OperationError("preview is not a valid PNG", "invalid_params")
    bpy.context.view_layer.update()
    tris = 0
    lo, hi = Vector((float("inf"),) * 3), Vector((float("-inf"),) * 3)
    for o in objs:
        if o.type == "MESH":
            tris += sum(len(poly.vertices) - 2 for poly in o.data.polygons)
        if o.type in ("MESH", "CURVE", "SURFACE", "FONT", "META"):
            for c in o.bound_box:
                w = o.matrix_world @ Vector(c)
                lo = Vector(map(min, lo, w))
                hi = Vector(map(max, hi, w))
    sockets = list(p.get("sockets", []))
    known = {s.get("name") for s in sockets}
    for o in objs:  # empties named socket*/SOCKET_* become sockets automatically
        if o.type == "EMPTY" and o.name.lower().startswith("socket") and o.name not in known:
            sockets.append({"name": o.name, "location": [round(v, 6) for v in o.matrix_world.translation],
                            "rotation_euler": [round(v, 6) for v in o.matrix_world.to_euler("XYZ")],
                            "source": "empty"})
    d.mkdir(exist_ok=True)
    blend = d / f"{p['name']}.blend"
    bpy.data.libraries.write(str(blend), set(objs), fake_user=True, compress=True)
    meta = {
        "name": p["name"], "version": p["version"], "license": p["license"],
        "provenance": p.get("provenance", "created in MESH FORGE"),
        "description": p.get("description", ""), "tags": p.get("tags", []),
        "parameters": p.get("parameters", {}), "sockets": sockets,
        "created": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "objects": [o.name for o in objs],
        "object_types": {o.name: o.type for o in objs},
        "triangles": tris, "triangles_note": "base meshes, modifiers not applied",
        "dimensions": [round(v, 6) for v in (hi - lo)] if lo.x != float("inf") else None,
        "blend": blend.name, "preview": None, "blender": bpy.app.version_string, "format": 1,
    }
    if preview_src is not None:
        shutil.copyfile(preview_src, d / "preview.png")
        meta["preview"] = "preview.png"
    elif (d / "preview.png").exists():
        (d / "preview.png").unlink()
    (d / META).write_text(json.dumps(meta, indent=1), encoding="utf-8")
    ctx.artifact(str(blend))
    res = {"action": "save", "asset": _with_paths(d, meta), "file_size": blend.stat().st_size}
    if meta["preview"]:
        res["images"] = [str(d / "preview.png")]
    return res


def _load(ctx, p) -> dict:
    if "name" not in p:
        raise OperationError("load requires 'name'", "invalid_params")
    d, meta = _existing(p["name"])
    blend = d / meta.get("blend", "")
    if not blend.is_file():
        raise OperationError(f"asset file missing: {blend}", "asset_corrupt")
    before = {o.as_pointer() for o in bpy.data.objects}
    wanted = list(meta.get("objects", []))
    with bpy.data.libraries.load(str(blend), link=False) as (src, dst):
        names = [n for n in wanted if n in src.objects]
        dst.objects = list(names)
    if not names:
        raise OperationError("asset contains none of the objects listed in its metadata", "asset_corrupt")
    new = [o for o in bpy.data.objects if o.as_pointer() not in before]
    col = ids.managed_collection()
    off = Vector(p["location"])
    for o in new:
        for k in (ids.UUID_KEY, ids.REV_KEY):
            if k in o:
                del o[k]
        if o.name not in col.objects:
            col.objects.link(o)
        if o.parent is None:
            o.location = o.location + off
        ids.ensure_uuid(o)
        o["mf_asset"] = f"{meta['name']}@{meta.get('version', '')}"
        ids.bump(o)
    return {"action": "load", "objects": [ctx.describe(o) for o in new], "asset": _summary(meta),
            "license": meta.get("license"), "provenance": meta.get("provenance")}


_PARAMS = {
    "action": {"type": "string", "enum": ["list", "save", "load", "delete", "describe"]},
    "name": {**NAME, "description": "Asset name (folder name inside the library)."},
    "objects": {"type": "array", "items": OBJ_REF, "minItems": 1, "description": "save: objects to store."},
    "version": {"type": "string", "pattern": r"[0-9A-Za-z.\-+]{1,32}", "default": "1.0.0"},
    "license": {"type": "string", "minLength": 1, "maxLength": 200,
                "description": "save: license of the asset (e.g. 'CC0-1.0', 'proprietary'). Required."},
    "provenance": {"type": "string", "maxLength": 2000,
                   "description": "save: where the asset comes from (author, source, recipe id)."},
    "description": {"type": "string", "maxLength": 2000},
    "tags": {"type": "array", "items": {"type": "string", "maxLength": 64}, "maxItems": 32},
    "parameters": {"type": "object", "description": "save: free-form parameters used to build the asset."},
    "sockets": {"type": "array", "maxItems": 256, "items": {
        "type": "object", "required": ["name"],
        "properties": {"name": NAME, "location": VEC3, "rotation_euler": VEC3}},
        "description": "save: attachment points. Empties named 'socket*' among the objects are added automatically."},
    "preview": {"type": "string", "description": "save: existing PNG inside the allowed roots; copied into the asset."},
    "overwrite": {"type": "boolean", "default": False},
    "location": {**VEC3, "default": [0, 0, 0], "description": "load: offset applied to root objects."},
}


@operation(
    name="assets.manage", category="assets",
    summary="Local asset library: list / save / load / delete / describe assets (.blend + metadata JSON).",
    params=_PARAMS, required=["action"],
    side_effects="save/delete change files in the user library folder; load appends objects into MESHFORGE",
    limitations="One version per asset name (overwrite replaces it). Triangle count is of base meshes. "
                "Children of saved objects are not saved unless listed; parents and data dependencies are. "
                "delete removes the asset folder permanently.",
    examples=[{"action": "save", "name": "bolt_m8", "objects": ["Bolt"], "license": "CC0-1.0"},
              {"action": "load", "name": "bolt_m8", "location": [1, 0, 0]}])
def assets_manage(ctx, p):
    act = p["action"]
    if act == "list":
        items = _list()
        return {"action": "list", "library": str(library_root()), "count": len(items),
                "assets": [_summary(m) for m in items]}
    if act == "save":
        return _save(ctx, p)
    if act == "load":
        return _load(ctx, p)
    if "name" not in p:
        raise OperationError(f"{act} requires 'name'", "invalid_params")
    d, meta = _existing(p["name"])
    if act == "describe":
        res = {"action": "describe", "asset": _with_paths(d, meta)}
        if meta.get("preview") and (d / meta["preview"]).is_file():
            res["images"] = [str(d / meta["preview"])]
        return res
    shutil.rmtree(d)
    return {"action": "delete", "deleted": p["name"], "remaining": len(_list())}


@operation(name="assets.list", category="assets", mutates=False, side_effects="none",
           summary="Read-only list of the local asset library (same as assets.manage action=list, no checkpoint).",
           params={}, examples=[{}])
def assets_list(ctx, p):
    items = _list()
    return {"library": str(library_root()), "count": len(items), "assets": [_summary(m) for m in items]}
