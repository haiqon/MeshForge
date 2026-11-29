# SPDX-License-Identifier: GPL-3.0-or-later
"""LOD chains, collision meshes and triangle budgets."""
from __future__ import annotations

import bpy
import bmesh
import numpy as np
from mathutils import Matrix, Vector

from ..core import ids
from ..core.registry import operation, OperationError
from ..core.schema import NAME, OBJ_REF
from . import topology as T


def _baked_mesh(obj, name: str):
    """New mesh datablock = obj's mesh with all modifiers applied."""
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
    me.name = name
    return me


def _bbox(co):
    if not len(co):
        return np.zeros(3), np.zeros(3)
    return co.min(axis=0), co.max(axis=0)


def _remove_existing(name: str, replace: bool):
    old = bpy.data.objects.get(name)
    if old is None:
        return
    if not replace:
        raise OperationError(f"object '{name}' already exists (pass replace=true to overwrite)", "already_exists")
    if not ids.is_managed(old):
        raise OperationError(f"object '{name}' exists outside the MESHFORGE collection; not replacing it",
                             "not_managed")
    data = old.data
    bpy.data.objects.remove(old)
    if data is not None and data.users == 0 and isinstance(data, bpy.types.Mesh):
        bpy.data.meshes.remove(data)


# --------------------------------------------------------------------------- LOD
@operation(name="optimization.lod", category="optimization",
           summary="Create an LOD chain (<name>_LOD0..N) by decimation with measured silhouette deviation",
           params={
               "object": OBJ_REF,
               "ratios": {"type": "array", "items": {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
                          "minItems": 1, "maxItems": 8, "default": [1.0, 0.5, 0.25, 0.1],
                          "description": "Triangle ratio per level relative to the source; must be non-increasing."},
               "max_deviation": {"type": "number", "exclusiveMinimum": 0,
                                 "description": "Largest accepted Hausdorff distance to LOD0 in meters. "
                                                "Default: max_deviation_fraction x bbox diagonal."},
               "max_deviation_fraction": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "default": 0.03,
                                          "description": "Deviation limit as a fraction of the LOD0 bbox diagonal."},
               "allow_exceed": {"type": "boolean", "default": False,
                                "description": "Keep levels that exceed the deviation limit (flagged) instead "
                                               "of rejecting the whole chain."},
               "replace": {"type": "boolean", "default": False, "description": "Overwrite existing _LODn objects."},
               "base_name": NAME,
           },
           required=["object"], side_effects="creates one new object per level (tagged mf_role='lod': excluded from "
                                             "default render / QA object lists); the source object is not modified",
           units="meters",
           limitations="Decimate (collapse) is not silhouette-aware by construction: silhouette preservation is "
                       "only MEASURED (sampled two-sided surface distance + bbox change) and enforced through "
                       "the deviation limit. Views are not rendered - check LODs in a render at the intended "
                       "distance. Modifiers are baked into the LOD meshes. UVs are preserved by decimate but "
                       "can distort; rig weights are kept as vertex groups without quality guarantees. "
                       "Achieved triangle counts are approximate and reported.",
           examples=[{"object": "Mech_Body"}, {"object": "Rock", "ratios": [1, 0.4, 0.15], "allow_exceed": True}],
           mutates=True)
