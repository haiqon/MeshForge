# SPDX-License-Identifier: GPL-3.0-or-later
"""System/scene operations: inspection, adoption of user objects, checkpoints, test wait."""
from __future__ import annotations

import json
import time

import bpy

from ..core import ids, paths, transactions
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF, VEC3


@operation(name="scene.inspect", category="scene", mutates=False, side_effects="none",
           summary="List scene objects (default: MESHFORGE collection only) with UUID, revision, dims, tris; "
                   "paged with offset/limit (objects sorted by name).",
           params={"scope": {"type": "string", "enum": ["managed", "all", "asset"], "default": "managed",
                             "description": "asset = only the active asset's collection"},
                   "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 200,
                             "description": "Page size."},
                   "offset": {"type": "integer", "minimum": 0, "default": 0,
                              "description": "Index of the first object of the page (use next_offset of the "
                                             "previous page)."},
                   "include_auxiliary": {"type": "boolean", "default": True,
                                         "description": "false = leave out LOD / collision helper objects "
                                                        "(mf_role), like the render and QA defaults."},
                   "types": {"type": "array", "maxItems": 12,
                             "items": {"type": "string", "enum": ["MESH", "EMPTY", "LIGHT", "CAMERA", "CURVE",
                                                                  "ARMATURE"]},
                             "description": "Only objects of these types (default: every type)."}},
           limitations="Paging is by name order at call time; objects created or deleted between pages shift "
                       "the pages (compare scene_revision). metrics count ALL matching objects, not just the "
                       "returned page.",
           examples=[{"scope": "managed"}, {"scope": "asset", "offset": 200, "limit": 200,
                                            "include_auxiliary": False}])
def scene_inspect(ctx, p):
    col = bpy.data.collections.get(ids.COLLECTION)
    if p["scope"] == "asset":
        col = ids.active_asset_collection()
        if col is None:
            raise OperationError("no active asset", "not_found")
        p = dict(p, scope="managed")
    objs = list(col.all_objects) if (p["scope"] == "managed" and col) else (
        [] if p["scope"] == "managed" else list(bpy.context.scene.objects))
    aux = [o for o in objs if ids.is_auxiliary(o)]
    if not p["include_auxiliary"]:
        objs = [o for o in objs if not ids.is_auxiliary(o)]
    if p.get("types"):
        objs = [o for o in objs if o.type in p["types"]]
    objs.sort(key=lambda o: o.name)
    tris = sum(sum(len(f.vertices) - 2 for f in o.data.polygons) for o in objs if o.type == "MESH")
    by_type = {}
    for o in objs:
        by_type[o.type] = by_type.get(o.type, 0) + 1
    off, lim = p["offset"], p["limit"]
    page = objs[off: off + lim]
    out = [ids.describe(o) for o in page]
    nxt = off + len(page)
    return {"objects": out, "count": len(objs), "offset": off, "returned": len(out),
            "truncated": nxt < len(objs), "next_offset": nxt if nxt < len(objs) else None,
            "auxiliary": {"count": len(aux), "included": bool(p["include_auxiliary"])},
            "metrics": {"triangles_base_mesh": tris, "objects_by_type": by_type},
            "scene_revision": ids.scene_rev(),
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
           side_effects="deletes managed objects and their child SOCKET_* empties; removes the managed "
                        "sub-collections this leaves empty",
           summary="Delete managed objects (never user objects outside MESHFORGE) together with the SOCKET_* "
                   "empties parented to them, and/or whole managed sub-collections (e.g. an env.layout) with "
                   "everything inside. Sub-collections left empty are removed too.",
           params={"objects": {"type": "array", "items": OBJ_REF, "minItems": 1, "maxItems": 500},
                   "collections": {"type": "array", "items": NAME, "minItems": 1, "maxItems": 50,
                                   "description": "Sub-collections of MESHFORGE to delete with all their "
                                                  "objects and child collections (not MESHFORGE itself)."},
                   "remove_empty_collections": {"type": "boolean", "default": True,
                                                "description": "Remove managed sub-collections that held a "
                                                               "deleted object and are now empty (no objects, "
                                                               "no child collections). The MESHFORGE root and "
                                                               "asset collections (MF_<asset>) are kept."}},
           limitations="Give 'objects' and/or 'collections' (at least one). Only socket empties (custom prop "
                       "mf_socket) directly parented to a deleted object are "
                       "removed with it (reported as deleted_sockets); other children are kept and become "
                       "unparented at their current world transform. Deleting an asset collection (MF_<asset>) "
                       "by name removes its objects but does not delete the asset workspace folder.",
           examples=[{"objects": ["Crate"]}, {"collections": ["Plan"]}])
