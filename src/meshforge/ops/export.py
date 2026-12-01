# SPDX-License-Identifier: GPL-3.0-or-later
"""Export operations: engine profiles, round-trip verification, Godot smoke test.

Export and verification both run inside a *temporary scene* (the window is switched to it and
switched back in a ``finally``), so the user's selection, active object and scene content are
never modified. Everything the verification import creates is removed again.
"""
from __future__ import annotations

import contextlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import uuid

import bpy
import numpy as np

from ..core import ids, paths
from ..core.registry import OperationError, operation
from ..core.schema import OBJ_REF

FORMATS = ("glb", "gltf", "fbx", "obj", "stl", "ply", "usd", "usdz")
PROFILES = ("generic", "godot", "unreal", "unity")

# (export operator, import operator) per format
_OPS = {
    "glb": (("export_scene", "gltf"), ("import_scene", "gltf")),
    "gltf": (("export_scene", "gltf"), ("import_scene", "gltf")),
    "fbx": (("export_scene", "fbx"), ("import_scene", "fbx")),
    "obj": (("wm", "obj_export"), ("wm", "obj_import")),
    "stl": (("wm", "stl_export"), ("wm", "stl_import")),
    "ply": (("wm", "ply_export"), ("wm", "ply_import")),
    # one exporter for every USD flavour: the container is chosen by the file extension
    # (.usd/.usdc binary crate, .usda text, .usdz zip package with the textures inside)
    "usd": (("wm", "usd_export"), ("wm", "usd_import")),
    "usdz": (("wm", "usd_export"), ("wm", "usd_import")),
}
_USD = ("usd", "usdz")

# Axis conventions. glTF is always +Y up by specification (export_yup=True).
# FBX axis enums use '-Z' style, the C++ OBJ/STL/PLY exporters use 'NEGATIVE_Z' style.
_PROFILE = {
    "generic": {
        "fbx": {"axis_forward": "-Z", "axis_up": "Y", "apply_scale_options": "FBX_SCALE_NONE",
                "mesh_smooth_type": "OFF"},
        "obj": {"forward_axis": "NEGATIVE_Z", "up_axis": "Y"},
        "stl": {"forward_axis": "Y", "up_axis": "Z"},
        "ply": {"forward_axis": "Y", "up_axis": "Z"},
        "collision": None,
        "notes": "glTF +Y up; FBX -Z forward/Y up; OBJ -Z forward/Y up; STL/PLY keep Blender Z up.",
    },
    "godot": {
        "fbx": {"axis_forward": "-Z", "axis_up": "Y", "apply_scale_options": "FBX_SCALE_UNITS",
                "mesh_smooth_type": "OFF"},
        "obj": {"forward_axis": "NEGATIVE_Z", "up_axis": "Y"},
        "stl": {"forward_axis": "NEGATIVE_Z", "up_axis": "Y"},
        "ply": {"forward_axis": "NEGATIVE_Z", "up_axis": "Y"},
        "collision": r".*-(col|convcol|colonly|convcolonly|navmesh|occ|occonly)$",
        "notes": "Godot 4: GLB recommended (+Y up, meters). Object name suffixes -col/-convcol/"
                 "-colonly/-convcolonly are passed through unchanged for Godot's importer.",
    },
    "unreal": {
        "fbx": {"axis_forward": "-Z", "axis_up": "Y", "apply_scale_options": "FBX_SCALE_NONE",
                "mesh_smooth_type": "FACE"},
        "obj": {"forward_axis": "NEGATIVE_Z", "up_axis": "Y"},
        "stl": {"forward_axis": "NEGATIVE_Z", "up_axis": "Y"},
        "ply": {"forward_axis": "NEGATIVE_Z", "up_axis": "Y"},
        "collision": r"^(UCX|UBX|USP|UCP)_.+",
        "notes": "Unreal: FBX with FBX_SCALE_NONE (file is in centimetres, 1 m -> 100 uu baked into "
                 "object transforms), smoothing groups by face, no leaf bones. Armatures get a x100 "
                 "object scale with this mode; set fbx_scale_mode=FBX_SCALE_UNITS and enable "
                 "'Convert Scene Unit' in Unreal for skeletal meshes. UCX_/UBX_/USP_/UCP_ collision "
                 "names are passed through unchanged.",
    },
    "unity": {
        "fbx": {"axis_forward": "-Z", "axis_up": "Y", "apply_scale_options": "FBX_SCALE_UNITS",
                "mesh_smooth_type": "OFF"},
        "obj": {"forward_axis": "NEGATIVE_Z", "up_axis": "Y"},
        "stl": {"forward_axis": "NEGATIVE_Z", "up_axis": "Y"},
        "ply": {"forward_axis": "NEGATIVE_Z", "up_axis": "Y"},
        "collision": None,
        "notes": "Unity: FBX with FBX_SCALE_UNITS (file unit = metres, scale factor 1 in Unity); "
                 "bake_space_transform is enabled only when no armature is exported (Blender marks "
                 "it experimental and it breaks armatures/animation).",
    },
}

_ID_COLLECTIONS = ("objects", "meshes", "armatures", "curves", "materials", "images", "textures",
                   "actions", "collections", "node_groups", "cameras", "lights", "worlds")


def _op(path):
    return getattr(getattr(bpy.ops, path[0]), path[1])


def _op_exists(path) -> bool:
    try:
        _op(path).get_rna_type()
        return True
    except (AttributeError, KeyError, RuntimeError):
        return False