def lod(ctx, p):
    src = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    T.require_object_mode(src)
    ratios = [float(r) for r in p["ratios"]]
    if any(b > a + 1e-9 for a, b in zip(ratios, ratios[1:])):
        raise OperationError("ratios must be non-increasing", "invalid_params")
    base = p.get("base_name") or src.name
    for i in range(len(ratios)):
        _remove_existing(f"{base}_LOD{i}", p["replace"])

    lod0_me = _baked_mesh(src, f"{base}_LOD0")
    tri0 = T.mesh_tri_count(lod0_me)
    if tri0 == 0:
        bpy.data.meshes.remove(lod0_me)
        raise OperationError(f"'{src.name}' has no faces", "empty_mesh")

    levels, objects = [], []
    ref = T.world_triangles(src, evaluated=True)
    mn0, mx0 = _bbox(ref[0])
    diag = float(np.linalg.norm(mx0 - mn0))
    limit = p.get("max_deviation") or p["max_deviation_fraction"] * diag
    for i, r in enumerate(ratios):
        ctx.check_cancel()
        ctx.progress(i / len(ratios), f"LOD{i}")
        name = f"{base}_LOD{i}"
        if r >= 1.0:
            me = lod0_me if lod0_me.users == 0 else lod0_me.copy()
        else:
            me = T.decimate_mesh(lod0_me, name, ratio=r, triangulate=True)
        me.name = name
        o = ctx.new_object(name, me)
        o.matrix_world = src.matrix_world.copy()
        o[ids.ROLE_KEY] = "lod"
        o["mf_lod_level"] = i
        o["mf_lod_source"] = ids.ensure_uuid(src)
        objects.append(o)
        bpy.context.view_layer.update()
        if r >= 1.0:
            dev = {"hausdorff": 0.0, "a_to_b": {"mean": 0.0, "rms": 0.0}, "b_to_a": {"mean": 0.0, "rms": 0.0}}
            bbox_change = 0.0
        else:
            tris = T.world_triangles(o)
            dev = T.deviation_between(ref, tris, seed=ctx.seed)
            mn1, mx1 = _bbox(tris[0])
            bbox_change = float(max(np.abs(mn1 - mn0).max(), np.abs(mx1 - mx0).max()))
        t = T.mesh_tri_count(me)
        h = dev["hausdorff"]
        levels.append({
            "level": i, "object": name, "requested_ratio": r, "triangles": t, "actual_ratio": t / tri0,
            "verts": len(me.vertices), "hausdorff": h,
            "mean_deviation": max(dev["a_to_b"]["mean"] or 0.0, dev["b_to_a"]["mean"] or 0.0),
            "rms_deviation": max(dev["a_to_b"]["rms"] or 0.0, dev["b_to_a"]["rms"] or 0.0),
            "bbox_change": bbox_change, "deviation_limit": limit,
            "within_limit": bool(h is not None and h <= limit),
        })
    if lod0_me.users == 0:
        bpy.data.meshes.remove(lod0_me)
    bad = [l for l in levels if not l["within_limit"]]
    if bad and not p["allow_exceed"]:
        raise OperationError(
            "LOD chain rejected: silhouette deviation above the limit at "
            + ", ".join(f"LOD{l['level']} ({l['hausdorff']:.4g} m > {limit:.4g} m)" for l in bad)
            + ". Use gentler ratios, raise max_deviation, or pass allow_exceed=true.",
            "lod_deviation", {"levels": levels})
    for l in bad:
        ctx.warn(f"LOD{l['level']} exceeds the deviation limit ({l['hausdorff']:.4g} m > {limit:.4g} m)")
    return {"objects": [ctx.describe(o) for o in objects], "levels": levels,
            "source": src.name, "source_triangles": tri0, "deviation_limit": limit}


# --------------------------------------------------------------------------- collision
ENGINE_NAMING = {
    # Godot import hints: "-convcolonly" = convex collision shape only; "-colonly" = trimesh collision only.
    # Boxes and hulls are both convex, so every shape made here (and by env.collision_proxies) is -convcolonly.
    "godot": lambda base, i, n, kind: f"{base}{'' if n == 1 else f'_{i:02d}'}-convcolonly",
    # Unreal FBX collision prefixes: UCX_ convex, UBX_ box; numbered per render mesh.
    "unreal": lambda base, i, n, kind: f"{'UBX' if kind == 'box' else 'UCX'}_{base}_{i:02d}",
    # Unity has no import naming convention for colliders; this is just a readable name.
    "unity": lambda base, i, n, kind: f"{base}_collider{'' if n == 1 else f'_{i:02d}'}",
    "none": lambda base, i, n, kind: f"{base}_collision{'' if n == 1 else f'_{i:02d}'}",
}


