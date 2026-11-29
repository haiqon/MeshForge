# SPDX-License-Identifier: GPL-3.0-or-later
"""UV seams, unwrap, packing, analysis (overlap / stretch / texel density / padding), lightmap UVs
and a checker material for visual inspection."""
from __future__ import annotations

import contextlib
import json
import math

import bpy
import bmesh
import numpy as np

from ..core import ids
from ..core.registry import operation, OperationError
from ..core.schema import NAME, OBJ_REF

CHECKER_PREV_KEY = "mf_checker_prev"
SAMPLE_OFFSET = (0.5137, 0.5071)   # pixel sample point; off-centre so UVs on texel grid lines do not tie


# --------------------------------------------------------------------------- helpers
TILING_KEY = "mf_uv_tiling"


def is_tiling(obj) -> bool:
    """Tiling / trim UVs declared (custom prop mf_uv_tiling on the mesh data or the object): the UVs repeat a
    tiling texture, so overlap, 0-1 bounds and island padding are not defects."""
    return bool((obj.data is not None and obj.data.get(TILING_KEY)) or obj.get(TILING_KEY))


def set_tiling(obj, flag: bool):
    """Declare (on the mesh data, shared by linked instances) or clear the tiling-UV flag."""
    for holder in (obj, obj.data):
        if holder is not None and TILING_KEY in holder:
            del holder[TILING_KEY]
    if flag:
        obj.data[TILING_KEY] = True


def _require_object_mode(obj):
    if obj.mode != "OBJECT":
        raise OperationError(f"object '{obj.name}' is in {obj.mode} mode; switch to Object mode first",
                             "wrong_mode")


def ensure_uv_layer(me, name: str | None, create: bool = True):
    """Return the UV layer called *name* (or the active one), creating it when missing. Makes it active."""
    layer = me.uv_layers.get(name) if name else me.uv_layers.active
    if layer is None:
        if not create:
            raise OperationError(f"mesh '{me.name}' has no UV layer" + (f" '{name}'" if name else ""), "no_uv")
        layer = me.uv_layers.new(name=name or "UVMap", do_init=False)
        if layer is None:
            raise OperationError("could not create UV layer (Blender allows at most 8)", "uv_layer_limit")
    me.uv_layers.active = layer
    return layer


@contextlib.contextmanager
def edit_mode(obj):
    """Enter edit mode on *obj* with everything selected (mesh and UV); always returns to object mode
    and restores the previous object selection. Works in background mode."""
    _require_object_mode(obj)
    vl = bpy.context.view_layer
    if obj.name not in vl.objects:
        vl.update()                      # objects linked in this same operation are not synced yet
    if obj.name not in vl.objects:
        raise OperationError(f"'{obj.name}' is not in the active view layer", "not_in_view_layer")
    if obj.hide_get() or obj.hide_viewport:
        raise OperationError(f"'{obj.name}' is hidden; UV operators need a visible object", "object_hidden")
    me = obj.data
    if not len(me.polygons):
        raise OperationError(f"'{obj.name}' has no faces", "empty_mesh")
    prev_active = vl.objects.active
    prev_sel = [o for o in vl.objects if o.select_get()]
    for o in prev_sel:
        o.select_set(False)
    obj.select_set(True)
    vl.objects.active = obj
    me.vertices.foreach_set("select", [True] * len(me.vertices))
    me.edges.foreach_set("select", [True] * len(me.edges))
    me.polygons.foreach_set("select", [True] * len(me.polygons))
    try:
        try:
            bpy.ops.object.mode_set(mode="EDIT")
        except RuntimeError as e:
            raise OperationError(f"cannot enter edit mode on '{obj.name}': {e}", "edit_mode_failed")
        yield
    finally:
        if obj.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        obj.select_set(False)
        for o in prev_sel:
            try:
                o.select_set(True)
            except ReferenceError:
                pass
        vl.objects.active = prev_active


def _run(opfn, label, **kw):
    try:
        res = opfn(**kw)
    except RuntimeError as e:
        raise OperationError(f"{label} failed: {e}", "uv_operator_failed")
    if "FINISHED" not in res:
        raise OperationError(f"{label} did not finish ({sorted(res)})", "uv_operator_failed")


def _hidden_warning(ctx, me):
    hidden = sum(1 for pl in me.polygons if pl.hide)
    if hidden:
        ctx.warn(f"{hidden} hidden faces were skipped by the UV operator")


def _summary(obj, layer_name, texture_size=1024):
    m, _ = analyze_object(obj, uv_layer=layer_name, texture_size=texture_size,
                          raster_resolution=min(texture_size, 512))
    return {k: m[k] for k in ("uv_layer", "islands", "in_bounds", "uv_min", "uv_max", "overlap_fraction",
                              "uv_area_used", "texel_density")}


# --------------------------------------------------------------------------- seams
@operation(name="uv.mark_seams", category="uv", summary="Mark UV seams by sharp angle, boundary, sharp marks or edge list",
           params={
               "object": OBJ_REF,
               "sharp_angle_deg": {"type": "number", "exclusiveMinimum": 0, "maximum": 180,
                                   "description": "Edges whose face angle is >= this become seams."},
               "boundary": {"type": "boolean", "default": False, "description": "Mark open boundary edges."},
               "from_sharp_marks": {"type": "boolean", "default": False,
                                    "description": "Mark edges flagged sharp (smooth=False)."},
               "edges": {"type": "array", "items": {"type": "integer", "minimum": 0}, "maxItems": 100000,
                         "description": "Explicit edge indices to mark."},
               "clear_existing": {"type": "boolean", "default": True,
                                  "description": "Remove all existing seams first. With no other criterion "
                                                 "this just clears seams."},
           },
           required=["object"], side_effects="changes seam flags on mesh edges", units="degrees",
           limitations="Angle-based seams suit hard-surface shapes; smooth organic meshes need explicit edge "
                       "lists (no automatic seam placement by visibility or distortion).",
           examples=[{"object": "Body", "sharp_angle_deg": 60}, {"object": "Cloth", "boundary": True}], mutates=True)