def scene_delete(ctx, p):
    if not p.get("objects") and not p.get("collections"):
        raise OperationError("give 'objects' and/or 'collections'", "invalid_params")
    root = bpy.data.collections.get(ids.COLLECTION)
    managed_cols = {c.name: c for c in root.children_recursive} if root else {}
    del_cols = []
    for name in p.get("collections", []):
        if name == ids.COLLECTION:
            raise OperationError(f"the {ids.COLLECTION} root collection cannot be deleted", "invalid_params")
        c = managed_cols.get(name)
        if c is None:
            code = "not_managed" if bpy.data.collections.get(name) is not None else "not_found"
            raise OperationError(f"collection '{name}' is not a sub-collection of {ids.COLLECTION}", code)
        if c not in del_cols:
            del_cols.append(c)
    targets = []
    for r in p.get("objects", []):
        o = ctx.resolve(r, managed=True)
        if o not in targets:
            targets.append(o)
    for c in del_cols:
        for o in c.all_objects:
            if o not in targets:
                targets.append(o)
    touched = list(dict.fromkeys(c.name for o in targets for c in o.users_collection if c.name in managed_cols))
    parent_of = {ch.name: q.name for q in managed_cols.values() for ch in q.children}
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
    removed_cols = []
    # collections are handled by NAME from here on: removing one invalidates Python references to it
    for name in [sub.name for c in del_cols for sub in list(c.children_recursive) + [c]]:
        sub = bpy.data.collections.get(name)       # explicit: the collection and every child collection
        if sub is not None and name not in removed_cols and not sub.all_objects:
            removed_cols.append(name)
            bpy.data.collections.remove(sub)
    if p["remove_empty_collections"]:
        pending = [n for n in touched if n not in removed_cols]
        while pending:
            name = pending.pop()
            c = bpy.data.collections.get(name)
            if c is None or name in removed_cols or c.objects or c.children or "mf_asset" in c:
                continue
            removed_cols.append(name)
            bpy.data.collections.remove(c)
            if name in parent_of:                  # a parent that only held this collection is empty now
                pending.append(parent_of[name])
    ids.scene_bump()
    return {"deleted": names, "deleted_sockets": socket_names, "removed_collections": sorted(removed_cols)}


@operation(name="scene.set_role", category="scene",
           side_effects="sets/clears the custom properties mf_role and mf_walkable (and display options) on "
                        "managed objects",
           summary="Tag managed objects as auxiliary helpers (role collision / lod: left out of default render, "
                   "QA and navigation obstacle lists, like the helpers made by optimization.collision / "
                   "optimization.lod) and/or declare meshes walkable for env.navigation_check. Use it for "
                   "hand-made collision meshes and platforms.",
           params={"objects": {"type": "array", "items": OBJ_REF, "minItems": 1, "maxItems": 2000},
                   "role": {"type": "string", "enum": ["collision", "lod", "none"],
                            "description": "collision / lod = auxiliary helper (mf_role); none = clear the "
                                           "role (a normal asset object again). Omit to leave it unchanged."},
                   "walkable": {"type": "boolean",
                                "description": "true = upward-facing surfaces of the mesh are walkable in "
                                               "env.navigation_check (mf_walkable); false = clear."},
                   "collision_for": dict(OBJ_REF, description="role=collision: the render object this "
                                                              "collision mesh belongs to (stored as "
                                                              "mf_collision_for = its UUID)."),
                   "display": {"type": "boolean", "default": True,
                               "description": "role=collision: show as wireframe and hide from renders "
                                              "(like generated proxies); role=none: restore textured "
                                              "display and render visibility."}},
           required=["objects"], mutates=True,
           limitations="Give 'role' and/or 'walkable'. The role does not rename objects: engine collision "
                       "naming (Godot '-convcolonly'/'-colonly', Unreal 'UCX_') is still what exporters and "
                       "importers use. walkable needs MESH objects. An object cannot be auxiliary and walkable "
                       "at once (auxiliary objects are not part of the navigation scene).",
           examples=[{"objects": ["Console_col-convcolonly"], "role": "collision", "collision_for": "Console"},
                     {"objects": ["Platform", "Step_A"], "walkable": True}])