def convex_hull_bmesh(points, simplify_planar: bool = True):
    """Convex hull of points as a new bmesh (caller frees). Raises OperationError when degenerate."""
    bm = bmesh.new()
    seen = set()
    for pt in points:
        key = (round(pt[0], 7), round(pt[1], 7), round(pt[2], 7))
        if key not in seen:
            seen.add(key)
            bm.verts.new(pt)
    if len(bm.verts) < 4:
        bm.free()
        raise OperationError("convex hull needs at least 4 distinct points", "degenerate_hull")
    res = bmesh.ops.convex_hull(bm, input=list(bm.verts), use_existing_faces=False)
    junk = {e for e in res["geom_interior"] + res["geom_unused"] if isinstance(e, bmesh.types.BMVert)}
    junk |= {v for v in bm.verts if not v.link_faces}
    if junk:
        bmesh.ops.delete(bm, geom=list(junk), context="VERTS")
    if len(bm.faces) < 4:
        bm.free()
        raise OperationError("points are coplanar or collinear: no volume for a convex hull", "degenerate_hull")
    if simplify_planar:
        bmesh.ops.dissolve_limit(bm, angle_limit=0.0017, verts=list(bm.verts), edges=list(bm.edges),
                                 use_dissolve_boundaries=False)
    T.orient_shells_outward(bm)
    return bm


HULL_REL_EPS = 1e-3     # convexity tolerance as a fraction of the hull bbox diagonal
HULL_ABS_EPS = 1e-6     # meters; floor for tiny parts


def convexity_report(bm, rel_eps: float | None = None, abs_eps: float | None = None) -> dict:
    """Checks: closed manifold, and no vertex lies outside any face plane (convex).
    Tolerance is relative to the part size: max(abs_eps, rel_eps * bbox diagonal). Merged near-coplanar hull
    faces are slightly non-planar, so an absolute/very tight tolerance rejects valid hulls of large parts."""
    bm.normal_update()
    pts = [v.co.copy() for v in bm.verts]
    if not pts or not bm.faces:
        return {"manifold": False, "convex": False, "max_outside": None, "tolerance": None, "volume": 0.0}
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    eps = max(HULL_ABS_EPS if abs_eps is None else abs_eps,
              (HULL_REL_EPS if rel_eps is None else rel_eps) * (mx - mn).length)
    worst = 0.0
    for f in bm.faces:
        n = f.normal
        lo = min(v.co.dot(n) for v in f.verts)      # lowest face vertex: also counts the face's own non-planarity
        worst = max(worst, max(q.dot(n) for q in pts) - lo)
    manifold = all(len(e.link_faces) == 2 and e.is_contiguous for e in bm.edges) and \
        all(v.is_manifold for v in bm.verts)
    return {"manifold": bool(manifold), "convex": bool(worst <= eps), "max_outside": float(worst),
            "tolerance": float(eps), "volume": float(bm.calc_volume(signed=True))}


def _box_bmesh(mn, mx):
    bm = bmesh.new()
    size = Vector(mx) - Vector(mn)
    if min(size) <= 0:
        bm.free()
        raise OperationError("bounding box has zero thickness on an axis; box collision needs volume",
                             "degenerate_hull")
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((Vector(mx) + Vector(mn)) / 2)
                          @ Matrix.Diagonal((size.x, size.y, size.z, 1.0)))
    T.orient_shells_outward(bm)
    return bm


