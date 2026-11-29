# SPDX-License-Identifier: GPL-3.0-or-later
"""Stable object identity, managed collection and revisions (main thread only)."""
from __future__ import annotations

import uuid

import bpy

from .registry import OperationError

COLLECTION = "MESHFORGE"
UUID_KEY = "mf_uuid"
REV_KEY = "mf_rev"
SCENE_REV_KEY = "mf_scene_rev"


def managed_collection(scene=None) -> bpy.types.Collection:
    scene = scene or bpy.context.scene
    col = bpy.data.collections.get(COLLECTION)
    if col is None:
        col = bpy.data.collections.new(COLLECTION)
    if col.name not in scene.collection.children:
        scene.collection.children.link(col)
    return col


def ensure_uuid(obj) -> str:
    u = obj.get(UUID_KEY)
    if not u:
        u = uuid.uuid4().hex
        obj[UUID_KEY] = u
        obj[REV_KEY] = 0
    return u


def bump(obj) -> int:
    ensure_uuid(obj)
    obj[REV_KEY] = int(obj.get(REV_KEY, 0)) + 1
    scene_bump()
    return obj[REV_KEY]


def scene_rev() -> int:
    return int(bpy.context.scene.get(SCENE_REV_KEY, 0))


def scene_bump() -> int:
    sc = bpy.context.scene
    sc[SCENE_REV_KEY] = int(sc.get(SCENE_REV_KEY, 0)) + 1
    return sc[SCENE_REV_KEY]


def find_by_uuid(u: str):
    for o in bpy.data.objects:
        if o.get(UUID_KEY) == u:
            return o
    return None


def is_managed(obj) -> bool:
    col = bpy.data.collections.get(COLLECTION)
    return col is not None and obj.name in col.all_objects


def resolve(ref: str, expect_type: str | None = None, managed: bool = False):
    """Find object by mf UUID or name. ``managed=True`` (required for mutation) rejects
    objects outside the MESHFORGE collection so user content is never modified."""
    if not isinstance(ref, str) or not ref:
        raise OperationError("object reference must be a non-empty string", "bad_reference")
    obj = find_by_uuid(ref) if len(ref) == 32 else None
    if obj is None:
        obj = bpy.data.objects.get(ref)
    if obj is None:
        raise OperationError(f"object '{ref}' not found", "not_found")
    if expect_type and obj.type != expect_type:
        raise OperationError(f"object '{obj.name}' is {obj.type}, expected {expect_type}", "wrong_type")
    if managed and not is_managed(obj):
        raise OperationError(f"object '{obj.name}' is not in the {COLLECTION} collection; "
                             "use scene.adopt to copy it in before editing", "not_managed")
    ensure_uuid(obj)
    return obj


def resolve_mesh(ref: str, managed: bool = True):
    return resolve(ref, "MESH", managed)


def check_revision(obj, expected: int | None):
    if expected is None:
        return
    cur = int(obj.get(REV_KEY, 0))
    if cur != expected:
        raise OperationError(f"revision conflict on '{obj.name}': expected {expected}, current {cur}",
                             "revision_conflict", {"current": cur})


ASSET_KEY = "mf_active_asset"
ROLE_KEY = "mf_role"
AUX_ROLES = ("lod", "collision")
WALKABLE_KEY = "mf_walkable"


def is_auxiliary(obj) -> bool:
    """LOD / collision helper objects (tagged mf_role): kept out of default render and QA object lists."""
    return obj.get(ROLE_KEY) in AUX_ROLES


def active_asset_collection():
    """Sub-collection MESHFORGE/<asset> of the active asset (set by asset.create / asset.activate), or None."""
    name = bpy.context.scene.get(ASSET_KEY)
    if not name:
        return None
    root = managed_collection()
    col = bpy.data.collections.get(f"MF_{name}")
    if col is None:
        col = bpy.data.collections.new(f"MF_{name}")
        col["mf_asset"] = name
    if col.name not in root.children:
        root.children.link(col)
    return col


def new_object(name: str, data=None, collection=None):
    obj = bpy.data.objects.new(name, data)
    (collection or active_asset_collection() or managed_collection()).objects.link(obj)
    ensure_uuid(obj)
    bump(obj)
    try:
        bpy.context.view_layer.update()  # make the object visible to view_layer / edit-mode ops at once
    except Exception:
        pass
    return obj


def describe(obj) -> dict:
    d = {
        "name": obj.name, "uuid": ensure_uuid(obj), "type": obj.type,
        "revision": int(obj.get(REV_KEY, 0)),
        "location": [round(v, 6) for v in obj.location],
        "rotation_euler": [round(v, 6) for v in obj.rotation_euler],
        "scale": [round(v, 6) for v in obj.scale],
        "dimensions": [round(v, 6) for v in obj.dimensions],
        "parent": obj.parent.name if obj.parent else None,
        "managed": is_managed(obj),
    }
    if obj.get(ROLE_KEY):
        d["role"] = str(obj[ROLE_KEY])
    if obj.get(WALKABLE_KEY):
        d["walkable"] = True
    if obj.type == "MESH":
        me = obj.data
        d["mesh"] = {"vertices": len(me.vertices), "edges": len(me.edges), "faces": len(me.polygons),
                     "triangles": sum(len(p.vertices) - 2 for p in me.polygons)}
        d["modifiers"] = [{"name": m.name, "type": m.type} for m in obj.modifiers]
        d["materials"] = [m.name if m else None for m in me.materials]
    return d