def scene_set_role(ctx, p):
    if "role" not in p and "walkable" not in p:
        raise OperationError("give 'role' and/or 'walkable'", "invalid_params")
    if "collision_for" in p and p.get("role") != "collision":
        raise OperationError("collision_for needs role='collision'", "invalid_params")
    objs = []
    for r in p["objects"]:
        o = ctx.resolve(r, managed=True)
        if o not in objs:
            objs.append(o)
    owner = ctx.resolve(p["collision_for"], managed=True) if "collision_for" in p else None
    if owner is not None and owner in objs:
        raise OperationError("collision_for cannot be one of the tagged objects", "invalid_params")
    role, walk = p.get("role"), p.get("walkable")
    for o in objs:
        new_role = (None if role == "none" else role) if role is not None else o.get(ids.ROLE_KEY)
        new_walk = walk if walk is not None else bool(o.get(ids.WALKABLE_KEY))
        if walk and o.type != "MESH":
            raise OperationError(f"'{o.name}' is {o.type}; only meshes can be walkable", "wrong_type")
        if new_walk and new_role in ids.AUX_ROLES:
            raise OperationError(f"'{o.name}' cannot be both auxiliary ({new_role}) and walkable",
                                 "invalid_params")
    for o in objs:
        if role is not None:
            if role == "none":
                was = o.get(ids.ROLE_KEY)
                for k in (ids.ROLE_KEY, "mf_collision_for"):
                    if k in o:
                        del o[k]
                if p["display"] and was == "collision":
                    o.display_type = "TEXTURED"
                    o.hide_render = False
            else:
                o[ids.ROLE_KEY] = role
                if role == "collision":
                    if owner is not None:
                        o["mf_collision_for"] = ids.ensure_uuid(owner)
                    if p["display"]:
                        o.display_type = "WIRE"
                        o.hide_render = True
        if walk is not None:
            if walk:
                o[ids.WALKABLE_KEY] = True
            elif ids.WALKABLE_KEY in o:
                del o[ids.WALKABLE_KEY]
        ids.bump(o)
    return {"objects": [ids.describe(o) for o in objs[:50]], "objects_truncated": len(objs) > 50,
            "tagged": [{"name": o.name, "role": o.get(ids.ROLE_KEY), "walkable": bool(o.get(ids.WALKABLE_KEY)),
                        "auxiliary": ids.is_auxiliary(o)} for o in objs]}


@operation(name="scene.instance", category="scene",
           side_effects="creates managed objects that share the source object's data (and its snap empties)",
           summary="Place linked-data instances of a managed object (e.g. a customised kit module): every "
                   "instance shares the source's mesh data and has its own transform; custom properties (kit "
                   "metadata, snap data), modifiers and material slots are carried over.",
           params={"object": OBJ_REF,
                   "placements": {"type": "array", "minItems": 1, "maxItems": 2000,
                                  "items": {"type": "object", "additionalProperties": False,
                                            "required": ["location"],
                                            "properties": {
                                                "location": dict(VEC3, description="World position (m)."),
                                                "rotation": dict(VEC3, description="XYZ euler, RADIANS. Default: "
                                                                                   "the source's world rotation."),
                                                "scale": dict(VEC3, description="Default: the source's scale."),
                                                "name": dict(NAME, description="Default: <source>_inst_NNN.")}}},
                   "collection": dict(NAME, description="Existing collection inside MESHFORGE to link the "
                                                        "instances to. Default: the source's collection."),
                   "snap_empties": {"type": "boolean", "default": True,
                                    "description": "Also duplicate the source's child SNAP empties (mf_env_snap) "
                                                   "under each instance as SNAP_<instance>_<snap>."}},
           required=["object", "placements"], units="meters, radians",
           limitations="Instances are unparented (placements are world transforms). Mesh data is SHARED: any "
                       "geometry/UV edit of one instance changes all of them; per-instance mesh edits need "
                       "scene.adopt-style copies instead. Kit instances keep the source's mf_env_* metadata "
                       "(including mf_env_layout, so they count as modules of that layout) but not its "
                       "mf_env_cell. SOCKET_* empties and other children are not duplicated. Runs in the "
                       "operation transaction like every mutating op (rolled back on failure, restorable via "
                       "checkpoints).",
           examples=[{"object": "KIT_wall_custom", "placements": [{"location": [2, 0, 0]},
                                                                 {"location": [4, 0, 0], "rotation": [0, 0, 1.570796]}]}])