@operation(name="optimization.collision", category="optimization",
           summary="Create collision meshes: convex hull, box (from the mesh bounds or from explicit bounds), "
                   "or one convex hull per loose part",
           params={
               "object": dict(OBJ_REF, description="Source mesh. Optional only for method=box with explicit "
                                                   "'bounds' (then 'name' is required and the box is a "
                                                   "free-standing world-space collision object)."),
               "method": {"enum": ["convex_hull", "box", "convex_parts"], "default": "convex_hull"},
               "bounds": {"type": "object", "additionalProperties": False, "required": ["min", "max"],
                          "properties": {"min": {"type": "array", "items": {"type": "number"}, "minItems": 3,
                                                 "maxItems": 3},
                                         "max": {"type": "array", "items": {"type": "number"}, "minItems": 3,
                                                 "maxItems": 3}},
                          "description": "method=box: explicit box corners (m) instead of the mesh bounding box, "
                                         "e.g. a thin floor slab, a closed window opening or one box covering "
                                         "several render meshes."},
               "bounds_space": {"enum": ["local", "world"], "default": "local",
                                "description": "Space of 'bounds' when 'object' is given: the object's local "
                                               "space or world space. Without 'object' bounds are always world."},
               "engine": {"enum": sorted(ENGINE_NAMING), "default": "godot",
                          "description": "Naming convention: godot '<name>-convcolonly' for every shape incl. "
                                         "boxes (convex collision shape, no visible mesh), unreal "
                                         "'UCX_<name>_NN' (box: 'UBX_'), unity '<name>_collider' (no engine "
                                         "convention), none."},
               "name": NAME,
               "max_parts": {"type": "integer", "minimum": 1, "maximum": 256, "default": 32,
                             "description": "convex_parts: refuse meshes with more loose parts than this."},
               "simplify_planar": {"type": "boolean", "default": True,
                                   "description": "Merge coplanar hull triangles into polygons."},
               "parent": {"type": "boolean", "default": True,
                          "description": "Parent the collision objects to the source (same local space)."},
               "replace": {"type": "boolean", "default": False},
           },
           side_effects="creates collision objects (wire display, tagged mf_role='collision': "
                        "excluded from default render / QA object lists); source is not modified",
           units="meters",
           limitations="convex_parts splits by existing loose parts only - it is not an approximate convex "
                       "decomposition (no V-HACD): a single concave part still gets one convex hull that fills "
                       "its concavities. Hulls are not vertex-count limited. Convexity is verified with a tolerance "
                       "of max(1e-6 m, 0.1% of the hull bbox diagonal) (reported per part); when merging coplanar "
                       "faces breaks it, the unsimplified triangle hull is kept (planar_simplified=false). The box is axis-aligned in the "
                       "source object's local space (bounds_space=world or no object: axis-aligned in world "
                       "space; with parent=true it still follows the source). Give 'object' and/or box 'bounds'. "
                       "Engine import behaviour of the names is not verified here.",
           examples=[{"object": "Crate", "method": "box", "engine": "unreal"},
                     {"object": "Mech", "method": "convex_parts", "engine": "godot"},
                     {"method": "box", "name": "Floor", "bounds": {"min": [0, 0, -0.2], "max": [8, 6, 0]}}],
           mutates=True)
def collision(ctx, p):
    method = p["method"]
    bounds = p.get("bounds")
    if bounds is not None:
        if method != "box":
            raise OperationError("'bounds' needs method='box'", "invalid_params")
        if any(b - a <= 1e-9 for a, b in zip(bounds["min"], bounds["max"])):
            raise OperationError("bounds max must be greater than min on every axis; box collision needs volume",
                                 "degenerate_hull")
    if "object" not in p:
        if bounds is None:
            raise OperationError("give 'object' (or method='box' with explicit 'bounds')", "invalid_params")
        if not p.get("name"):
            raise OperationError("'name' is required when no source object is given", "invalid_params")
        return _collision_objects(ctx, p, None, [None], [(bounds["min"], bounds["max"])])
    src = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    T.require_object_mode(src)
    if bounds is not None:
        return _collision_objects(ctx, p, src, [None], [(bounds["min"], bounds["max"])])
    bm = T.bm_from_object(src, evaluated=True, world=False)
    try:
        if not bm.verts:
            raise OperationError(f"'{src.name}' has no geometry", "empty_mesh")
        bm.verts.index_update()
        groups = []
        if method == "convex_parts":
            uf, shells = T._shell_labels(bm)
            for faces in shells.values():
                groups.append([tuple(v.co) for v in {v for f in faces for v in f.verts}])
            if not groups:
                raise OperationError(f"'{src.name}' has no faces", "empty_mesh")
            if len(groups) > p["max_parts"]:
                raise OperationError(f"{len(groups)} loose parts exceed max_parts={p['max_parts']}", "too_many_parts")
        else:
            groups.append([tuple(v.co) for v in bm.verts])
    finally:
        bm.free()
    return _collision_objects(ctx, p, src, groups, None)