def available_formats() -> dict:
    return {f: {"export": _op_exists(e), "import_for_verify": _op_exists(i),
                "exporter": f"bpy.ops.{e[0]}.{e[1]}"} for f, (e, i) in _OPS.items()}


@contextlib.contextmanager
def _temp_scene(name: str):
    """Switch the window to a fresh scene; always switch back and delete the scene."""
    wm = bpy.context.window_manager
    win = bpy.context.window or (wm.windows[0] if wm.windows else None)
    if win is None:
        raise OperationError("no Blender window available for export context", "no_context")
    old = win.scene
    tmp = bpy.data.scenes.new(name)
    tmp.unit_settings.system = old.unit_settings.system
    tmp.unit_settings.scale_length = old.unit_settings.scale_length
    tmp.render.fps = old.render.fps
    tmp.render.fps_base = old.render.fps_base
    tmp.frame_start, tmp.frame_end = old.frame_start, old.frame_end
    tmp.frame_current = old.frame_current
    win.scene = tmp
    try:
        with bpy.context.temp_override(window=win):
            yield tmp
    finally:
        win.scene = old
        bpy.data.scenes.remove(tmp)


@contextlib.contextmanager
def _render_like_viewport(objs, active: bool):
    """Some exporters evaluate modifiers with RENDER settings (STL/PLY in Blender 5.x; PLY has no option
    to change it) while MeshForge reports and verifies the VIEWPORT evaluation used everywhere else.
    While active, every modifier's render state is made equal to its viewport state (visibility and
    subdivision levels), so both evaluations give the same mesh on every Blender version; the original
    values are restored afterwards."""
    saved = []
    try:
        if active:
            for o in objs:
                for m in getattr(o, "modifiers", []):
                    rec = {"show_render": m.show_render}
                    if hasattr(m, "render_levels") and hasattr(m, "levels"):
                        rec["render_levels"] = m.render_levels
                    saved.append((m, rec))
                    m.show_render = m.show_viewport
                    if "render_levels" in rec:
                        m.render_levels = m.levels
        yield
    finally:
        for m, rec in saved:
            for k, v in rec.items():
                setattr(m, k, v)


def _pointers() -> dict:
    return {k: {i.as_pointer() for i in getattr(bpy.data, k)} for k in _ID_COLLECTIONS}


def _new_ids(before: dict) -> dict:
    return {k: [i for i in getattr(bpy.data, k) if i.as_pointer() not in before[k]]
            for k in _ID_COLLECTIONS}


def _image_missing(img) -> bool:
    if img.source not in ("FILE", "SEQUENCE", "MOVIE", "TILED"):
        return False
    if img.packed_file is not None:
        return False
    fp = bpy.path.abspath(img.filepath, library=img.library) if img.filepath else ""
    if img.source == "TILED":
        fp = fp.replace("<UDIM>", "1001")
    return not (fp and os.path.exists(fp))


def _material_images(mat) -> list:
    out = []
    if mat is not None and mat.use_nodes and mat.node_tree:
        for n in mat.node_tree.nodes:
            if n.type == "TEX_IMAGE" and n.image is not None:
                out.append(n.image)
    return out


def _stats(objs, apply_modifiers: bool) -> dict:
    """Triangles / world bounds / used materials / bones of *objs* evaluated in the current
    (temporary) scene with armatures forced to rest position for a deterministic comparison."""
    arms = [o for o in objs if o.type == "ARMATURE"]
    saved = [(a.data, a.data.pose_position) for a in arms]
    for a in arms:
        a.data.pose_position = "REST"
    try:
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        tris = 0
        lo = np.full(3, np.inf)
        hi = np.full(3, -np.inf)
        mats = set()
        per = {}
        for o in objs:
            if o.type != "MESH":
                continue
            ev = o.evaluated_get(dg)
            me = ev.to_mesh() if apply_modifiers else o.data
            n = len(me.polygons)
            t = 0
            if n:
                lt = np.empty(n, dtype=np.int32)
                me.polygons.foreach_get("loop_total", lt)
                t = int(lt.sum() - 2 * n)
                mi = np.empty(n, dtype=np.int32)
                me.polygons.foreach_get("material_index", mi)
                slots = me.materials
                for idx in np.unique(mi):
                    if 0 <= idx < len(slots) and slots[idx] is not None:
                        mats.add(slots[idx].original)
            nv = len(me.vertices)
            if nv:
                co = np.empty(nv * 3, dtype=np.float64)
                me.vertices.foreach_get("co", co)
                co = co.reshape(-1, 3)
                m = np.array(ev.matrix_world, dtype=np.float64)
                w = co @ m[:3, :3].T + m[:3, 3]
                lo = np.minimum(lo, w.min(axis=0))
                hi = np.maximum(hi, w.max(axis=0))
            if apply_modifiers:
                ev.to_mesh_clear()
            tris += t
            per[o.name] = t
        has_bounds = bool(np.isfinite(lo).all())
        return {
            "mesh_objects": sum(o.type == "MESH" for o in objs),
            "armatures": len(arms),
            "bones": sum(len(a.data.bones) for a in arms),
            "triangles": tris,
            "triangles_per_object": per,
            "bounds_min": [float(v) for v in lo] if has_bounds else None,
            "bounds_max": [float(v) for v in hi] if has_bounds else None,
            "dimensions": [float(v) for v in (hi - lo)] if has_bounds else None,
            "materials": sorted(m.name for m in mats),
            "_material_ids": list(mats),
        }
    finally:
        for data, pp in saved:
            data.pose_position = pp
        bpy.context.view_layer.update()