def mark_seams(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    _require_object_mode(obj)
    me = obj.data
    bad = [i for i in p.get("edges") or [] if i >= len(me.edges)]
    if bad:
        raise OperationError(f"edge indices out of range: {bad[:10]}", "bad_index")
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bm.edges.ensure_lookup_table()
        before = sum(1 for e in bm.edges if e.seam)
        if p["clear_existing"]:
            for e in bm.edges:
                e.seam = False
        ang = math.radians(p["sharp_angle_deg"]) if p.get("sharp_angle_deg") is not None else None
        for e in bm.edges:
            n = len(e.link_faces)
            if ang is not None and n == 2 and e.calc_face_angle(0.0) >= ang - 1e-6:
                e.seam = True
            if p["boundary"] and n == 1:
                e.seam = True
            if p["from_sharp_marks"] and not e.smooth:
                e.seam = True
        for i in p.get("edges") or []:
            bm.edges[i].seam = True
        after = sum(1 for e in bm.edges if e.seam)
        bm.to_mesh(me)
    finally:
        bm.free()
    me.update()
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "metrics": {"seams_before": before, "seams": after,
                                                        "edges": len(me.edges)}}


# --------------------------------------------------------------------------- unwrap / project
_LAYER = {"type": "string", "minLength": 1, "maxLength": 63,
          "description": "UV layer name; created if missing. Default: active layer (or new 'UVMap')."}


@operation(name="uv.unwrap", category="uv", summary="Unwrap along seams (angle based, conformal or minimum stretch)",
           params={
               "object": OBJ_REF,
               "method": {"enum": ["ANGLE_BASED", "CONFORMAL", "MINIMUM_STRETCH"], "default": "ANGLE_BASED"},
               "seams_sharp_angle_deg": {"type": "number", "exclusiveMinimum": 0, "maximum": 180,
                                         "description": "If given, seams are first re-marked at edges with a "
                                                        "face angle >= this (existing seams are kept)."},
               "fill_holes": {"type": "boolean", "default": True},
               "correct_aspect": {"type": "boolean", "default": True},
               "margin": {"type": "number", "minimum": 0, "maximum": 0.5, "default": 0.001,
                          "description": "Island margin used by Blender's built-in pack after unwrap "
                                         "(use uv.pack for pixel-accurate padding)."},
               "uv_layer": _LAYER,
           },
           required=["object"], side_effects="writes the UV layer; selects all faces; object stays in Object mode",
           units="UV units",
           limitations="A closed mesh without seams unwraps to a heavily distorted or collapsed island - mark "
                       "seams first (uv.mark_seams or seams_sharp_angle_deg). Hidden faces are skipped. Uses "
                       "bpy.ops.uv.unwrap in edit mode (works in background mode).",
           examples=[{"object": "Body", "seams_sharp_angle_deg": 60}], mutates=True)
def unwrap(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    _require_object_mode(obj)
    me = obj.data
    if p.get("seams_sharp_angle_deg") is not None:
        ang = math.radians(p["seams_sharp_angle_deg"])
        bm = bmesh.new()
        try:
            bm.from_mesh(me)
            for e in bm.edges:
                if len(e.link_faces) == 2 and e.calc_face_angle(0.0) >= ang - 1e-6:
                    e.seam = True
            bm.to_mesh(me)
        finally:
            bm.free()
    layer = ensure_uv_layer(me, p.get("uv_layer")).name
    with edit_mode(obj):
        _run(bpy.ops.uv.unwrap, "uv.unwrap", method=p["method"], fill_holes=p["fill_holes"],
             correct_aspect=p["correct_aspect"], margin=p["margin"])
    _hidden_warning(ctx, me)
    set_tiling(obj, False)
    ids.bump(obj)
    s = _summary(obj, layer)
    if s["uv_area_used"] < 1e-6:
        ctx.warn("unwrap produced (near) zero UV area - the mesh probably has no seams")
    return {"objects": [ctx.describe(obj)], "metrics": s}


@operation(name="uv.smart_project", category="uv", summary="Smart UV Project (angle-clustered planar islands)",
           params={
               "object": OBJ_REF,
               "angle_limit": {"type": "number", "exclusiveMinimum": 0, "maximum": math.radians(89.0),
                               "default": math.radians(66.0), "description": "Radians."},
               "island_margin": {"type": "number", "minimum": 0, "maximum": 0.5, "default": 0.005},
               "area_weight": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.0},
               "correct_aspect": {"type": "boolean", "default": True},
               "scale_to_bounds": {"type": "boolean", "default": False},
               "uv_layer": _LAYER,
           },
           required=["object"], side_effects="writes the UV layer", units="radians, UV units",
           limitations="Creates many islands and seams on curved surfaces; texel density is uniform only "
                       "approximately. Hidden faces are skipped.",
           examples=[{"object": "Crate"}], mutates=True)
