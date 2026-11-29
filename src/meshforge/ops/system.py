# SPDX-License-Identifier: GPL-3.0-or-later
"""System/scene operations: inspection, adoption of user objects, checkpoints, test wait."""
from __future__ import annotations

import json
import time

import bpy

from ..core import ids, paths, transactions
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF


@operation(name="scene.inspect", category="scene", mutates=False, side_effects="none",
           summary="List scene objects (default: MESHFORGE collection only) with UUID, revision, dims, tris.",
           params={"scope": {"type": "string", "enum": ["managed", "all", "asset"], "default": "managed",
                             "description": "asset = only the active asset's collection"},
                   "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 200}},
           examples=[{"scope": "managed"}])
def scene_inspect(ctx, p):
    col = bpy.data.collections.get(ids.COLLECTION)
    if p["scope"] == "asset":
        col = ids.active_asset_collection()
        if col is None:
            raise OperationError("no active asset", "not_found")
        p = dict(p, scope="managed")
    objs = list(col.all_objects) if (p["scope"] == "managed" and col) else (
        [] if p["scope"] == "managed" else list(bpy.context.scene.objects))
    tris = 0
    out = []
    for o in objs[: p["limit"]]:
        d = ids.describe(o)
        tris += d.get("mesh", {}).get("triangles", 0)
        out.append(d)
    return {"objects": out, "count": len(objs), "truncated": len(objs) > p["limit"],
            "metrics": {"triangles_base_mesh": tris}, "scene_revision": ids.scene_rev(),
            "unit_system": bpy.context.scene.unit_settings.system,
            "scale_length": bpy.context.scene.unit_settings.scale_length}


@operation(name="scene.inspect_object", category="scene", mutates=False,
           summary="Detailed description of one object: transforms, bounds, modifiers, materials, custom props.",
           params={"object": OBJ_REF}, required=["object"])
def scene_inspect_object(ctx, p):
    o = ctx.resolve(p["object"])
    d = ids.describe(o)
    from mathutils import Vector
    bb = [o.matrix_world @ Vector(c) for c in o.bound_box]
    d["world_bounds"] = {"min": [round(min(v[i] for v in bb), 6) for i in range(3)],
                         "max": [round(max(v[i] for v in bb), 6) for i in range(3)]}
    d["custom_properties"] = {k: (v if isinstance(v, (int, float, str)) else str(v)) for k, v in o.items()
                              if not k.startswith("_")}
    if o.type == "MESH":
        d["modifiers"] = []
        for m in o.modifiers:
            md = {"name": m.name, "type": m.type, "show_viewport": m.show_viewport}
            for attr in ("levels", "width", "segments", "thickness", "count", "operation", "ratio", "angle_limit"):
                if hasattr(m, attr):
                    v = getattr(m, attr)
                    md[attr] = v if isinstance(v, (int, float, str, bool)) else str(v)
            d["modifiers"].append(md)
        d["uv_layers"] = [u.name for u in o.data.uv_layers]
        d["attributes"] = [{"name": a.name, "domain": a.domain, "type": a.data_type} for a in o.data.attributes
                           if not a.name.startswith(".")]
    d["children"] = [c.name for c in o.children]
    return {"objects": [d]}


@operation(name="scene.adopt", category="scene", side_effects="creates a copy inside MESHFORGE collection",
           summary="Copy a user object into the MESHFORGE collection so it can be edited non-destructively.",
           params={"object": OBJ_REF, "name": NAME, "hide_original": {"type": "boolean", "default": False}},
           required=["object"])
def scene_adopt(ctx, p):
    src = ctx.resolve(p["object"])
    if ids.is_managed(src):
        raise OperationError("object is already managed", "already_managed")
    o = src.copy()
    if src.data is not None:
        o.data = src.data.copy()
    for k in (ids.UUID_KEY, ids.REV_KEY):
        if k in o:
            del o[k]
    o.name = p.get("name") or (src.name + "_mf")
    ids.managed_collection().objects.link(o)
    ids.ensure_uuid(o)
    ids.bump(o)
    if p["hide_original"]:
        src.hide_set(True)
    return {"objects": [ids.describe(o)], "source": src.name}


@operation(name="scene.delete", category="scene",
           side_effects="deletes managed objects and their child SOCKET_* empties",
           summary="Delete managed objects (never user objects outside MESHFORGE) together with the SOCKET_* "
                   "empties parented to them.",
           params={"objects": {"type": "array", "items": OBJ_REF, "minItems": 1, "maxItems": 500}},
           required=["objects"],
           limitations="Only socket empties (custom prop mf_socket) directly parented to a deleted object are "
                       "removed with it (reported as deleted_sockets); other children are kept and become "
                       "unparented at their current world transform.")
def scene_delete(ctx, p):
    targets = []
    for r in p["objects"]:
        o = ctx.resolve(r, managed=True)
        if o not in targets:
            targets.append(o)
    sockets = []
    for o in targets:
        for c in o.children:
            if c.type == "EMPTY" and "mf_socket" in c and ids.is_managed(c) and c not in targets and c not in sockets:
                sockets.append(c)
    keep = [(c, c.matrix_world.copy()) for o in targets for c in o.children if c not in targets and c not in sockets]
    names, socket_names = [o.name for o in targets], [c.name for c in sockets]
    for o in targets + sockets:
        data = o.data
        bpy.data.objects.remove(o, do_unlink=True)
        if data is not None and data.users == 0 and hasattr(bpy.data, "meshes") and isinstance(data, bpy.types.Mesh):
            bpy.data.meshes.remove(data)
    for c, mw in keep:                     # surviving children keep their world placement
        c.matrix_world = mw
    ids.scene_bump()
    return {"deleted": names, "deleted_sockets": socket_names}


@operation(name="scene.transform", category="scene", side_effects="modifies object transform",
           summary="Set location/rotation(radians, XYZ euler)/scale/parent of a managed object.",
           params={"object": OBJ_REF, "location": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                   "rotation": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                   "scale": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                   "parent": {"type": ["string", "null"]},
                   "expected_revision": {"type": "integer"}},
           required=["object"])
def scene_transform(ctx, p):
    o = ctx.resolve(p["object"], managed=True)
    ids.check_revision(o, p.get("expected_revision"))
    if "location" in p:
        o.location = p["location"]
    if "rotation" in p:
        o.rotation_mode = "XYZ"
        o.rotation_euler = p["rotation"]
    if "scale" in p:
        o.scale = p["scale"]
    if "parent" in p:
        if p["parent"] is None:
            mw = o.matrix_world.copy()
            o.parent = None
            o.matrix_world = mw
        else:
            par = ctx.resolve(p["parent"], managed=True)
            if par == o:
                raise OperationError("object cannot parent itself", "invalid_params")
            mw = o.matrix_world.copy()
            o.parent = par
            o.matrix_parent_inverse = par.matrix_world.inverted()
            o.matrix_world = mw
    ids.bump(o)
    bpy.context.view_layer.update()
    return {"objects": [ids.describe(o)]}


@operation(name="system.checkpoint_create", category="system", mutates=False,
           side_effects="writes a .blend snapshot to the user data directory",
           summary="Persistent checkpoint of the MESHFORGE collection.",
           params={"label": {"type": "string", "pattern": r"[A-Za-z0-9_\-]{1,40}", "default": "checkpoint"}})
def checkpoint_create(ctx, p):
    s = transactions.snapshot(p["label"], persistent=True)
    return {"checkpoint": {k: v for k, v in s.meta.items() if k != "names"}}


@operation(name="system.checkpoint_restore", category="system", side_effects="replaces MESHFORGE collection content",
           summary="Restore a checkpoint by id/label ({checkpoint: id}); without 'checkpoint' (or action=list) "
                   "list the checkpoints.",
           params={"action": {"type": "string", "enum": ["list", "restore"],
                              "description": "Default: 'restore' when 'checkpoint' is given, else 'list'. "
                                             "action=list with a checkpoint is rejected (ambiguous)."},
                   "checkpoint": {"type": "string", "maxLength": 80,
                                  "description": "Checkpoint id or label (from system.checkpoint_create / the list)."}},
           examples=[{"checkpoint": "cp_id_or_label"}, {"action": "list"}])
def checkpoint_restore(ctx, p):
    cp = p.get("checkpoint")
    action = p.get("action") or ("restore" if cp is not None else "list")
    if action == "list":
        if cp is not None:
            raise OperationError("action=list does not take 'checkpoint'; omit action (or use action=restore) to "
                                 "restore it", "invalid_params")
        return {"action": "list", "checkpoints": transactions.list_checkpoints()}
    if not cp:
        raise OperationError("checkpoint id or label required for restore", "invalid_params")
    snap = transactions.load_checkpoint(cp)
    return {"action": "restore", "checkpoint": cp, "restored": transactions.restore(snap)}


@operation(name="system.wait", category="system", mutates=False,
           summary="Cooperative wait (testing cancellation/timeouts). Checks cancellation every 50 ms.",
           params={"seconds": {"type": "number", "minimum": 0, "maximum": 30, "default": 1}})
def system_wait(ctx, p):
    end = time.perf_counter() + p["seconds"]
    while time.perf_counter() < end:
        ctx.check_cancel()
        ctx.progress(1 - (end - time.perf_counter()) / max(p["seconds"], 1e-6))
        time.sleep(0.05)
    return {"waited": p["seconds"]}


@operation(name="asset.create", category="workflow", mutates=True,
           side_effects="creates asset output folder with brief.json; makes the asset active so new objects go to "
                        "collection MESHFORGE/MF_<asset>",
           summary="Create an asset workspace folder (outputs/<asset>/) and record the brief and chosen profile.",
           params={"asset": {"type": "string", "pattern": r"[A-Za-z0-9_\-]{1,60}"},
                   "brief": {"type": "object"},
                   "profile": {"type": "string", "enum": ["small_prop", "large_prop", "hero_mech", "stylized_character",
                                                          "environment_module", "ps1", "custom"], "default": "custom"},
                   "triangle_budget": {"type": "integer", "minimum": 12, "maximum": 5_000_000},
                   "target_engine": {"type": "string", "enum": ["godot", "unreal", "unity", "generic"], "default": "godot"}},
           required=["asset", "brief"])
def asset_create(ctx, p):
    if paths.is_reserved_name(p["asset"]):
        raise OperationError("Windows reserved device name", "invalid_params")
    d = paths.outputs() / p["asset"]
    for s in ("renders", "exports", "qa", "source"):
        (d / s).mkdir(parents=True, exist_ok=True)
    brief = {"asset": p["asset"], "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "profile": p["profile"],
             "triangle_budget": p.get("triangle_budget"), "target_engine": p["target_engine"], "brief": p["brief"]}
    bp = d / "brief.json"
    bp.write_text(json.dumps(brief, indent=1, ensure_ascii=False), encoding="utf-8")
    ctx.artifact(str(bp))
    bpy.context.scene[ids.ASSET_KEY] = p["asset"]
    col = ids.active_asset_collection()
    return {"asset_dir": str(d), "brief_path": str(bp), "collection": col.name, "active_asset": p["asset"]}


@operation(name="asset.activate", category="workflow",
           summary="Set (or clear with asset=null) the active asset: new objects go to its collection MF_<asset>.",
           params={"asset": {"type": ["string", "null"], "pattern": r"[A-Za-z0-9_\-]{1,60}"}}, required=["asset"],
           side_effects="sets scene active-asset property")
def asset_activate(ctx, p):
    sc = bpy.context.scene
    if p["asset"] is None:
        sc.pop(ids.ASSET_KEY, None)
        return {"active_asset": None}
    if not (paths.outputs() / p["asset"]).is_dir():
        raise OperationError(f"asset '{p['asset']}' has no workspace; call asset.create first", "not_found")
    sc[ids.ASSET_KEY] = p["asset"]
    col = ids.active_asset_collection()
    return {"active_asset": p["asset"], "collection": col.name, "objects": [o.name for o in col.all_objects]}


@operation(name="asset.objects", category="workflow", mutates=False,
           summary="List objects of an asset collection (default: active asset).",
           params={"asset": {"type": "string", "pattern": r"[A-Za-z0-9_\-]{1,60}"}})
def asset_objects(ctx, p):
    name = p.get("asset") or bpy.context.scene.get(ids.ASSET_KEY)
    col = bpy.data.collections.get(f"MF_{name}") if name else None
    if col is None:
        raise OperationError("no such asset collection (or no active asset)", "not_found")
    return {"asset": name, "objects": [ids.describe(o) for o in col.all_objects]}


_TEXT_EXT = (".json", ".md", ".txt")
_RESERVED_FILES = {"qa.json", "brief.json", "export_last.json"}


@operation(name="asset.save_file", category="workflow", mutates=False,
           side_effects="writes a text file inside the asset workspace",
           summary="Save a text artifact (recipe.json, iteration_log.md, notes) into outputs/<asset>/.",
           params={"asset": {"type": "string", "pattern": r"[A-Za-z0-9_\-]{1,60}"},
                   "filename": {"type": "string", "pattern": r"[A-Za-z0-9_\-][A-Za-z0-9_.\-]{0,80}"},
                   "content": {"type": "string", "maxLength": 1_000_000},
                   "json": {"description": "Alternative to content: any JSON value, written pretty-printed."},
                   "overwrite": {"type": "boolean", "default": True}},
           required=["asset", "filename"],
           limitations="Only .json/.md/.txt files, max 1 MB, inside the asset folder (no subfolders).")
def asset_save_file(ctx, p):
    fn = p["filename"]
    if not fn.lower().endswith(_TEXT_EXT) or ".." in fn:
        raise OperationError(f"filename must end with {_TEXT_EXT} and contain no '..'", "invalid_params")
    if fn.lower() in _RESERVED_FILES:
        raise OperationError(f"{fn} is written only by MESH FORGE itself (QA/brief/export records)", "reserved_file")
    if paths.is_reserved_name(fn) or paths.is_reserved_name(p["asset"]):
        raise OperationError("Windows reserved device name", "invalid_params")
    d = paths.outputs() / p["asset"]
    if not d.is_dir():
        raise OperationError(f"asset '{p['asset']}' has no workspace; call asset.create first", "not_found")
    if ("content" in p) == ("json" in p):
        raise OperationError("give exactly one of content / json", "invalid_params")
    target = d / fn
    if target.exists() and not p["overwrite"]:
        raise OperationError(f"{fn} exists (overwrite=false)", "exists")
    text = p["content"] if "content" in p else json.dumps(p["json"], indent=1, ensure_ascii=False)
    target.write_text(text, encoding="utf-8")
    ctx.artifact(str(target))
    return {"path": str(target), "bytes": len(text.encode("utf-8"))}