def _source_actions(objs) -> list:
    acts = set()
    for o in objs:
        ad = o.animation_data
        if ad is None:
            continue
        if ad.action is not None:
            acts.add(ad.action.name)
        for tr in ad.nla_tracks:
            for st in tr.strips:
                if st.action is not None:
                    acts.add(st.action.name)
    return sorted(acts)


def _object_level_animation(objs) -> bool:
    """True when an exported non-armature object has transform animation (its imported rest
    placement then depends on the importer's frame mapping, so bounds are not comparable)."""
    for o in objs:
        if o.type == "ARMATURE":
            continue
        ad = o.animation_data
        if ad and (ad.action is not None or any(len(t.strips) for t in ad.nla_tracks)):
            return True
    return False


def _collect_objects(ctx, p) -> list:
    if p.get("objects") and p.get("collection"):
        raise OperationError("give either 'objects' or 'collection', not both", "invalid_params")
    if p.get("collection"):
        col = bpy.data.collections.get(p["collection"])
        if col is None:
            raise OperationError(f"collection '{p['collection']}' not found", "not_found")
        objs = list(col.all_objects)
    elif p.get("objects"):
        objs = []
        for ref in p["objects"]:
            o = ctx.resolve(ref)
            if o not in objs:
                objs.append(o)
    else:
        asset = bpy.context.scene.get(ids.ASSET_KEY)
        col = ids.active_asset_collection() if asset else bpy.data.collections.get(ids.COLLECTION)
        objs = list(col.all_objects) if col else []
        if asset and not objs:
            raise OperationError(f"nothing to export: active asset '{asset}' has no objects (pass objects/collection "
                                 "or deactivate the asset)", "nothing_to_export")
    if p["include_armatures"]:
        extra = []
        for o in objs:
            cand = [m.object for m in getattr(o, "modifiers", []) if m.type == "ARMATURE" and m.object]
            par = o.parent
            while par is not None:
                cand.append(par)
                par = par.parent
            for c in cand:
                if c.type == "ARMATURE" and c not in objs and c not in extra:
                    extra.append(c)
        if extra:
            ctx.warn("auto-included armature(s): " + ", ".join(a.name for a in extra))
        objs += extra
    if not objs:
        raise OperationError("nothing to export (no objects resolved)", "nothing_to_export")
    if not any(o.type == "MESH" for o in objs):
        raise OperationError("selection contains no mesh object", "nothing_to_export")
    return objs


def _export_kwargs(fmt, profile, p, objs, filepath) -> dict:
    prof = _PROFILE[profile]
    has_arm = any(o.type == "ARMATURE" for o in objs)
    scale = p["scale"]
    if fmt in ("glb", "gltf"):
        if abs(scale - 1.0) > 1e-12:
            raise OperationError("glTF is metres by specification; 'scale' must be 1.0 for glb/gltf",
                                 "invalid_params")
        return dict(filepath=filepath, export_format="GLB" if fmt == "glb" else "GLTF_SEPARATE",
                    use_selection=True, use_active_scene=True, export_yup=True,
                    export_apply=p["apply_modifiers"],
                    export_materials="EXPORT" if p["materials"] else "NONE",
                    export_animations=p["animations"], export_skins=True,
                    export_tangents=p["tangents"])
    if fmt == "fbx":
        f = prof["fbx"]
        types = {"MESH", "EMPTY", "OTHER"} | ({"ARMATURE"} if has_arm else set())
        return dict(filepath=filepath, use_selection=True, global_scale=scale, apply_unit_scale=True,
                    apply_scale_options=p.get("fbx_scale_mode") or f["apply_scale_options"],
                    axis_forward=f["axis_forward"], axis_up=f["axis_up"],
                    use_mesh_modifiers=p["apply_modifiers"], mesh_smooth_type=f["mesh_smooth_type"],
                    use_triangles=p["triangulate"], add_leaf_bones=False, object_types=types,
                    bake_anim=p["animations"], bake_anim_use_all_actions=False,
                    bake_anim_use_nla_strips=True,
                    bake_space_transform=(profile == "unity" and not has_arm),
                    path_mode="COPY" if p["materials"] else "AUTO", embed_textures=p["materials"],
                    use_tspace=p["tangents"])
    if fmt in _USD:
        if abs(scale - 1.0) > 1e-12:
            raise OperationError("USD is written in metres (metersPerUnit=1); 'scale' must be 1.0 for usd/usdz",
                                 "invalid_params")
        if not p["apply_modifiers"]:
            raise OperationError("the USD exporter always writes evaluated geometry; apply_modifiers=false is "
                                 "not available for usd/usdz", "invalid_params")
        animate = bool(p["animations"] and (_source_actions(objs) or _object_level_animation(objs)))
        kw = dict(filepath=filepath, check_existing=False, selected_objects_only=True,
                  export_animation=animate, export_materials=p["materials"], export_uvmaps=True,
                  export_normals=True, export_mesh_colors=True, export_armatures=has_arm,
                  export_shapekeys=animate, export_subdivision="IGNORE", evaluation_mode="VIEWPORT",
                  use_instancing=False, generate_preview_surface=True, convert_orientation=False,
                  export_textures_mode="NEW" if p["materials"] else "KEEP", overwrite_textures=True,
                  relative_paths=True, root_prim_path="/root", convert_world_material=False,
                  export_meshes=True, export_lights=False, export_cameras=False, export_curves=False,
                  export_points=False, export_volumes=False, export_hair=False,
                  triangulate_meshes=p["triangulate"], convert_scene_units="METERS")
        # option names differ between Blender releases: pass only what this build knows
        known = {pr.identifier for pr in _op(_OPS[fmt][0]).get_rna_type().properties}
        return {k: v for k, v in kw.items() if k in known}
    axes = dict(prof[fmt])
    if fmt == "obj":
        return dict(filepath=filepath, export_selected_objects=True, apply_modifiers=p["apply_modifiers"],
                    export_materials=p["materials"], export_triangulated_mesh=p["triangulate"],
                    global_scale=scale, export_uv=True, export_normals=True,
                    path_mode="COPY" if p["materials"] else "AUTO", **axes)
    if fmt == "stl":
        return dict(filepath=filepath, export_selected_objects=True, apply_modifiers=p["apply_modifiers"],
                    global_scale=scale, ascii_format=False, use_scene_unit=False, **axes)
    if fmt == "ply":
        return dict(filepath=filepath, export_selected_objects=True, apply_modifiers=p["apply_modifiers"],
                    global_scale=scale, export_triangulated_mesh=p["triangulate"], export_uv=True,
                    export_normals=True, ascii_format=False, **axes)
    raise OperationError(f"unknown format {fmt}", "invalid_params")