def _collision_objects(ctx, p, src, groups, boxes):
    """Build, verify, name and tag the collision objects. groups: point lists (hull / mesh bbox);
    boxes: explicit (min, max) per shape instead (src may then be None = free-standing, world space)."""
    method = p["method"]
    world_box = boxes is not None and (src is None or p["bounds_space"] == "world")
    base = p.get("name") or src.name
    kind = "box" if method == "box" else "convex"
    namer = ENGINE_NAMING[p["engine"]]
    names = [namer(base, i + 1, len(groups), kind) for i in range(len(groups))]
    for n in names:
        if len(n) > 63:
            raise OperationError(f"collision name '{n}' exceeds Blender's 63 character limit", "invalid_params")
        _remove_existing(n, p["replace"])

    out_objs, parts = [], []
    for n_shape, (name, pts) in enumerate(zip(names, groups)):
        ctx.check_cancel()
        if boxes is not None:
            hb = _box_bmesh(*boxes[n_shape])
        elif method == "box":
            arr = np.array(pts, dtype=float)
            hb = _box_bmesh(arr.min(axis=0), arr.max(axis=0))
        else:
            hb = convex_hull_bmesh(pts, p["simplify_planar"])
        simplified = method != "box" and p["simplify_planar"]
        try:
            rep = convexity_report(hb)
            if simplified and not (rep["manifold"] and rep["convex"] and rep["volume"] > 0):
                # planar merge chained across a gently curved surface: keep the exact triangle hull instead
                hb.free()
                hb = convex_hull_bmesh(pts, False)
                rep = convexity_report(hb)
                simplified = False
                ctx.warn(f"'{name}': planar simplification broke convexity; kept the unsimplified hull")
            me = bpy.data.meshes.new(name)
            hb.to_mesh(me)
        finally:
            hb.free()
        if not (rep["manifold"] and rep["convex"] and rep["volume"] > 0):
            bpy.data.meshes.remove(me)
            raise OperationError(f"collision shape '{name}' failed verification", "collision_invalid", rep)
        o = ctx.new_object(name, me)
        if src is None:
            pass                                             # world-space box, identity transform
        elif world_box:
            if p["parent"]:                                  # keep the world placement under the parent
                bpy.context.view_layer.update()
                o.parent = src
                o.matrix_parent_inverse = src.matrix_world.inverted()
        elif p["parent"]:
            o.parent = src
            o.matrix_parent_inverse = Matrix.Identity(4)
        else:
            o.matrix_world = src.matrix_world.copy()
        o.display_type = "WIRE"
        o.hide_render = True
        o[ids.ROLE_KEY] = "collision"
        if src is not None:
            o["mf_collision_for"] = ids.ensure_uuid(src)
        o["mf_collision_kind"] = kind
        if boxes is not None:
            o["mf_collision_bounds"] = "world" if world_box else "local"
        out_objs.append(o)
        parts.append({"object": o.name, "verts": len(me.vertices), "faces": len(me.polygons),
                      "triangles": T.mesh_tri_count(me), "volume_local": rep["volume"],
                      "convex": rep["convex"], "manifold": rep["manifold"], "max_outside": rep["max_outside"],
                      "tolerance": rep["tolerance"], "planar_simplified": bool(simplified)})
        if o.name != name:
            ctx.warn(f"Blender renamed '{name}' to '{o.name}' (name collision); the engine suffix may be affected")
    bpy.context.view_layer.update()
    return {"objects": [ctx.describe(o) for o in out_objs], "parts": parts, "method": method,
            "engine": p["engine"], "source": src.name if src is not None else None,
            "bounds": None if boxes is None else {"min": [float(v) for v in boxes[0][0]],
                                                  "max": [float(v) for v in boxes[0][1]],
                                                  "space": "world" if world_box else "local"}}


# --------------------------------------------------------------------------- triangle budget
def _evaluated_tris(obj) -> int:
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        me.calc_loop_triangles()
        return len(me.loop_triangles)
    finally:
        ev.to_mesh_clear()


