# SPDX-License-Identifier: GPL-3.0-or-later
"""Checkpoints and rollback for the managed MESHFORGE collection (main thread only).

A snapshot writes the managed collection (with all dependencies: meshes,
materials, images, node groups, armatures, actions) to a .blend library file
via ``bpy.data.libraries.write``. Restoring deletes the current managed content,
removes datablocks created after the snapshot, appends the snapshot back and
remaps any surviving same-named datablocks to the restored versions.
Objects outside the managed collection are never touched.
"""
from __future__ import annotations

import json
import os
import pathlib
import time
import uuid

import bpy

from . import ids, paths
from .registry import OperationError

ID_COLLECTIONS = ("objects", "meshes", "curves", "materials", "images", "node_groups",
                  "armatures", "actions", "textures", "collections", "lattices", "cameras", "lights")


def _names() -> dict[str, set]:
    return {k: {i.name for i in getattr(bpy.data, k)} for k in ID_COLLECTIONS}


def _iter_collection_tree(col):
    yield col
    for c in col.children:
        yield from _iter_collection_tree(c)


class Snapshot:
    def __init__(self, path: pathlib.Path, names: dict, label: str, meta: dict):
        self.path = path
        self.names = names
        self.label = label
        self.meta = meta


def snapshot(label: str = "tx", persistent: bool = False) -> Snapshot:
    col = ids.managed_collection()
    folder = paths.checkpoints() if persistent else paths.sub("tx")
    sid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    path = folder / f"{label}-{sid}.blend"
    bpy.data.libraries.write(str(path), {col}, fake_user=False, compress=False)
    meta = {"id": sid, "label": label, "created": time.time(), "scene_rev": ids.scene_rev(),
            "objects": [o.name for o in col.all_objects], "path": str(path)}
    names = _names()
    if persistent:
        meta["names"] = {k: sorted(v) for k, v in names.items()}
        path.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return Snapshot(path, names, label, meta)


def _purge_managed():
    col = bpy.data.collections.get(ids.COLLECTION)
    if col is None:
        return
    cols = list(_iter_collection_tree(col))
    objs = {o for c in cols for o in c.objects}
    for o in objs:
        bpy.data.objects.remove(o, do_unlink=True)
    for c in reversed(cols):
        bpy.data.collections.remove(c)


def _validate_library(path) -> None:
    try:
        with bpy.data.libraries.load(str(path), link=False) as (src, dst):
            ok = ids.COLLECTION in src.collections
    except Exception as e:  # corrupt / not a .blend
        raise OperationError(f"checkpoint file is not a readable .blend ({type(e).__name__})", "checkpoint_corrupt")
    if not ok:
        raise OperationError("checkpoint does not contain the managed collection", "checkpoint_corrupt")


def restore(snap: Snapshot) -> dict:
    if not snap.path.exists():
        raise OperationError(f"checkpoint file missing: {snap.path}", "checkpoint_missing")
    _validate_library(snap.path)  # validate BEFORE purging anything
    _purge_managed()
    # Remove datablocks created after the snapshot (only those with no remaining users
    # outside the managed tree; managed objects were deleted above).
    removed = 0
    for k in ID_COLLECTIONS:
        if k in ("objects", "collections"):
            continue
        coll = getattr(bpy.data, k)
        for idb in list(coll):
            if idb.name not in snap.names.get(k, set()) and idb.users == 0:
                coll.remove(idb)
                removed += 1
    before = {k: {i.as_pointer() for i in getattr(bpy.data, k)} for k in ID_COLLECTIONS}
    with bpy.data.libraries.load(str(snap.path), link=False) as (src, dst):
        dst.collections = [n for n in src.collections if n == ids.COLLECTION]
    if not dst.collections or dst.collections[0] is None:
        raise OperationError("checkpoint does not contain the managed collection", "checkpoint_corrupt")
    new_col = dst.collections[0]
    remapped = 0
    for k in ID_COLLECTIONS:
        coll = getattr(bpy.data, k)
        new_ids = [i for i in coll if i.as_pointer() not in before[k]]
        for nid in new_ids:
            base = nid.name
            if len(base) > 4 and base[-4] == "." and base[-3:].isdigit():
                base = base[:-4]
            old = coll.get(base)
            if old is not None and old != nid and old.as_pointer() in before[k]:
                old.user_remap(nid)
                coll.remove(old)
                nid.name = base
                remapped += 1
    scene = bpy.context.scene
    if new_col.name not in scene.collection.children:
        scene.collection.children.link(new_col)
    ids.scene_bump()
    try:
        bpy.context.view_layer.update()  # restored objects get valid matrix_world immediately
    except Exception:
        pass
    return {"restored_objects": len(new_col.all_objects), "removed_new_datablocks": removed,
            "remapped": remapped, "checkpoint": str(snap.path)}


def discard(snap: Snapshot):
    try:
        if snap.path.parent.name == "tx":
            os.remove(snap.path)
    except OSError:
        pass


def list_checkpoints() -> list[dict]:
    out = []
    for j in sorted(paths.checkpoints().glob("*.json")):
        try:
            m = json.loads(j.read_text(encoding="utf-8"))
            if not isinstance(m, dict) or "id" not in m:
                continue
            m.pop("names", None)
            out.append(m)
        except (OSError, ValueError):
            continue
    return out


def load_checkpoint(checkpoint_id: str) -> Snapshot:
    for j in paths.checkpoints().glob("*.json"):
        try:
            m = json.loads(j.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(m, dict) or "path" not in m:
            continue
        if m.get("id") == checkpoint_id or m.get("label") == checkpoint_id:
            names = {k: set(v) for k, v in m.get("names", {}).items()}
            return Snapshot(pathlib.Path(m["path"]), names, m["label"], m)
    raise OperationError(f"checkpoint '{checkpoint_id}' not found", "not_found")