def _import_kwargs(fmt, profile, filepath) -> dict:
    if fmt in ("glb", "gltf"):
        kw = dict(filepath=filepath, merge_vertices=False)
        # the importer otherwise adds an icosphere mesh object as custom bone shape
        if "disable_bone_shape" in _op(_OPS[fmt][1]).get_rna_type().properties:
            kw["disable_bone_shape"] = True
        return kw
    if fmt == "fbx":
        return dict(filepath=filepath, use_anim=True, ignore_leaf_bones=False)
    if fmt in _USD:
        kw = dict(filepath=filepath, scale=1.0, set_frame_range=False, import_cameras=False,
                  import_lights=False, import_curves=False, import_volumes=False, import_points=False,
                  import_materials=True, import_meshes=True, import_subdivision=False,
                  create_collection=False, create_world_material=False, validate_meshes=False,
                  import_textures_mode="IMPORT_PACK", apply_unit_conversion_scale=True)
        known = {pr.identifier for pr in _op(_OPS[fmt][1]).get_rna_type().properties}
        return {k: v for k, v in kw.items() if k in known}
    axes = dict(_PROFILE[profile][fmt])
    if fmt == "obj":
        return dict(filepath=filepath, global_scale=1.0, **axes)
    if fmt == "stl":
        return dict(filepath=filepath, global_scale=1.0, use_scene_unit=False, **axes)
    return dict(filepath=filepath, global_scale=1.0, merge_verts=False, **axes)


def _run_op(path, kwargs, what):
    try:
        res = _op(path)(**kwargs)
    except (RuntimeError, TypeError) as e:
        raise OperationError(f"{what} failed: {e}", "export_failed")
    if "FINISHED" not in res:
        raise OperationError(f"{what} returned {res}", "export_failed")


def _check(name, ok, expected, observed, tolerance=None, note=None) -> dict:
    d = {"check": name, "status": "PASS" if ok else "FAIL", "expected": expected, "observed": observed}
    if tolerance is not None:
        d["tolerance"] = tolerance
    if note:
        d["note"] = note
    return d


def _na(name, note) -> dict:
    return {"check": name, "status": "NOT_APPLICABLE", "note": note}