@operation(name="optimization.triangle_budget", category="optimization",
           summary="Report triangle counts against a budget and optionally decimate to fit",
           params={
               "object": OBJ_REF,
               "objects": {"type": "array", "items": OBJ_REF, "maxItems": 256},
               "budget": {"type": "integer", "minimum": 4,
                          "description": "Total triangle budget for all listed objects together."},
               "apply": {"type": "boolean", "default": False,
                         "description": "Decimate over-budget meshes (proportionally) until the total fits."},
               "max_deviation_fraction": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "default": 0.05,
                                          "description": "apply: reject if any object's Hausdorff deviation "
                                                         "exceeds this fraction of its bbox diagonal."},
               "allow_exceed": {"type": "boolean", "default": False},
           },
           required=["budget"], side_effects="apply=false: none. apply=true: replaces mesh data of the objects",
           units="triangles, meters",
           limitations="Counts triangles of the evaluated mesh (modifiers applied, triangulated). apply=true "
                       "works on the base mesh and therefore refuses objects with modifiers (bake or remove "
                       "them first, or use optimization.lod). Decimate collapse is generic: it does not know "
                       "which details matter - review renders afterwards.",
           examples=[{"object": "Crate", "budget": 5000}, {"objects": ["A", "B"], "budget": 20000, "apply": True}],
           mutates=True)
def triangle_budget(ctx, p):
    apply = p["apply"]
    objs = T._object_list(ctx, p, managed=apply)
    budget = p["budget"]
    before = {o.name: _evaluated_tris(o) for o in objs}
    total = sum(before.values())
    out = {"budget": budget, "before": before, "total_before": total, "within_budget_before": total <= budget,
           "applied": False}
    if not apply or total <= budget:
        out.update({"after": before, "total_after": total, "within_budget": total <= budget,
                    "objects": [ctx.describe(o) for o in objs]})
        return out
    with_mods = [o.name for o in objs if len(o.modifiers)]
    if with_mods:
        raise OperationError(f"objects with modifiers cannot be decimated in place: {with_mods}", "has_modifiers")
    for o in objs:
        T.require_object_mode(o)
    refs = {o.name: T.world_triangles(o) for o in objs}
    originals = {o.name: o.data for o in objs}
    after = dict(before)
    scale = budget / total
    for attempt in range(8):
        ctx.check_cancel()
        for o in objs:
            src_me = originals[o.name]
            ratio = max(min(scale, 1.0), 1e-4)
            new = T.decimate_mesh(src_me, src_me.name + "_budget", ratio=ratio, triangulate=True)
            prev = o.data
            o.data = new
            if prev is not src_me and prev.users == 0:
                bpy.data.meshes.remove(prev)
            after[o.name] = T.mesh_tri_count(new)
        tot = sum(after.values())
        if tot <= budget:
            break
        scale *= 0.97 * budget / tot
    tot = sum(after.values())
    if tot > budget:
        raise OperationError(f"could not reach the budget: {tot} > {budget} triangles after decimation",
                             "budget_unreachable", {"after": after})
    deviations, bad = {}, []
    for o in objs:
        old = originals[o.name]
        name = old.name
        if old.users == 0:
            bpy.data.meshes.remove(old)
        o.data.name = name
        ids.bump(o)
        if not len(o.data.polygons):
            raise OperationError(f"decimation removed all faces of '{o.name}'", "remesh_empty")
        d = T.deviation_between(refs[o.name], T.world_triangles(o), seed=ctx.seed)
        deviations[o.name] = {"hausdorff": d["hausdorff"], "hausdorff_relative": d["hausdorff_relative"]}
        if d["hausdorff_relative"] is not None and d["hausdorff_relative"] > p["max_deviation_fraction"]:
            bad.append(o.name)
    if bad and not p["allow_exceed"]:
        raise OperationError(f"decimating to the budget deforms {bad} beyond max_deviation_fraction "
                             f"({p['max_deviation_fraction']}); raise the budget, simplify by hand, or pass "
                             "allow_exceed=true", "budget_deviation", {"deviation": deviations, "after": after})
    for n in bad:
        ctx.warn(f"'{n}' exceeds the deviation limit after decimation")
    out.update({"applied": True, "after": after, "total_after": tot, "within_budget": True,
                "deviation": deviations, "objects": [ctx.describe(o) for o in objs]})
    return out