def smart_project(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    me = obj.data
    _require_object_mode(obj)
    layer = ensure_uv_layer(me, p.get("uv_layer")).name
    with edit_mode(obj):
        _run(bpy.ops.uv.smart_project, "uv.smart_project", angle_limit=p["angle_limit"],
             island_margin=p["island_margin"], area_weight=p["area_weight"],
             correct_aspect=p["correct_aspect"], scale_to_bounds=p["scale_to_bounds"])
    _hidden_warning(ctx, me)
    set_tiling(obj, False)
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "metrics": _summary(obj, layer)}


@operation(name="uv.cube_project", category="uv", summary="Cube (box) projection UVs",
           params={
               "object": OBJ_REF,
               "cube_size": {"type": "number", "exclusiveMinimum": 0, "default": 1.0,
                             "description": "Size of the projection cube in object units."},
               "correct_aspect": {"type": "boolean", "default": True},
               "clip_to_bounds": {"type": "boolean", "default": False},
               "scale_to_bounds": {"type": "boolean", "default": False},
               "tiling": {"type": "boolean", "default": False,
                          "description": "Declare the result as tiling / world-space UVs: sets custom property "
                                         "mf_uv_tiling on the mesh data, so quality.validate reports uv_overlap, "
                                         "uv_bounds and uv_padding as NOT_APPLICABLE for this mesh (texel "
                                         "density is still gated per object). false clears the flag."},
               "uv_layer": _LAYER,
           },
           required=["object"], side_effects="writes the UV layer; sets/clears mesh property mf_uv_tiling",
           units="object units",
           limitations="Opposite sides project onto the same UV area, so the result OVERLAPS by design "
                       "(fine for tiling materials, not for baking or lightmaps): pass tiling=true to declare "
                       "that, otherwise quality.validate fails uv_overlap. Neighbouring sides stay "
                       "connected in UV space, so uv.pack cannot separate the overlap - use uv.unwrap or "
                       "uv.smart_project for unique UVs. The tiling flag is per mesh (active UV layer); "
                       "uv.unwrap, uv.smart_project, uv.pack, uv.pack_pro and uv.auto clear it.",
           examples=[{"object": "Wall", "cube_size": 2.0, "tiling": True}], mutates=True)
def cube_project(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    me = obj.data
    _require_object_mode(obj)
    layer = ensure_uv_layer(me, p.get("uv_layer")).name
    with edit_mode(obj):
        _run(bpy.ops.uv.cube_project, "uv.cube_project", cube_size=p["cube_size"],
             correct_aspect=p["correct_aspect"], clip_to_bounds=p["clip_to_bounds"],
             scale_to_bounds=p["scale_to_bounds"])
    _hidden_warning(ctx, me)
    set_tiling(obj, p["tiling"])
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "tiling_declared": p["tiling"], "metrics": _summary(obj, layer)}


# --------------------------------------------------------------------------- pack
def pack_islands(obj, *, margin_px: float, texture_size: int, rotate: bool, rotate_method: str = "ANY",
                 shape_method: str = "AABB", scale: bool = True, merge_overlap: bool = False):
    """Pack the active UV layer into 0-1. Blender applies the margin around every island, so the gap
    between two islands is 2 x margin: we pass half of the requested gap."""
    frac = (margin_px / texture_size) / 2.0
    with edit_mode(obj):
        _run(bpy.ops.uv.select_all, "uv.select_all", action="SELECT")
        _run(bpy.ops.uv.pack_islands, "uv.pack_islands", udim_source="CLOSEST_UDIM", rotate=rotate,
             rotate_method=rotate_method, scale=scale, merge_overlap=merge_overlap,
             margin_method="FRACTION", margin=frac, shape_method=shape_method)
    return frac


@operation(name="uv.pack", category="uv", summary="Pack UV islands into 0-1 with padding given in pixels",
           params={
               "object": OBJ_REF,
               "texture_size": {"type": "integer", "minimum": 16, "maximum": 16384, "default": 2048},
               "margin_px": {"type": "number", "minimum": 0, "default": 8.0,
                             "description": "Requested minimum gap between islands in pixels at texture_size "
                                            "(distance to the tile border is half of it)."},
               "rotate": {"type": "boolean", "default": True},
               "rotate_method": {"enum": ["ANY", "CARDINAL", "AXIS_ALIGNED", "AXIS_ALIGNED_X", "AXIS_ALIGNED_Y"],
                                 "default": "CARDINAL"},
               "shape_method": {"enum": ["AABB", "CONVEX", "CONCAVE"], "default": "AABB",
                                "description": "AABB packs bounding boxes (fast). CONVEX/CONCAVE pack tighter "
                                               "but took 3-40 s for six quads in tests with exact margins."},
               "scale": {"type": "boolean", "default": True, "description": "Scale islands to fill the tile."},
               "merge_overlap": {"type": "boolean", "default": False,
                                 "description": "Keep overlapping islands stacked (for declared mirrored UVs)."},
               "uv_layer": _LAYER,
           },
           required=["object"], side_effects="moves/rotates/scales islands of the UV layer", units="pixels",
           limitations="Uses Blender 4.5 uv.pack_islands (margin_method FRACTION = exact margin, which makes "
                       "the CONVEX/CONCAVE shape methods very slow; default AABB wastes space around "
                       "non-rectangular islands). The achieved gap is measured by rasterization and "
                       "reported; it is approximate to about one pixel. "
                       "Hidden faces are not packed. Non-square textures are not supported.",
           examples=[{"object": "Body", "texture_size": 2048, "margin_px": 8}], mutates=True)