def _verify(fmt, profile, p, filepath, src, src_actions, obj_anim, src_missing_images) -> dict:
    imp_path = _OPS[fmt][1]
    if not _op_exists(imp_path):
        return {"status": "NOT_RUN", "reason": f"importer bpy.ops.{imp_path[0]}.{imp_path[1]} unavailable",
                "checks": []}
    before = _pointers()
    checks = []
    try:
        with _temp_scene("MF_verify_tmp") as tmp:
            _run_op(imp_path, _import_kwargs(fmt, profile, filepath), f"re-import of {fmt}")
            new = _new_ids(before)
            objs = [o for o in new["objects"] if tmp in o.users_scene]
            st = _stats(objs, True)
            imp_actions = sorted(a.name for a in new["actions"])
            imgs = list(new["images"])
            missing = sorted(i.name for i in imgs if _image_missing(i))
            n_images = len(imgs)
    finally:
        fresh = _new_ids(before)
        doomed = [i for k in _ID_COLLECTIONS for i in fresh[k]]
        if doomed:
            bpy.data.batch_remove(doomed)

    merged = fmt in ("stl", "ply")  # these formats store one merged mesh
    exp_objs = 1 if merged else src["mesh_objects"]
    checks.append(_check("object_count", st["mesh_objects"] == exp_objs, exp_objs, st["mesh_objects"],
                         note="mesh objects" + (" (format merges all meshes into one)" if merged else "")))
    checks.append(_check("triangle_count", st["triangles"] == src["triangles"], src["triangles"],
                         st["triangles"], note="evaluated source after triangulation vs re-imported file"))
    tol = p["tolerance"]
    if src["dimensions"] is None or st["dimensions"] is None:
        checks.append(_check("bounds", False, src["dimensions"], st["dimensions"], tol, "no geometry"))
    elif obj_anim and p["animations"] and fmt in ("glb", "gltf", "fbx"):
        checks.append(_na("bounds", "exported objects carry object-level animation; imported placement "
                                    "depends on the importer's frame mapping"))
    else:
        s = p["scale"]
        exp_min = [v * s for v in src["bounds_min"]]
        exp_max = [v * s for v in src["bounds_max"]]
        err = max(max(abs(a - b) for a, b in zip(exp_min, st["bounds_min"])),
                  max(abs(a - b) for a, b in zip(exp_max, st["bounds_max"])))
        checks.append(_check("bounds", err <= tol,
                             {"min": [round(v, 6) for v in exp_min], "max": [round(v, 6) for v in exp_max]},
                             {"min": [round(v, 6) for v in st["bounds_min"]],
                              "max": [round(v, 6) for v in st["bounds_max"]], "max_error": err}, tol,
                             "world bounds in Blender space after axis conversion back"))
    if fmt in ("stl", "ply") or not p["materials"]:
        checks.append(_na("material_count", "format/option does not carry materials"))
        checks.append(_na("image_references", "format/option does not carry textures"))
    else:
        checks.append(_check("material_count", len(st["materials"]) == len(src["materials"]),
                             len(src["materials"]), len(st["materials"]),
                             note="materials used by faces"))
        ok = not missing and not src_missing_images
        checks.append(_check("image_references", ok, {"missing": 0},
                             {"missing_after_import": missing, "missing_in_source": src_missing_images,
                              "images_after_import": n_images}))
    if src["armatures"] and fmt in ("glb", "gltf", "fbx"):
        checks.append(_check("armature_count", st["armatures"] == src["armatures"], src["armatures"],
                             st["armatures"]))
        checks.append(_check("bone_count", st["bones"] == src["bones"], src["bones"], st["bones"]))
    else:
        checks.append(_na("armature_count", "no armature exported or format has no skeleton"))
        checks.append(_na("bone_count", "no armature exported or format has no skeleton"))
    if src_actions and p["animations"] and fmt in ("glb", "gltf", "fbx"):
        checks.append(_check("action_count", len(imp_actions) >= 1, {"min": 1, "source_actions": src_actions},
                             {"count": len(imp_actions), "names": imp_actions},
                             note="importers may split/merge actions per object; at least one required"))
    else:
        checks.append(_na("action_count", "no animation exported"))
    failed = [c["check"] for c in checks if c["status"] == "FAIL"]
    return {"status": "FAIL" if failed else "PASS", "failed": failed, "checks": checks,
            "imported": {k: v for k, v in st.items() if not k.startswith("_")}}