def scene_instance(ctx, p):
    src = ctx.resolve(p["object"], managed=True)
    if src.data is None:
        raise OperationError(f"'{src.name}' has no data to share (empty)", "wrong_type")
    root = ids.managed_collection()
    if p.get("collection"):
        col = bpy.data.collections.get(p["collection"])
        if col is None:
            raise OperationError(f"collection '{p['collection']}' not found", "not_found")
        if col is not root and col.name not in {c.name for c in root.children_recursive}:
            raise OperationError(f"collection '{p['collection']}' is outside {ids.COLLECTION}", "not_managed")
    else:
        managed = {root.name} | {c.name for c in root.children_recursive}
        col = next((c for c in src.users_collection if c.name in managed), root)
    names, n = [], 1
    for pl in p["placements"]:
        nm = pl.get("name")
        if nm is None:
            while f"{src.name}_inst_{n:03d}" in bpy.data.objects or f"{src.name}_inst_{n:03d}" in names:
                n += 1
            nm = f"{src.name}_inst_{n:03d}"
        elif nm in bpy.data.objects or nm in names:
            raise OperationError(f"object '{nm}' already exists", "already_exists")
        if len(nm.encode()) > 63:
            raise OperationError(f"name '{nm}' exceeds Blender's 63 byte limit", "name_too_long")
        names.append(nm)
    bpy.context.view_layer.update()
    src_rot = src.matrix_world.to_euler("XYZ")
    snaps = [c for c in src.children if c.type == "EMPTY" and "mf_env_snap" in c] if p["snap_empties"] else []
    out, empties = [], []
    for i, (pl, nm) in enumerate(zip(p["placements"], names)):
        if i % 50 == 0:
            ctx.check_cancel()
        o = src.copy()                       # object copy: data, modifiers, material slots, custom props shared/copied
        for k in (ids.UUID_KEY, ids.REV_KEY, "mf_env_cell"):
            if k in o:
                del o[k]
        o.name = nm
        o.parent = None
        o.matrix_parent_inverse.identity()
        o.rotation_mode = "XYZ"
        o.location = pl["location"]
        o.rotation_euler = pl.get("rotation", src_rot)
        o.scale = pl.get("scale", src.scale)
        o["mf_instance_of"] = src.name
        col.objects.link(o)
        ids.ensure_uuid(o)
        ids.bump(o)
        for c in snaps:
            e = c.copy()
            for k in (ids.UUID_KEY, ids.REV_KEY):
                if k in e:
                    del e[k]
            e.name = f"SNAP_{o.name}_{c['mf_env_snap']}"
            e.parent = o
            col.objects.link(e)
            ids.ensure_uuid(e)
            ids.bump(e)
            empties.append(e.name)
        out.append(o)
    bpy.context.view_layer.update()
    return {"objects": [ids.describe(o) for o in out[:40]], "objects_truncated": len(out) > 40,
            "instance_names": [o.name for o in out], "snap_empties": empties, "collection": col.name,
            "metrics": {"instances": len(out), "shared_data": src.data.name, "data_users": src.data.users}}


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
           summary="List objects of an asset collection (default: active asset), including objects in its "
                   "sub-collections (env.layout / props / lights collections created while the asset is active).",
           params={"asset": {"type": "string", "pattern": r"[A-Za-z0-9_\-]{1,60}"}})
def asset_objects(ctx, p):
    name = p.get("asset") or bpy.context.scene.get(ids.ASSET_KEY)
    col = bpy.data.collections.get(f"MF_{name}") if name else None
    if col is None:
        raise OperationError("no such asset collection (or no active asset)", "not_found")
    subs = {c.name: [o.name for o in c.objects] for c in col.children_recursive}
    return {"asset": name, "objects": [ids.describe(o) for o in col.all_objects], "count": len(col.all_objects),
            "direct_objects": [o.name for o in col.objects], "sub_collections": subs}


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