def pack(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    me = obj.data
    _require_object_mode(obj)
    if p.get("uv_layer") and me.uv_layers.get(p["uv_layer"]) is None:
        raise OperationError(f"UV layer '{p['uv_layer']}' not found", "no_uv")
    layer = ensure_uv_layer(me, p.get("uv_layer"), create=False).name
    frac = pack_islands(obj, margin_px=p["margin_px"], texture_size=p["texture_size"], rotate=p["rotate"],
                        rotate_method=p["rotate_method"], shape_method=p["shape_method"], scale=p["scale"],
                        merge_overlap=p["merge_overlap"])
    _hidden_warning(ctx, me)
    set_tiling(obj, False)
    ids.bump(obj)
    m, verdicts = analyze_object(obj, uv_layer=layer, texture_size=p["texture_size"])
    keys = ("uv_layer", "islands", "in_bounds", "uv_min", "uv_max", "overlap_fraction", "uv_area_used",
            "padding_px_min", "padding_at_least_px", "padding_resolution_px", "border_padding_px")
    out = {k: m[k] for k in keys}
    out["margin_fraction_passed_to_blender"] = frac
    out["margin_px_requested"] = p["margin_px"]
    return {"objects": [ctx.describe(obj)], "metrics": out}


# --------------------------------------------------------------------------- analysis core
def _islands(n_poly, loop_start, loop_total, loop_vert, uv, tol=1e-5):
    """Union polygons that share a mesh edge with identical UVs at both ends. Returns island id per polygon."""
    parent = list(range(n_poly))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    edge_map: dict[tuple, list] = {}
    for pi in range(n_poly):
        s, n = int(loop_start[pi]), int(loop_total[pi])
        for k in range(n):
            la, lb = s + k, s + (k + 1) % n
            va, vb = int(loop_vert[la]), int(loop_vert[lb])
            if va > vb:
                va, vb, la, lb = vb, va, lb, la
            ua, ub = uv[la], uv[lb]
            lst = edge_map.setdefault((va, vb), [])
            for (oa, ob, opi) in lst:
                if (abs(oa[0] - ua[0]) <= tol and abs(oa[1] - ua[1]) <= tol
                        and abs(ob[0] - ub[0]) <= tol and abs(ob[1] - ub[1]) <= tol):
                    ra, rb = find(pi), find(opi)
                    if ra != rb:
                        parent[max(ra, rb)] = min(ra, rb)
            lst.append((ua, ub, pi))
    roots = {}
    out = np.empty(n_poly, dtype=np.int32)
    for pi in range(n_poly):
        r = find(pi)
        out[pi] = roots.setdefault(r, len(roots))
    return out


def _rasterize(tri_uv, tri_island, mirrored, res, mirrored_declared, check_cancel=None):
    """Sample-point rasterization of UV triangles into a res x res grid over the 0-1 tile."""
    cover = np.zeros((res, res), dtype=np.uint16)
    owner = np.full((res, res), -1, dtype=np.int32)
    bad = np.zeros((res, res), dtype=bool)        # overlap that is not a declared mirrored pair
    pair_px: dict[tuple, int] = {}
    ox, oy = SAMPLE_OFFSET
    P = tri_uv * res
    for t in range(len(P)):
        if check_cancel and t % 20000 == 0:
            check_cancel()
        (x0, y0), (x1, y1), (x2, y2) = P[t]
        area2 = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if abs(area2) < 1e-12:
            continue
        ix0 = max(int(math.ceil(min(x0, x1, x2) - ox)), 0)
        ix1 = min(int(math.floor(max(x0, x1, x2) - ox)), res - 1)
        iy0 = max(int(math.ceil(min(y0, y1, y2) - oy)), 0)
        iy1 = min(int(math.floor(max(y0, y1, y2) - oy)), res - 1)
        if ix1 < ix0 or iy1 < iy0:
            continue
        X = (np.arange(ix0, ix1 + 1) + ox)[None, :]
        Y = (np.arange(iy0, iy1 + 1) + oy)[:, None]
        sgn = 1.0 if area2 > 0 else -1.0
        w0 = sgn * ((x1 - x0) * (Y - y0) - (y1 - y0) * (X - x0))
        w1 = sgn * ((x2 - x1) * (Y - y1) - (y2 - y1) * (X - x1))
        w2 = sgn * ((x0 - x2) * (Y - y2) - (y0 - y2) * (X - x2))
        hit = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        if not hit.any():
            continue
        isl = int(tri_island[t])
        cv = cover[iy0:iy1 + 1, ix0:ix1 + 1]
        ow = owner[iy0:iy1 + 1, ix0:ix1 + 1]
        bd = bad[iy0:iy1 + 1, ix0:ix1 + 1]
        o = ow[hit]
        fresh = o < 0
        if not fresh.all():
            prev = o[~fresh]
            ids_, counts = np.unique(prev, return_counts=True)
            flag = np.ones(len(prev), dtype=bool)
            for a, c in zip(ids_, counts):
                a = int(a)
                key = (a, isl) if a <= isl else (isl, a)
                pair_px[key] = pair_px.get(key, 0) + int(c)
                if mirrored_declared and a != isl and bool(mirrored[a]) != bool(mirrored[isl]):
                    flag[prev == a] = False
            b = bd[hit]
            nb = b[~fresh] | flag
            b[~fresh] = nb
            bd[hit] = b
        o[fresh] = isl
        ow[hit] = o
        cv[hit] += 1
    return cover, owner, bad, pair_px


def _min_gap(owner, max_steps):
    """Smallest gap (in raster pixels) between differently labelled regions via synchronous 8-neighbour
    dilation. Returns (gap or None if larger than 2*max_steps)."""
    L = owner

    def touching(A):
        for a, b in ((A[:, :-1], A[:, 1:]), (A[:-1, :], A[1:, :]), (A[:-1, :-1], A[1:, 1:]), (A[:-1, 1:], A[1:, :-1])):
            if ((a >= 0) & (b >= 0) & (a != b)).any():
                return True
        return False

    for k in range(max_steps + 1):
        if touching(L):
            # the fronts met after k steps: the number of empty pixels g satisfies 2k-1 <= g <= 2k
            return max(2 * k - 1, 0)
        if k == max_steps:
            break
        Pd = np.pad(L, 1, constant_values=-1)
        nb = Pd[1:-1, 1:-1].copy()
        h, w = L.shape
        for dy in (0, 1, 2):
            for dx in (0, 1, 2):
                if dy == 1 and dx == 1:
                    continue
                np.maximum(nb, Pd[dy:dy + h, dx:dx + w], out=nb)
        L = np.where(L >= 0, L, nb)
    return None


def _wstats(vals, weights):
    w = weights / weights.sum()
    mean = float((vals * w).sum())
    std = float(math.sqrt(float((w * (vals - mean) ** 2).sum())))
    return mean, std


def analyze_object(obj, *, uv_layer: str | None = None, texture_size: int = 2048,
                   raster_resolution: int | None = None, density_tolerance: float = 0.2,
                   density_min_fraction: float = 0.95, mirrored_overlap_declared: bool = False,
                   min_padding_px: float | None = None, overlap_tolerance: float = 0.001,
                   max_tris: int = 400_000, max_islands_listed: int = 50, check_cancel=None):
    """Compute UV metrics for one UV layer. Returns (metrics, verdicts)."""
    _require_object_mode(obj)
    me = obj.data
    layer = me.uv_layers.get(uv_layer) if uv_layer else me.uv_layers.active
    if layer is None:
        raise OperationError(f"mesh '{me.name}' has no UV layer" + (f" '{uv_layer}'" if uv_layer else ""), "no_uv")
    n_poly, n_loop = len(me.polygons), len(me.loops)
    if not n_poly:
        raise OperationError(f"'{obj.name}' has no faces", "empty_mesh")
    uv = np.empty(n_loop * 2, dtype=np.float32)
    layer.data.foreach_get("uv", uv)
    uv = uv.reshape(-1, 2).astype(np.float64)
    loop_vert = np.empty(n_loop, dtype=np.int32)
    me.loops.foreach_get("vertex_index", loop_vert)
    loop_start = np.empty(n_poly, dtype=np.int32)
    loop_total = np.empty(n_poly, dtype=np.int32)
    me.polygons.foreach_get("loop_start", loop_start)
    me.polygons.foreach_get("loop_total", loop_total)
    co = np.empty(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    M = np.array(obj.matrix_world, dtype=np.float64)
    co = co.reshape(-1, 3).astype(np.float64) @ M[:3, :3].T + M[:3, 3]
    me.calc_loop_triangles()
    nt = len(me.loop_triangles)
    tri_loops = np.empty(nt * 3, dtype=np.int32)
    me.loop_triangles.foreach_get("loops", tri_loops)
    tri_loops = tri_loops.reshape(-1, 3)
    tri_poly = np.empty(nt, dtype=np.int32)
    me.loop_triangles.foreach_get("polygon_index", tri_poly)

    finite_uv = bool(np.isfinite(uv).all())
    uvs = np.where(np.isfinite(uv), uv, 0.0)
    t_uv = uvs[tri_loops]                                   # (nt,3,2)
    t_co = co[loop_vert[tri_loops]]                         # (nt,3,3)
    e1, e2 = t_uv[:, 1] - t_uv[:, 0], t_uv[:, 2] - t_uv[:, 0]
    a_uv_signed = 0.5 * (e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])
    a_3d = 0.5 * np.linalg.norm(np.cross(t_co[:, 1] - t_co[:, 0], t_co[:, 2] - t_co[:, 0]), axis=1)
    a_3d = np.where(np.isfinite(a_3d), a_3d, 0.0)
    p_uv_signed = np.bincount(tri_poly, a_uv_signed, minlength=n_poly)
    p_uv = np.bincount(tri_poly, np.abs(a_uv_signed), minlength=n_poly)
    p_3d = np.bincount(tri_poly, a_3d, minlength=n_poly)

    # ---- islands
    poly_island = _islands(n_poly, loop_start, loop_total, loop_vert, uvs)
    n_isl = int(poly_island.max()) + 1
    isl_signed = np.bincount(poly_island, p_uv_signed, minlength=n_isl)
    isl_area = np.bincount(poly_island, p_uv, minlength=n_isl)
    isl_faces = np.bincount(poly_island, minlength=n_isl)
    mirrored = isl_signed < 0
    loop_island = np.repeat(poly_island, loop_total) if np.array_equal(
        loop_start, np.concatenate([[0], np.cumsum(loop_total)[:-1]])) else None
    islands = []
    if loop_island is not None:
        order = np.argsort(-isl_area)[:max_islands_listed]
        for i in order:
            pts = uvs[loop_island == i]
            islands.append({"id": int(i), "faces": int(isl_faces[i]), "uv_area": float(isl_area[i]),
                            "mirrored": bool(mirrored[i]),
                            "uv_min": [float(pts[:, 0].min()), float(pts[:, 1].min())],
                            "uv_max": [float(pts[:, 0].max()), float(pts[:, 1].max())]})

    # ---- bounds
    uv_min = uvs.min(axis=0)
    uv_max = uvs.max(axis=0)
    eps = 1e-5
    in_bounds = bool(finite_uv and uv_min.min() >= -eps and uv_max.max() <= 1.0 + eps)
    out_loops = int(((uvs < -eps) | (uvs > 1.0 + eps)).any(axis=1).sum())

    # ---- raster: overlap + padding
    res = int(raster_resolution or min(texture_size, 2048))
    px_scale = texture_size / res                           # texture pixels per raster pixel
    raster_done = nt <= max_tris
    overlap_px = used_px = undeclared_px = 0
    pairs = []
    padding_px = None
    padding_at_least = None
    pad_threshold = float(min_padding_px) if min_padding_px is not None else 4.0 * texture_size / 2048.0
    if raster_done:
        cover, owner, bad, pair_px = _rasterize(t_uv, poly_island[tri_poly], mirrored, res,
                                                mirrored_overlap_declared, check_cancel)
        used_px = int((cover > 0).sum())
        overlap_px = int((cover > 1).sum())
        undeclared_px = int(bad.sum())
        for (a, b), c in sorted(pair_px.items(), key=lambda kv: -kv[1])[:max_islands_listed]:
            is_mir = a != b and bool(mirrored[a]) != bool(mirrored[b])
            pairs.append({"islands": [a, b], "pixels": c, "self_overlap": a == b, "mirrored_pair": is_mir,
                          "declared": bool(is_mir and mirrored_overlap_declared)})
        if n_isl > 1:
            search_px = max(4.0 * pad_threshold, 16.0)
            steps = max(1, int(math.ceil(search_px / px_scale / 2.0)))
            gap = _min_gap(owner, steps)
            if gap is None:
                padding_at_least = 2 * steps * px_scale
            else:
                padding_px = gap * px_scale
    overlap_fraction = (overlap_px / used_px) if used_px else 0.0
    undeclared_fraction = (undeclared_px / used_px) if used_px else 0.0
    border_px = float(min(uv_min.min(), 1.0 - uv_max.max()) * texture_size)

    # ---- stretch and texel density
    ok = (p_3d > 1e-14)
    dens_stats = {"faces_measured": int(ok.sum()), "mean": None, "std": None, "min": None, "max": None,
                  "cv": None, "fraction_faces_within": None, "fraction_area_within": None,
                  "tolerance": density_tolerance, "texture_size": texture_size, "unit": "px/m"}
    area_stretch = {"mean_abs_log2": None, "max_abs_log2": None}
    if ok.any():
        d = np.sqrt(p_uv[ok] / p_3d[ok]) * texture_size
        mean, std = _wstats(d, p_3d[ok])
        within = np.abs(d - mean) <= density_tolerance * mean if mean > 0 else np.zeros(len(d), dtype=bool)
        dens_stats.update({"mean": mean, "std": std, "min": float(d.min()), "max": float(d.max()),
                           "cv": (std / mean) if mean > 0 else None,
                           "fraction_faces_within": float(within.mean()),
                           "fraction_area_within": float(p_3d[ok][within].sum() / p_3d[ok].sum())})
        tot_uv, tot_3d = p_uv[ok].sum(), p_3d[ok].sum()
        if tot_uv > 0:
            ratio = (p_uv[ok] / tot_uv) / (p_3d[ok] / tot_3d)
            with np.errstate(divide="ignore"):
                lg = np.abs(np.log2(np.where(ratio > 0, ratio, np.nan)))
            if np.isfinite(lg).any():
                area_stretch = {"mean_abs_log2": float(np.nanmean(lg)), "max_abs_log2": float(np.nanmax(lg))}
            area_stretch["collapsed_faces"] = int((ratio <= 0).sum())

    def angles(pts):
        out = []
        for i in range(3):
            a = pts[:, (i + 1) % 3] - pts[:, i]
            b = pts[:, (i + 2) % 3] - pts[:, i]
            na, nb = np.linalg.norm(a, axis=1), np.linalg.norm(b, axis=1)
            with np.errstate(divide="ignore", invalid="ignore"):
                c = np.clip((a * b).sum(axis=1) / (na * nb), -1.0, 1.0)
            out.append(np.degrees(np.arccos(c)))
        return np.stack(out, axis=1)

    valid = (a_3d > 1e-14) & (np.abs(a_uv_signed) > 1e-14)
    angle_stats = {"mean_deg": None, "p95_deg": None, "max_deg": None}
    if valid.any():
        diff = np.abs(angles(t_co[valid]) - angles(t_uv[valid]))
        diff = diff[np.isfinite(diff)]
        if diff.size:
            angle_stats = {"mean_deg": float(diff.mean()), "p95_deg": float(np.percentile(diff, 95)),
                           "max_deg": float(diff.max())}

    metrics = {
        "uv_layer": layer.name, "faces": n_poly, "islands": n_isl, "islands_listed": islands,
        "mirrored_islands": int(mirrored.sum()),
        "uv_min": [float(x) for x in uv_min], "uv_max": [float(x) for x in uv_max],
        "in_bounds": in_bounds, "loops_out_of_bounds": out_loops, "uv_finite": finite_uv,
        "uv_area_used": float(p_uv.sum()),
        "raster_resolution": res, "raster_done": raster_done,
        "overlap_pixels": overlap_px, "used_pixels": used_px, "overlap_fraction": overlap_fraction,
        "undeclared_overlap_fraction": undeclared_fraction if mirrored_overlap_declared else overlap_fraction,
        "mirrored_overlap_declared": mirrored_overlap_declared,
        "overlap_pairs": pairs,
        "padding_px_min": padding_px, "padding_at_least_px": padding_at_least,
        "padding_resolution_px": px_scale, "padding_threshold_px": pad_threshold,
        "border_padding_px": border_px,
        "texel_density": dens_stats, "area_stretch": area_stretch, "angle_distortion": angle_stats,
    }

    verdicts = []

    def gate(name, threshold, observed, status, note=None):
        row = {"gate": name, "threshold": threshold, "observed": observed, "status": status}
        if note:
            row["note"] = note
        verdicts.append(row)

    gate("uv_bounds_0_1", 0, out_loops, "PASS" if in_bounds else "FAIL")
    if raster_done:
        und = metrics["undeclared_overlap_fraction"]
        gate("uv_overlap", overlap_tolerance, und, "PASS" if und <= overlap_tolerance else "FAIL",
             "fraction of used pixels covered more than once" +
             ("; declared mirrored pairs excluded" if mirrored_overlap_declared else ""))
        if n_isl < 2:
            gate("uv_padding_px", pad_threshold, None, "NOT_APPLICABLE", "single island")
        elif padding_px is None:
            gate("uv_padding_px", pad_threshold, f">={padding_at_least}", "PASS")
        elif overlap_px and padding_px == 0 and und <= overlap_tolerance and mirrored_overlap_declared:
            gate("uv_padding_px", pad_threshold, padding_px, "NOT_APPLICABLE", "declared stacked islands")
        else:
            gate("uv_padding_px", pad_threshold, padding_px, "PASS" if padding_px >= pad_threshold else "FAIL",
                 f"raster estimate, resolution {px_scale:g} px")
    else:
        gate("uv_overlap", overlap_tolerance, None, "NOT_RUN", f"more than {max_tris} triangles")
        gate("uv_padding_px", pad_threshold, None, "NOT_RUN", f"more than {max_tris} triangles")
    fa = dens_stats["fraction_area_within"]
    if fa is None:
        gate("texel_density", density_min_fraction, None, "NOT_RUN", "no measurable faces")
    else:
        gate("texel_density", density_min_fraction, fa, "PASS" if fa >= density_min_fraction else "FAIL",
             f"area fraction within +/-{density_tolerance * 100:g}% of the area-weighted mean")
    return metrics, verdicts


@operation(name="uv.analyze", category="uv",
           summary="UV metrics: islands, bounds, overlap, stretch, texel density, padding",
           params={
               "object": OBJ_REF,
               "uv_layer": {"type": "string", "minLength": 1, "maxLength": 63, "description": "Default: active layer."},
               "texture_size": {"type": "integer", "minimum": 16, "maximum": 16384, "default": 2048},
               "raster_resolution": {"type": "integer", "minimum": 64, "maximum": 4096,
                                     "description": "Overlap/padding raster size; default min(texture_size, 2048)."},
               "density_tolerance": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "default": 0.2},
               "density_min_fraction": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.95,
                                        "description": "Area fraction that must lie within the tolerance to pass."},
               "mirrored_overlap_declared": {"type": "boolean", "default": False,
                                             "description": "Declare overlaps between a mirrored (flipped) island "
                                                            "and a non-mirrored one as intentional."},
               "min_padding_px": {"type": "number", "minimum": 0,
                                  "description": "Gate for the smallest island gap; default 4 px at 2K, scaled."},
               "overlap_tolerance": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.001,
                                     "description": "Allowed overlapping fraction of used pixels."},
           },
           required=["object"], side_effects="none (read-only)", units="pixels, px/m, degrees",
           limitations="Overlap and padding come from point-sampled rasterization of the 0-1 tile: overlaps "
                       "smaller than a raster pixel can be missed, and padding is accurate to about +/-1 "
                       "raster pixel (chessboard distance, conservative). UVs outside 0-1 are reported by the "
                       "bounds check but not rasterized (no UDIM support). Islands joined only at a single UV "
                       "vertex count as separate. Mirrored = island with negative UV winding; a declared "
                       "mirrored overlap is only recognised between islands of opposite winding. Meshes above "
                       "400k triangles skip the raster checks (NOT_RUN). Texel density uses world-space area.",
           examples=[{"object": "Body", "texture_size": 2048}], mutates=False)