def _qa_blocked():
    """Names of failed checks if the active asset's qa.json blocks export, else None."""
    import json as _json
    name = bpy.context.scene.get(ids.ASSET_KEY)
    if not name:
        return None
    q = paths.outputs() / name / "qa.json"
    try:
        data = _json.loads(q.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("blocked_export"):
        return None
    return [c.get("name") for c in data.get("checks", []) if isinstance(c, dict) and c.get("status") == "FAIL"] or ["?"]


@operation(
    name="export.asset", category="export", mutates=False,
    summary="Export objects/collection to glb/gltf/fbx/obj/stl/ply/usd/usdz with an engine profile and verify by "
            "re-import.",
    params={
        "path": {"type": "string", "minLength": 1,
                 "description": "Output file. Relative paths go under the user outputs dir; extension is added/"
                                "replaced to match 'format'."},
        "format": {"type": "string", "enum": list(FORMATS), "default": "glb"},
        "profile": {"type": "string", "enum": list(PROFILES), "default": "generic",
                    "description": "Engine axis/scale/collision-name conventions."},
        "objects": {"type": "array", "items": OBJ_REF,
                    "description": "Objects to export. Default: every object of the ACTIVE ASSET (asset.create / "
                                   "asset.activate) when one is active, otherwise every object of the MESHFORGE "
                                   "collection."},
        "collection": {"type": "string", "description": "Export all objects of this collection instead."},
        "override_blocked_export": {"type": "boolean", "default": False,
                                    "description": "Export although the active asset's qa.json has critical FAILs. "
                                                   "Only with explicit user approval."},
        "apply_modifiers": {"type": "boolean", "default": True},
        "materials": {"type": "boolean", "default": True,
                      "description": "Include materials and textures (embedded in GLB)."},
        "animations": {"type": "boolean", "default": True},
        "triangulate": {"type": "boolean", "default": True,
                        "description": "FBX/OBJ/PLY/USD: write triangles (glTF and STL always do)."},
        "tangents": {"type": "boolean", "default": False},
        "scale": {"type": "number", "exclusiveMinimum": 0, "default": 1.0,
                  "description": "Extra global scale (not allowed for glTF and USD)."},
        "fbx_scale_mode": {"type": "string",
                           "enum": ["FBX_SCALE_NONE", "FBX_SCALE_UNITS", "FBX_SCALE_CUSTOM", "FBX_SCALE_ALL"],
                           "description": "Override the profile's FBX 'apply scalings' mode."},
        "include_armatures": {"type": "boolean", "default": True,
                              "description": "Also export armatures that deform or parent the chosen objects."},
        "save_blend": {"type": "boolean", "default": False,
                       "description": "Also save an editable copy of the whole current .blend next to the export."},
        "verify": {"type": "boolean", "default": True,
                   "description": "Re-import the file into a temporary scene and compare with the source."},
        "tolerance": {"type": "number", "exclusiveMinimum": 0, "default": 1e-4,
                      "description": "Bounds tolerance in metres for the round-trip check."},
        "strict": {"type": "boolean", "default": False,
                   "description": "Fail the operation (file is kept) when a round-trip check fails."},
    },
    required=["path"], side_effects="writes files; scene, selection and active object are left unchanged. With an "
                                    "active asset that has a workspace (outputs/<asset>/brief.json) the result is "
                                    "also stored as outputs/<asset>/export_last.json and, if outputs/<asset>/qa.json "
                                    "exists, its 'export' check is set to the verify status (result key 'qa')",
    units="meters",
    limitations="Engine profiles set Blender exporter options only; behaviour inside Unreal/Unity is not "
                "tested here (Godot only via export.godot_smoke when Godot is installed). Bounds are compared "
                "with armatures in rest position; with object-level animation the bounds check is "
                "NOT_APPLICABLE. STL/PLY merge all meshes and carry no materials; Blender's STL importer drops "
                "exactly duplicated coincident triangles, which shows up as a triangle_count FAIL. save_blend stores the whole "
                "file, not only the exported objects. Action check requires >=1 imported action, not equality. "
                "usd/usdz: Blender's USD exporter, Z up and metres for every profile (engine profiles do not "
                "change USD options), always evaluated geometry, UsdPreviewSurface materials; usdz packs the "
                "textures into the archive. The file is checked by Blender's own importer only - Apple AR "
                "Quick Look / usdchecker compliance is NOT tested. Armature, bone and action checks are "
                "NOT_APPLICABLE for USD.",
    examples=[{"path": "crate.glb", "format": "glb", "profile": "godot"},
              {"path": "arm.fbx", "format": "fbx", "profile": "unreal", "objects": ["Arm"]}])
def export_asset(ctx, p):
    blocked = _qa_blocked()
    if blocked and not p["override_blocked_export"]:
        raise OperationError(f"export blocked: qa.json of the active asset has critical FAIL(s) {blocked}; fix them "
                             "or get explicit user approval and pass override_blocked_export=true", "export_blocked")
    if blocked:
        ctx.warn(f"exported despite blocked QA {blocked} (override_blocked_export=true)")
    fmt, profile = p["format"], p["profile"]
    exp_path = _OPS[fmt][0]
    if not _op_exists(exp_path):
        raise OperationError(f"exporter for '{fmt}' is not available in this Blender", "exporter_unavailable")
    if bpy.context.mode != "OBJECT":
        raise OperationError("export requires Object Mode", "wrong_mode")
    out = paths.check_output_path(p["path"])
    out = out.with_suffix("." + fmt)
    objs = _collect_objects(ctx, p)
    kwargs = _export_kwargs(fmt, profile, p, objs, str(out))
    src_actions = _source_actions(objs) if p["animations"] else []
    obj_anim = _object_level_animation(objs)
    main_scene = bpy.context.scene
    before_files = {f.name for f in out.parent.iterdir()}

    hidden = [o for o in objs if o.hide_viewport]
    try:
        for o in hidden:
            o.hide_viewport = False
        with _temp_scene("MF_export_tmp") as tmp:
            vl = tmp.view_layers[0]
            for o in objs:
                tmp.collection.objects.link(o)
            for o in objs:
                o.select_set(True, view_layer=vl)
            vl.objects.active = next(o for o in objs if o.type == "MESH")
            src = _stats(objs, p["apply_modifiers"])
            with _render_like_viewport(objs, fmt in ("stl", "ply") and p["apply_modifiers"]):
                _run_op(exp_path, kwargs, f"{fmt} export")
    finally:
        for o in hidden:
            o.hide_viewport = True
        if src_actions:  # exporters step through frames; restore the evaluated state
            main_scene.frame_set(main_scene.frame_current)
    if not out.exists():
        raise OperationError(f"exporter reported success but '{out}' was not written", "export_failed")

    src_missing = sorted({i.name for m in src.pop("_material_ids") for i in _material_images(m)
                          if _image_missing(i)}) if p["materials"] else []
    if src_missing:
        ctx.warn("source materials reference missing image files: " + ", ".join(src_missing))
    ctx.artifact(str(out))
    extra = sorted(f.name for f in out.parent.iterdir()
                   if f.name not in before_files and f.name != out.name)
    for name in extra:
        ctx.artifact(str(out.parent / name))

    result = {
        "path": str(out), "format": fmt, "profile": profile, "file_size": out.stat().st_size,
        "sidecar_files": extra, "exported_objects": [o.name for o in objs],
        "source": src, "source_actions": src_actions,
        "profile_notes": _PROFILE[profile]["notes"],
        "exporter_options": {k: (sorted(v) if isinstance(v, set) else v) for k, v in kwargs.items()
                             if k != "filepath"},
    }
    pat = _PROFILE[profile]["collision"]
    if pat:
        result["collision_objects"] = [o.name for o in objs if re.match(pat, o.name)]
    if p["save_blend"]:
        blend = out.with_suffix(".blend")
        try:
            bpy.ops.wm.save_as_mainfile(filepath=str(blend), copy=True, compress=True)
        except RuntimeError as e:
            raise OperationError(f"saving source .blend failed: {e}", "save_failed")
        ctx.artifact(str(blend))
        result["source_blend"] = str(blend)
    def record():
        """Active asset with a workspace: store the result and update its qa.json 'export' check."""
        asset = bpy.context.scene.get(ids.ASSET_KEY)
        adir = paths.outputs() / asset if asset else None
        if adir is None or not (adir / "brief.json").is_file():
            return
        from . import quality
        result["qa"] = quality.record_export(adir, result)
        ctx.artifact(result["qa"]["record"])

    if p["verify"]:
        report = _verify(fmt, profile, p, str(out), src, src_actions, obj_anim, src_missing)
        result["verify"] = report
        record()
        if report["status"] == "FAIL":
            msg = f"round-trip verification FAILED: {', '.join(report['failed'])}"
            if p["strict"]:
                raise OperationError(msg, "verify_failed", report)
            ctx.warn(msg)
    else:
        result["verify"] = {"status": "NOT_RUN", "reason": "verify=false", "checks": []}
        record()
    return result


@operation(name="export.formats", category="export", mutates=False,
           summary="List which exporters (and matching importers used for verification) exist in this Blender.",
           params={}, side_effects="none")
def export_formats(ctx, p):
    return {"formats": available_formats(), "profiles": {k: v["notes"] for k, v in _PROFILE.items()},
            "blender": bpy.app.version_string}


# --------------------------------------------------------------------------- Godot smoke test
_GODOT_NAME = re.compile(r"godot[\w.\-]*\.exe|godot[\w.\-]*", re.IGNORECASE)

_SMOKE_GD = """extends SceneTree

func _count(node, acc):
\tacc["nodes"] += 1
\tif node is MeshInstance3D and node.mesh != null:
\t\tacc["meshes"] += 1
\t\tfor s in range(node.mesh.get_surface_count()):
\t\t\tacc["surfaces"] += 1
\t\t\tvar arrays = node.mesh.surface_get_arrays(s)
\t\t\tvar idx = arrays[Mesh.ARRAY_INDEX]
\t\t\tif idx != null and idx.size() > 0:
\t\t\t\tacc["triangles"] += idx.size() / 3
\t\t\telse:
\t\t\t\tacc["triangles"] += arrays[Mesh.ARRAY_VERTEX].size() / 3
\tif node is Skeleton3D:
\t\tacc["skeletons"] += 1
\t\tacc["bones"] += node.get_bone_count()
\tif node is AnimationPlayer:
\t\tacc["animations"] += node.get_animation_list().size()
\tfor c in node.get_children():
\t\t_count(c, acc)

func _init():
\tvar acc = {"nodes": 0, "meshes": 0, "surfaces": 0, "triangles": 0, "skeletons": 0, "bones": 0,
\t\t"animations": 0, "loader": "", "error": ""}
\tvar root = null
\tvar res = ResourceLoader.load("res://asset.glb")
\tif res != null and res is PackedScene:
\t\troot = res.instantiate()
\t\tacc["loader"] = "imported_resource"
\telse:
\t\tvar doc = GLTFDocument.new()
\t\tvar state = GLTFState.new()
\t\tvar err = doc.append_from_file("res://asset.glb", state)
\t\tif err == OK:
\t\t\troot = doc.generate_scene(state)
\t\t\tacc["loader"] = "gltf_document"
\t\telse:
\t\t\tacc["error"] = "GLTFDocument error %d" % err
\tif root != null:
\t\t_count(root, acc)
\t\troot.free()
\telif acc["error"] == "":
\t\tacc["error"] = "scene could not be loaded"
\tprint("MF_SMOKE " + JSON.stringify(acc))
\tquit(0 if acc["error"] == "" else 1)
"""


def find_godot(explicit: str | None = None) -> tuple[str | None, list]:
    """Return (executable or None, list of places searched)."""
    searched = []
    if explicit:
        searched.append(explicit)
        pth = pathlib.Path(explicit)
        if pth.is_file() and _GODOT_NAME.fullmatch(pth.name):
            return str(pth), searched
        return None, searched
    for var in ("GODOT", "GODOT4", "GODOT_BIN", "GODOT_PATH"):
        v = os.environ.get(var)
        if v:
            searched.append(f"env {var}={v}")
            pth = pathlib.Path(v)
            if pth.is_file() and _GODOT_NAME.fullmatch(pth.name):
                return str(pth), searched
    for exe in ("godot", "godot4", "godot_console", "Godot"):
        searched.append(f"PATH:{exe}")
        w = shutil.which(exe)
        if w:
            return w, searched
    roots = []
    for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "USERPROFILE"):
        base = os.environ.get(var)
        if not base:
            continue
        b = pathlib.Path(base)
        if var == "LOCALAPPDATA":
            roots += [b / "Programs", b / "Godot", b / "Microsoft" / "WinGet" / "Packages",
                      b / "Microsoft" / "WinGet" / "Links"]
        elif var == "USERPROFILE":
            roots += [b / "scoop" / "apps" / "godot" / "current", b / "scoop" / "shims", b / "Godot",
                      b / "Downloads", b / "Desktop"]
        else:
            roots += [b, b / "Godot", b / "Godot Engine", b / "Steam" / "steamapps" / "common" / "Godot Engine"]
    roots += [pathlib.Path(r"C:\Steam\steamapps\common\Godot Engine"), pathlib.Path(r"C:\Godot"),
              pathlib.Path(r"C:\Tools\Godot")]
    for r in roots:
        searched.append(str(r))
        try:
            if not r.is_dir():
                continue
            cands = [c for pat in ("Godot*.exe", "godot*.exe", "*/Godot*.exe", "*/godot*.exe")
                     for c in r.glob(pat)]
        except OSError:
            continue
        cands = sorted({c for c in cands if c.is_file() and _GODOT_NAME.fullmatch(c.name)},
                       key=lambda c: ("console" not in c.name.lower(), c.name))
        if cands:
            return str(cands[0]), searched
    return None, searched


def _run_proc(args, timeout):
    try:
        pr = subprocess.run(args, capture_output=True, text=True, timeout=timeout, errors="replace",
                            stdin=subprocess.DEVNULL)
        return {"exit_code": pr.returncode, "stdout": pr.stdout[-4000:], "stderr": pr.stderr[-2000:],
                "timed_out": False}
    except subprocess.TimeoutExpired as e:
        return {"exit_code": None, "stdout": (e.stdout or "")[-4000:] if isinstance(e.stdout, str) else "",
                "stderr": "", "timed_out": True}
    except OSError as e:
        return {"exit_code": None, "stdout": "", "stderr": str(e), "timed_out": False}


@operation(
    name="export.godot_smoke", category="export", mutates=False,
    summary="Load an exported GLB in a headless Godot project and report node/mesh/triangle counts "
            "(status NOT_RUN when Godot is not installed).",
    params={
        "path": {"type": "string", "minLength": 1,
                 "description": "Existing .glb/.gltf file inside the allowed roots (relative: user outputs dir)."},
        "timeout": {"type": "number", "minimum": 5, "maximum": 600, "default": 120,
                    "description": "Seconds per Godot invocation."},
        "expect_triangles": {"type": "integer", "minimum": 0,
                             "description": "If given, the triangle count seen by Godot must match."},
        "keep_project": {"type": "boolean", "default": False},
    },
    required=["path"], side_effects="creates a temporary Godot project under the user data dir and runs Godot",
    limitations="Requires a Godot 4.x executable; without it the result status is NOT_RUN (not a pass). "
                "Blocks Blender while Godot runs. Checks loading and counts only, not rendering or gameplay.",
    examples=[{"path": "crate.glb"}])