def analyze(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH")
    m, verdicts = analyze_object(
        obj, uv_layer=p.get("uv_layer"), texture_size=p["texture_size"],
        raster_resolution=p.get("raster_resolution"), density_tolerance=p["density_tolerance"],
        density_min_fraction=p["density_min_fraction"],
        mirrored_overlap_declared=p["mirrored_overlap_declared"], min_padding_px=p.get("min_padding_px"),
        overlap_tolerance=p["overlap_tolerance"], check_cancel=ctx.check_cancel)
    return {"object": obj.name, "metrics": m, "verdicts": verdicts,
            "passed": all(v["status"] != "FAIL" for v in verdicts)}


# --------------------------------------------------------------------------- lightmap
@operation(name="uv.lightmap", category="uv", summary="Create a second, non-overlapping UV layer for lightmaps",
           params={
               "object": OBJ_REF,
               "name": {"type": "string", "minLength": 1, "maxLength": 63, "default": "UVMap_Lightmap"},
               "texture_size": {"type": "integer", "minimum": 16, "maximum": 8192, "default": 1024,
                                "description": "Lightmap resolution used to convert margin_px."},
               "margin_px": {"type": "number", "minimum": 0, "default": 4.0},
               "angle_limit": {"type": "number", "exclusiveMinimum": 0, "maximum": math.radians(89.0),
                               "default": math.radians(66.0)},
           },
           required=["object"], side_effects="adds/overwrites the named UV layer; the previously active and "
                                             "render UV layers stay active",
           units="pixels, radians",
           limitations="Islands come from Smart UV Project (many small charts on curved surfaces), then packed. "
                       "Fails with an error if the result still overlaps. A mesh with no UV layer first gets an "
                       "empty 'UVMap' so the lightmap is the second layer.",
           examples=[{"object": "Wall_A", "texture_size": 512}], mutates=True)
def lightmap(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    _require_object_mode(obj)
    me = obj.data
    if not me.uv_layers:
        me.uv_layers.new(name="UVMap")
    prev_active = me.uv_layers.active.name
    prev_render = next((l.name for l in me.uv_layers if l.active_render), prev_active)
    if prev_active == p["name"] and len(me.uv_layers) == 1:
        raise OperationError("lightmap layer name equals the only existing UV layer", "invalid_params")
    layer = ensure_uv_layer(me, p["name"]).name
    try:
        with edit_mode(obj):
            _run(bpy.ops.uv.smart_project, "uv.smart_project", angle_limit=p["angle_limit"],
                 island_margin=0.0, area_weight=0.0, correct_aspect=True, scale_to_bounds=False)
        pack_islands(obj, margin_px=p["margin_px"], texture_size=p["texture_size"], rotate=True,
                     rotate_method="CARDINAL")
    finally:
        if me.uv_layers.get(prev_active) is not None:
            me.uv_layers.active = me.uv_layers[prev_active]
        if me.uv_layers.get(prev_render) is not None:
            me.uv_layers[prev_render].active_render = True
    ids.bump(obj)
    m, verdicts = analyze_object(obj, uv_layer=layer, texture_size=p["texture_size"])
    if m["overlap_fraction"] > 0.001 or not m["in_bounds"]:
        raise OperationError("lightmap UVs overlap or leave the 0-1 tile", "lightmap_invalid",
                             {"overlap_fraction": m["overlap_fraction"], "in_bounds": m["in_bounds"]})
    keys = ("uv_layer", "islands", "in_bounds", "overlap_fraction", "uv_area_used", "padding_px_min",
            "padding_at_least_px", "border_padding_px")
    return {"objects": [ctx.describe(obj)], "metrics": {k: m[k] for k in keys},
            "uv_layers": [l.name for l in me.uv_layers], "active_uv": me.uv_layers.active.name}


# --------------------------------------------------------------------------- checker material
@operation(name="uv.checker_material", category="uv",
           summary="Assign (or remove) a generated UV-grid checker material for UV inspection",
           params={
               "object": OBJ_REF,
               "pattern": {"enum": ["UV_GRID", "COLOR_GRID"], "default": "COLOR_GRID"},
               "size": {"type": "integer", "minimum": 64, "maximum": 4096, "default": 1024},
               "uv_layer": {"type": "string", "minLength": 1, "maxLength": 63,
                            "description": "UV layer to display; default: the render-active layer."},
               "restore": {"type": "boolean", "default": False,
                           "description": "Put back the materials that were replaced by the checker."},
           },
           required=["object"], side_effects="replaces the object's material slots with a checker material "
                                             "(original slot materials are remembered on the object and "
                                             "returned by restore=true)",
           units="pixels",
           limitations="Inspection aid only: shows stretching and seams in a render; it measures nothing. "
                       "The checker image is generated (not saved to disk).",
           examples=[{"object": "Body"}, {"object": "Body", "restore": True}], mutates=True)
def checker_material(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    me = obj.data
    if p["restore"]:
        raw = obj.get(CHECKER_PREV_KEY)
        if raw is None:
            raise OperationError(f"'{obj.name}' has no checker material to restore", "nothing_to_restore")
        names = json.loads(raw)
        me.materials.clear()
        missing = []
        for n in names:
            mat = bpy.data.materials.get(n) if n else None
            if n and mat is None:
                missing.append(n)
            me.materials.append(mat)
        del obj[CHECKER_PREV_KEY]
        if missing:
            ctx.warn(f"materials no longer exist: {missing}")
        ids.bump(obj)
        return {"objects": [ctx.describe(obj)], "restored": names}

    if not me.uv_layers:
        raise OperationError(f"mesh '{me.name}' has no UV layer", "no_uv")
    if p.get("uv_layer") and me.uv_layers.get(p["uv_layer"]) is None:
        raise OperationError(f"UV layer '{p['uv_layer']}' not found", "no_uv")
    size = p["size"]
    img_name = f"MF_Checker_{p['pattern']}_{size}"
    img = bpy.data.images.get(img_name)
    if img is None or img.size[0] != size:
        img = bpy.data.images.new(img_name, width=size, height=size, alpha=False)
        img.generated_type = p["pattern"]
    mat_name = f"MF_Checker_{p['pattern']}_{size}" + (f"_{p['uv_layer']}" if p.get("uv_layer") else "")
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        mat = bpy.data.materials.new(mat_name)
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            raise OperationError("new material has no Principled BSDF node", "material_setup_failed")
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        tex.interpolation = "Closest"
        tex.location = (bsdf.location.x - 320, bsdf.location.y)
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = 0.8
        if p.get("uv_layer"):
            uvn = nt.nodes.new("ShaderNodeUVMap")
            uvn.uv_map = p["uv_layer"]
            uvn.location = (tex.location.x - 220, tex.location.y)
            nt.links.new(uvn.outputs["UV"], tex.inputs["Vector"])
    if obj.get(CHECKER_PREV_KEY) is None:
        obj[CHECKER_PREV_KEY] = json.dumps([m.name if m else None for m in me.materials])
    n_slots = max(1, len(me.materials))
    me.materials.clear()
    for _ in range(n_slots):
        me.materials.append(mat)
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "material": mat.name, "image": img.name,
            "image_size": [img.size[0], img.size[1]], "pattern": p["pattern"]}