def godot_smoke(ctx, p):
    src = paths.check_output_path(p["path"], must_exist_parent=False)
    if not src.is_file() or src.suffix.lower() not in (".glb", ".gltf"):
        raise OperationError(f"'{src}' is not an existing .glb/.gltf file", "not_found")
    # Security: the executable is never taken from the (network) request; only from the local
    # MESHFORGE_GODOT environment variable or auto-detection of installed Godot.
    exe, searched = find_godot(os.environ.get("MESHFORGE_GODOT"))
    if exe is None:
        reason = ("godot_path does not point to a Godot executable" if p.get("godot_path")
                  else "no Godot executable found (env GODOT/GODOT4/GODOT_BIN, PATH, common install folders)")
        return {"status": "NOT_RUN", "reason": reason, "searched": searched, "godot": None}
    proj = paths.sub("godot_smoke") / uuid.uuid4().hex[:10]
    proj.mkdir(parents=True)
    try:
        (proj / "project.godot").write_text(
            'config_version=5\n\n[application]\n\nconfig/name="MeshForgeSmoke"\n', encoding="utf-8")
        (proj / "smoke.gd").write_text(_SMOKE_GD, encoding="utf-8")
        if src.suffix.lower() == ".glb":
            shutil.copyfile(src, proj / "asset.glb")
        else:  # gltf + sidecars: copy the folder's direct files referenced by the gltf
            doc = json.loads(src.read_text(encoding="utf-8"))
            shutil.copyfile(src, proj / "asset.glb.gltf")
            uris = [b.get("uri") for b in doc.get("buffers", [])] + \
                          [i.get("uri") for i in doc.get("images", [])]
            for uri in uris:
                if uri and not uri.startswith("data:") and ".." not in uri and (src.parent / uri).is_file():
                    (proj / uri).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src.parent / uri, proj / uri)
            os.replace(proj / "asset.glb.gltf", proj / "asset.gltf")
            (proj / "smoke.gd").write_text(_SMOKE_GD.replace("asset.glb", "asset.gltf"), encoding="utf-8")
        version = _run_proc([exe, "--version"], 30)
        imp = _run_proc([exe, "--headless", "--path", str(proj), "--import"], p["timeout"])
        run = _run_proc([exe, "--headless", "--path", str(proj), "--script", "res://smoke.gd"], p["timeout"])
        counts = None
        for line in run["stdout"].splitlines():
            if line.startswith("MF_SMOKE "):
                try:
                    counts = json.loads(line[len("MF_SMOKE "):])
                except ValueError:
                    counts = None
        checks = []
        ok = counts is not None and not counts.get("error") and counts.get("meshes", 0) >= 1 \
            and run["exit_code"] == 0
        checks.append(_check("scene_loads", ok, "exit 0, >=1 mesh", {"exit_code": run["exit_code"],
                                                                    "counts": counts}))
        if "expect_triangles" in p and counts is not None:
            checks.append(_check("triangle_count", int(counts.get("triangles", -1)) == p["expect_triangles"],
                                 p["expect_triangles"], int(counts.get("triangles", -1))))
        status = "PASS" if all(c["status"] == "PASS" for c in checks) else "FAIL"
        return {"status": status, "godot": exe, "godot_version": version["stdout"].strip()[:80],
                "counts": counts, "checks": checks, "import_step": imp, "run_step": run,
                "project": str(proj) if p["keep_project"] else None}
    finally:
        if not p["keep_project"]:
            shutil.rmtree(proj, ignore_errors=True)
