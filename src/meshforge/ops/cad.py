# SPDX-License-Identifier: GPL-3.0-or-later
"""Mesh-based CAD operations: dimension-driven solids with explicit tessellation tolerance.

This is NOT a B-rep kernel. Every curved surface is a polygonal approximation whose
maximum chordal deviation is bounded by the ``tolerance`` parameter (meters); polygon
vertices lie exactly on the nominal curve (inscribed), so volumes/areas are slightly
smaller than the ideal analytic values and are reported honestly. External CAD
backends (build123d / CadQuery / OpenCascade) are not bundled.

2D profiles: a list of ``[x, y]`` or ``[x, y, bulge]`` points (DXF bulge convention:
``bulge = tan(arc_angle / 4)`` for the arc from this point to the next; positive =
counter-clockwise), or a shape object ``{"circle": {"center": [x, y], "radius": r}}`` /
``{"rect": {"center": [x, y], "size": [w, h]}}``.
"""
from __future__ import annotations

import json
import math

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils import geometry as mgeo

from ..core import ids
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF, VEC3
from . import geometry as G

TOL = {"type": "number", "exclusiveMinimum": 0, "maximum": 1.0, "default": 1e-4,
       "description": "max chordal deviation of curved edges from the ideal curve, meters"}
PROFILE = {"anyOf": [
    {"type": "array", "minItems": 2, "maxItems": 5000,
     "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 3}},
    {"type": "object"}],
    "description": "2D profile: [[x,y] | [x,y,bulge], ...] (bulge = tan(arc_angle/4), + = CCW arc to the next point) "
                   "or {circle:{center:[x,y],radius}} or {rect:{center:[x,y],size:[w,h]}}"}
MAX_SEGMENTS = 2048
MAX_PROFILE_POINTS = 20000


def _err(msg, code="invalid_profile", details=None):
    raise OperationError(msg, code, details)


def arc_steps(angle: float, radius: float, tol: float) -> int:
    """Number of chords so that the sagitta r*(1-cos(step/2)) <= tol."""
    if radius <= 0 or angle <= 0:
        return 1
    c = 1.0 - tol / radius
    step = math.pi if c <= -1.0 else 2.0 * math.acos(max(-1.0, min(1.0, c)))
    if step <= 1e-9:
        return MAX_SEGMENTS + 1
    return max(1, math.ceil(angle / step - 1e-9))


def tessellate_profile(spec, tol: float, closed: bool = True, what: str = "profile") -> list:
    """Profile spec -> list of (x, y) tuples (no repeated closing point)."""
    if isinstance(spec, dict):
        if set(spec) == {"circle"} and isinstance(spec["circle"], dict):
            c = spec["circle"]
            cen, r = c.get("center", [0, 0]), c.get("radius")
            if (not isinstance(r, (int, float)) or isinstance(r, bool) or not r > 0 or not isinstance(cen, list)
                    or len(cen) != 2 or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in cen)):
                _err(f"{what}: circle needs center [x, y] and radius > 0")
            n = max(8, arc_steps(2 * math.pi, r, tol))
            if n > MAX_SEGMENTS:
                _err(f"{what}: tolerance {tol} needs {n} segments (> {MAX_SEGMENTS}); loosen the tolerance",
                     "tolerance_too_fine")
            return [(cen[0] + r * math.cos(2 * math.pi * i / n), cen[1] + r * math.sin(2 * math.pi * i / n))
                    for i in range(n)]
        if set(spec) == {"rect"} and isinstance(spec["rect"], dict):
            c = spec["rect"]
            cen, sz = c.get("center", [0, 0]), c.get("size")
            ok = all(isinstance(v, list) and len(v) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                                                  for x in v) for v in (cen, sz))
            if not ok or sz[0] <= 0 or sz[1] <= 0:
                _err(f"{what}: rect needs center [x, y] and size [w, h] > 0")
            hx, hy = sz[0] / 2, sz[1] / 2
            return [(cen[0] - hx, cen[1] - hy), (cen[0] + hx, cen[1] - hy), (cen[0] + hx, cen[1] + hy),
                    (cen[0] - hx, cen[1] + hy)]
        _err(f"{what}: object form must be {{circle:{{center,radius}}}} or {{rect:{{center,size}}}}")
    pts = spec
    n = len(pts)
    out = []
    for i, pt in enumerate(pts):
        x0, y0 = float(pt[0]), float(pt[1])
        out.append((x0, y0))
        bulge = float(pt[2]) if len(pt) > 2 else 0.0
        last = i == n - 1
        if bulge == 0.0 or (last and not closed):
            continue
        if abs(bulge) > 1e3:
            _err(f"{what}: bulge {bulge} at point {i} is out of range")
        x1, y1 = float(pts[(i + 1) % n][0]), float(pts[(i + 1) % n][1])
        chord = math.hypot(x1 - x0, y1 - y0)
        if chord < 1e-12:
            _err(f"{what}: arc at point {i} has zero chord length")
        theta = 4.0 * math.atan(bulge)
        r = chord / (2.0 * math.sin(abs(theta) / 2.0))
        d = (chord / 2.0) / math.tan(theta / 2.0)
        ux, uy = (x1 - x0) / chord, (y1 - y0) / chord
        cx, cy = (x0 + x1) / 2 - uy * d, (y0 + y1) / 2 + ux * d
        steps = arc_steps(abs(theta), r, tol)
        if steps > MAX_SEGMENTS:
            _err(f"{what}: tolerance {tol} needs {steps} segments on one arc (> {MAX_SEGMENTS})", "tolerance_too_fine")
        a0 = math.atan2(y0 - cy, x0 - cx)
        for k in range(1, steps):
            a = a0 + theta * k / steps
            out.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    # drop consecutive duplicates (including closing duplicate)
    clean = []
    for q in out:
        if not clean or math.hypot(q[0] - clean[-1][0], q[1] - clean[-1][1]) > 1e-9:
            clean.append(q)
    if closed and len(clean) > 1 and math.hypot(clean[0][0] - clean[-1][0], clean[0][1] - clean[-1][1]) <= 1e-9:
        clean.pop()
    if len(clean) > MAX_PROFILE_POINTS:
        _err(f"{what}: {len(clean)} points after tessellation (> {MAX_PROFILE_POINTS})", "too_large")
    if len(clean) < (3 if closed else 2):
        _err(f"{what}: needs at least {3 if closed else 2} distinct points")
    return clean


def signed_area(loop) -> float:
    return 0.5 * sum(loop[i][0] * loop[(i + 1) % len(loop)][1] - loop[(i + 1) % len(loop)][0] * loop[i][1]
                     for i in range(len(loop)))


def _orient(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _seg_hit(a, b, c, d, eps=1e-12) -> bool:
    """True when segments ab and cd intersect or touch."""
    o1, o2, o3, o4 = _orient(a, b, c), _orient(a, b, d), _orient(c, d, a), _orient(c, d, b)
    if ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and ((o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)):
        return True

    def on(p, q, r, o):
        return abs(o) <= eps and min(p[0], q[0]) - 1e-9 <= r[0] <= max(p[0], q[0]) + 1e-9 \
            and min(p[1], q[1]) - 1e-9 <= r[1] <= max(p[1], q[1]) + 1e-9
    return on(a, b, c, o1) or on(a, b, d, o2) or on(c, d, a, o3) or on(c, d, b, o4)


def check_no_intersections(loops, ctx=None, closed=True) -> None:
    """Reject self-intersecting / mutually touching loops (sweep-pruned pair test)."""
    segs = []
    for li, loop in enumerate(loops):
        n = len(loop)
        for i in range(n if closed else n - 1):
            a, b = loop[i], loop[(i + 1) % n]
            segs.append((min(a[0], b[0]), max(a[0], b[0]), li, i, n, a, b))
    segs.sort(key=lambda s: s[0])
    for i, s in enumerate(segs):
        if ctx is not None and i % 500 == 0:
            ctx.check_cancel()
        for j in range(i + 1, len(segs)):
            t = segs[j]
            if t[0] > s[1] + 1e-9:
                break
            if s[2] == t[2]:
                di = abs(s[3] - t[3])
                if di == 1 or (closed and di == s[4] - 1):
                    continue        # neighbours share an endpoint
            if _seg_hit(s[5], s[6], t[5], t[6]):
                _err(f"profile edges intersect or touch (loop {s[2]} edge {s[3]} with loop {t[2]} edge {t[3]})",
                     "self_intersection")


def point_in_loop(pt, loop) -> bool:
    inside = False
    n = len(loop)
    for i in range(n):
        a, b = loop[i], loop[(i + 1) % n]
        if (a[1] > pt[1]) != (b[1] > pt[1]):
            if pt[0] < a[0] + (pt[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
                inside = not inside
    return inside


def triangulate_region(outer, holes) -> list:
    """Triangles (index triples into outer+holes concatenated, CCW) covering outer minus holes; area-verified."""
    flat = list(outer)
    for h in holes:
        flat += h
    polys = [[Vector((x, y, 0.0)) for x, y in loop] for loop in [outer] + holes]
    tris = []
    area = 0.0
    for t in mgeo.tessellate_polygon(polys):
        a = 0.5 * _orient(flat[t[0]], flat[t[1]], flat[t[2]])
        if abs(a) < 1e-15:
            continue
        tris.append(t if a > 0 else (t[0], t[2], t[1]))
        area += abs(a)
    want = abs(signed_area(outer)) - sum(abs(signed_area(h)) for h in holes)
    if abs(area - want) > 1e-7 * max(1.0, want) + 1e-12:
        _err(f"cap triangulation failed (area {area:.9g} vs expected {want:.9g}); simplify the profile",
             "triangulation_failed")
    return tris


_PLANES = {"XY": ((1, 0, 0), (0, 1, 0), (0, 0, 1)), "XZ": ((1, 0, 0), (0, 0, 1), (0, 1, 0)),
           "YZ": ((0, 1, 0), (0, 0, 1), (1, 0, 0))}


def _closed_stats(bm) -> dict:
    closed = bool(bm.edges) and all(e.is_manifold for e in bm.edges)
    return {"closed_manifold": closed, "volume": bm.calc_volume(signed=True) if closed else None,
            "surface_area": sum(f.calc_area() for f in bm.faces)}


VOLUME_REL_TOL = 1e-4   # relative; bmesh stores float32 coords, so a thin solid far from the origin loses ~1e-6..1e-5
VOLUME_ABS_TOL = 1e-15  # m^3, floor for vanishing volumes


def _volume_matches(volume, expected) -> bool:
    """Sanity check of a mesh volume against the analytic one.

    The tolerance is relative: float32 vertex coordinates quantize at ~6e-8 * |coord|, so the error of a
    12 mm slab at 0.95 m is already ~3e-6 of its volume. Topological errors (missing/flipped faces) are
    caught by the closed-manifold test and change the volume by far more than 1e-4.
    """
    return abs(volume - expected) <= max(VOLUME_REL_TOL * abs(expected), VOLUME_ABS_TOL)


SMOOTH_ANGLE = {"type": "number", "minimum": 0, "maximum": 180, "default": 30.0,
                "description": "shading only (geometry is unchanged): faces are smooth shaded and edges whose face "
                               "angle exceeds this many degrees are marked sharp, so curved walls look round while "
                               "caps and real corners stay crisp. 0 = flat shading"}


def _shade_by_angle(me, angle_deg: float) -> dict:
    """Smooth shading with sharp edges by face angle (Mesh.set_sharp_from_angle); 0 = flat. Data API only."""
    n = len(me.polygons)
    if angle_deg <= 0 or n == 0:
        me.polygons.foreach_set("use_smooth", [False] * n)
        me.update()
        return {"smooth_angle_deg": 0.0, "shading": "flat", "sharp_edges": 0}
    me.polygons.foreach_set("use_smooth", [True] * n)
    me.set_sharp_from_angle(angle=math.radians(min(angle_deg, 180.0)))
    me.update()
    return {"smooth_angle_deg": angle_deg, "shading": "smooth_by_angle",
            "sharp_edges": sum(1 for e in me.edges if e.use_edge_sharp)}


REVOLVE_KEY = "mf_revolve"
_AXIS_VEC = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}


def _world_rings(obj, rec: dict):
    """World-space circles (center, unit axis, radius) of a revolve record, using the object's current matrix."""
    mw = obj.matrix_world
    ax = Vector(_AXIS_VEC[rec["axis"]])
    wax = mw.to_3x3() @ ax
    if wax.length < 1e-12:
        return []
    perp = Vector(_AXIS_VEC["X" if rec["axis"] != "X" else "Y"])
    rscale = (mw.to_3x3() @ perp).length
    d = wax.normalized()
    return [(mw @ (ax * h), d, r * rscale) for r, h in rec["rings"]]


def _ring_segment_mismatches(obj, rec: dict) -> list:
    """Rings of *obj* that coincide (same circle in world space) with a ring of another revolved object built
    with a different angular step: the two inscribed polygons then share only some vertices."""
    col = bpy.data.collections.get(ids.COLLECTION)
    if col is None:
        return []
    mine = _world_rings(obj, rec)
    out = []
    for other in col.all_objects:
        if other == obj or other.type != "MESH" or REVOLVE_KEY not in other:
            continue
        try:
            orec = json.loads(other[REVOLVE_KEY])
            theirs = _world_rings(other, orec)
        except (ValueError, KeyError, TypeError):
            continue
        if abs(orec["step"] - rec["step"]) <= 1e-9:
            continue
        hit = None
        for c, d, r in mine:
            eps = max(1e-6, 1e-4 * r)
            for c2, d2, r2 in theirs:
                if abs(r - r2) <= eps and abs(d.dot(d2)) > 1.0 - 1e-9 and (c - c2).length <= eps:
                    hit = {"object": other.name, "radius": round(r, 9), "center": [round(x, 9) for x in c],
                           "segments": rec["segments"], "other_segments": orec["segments"],
                           "other_angle": orec["angle"]}
                    break
            if hit:
                break
        if hit:
            out.append(hit)
    return out


def _new_object(ctx, bm, name, p, extra, props=None):
    bm.normal_update()
    metrics = G.mesh_metrics(bm)
    st = _closed_stats(bm)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    extra = dict(extra, **_shade_by_angle(me, p["smooth_angle_deg"]))
    obj = ctx.new_object(name, me)
    obj.location = p.get("location", [0, 0, 0])
    obj.rotation_mode = "XYZ"
    obj.rotation_euler = p.get("rotation", [0, 0, 0])
    bpy.context.view_layer.update()
    for k, v in (props or {}).items():
        obj[k] = v
    metrics.update({"closed_manifold": st["closed_manifold"],
                    "volume": None if st["volume"] is None else round(st["volume"], 12),
                    "surface_area": round(st["surface_area"], 12)})
    metrics.update(extra)
    return {"objects": [ctx.describe(obj)], "metrics": metrics}


@operation(name="cad.sketch_extrude", category="cad", side_effects="creates object",
           summary="Extrude a closed 2D profile (lines + arcs) with optional holes into a manifold solid of exact depth.",
           params={"profile": PROFILE,
                   "holes": {"type": "array", "items": PROFILE, "maxItems": 500, "default": []},
                   "depth": {"type": "number", "exclusiveMinimum": 0},
                   "plane": {"type": "string", "enum": ["XY", "XZ", "YZ"], "default": "XY",
                             "description": "sketch plane; profile (x, y) maps to (X,Y) / (X,Z) / (Y,Z); extrusion along +Z / +Y / +X"},
                   "offset": {"type": "number", "default": 0.0, "description": "start of the extrusion along the plane normal"},
                   "symmetric": {"type": "boolean", "default": False, "description": "center the depth on the sketch plane (+offset)"},
                   "tolerance": TOL, "smooth_angle_deg": SMOOTH_ANGLE, "name": NAME,
                   "location": dict(VEC3, default=[0, 0, 0]), "rotation": dict(VEC3, default=[0, 0, 0])},
           required=["profile", "depth"], units="meters, radians",
           limitations="Mesh-based (no B-rep): arcs are polylines within 'tolerance' (inscribed, so area/volume are slightly "
                       "below the ideal). Profiles must be simple (no self-intersection); holes must lie strictly inside the "
                       "outer profile and not touch each other. Caps with holes are triangulated; without holes they are n-gons. "
                       "Returns mesh volume and the exact volume of the tessellated profile.",
           examples=[{"profile": {"rect": {"center": [0, 0], "size": [0.1, 0.06]}},
                      "holes": [{"circle": {"center": [0.02, 0], "radius": 0.01}}], "depth": 0.02, "tolerance": 0.0001},
                     {"profile": [[0, 0], [0.1, 0], [0.1, 0.05, 1], [0, 0.05]], "depth": 0.01}])
def sketch_extrude(ctx, p):
    tol = p["tolerance"]
    outer = tessellate_profile(p["profile"], tol, True, "profile")
    holes = [tessellate_profile(h, tol, True, f"holes[{i}]") for i, h in enumerate(p["holes"])]
    check_no_intersections([outer], ctx)
    if abs(signed_area(outer)) < 1e-14:
        _err("profile has zero area")
    if signed_area(outer) < 0:
        outer.reverse()
    for i, h in enumerate(holes):
        if abs(signed_area(h)) < 1e-14:
            _err(f"holes[{i}] has zero area")
        if signed_area(h) > 0:
            h.reverse()
    check_no_intersections([outer] + holes, ctx)
    for i, h in enumerate(holes):
        if not point_in_loop(h[0], outer):
            _err(f"holes[{i}] is outside the outer profile", "hole_outside")
        for j, h2 in enumerate(holes):
            if i != j and point_in_loop(h[0], h2):
                _err(f"holes[{i}] is inside holes[{j}]", "hole_nested")
    area = abs(signed_area(outer)) - sum(abs(signed_area(h)) for h in holes)
    depth = p["depth"]
    w0 = p["offset"] - (depth / 2 if p["symmetric"] else 0.0)
    u, v, w = (Vector(a) for a in _PLANES[p["plane"]])
    flip = u.cross(v).dot(w) < 0
    loops = [outer] + holes
    flat = [q for loop in loops for q in loop]
    bm = bmesh.new()
    try:
        bot = [bm.verts.new(u * x + v * y + w * w0) for x, y in flat]
        top = [bm.verts.new(u * x + v * y + w * (w0 + depth)) for x, y in flat]
        faces = []
        if holes:
            for a, b, c in triangulate_region(outer, holes):
                faces.append(bm.faces.new((top[a], top[b], top[c])))
                faces.append(bm.faces.new((bot[a], bot[c], bot[b])))
        else:
            faces.append(bm.faces.new(top))
            faces.append(bm.faces.new(bot[::-1]))
        base = 0
        for loop in loops:
            n = len(loop)
            for i in range(n):
                a, b = base + i, base + (i + 1) % n
                faces.append(bm.faces.new((bot[a], bot[b], top[b], top[a])))
            base += n
        if flip:
            bmesh.ops.reverse_faces(bm, faces=faces)
        bm.normal_update()
        st = _closed_stats(bm)
        expected = area * depth
        if not st["closed_manifold"] or not _volume_matches(st["volume"], expected):
            _err(f"internal check failed: closed={st['closed_manifold']} volume={st['volume']} expected={expected}",
                 "solid_check_failed")
    except BaseException:
        bm.free()
        raise
    return _new_object(ctx, bm, p.get("name") or "Extrusion", p,
                       {"profile_area": round(area, 12), "expected_volume": round(expected, 12), "depth": depth,
                        "tolerance": tol, "profile_points": len(outer), "hole_points": [len(h) for h in holes]})


@operation(name="cad.revolve_profile", category="cad", side_effects="creates object",
           summary="Revolve a 2D (radius, height) profile about an axis; segment count derived from a chordal tolerance.",
           params={"profile": dict(PROFILE, description="points [r, h] or [r, h, bulge]: r = distance from the axis (>= 0), "
                                                        "h = position along the axis"),
                   "closed": {"type": "boolean", "default": True, "description": "closed profile -> solid; open -> surface"},
                   "axis": {"type": "string", "enum": ["X", "Y", "Z"], "default": "Z"},
                   "angle": {"type": "number", "exclusiveMinimum": 0, "maximum": 6.283185307179587, "default": 6.283185307179586},
                   "tolerance": TOL,
                   "segments": {"type": "integer", "minimum": 1, "maximum": MAX_SEGMENTS,
                                "description": "override the tolerance-derived segment count (deviation is then reported, not bounded)"},
                   "match_segments": dict(OBJ_REF, description="use the segment count of this earlier cad.revolve_profile "
                                                               "object (same angle) so that rings shared with it get "
                                                               "identical vertices; exclusive with 'segments'"),
                   "cap_ends": {"type": "boolean", "default": True, "description": "partial angle + closed profile: close both ends"},
                   "smooth_angle_deg": SMOOTH_ANGLE,
                   "name": NAME, "location": dict(VEC3, default=[0, 0, 0]), "rotation": dict(VEC3, default=[0, 0, 0])},
           required=["profile"], units="meters, radians",
           limitations="Mesh-based: the circle of radius r is an inscribed polygon; reported max_deviation = "
                       "r_max*(1-cos(step/2)) <= tolerance unless 'segments' overrides it. Profile points with r=0 become "
                       "poles. Profile must not self-intersect or cross the axis. Mesh volume = ideal volume * sin(step)/step. "
                       "The segment count follows r_max, so two revolves of different size get different counts: where "
                       "they share a ring (same circle) the polygons do not match - only some vertices coincide. This is "
                       "detected against other revolved objects in the MESHFORGE collection and reported "
                       "(warning + metrics.ring_segment_mismatch); fix with match_segments or equal 'segments'.",
           examples=[{"profile": [[0, 0], [0.05, 0], [0.05, 0.1], [0, 0.1]], "tolerance": 0.0002},
                     {"profile": [[0.04, 0], [0.05, 0], [0.05, 0.02], [0.04, 0.02]], "angle": 3.14159, "axis": "Y"}])
def revolve_profile(ctx, p):
    tol = p["tolerance"]
    closed = p["closed"]
    pts = tessellate_profile(p["profile"], tol, closed, "profile")
    if isinstance(p["profile"], dict) and not closed:
        _err("shape profiles (circle/rect) are closed; pass closed=true")
    if min(q[0] for q in pts) < -1e-9:
        _err("profile radius must be >= 0 (profile crosses the axis)")
    pts = [(0.0 if abs(r) < 1e-9 else r, h) for r, h in pts]
    if closed:
        check_no_intersections([pts], ctx, True)
        if abs(signed_area(pts)) < 1e-14:
            _err("profile has zero area")
    elif len(pts) > 2:
        check_no_intersections([pts], ctx, False)
    r_max = max(q[0] for q in pts)
    if r_max <= 0:
        _err("profile lies entirely on the axis")
    angle = min(p["angle"], 2 * math.pi)
    full = angle >= 2 * math.pi - 1e-9
    forced = "segments" in p or "match_segments" in p
    if "segments" in p and "match_segments" in p:
        _err("give either 'segments' or 'match_segments', not both", "invalid_params")
    if "match_segments" in p:
        other = ctx.resolve(p["match_segments"], expect_type="MESH")
        try:
            orec = json.loads(other[REVOLVE_KEY])
            oseg, oang = int(orec["segments"]), float(orec["angle"])
        except (KeyError, ValueError, TypeError):
            _err(f"match_segments: '{other.name}' was not created by cad.revolve_profile (no revolve record)",
                 "not_a_revolve")
        if abs(oang - angle) > 1e-9:
            _err(f"match_segments: '{other.name}' was revolved by {oang:g} rad, this call by {angle:g} rad; "
                 "angles must be equal (or pass 'segments')", "invalid_params")
        nseg = oseg
    elif "segments" in p:
        nseg = p["segments"]
    else:
        nseg = arc_steps(angle, r_max, tol)
        if nseg > MAX_SEGMENTS:
            _err(f"tolerance {tol} at radius {r_max} needs {nseg} segments (> {MAX_SEGMENTS}); loosen the tolerance",
                 "tolerance_too_fine")
    if full and nseg < 3:
        nseg = 3
    step = angle / nseg
    deviation = r_max * (1.0 - math.cos(step / 2.0))
    m = len(pts)
    if m * (nseg + 1) > G.MAX_VERTS * 5:
        _err(f"result would have ~{m * nseg} vertices", "too_large")
    ncol = nseg if full else nseg + 1

    def place(r, h, a):
        c, s = r * math.cos(a), r * math.sin(a)
        return {"Z": (c, s, h), "X": (h, c, s), "Y": (s, h, c)}[p["axis"]]
    bm = bmesh.new()
    try:
        cols = []
        poles = {}
        for j in range(ncol):
            if j % 64 == 0:
                ctx.check_cancel()
            a = step * j
            col = []
            for i, (r, h) in enumerate(pts):
                if r == 0.0:
                    if i not in poles:
                        poles[i] = bm.verts.new(place(0.0, h, 0.0))
                    col.append(poles[i])
                else:
                    col.append(bm.verts.new(place(r, h, a)))
            cols.append(col)
        nedge = m if closed else m - 1
        for j in range(nseg):
            a, b = cols[j], cols[(j + 1) % ncol]
            for i in range(nedge):
                k = (i + 1) % m
                quad = []
                for vtx in (a[i], a[k], b[k], b[i]):
                    if vtx not in quad:
                        quad.append(vtx)
                if len(quad) >= 3:
                    bm.faces.new(quad)
        if closed and not full and p["cap_ends"]:
            ccw = pts if signed_area(pts) > 0 else pts[::-1]
            order = list(range(m)) if signed_area(pts) > 0 else list(range(m - 1, -1, -1))
            for t in triangulate_region(ccw, []):
                for col in (cols[0], cols[-1]):
                    tri = [col[order[t[0]]], col[order[t[1]]], col[order[t[2]]]]
                    if len(set(tri)) == 3:
                        bm.faces.new(tri)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.normal_update()
        st = _closed_stats(bm)
        if st["closed_manifold"] and st["volume"] < 0:
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
        extra = {"segments": nseg, "step_angle": round(step, 9), "max_deviation": round(deviation, 12),
                 "tolerance": tol, "tolerance_respected": deviation <= tol * (1 + 1e-9), "profile_points": m,
                 "angle": angle}
        if closed:
            moment = abs(sum((pts[i][0] + pts[(i + 1) % m][0])
                             * (pts[i][0] * pts[(i + 1) % m][1] - pts[(i + 1) % m][0] * pts[i][1])
                             for i in range(m))) / 6.0
            extra["ideal_volume"] = round(angle * moment, 12)
            extra["expected_mesh_volume"] = round(nseg * math.sin(step) * moment, 12)
            if (full or p["cap_ends"]) and not st["closed_manifold"]:
                _err("internal check failed: revolved solid is not a closed manifold "
                     "(profile may touch itself or the axis ambiguously)", "solid_check_failed")
        if forced and deviation > tol:
            ctx.warn(f"segments={nseg} gives max deviation {deviation:.6g} m > tolerance {tol}")
    except BaseException:
        bm.free()
        raise
    rings = sorted({(round(r, 9), round(h, 9)) for r, h in pts if r > 0.0})[:256]
    rec = {"axis": p["axis"], "segments": nseg, "angle": angle, "step": step, "rings": [list(q) for q in rings]}
    out = _new_object(ctx, bm, p.get("name") or "Revolve", p, extra, props={REVOLVE_KEY: json.dumps(rec)})
    obj = bpy.data.objects[out["objects"][0]["name"]]
    bad = _ring_segment_mismatches(obj, rec)
    out["metrics"]["ring_segment_mismatch"] = bad
    for b in bad[:5]:
        hint = (f"match_segments='{b['object']}'" if abs(b["other_angle"] - angle) <= 1e-9
                else "equal 'segments' on both")
        ctx.warn(f"ring r={b['radius']:g} coincides with a ring of '{b['object']}' that has {b['other_segments']} "
                 f"segments (this object: {nseg}): the two polygons share only some vertices, which leaves "
                 f"coincident vertices and slivers/gaps along the shared circle; rebuild with {hint}")
    return out


def _volume(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    st = _closed_stats(bm)
    bm.free()
    return st


@operation(name="cad.hole", category="cad", side_effects="modifies mesh (exact boolean)",
           summary="Drill a through or blind cylindrical hole at a position along a direction (exact boolean).",
           params={"object": OBJ_REF, "position": dict(VEC3, description="point on the hole axis (entry point for blind holes)"),
                   "direction": dict(VEC3, default=[0, 0, -1], description="drilling direction (into the material)"),
                   "space": {"type": "string", "enum": ["object", "world"], "default": "object",
                             "description": "space of position/direction; diameter and depth are always world meters"},
                   "diameter": {"type": "number", "exclusiveMinimum": 0},
                   "depth": {"type": "number", "exclusiveMinimum": 0, "description": "blind hole depth; omit for a through hole"},
                   "tolerance": TOL,
                   "segments": {"type": "integer", "minimum": 6, "maximum": 512, "description": "override tolerance-derived count"},
                   "fit": {"type": "string", "enum": ["inscribed", "circumscribed"], "default": "inscribed",
                           "description": "inscribed: polygon vertices on the nominal circle (hole never larger than nominal); "
                                          "circumscribed: polygon flats on the nominal circle (nominal pin always fits)"},
                   "overshoot": {"type": "number", "exclusiveMinimum": 0,
                                 "description": "blind hole: how far the cutter starts before 'position' (default = diameter)"},
                   "expected_revision": G.REV},
           required=["object", "position", "diameter"], units="meters",
           limitations="Polygonal hole (see 'fit'); flat bottom for blind holes (no drill point, counterbore or thread). "
                       "The target should be a closed manifold; fails if no material is removed. Leaves n-gons around the hole.",
           examples=[{"object": "Plate", "position": [0.02, 0.01, 0.01], "direction": [0, 0, -1], "diameter": 0.006},
                     {"object": "Plate", "position": [0, 0, 0.01], "diameter": 0.008, "depth": 0.005}])
def hole(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    ids.check_revision(obj, p.get("expected_revision"))
    if not obj.data.polygons:
        raise OperationError("object has no faces", "invalid_params")
    mw = obj.matrix_world
    pos, d = Vector(p["position"]), Vector(p["direction"])
    if d.length < 1e-12:
        raise OperationError("direction must be non-zero", "invalid_params")
    if p["space"] == "object":
        pos = mw @ pos
        d = mw.to_3x3() @ d
    d.normalize()
    r = p["diameter"] / 2.0
    nseg = p.get("segments") or max(8, arc_steps(2 * math.pi, r, p["tolerance"]))
    if nseg > 512:
        raise OperationError(f"tolerance needs {nseg} segments (> 512); loosen the tolerance", "tolerance_too_fine")
    rr = r / math.cos(math.pi / nseg) if p["fit"] == "circumscribed" else r
    proj = [(mw @ v.co - pos).dot(d) for v in obj.data.vertices]
    if "depth" in p:
        t0, t1 = -p.get("overshoot", p["diameter"]), p["depth"]
    else:
        span = max(proj) - min(proj)
        margin = max(1e-3, 0.05 * span)
        t0, t1 = min(proj) - margin, max(proj) + margin
    before = _volume(obj)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=nseg, radius1=rr, radius2=rr, depth=t1 - t0)
    rot = d.to_track_quat("Z", "Y").to_matrix().to_4x4()
    bmesh.ops.transform(bm, matrix=Matrix.Translation(pos + d * ((t0 + t1) / 2)) @ rot, verts=bm.verts)
    me = bpy.data.meshes.new("mf_hole_cutter")
    bm.to_mesh(me)
    bm.free()
    cutter = ctx.new_object("mf_hole_cutter", me)
    try:
        G.boolean_apply(obj, cutter, "DIFFERENCE", "EXACT")
    finally:
        bpy.data.objects.remove(cutter, do_unlink=True)
        bpy.data.meshes.remove(me)
    after = _volume(obj)
    if not obj.data.polygons:
        raise OperationError("hole removed the whole object", "no_result")
    removed = None
    if before["closed_manifold"] and after["closed_manifold"]:
        s = abs(mw.determinant())
        removed = (before["volume"] - after["volume"]) * s
        if removed <= 1e-15:
            raise OperationError("hole does not intersect the object (no material removed)", "no_intersection")
    else:
        ctx.warn("object is not a closed manifold before/after the cut; removed volume not verified")
    res = G._done(ctx, obj, {"through": "depth" not in p, "segments": nseg, "fit": p["fit"],
                             "cutter_radius": round(rr, 9),
                             "max_deviation": round(rr * (1 - math.cos(math.pi / nseg)), 12),
                             "removed_volume": None if removed is None else round(removed, 12),
                             "closed_manifold": after["closed_manifold"]})
    return res


@operation(name="cad.pattern", category="cad", side_effects="creates linked duplicate objects or grows the mesh",
           summary="Linear (1D/2D) or circular pattern of a managed object, as linked duplicates or joined into the source mesh.",
           params={"object": OBJ_REF, "mode": {"type": "string", "enum": ["linear", "circular"]},
                   "count": {"type": "integer", "minimum": 2, "maximum": 2000, "description": "total instances including the original"},
                   "offset": dict(VEC3, description="linear: world-space spacing between consecutive instances"),
                   "count2": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 1, "description": "linear: second direction count"},
                   "offset2": dict(VEC3, description="linear: second direction spacing"),
                   "axis": dict(VEC3, default=[0, 0, 1], description="circular: world rotation axis"),
                   "center": dict(VEC3, default=[0, 0, 0], description="circular: world point on the axis"),
                   "angle": {"type": "number", "default": 6.283185307179586,
                             "description": "circular: total angle (rad). Full turn: step = angle/count; partial: step = angle/(count-1)"},
                   "rotate_instances": {"type": "boolean", "default": True, "description": "circular: instances rotate with the pattern"},
                   "output": {"type": "string", "enum": ["linked", "joined"], "default": "linked",
                              "description": "linked: new objects sharing the mesh datablock; joined: copies merged into the source mesh"},
                   "weld_distance": {"type": "number", "minimum": 0, "default": 0.0, "description": "joined: merge touching vertices"},
                   "expected_revision": G.REV},
           required=["object", "mode", "count"], units="meters, radians",
           limitations="Linked duplicates share mesh data: editing one edits all. Joined copies are not booleaned together "
                       "(overlapping copies remain intersecting shells). Modifiers are copied to linked duplicates as-is.",
           examples=[{"object": "Bolt", "mode": "circular", "count": 6, "center": [0, 0, 0], "axis": [0, 0, 1]},
                     {"object": "Rib", "mode": "linear", "count": 5, "offset": [0.02, 0, 0], "output": "joined"}])
def pattern(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    ids.check_revision(obj, p.get("expected_revision"))
    mats = []
    if p["mode"] == "linear":
        if "offset" not in p or Vector(p["offset"]).length < 1e-12:
            raise OperationError("linear pattern needs a non-zero 'offset'", "invalid_params")
        if p["count2"] > 1 and ("offset2" not in p or Vector(p["offset2"]).length < 1e-12):
            raise OperationError("count2 > 1 needs a non-zero 'offset2'", "invalid_params")
        o1, o2 = Vector(p["offset"]), Vector(p.get("offset2", [0, 0, 0]))
        for j in range(p["count2"]):
            for i in range(p["count"]):
                mats.append(Matrix.Translation(o1 * i + o2 * j))
    else:
        axis = Vector(p["axis"])
        if axis.length < 1e-12:
            raise OperationError("axis must be non-zero", "invalid_params")
        axis.normalize()
        if p["angle"] == 0:
            raise OperationError("angle must be non-zero", "invalid_params")
        full = abs(p["angle"]) >= 2 * math.pi - 1e-9
        step = p["angle"] / (p["count"] if full else p["count"] - 1)
        c = Vector(p["center"])
        origin = obj.matrix_world.translation.copy()
        for i in range(p["count"]):
            rot = Matrix.Rotation(step * i, 4, axis)
            if p["rotate_instances"]:
                mats.append(Matrix.Translation(c) @ rot @ Matrix.Translation(-c))
            else:
                mats.append(Matrix.Translation(c + rot @ (origin - c) - origin))
    total = len(mats)
    if total * len(obj.data.vertices) > G.MAX_VERTS * 10 and p["output"] == "joined":
        raise OperationError("joined pattern would exceed 2,000,000 vertices", "too_large")
    mw = obj.matrix_world.copy()
    if p["output"] == "linked":
        new = []
        for k, t in enumerate(mats[1:], 1):
            if k % 100 == 0:
                ctx.check_cancel()
            o = obj.copy()                       # shares obj.data
            for key in (ids.UUID_KEY, ids.REV_KEY):
                if key in o:
                    del o[key]
            o.name = f"{obj.name}.pat{k:03d}"
            ids.managed_collection().objects.link(o)
            ids.ensure_uuid(o)
            ids.bump(o)
            o.parent = None
            o.matrix_world = t @ mw
            new.append(o)
        bpy.context.view_layer.update()
        return {"objects": [ctx.describe(obj)] + [ctx.describe(o) for o in new],
                "metrics": {"instances": total, "output": "linked", "shared_mesh": obj.data.name}}
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    try:
        inv = mw.inverted()
        for k, t in enumerate(mats[1:], 1):
            if k % 50 == 0:
                ctx.check_cancel()
            nv = len(bm.verts)
            bm.from_mesh(obj.data)
            bm.verts.ensure_lookup_table()
            bmesh.ops.transform(bm, matrix=inv @ t @ mw, verts=bm.verts[nv:])
        merged = 0
        if p["weld_distance"] > 0:
            n0 = len(bm.verts)
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=p["weld_distance"])
            merged = n0 - len(bm.verts)
    except BaseException:
        bm.free()
        raise
    return G.bm_close(ctx, obj, bm, {"instances": total, "output": "joined", "merged_vertices": merged})


def _edge_setback_check(edges, offset):
    """Reject offsets larger than the neighbouring geometry allows (bevel would overlap)."""
    sel = set(edges)
    for e in edges:
        for v in e.verts:
            for f in e.link_faces:
                for o in f.edges:
                    if o is e or o in sel or v not in o.verts:
                        continue
                    other = o.other_vert(v)
                    ofaces = set(o.link_faces)
                    both = any(x in sel and (ofaces & set(x.link_faces)) for x in other.link_edges)
                    need = offset * (2.0 if both else 1.0)
                    if o.calc_length() < need - 1e-9:
                        raise OperationError(
                            f"setback {offset:.6g} m does not fit: adjacent edge is {o.calc_length():.6g} m long "
                            f"(needs >= {need:.6g})", "too_large", {"edge_index": e.index})


def _no_degenerate(bm, what):
    bad = sum(1 for f in bm.faces if f.calc_area() < 1e-13)
    if bad:
        raise OperationError(f"{what} too large: result has {bad} zero-area faces", "too_large")


def _edge_angles(edges):
    out = []
    for e in edges:
        if len(e.link_faces) != 2:
            raise OperationError(f"edge {e.index} has {len(e.link_faces)} faces; fillet/chamfer needs manifold edges",
                                 "non_manifold_edge", {"edge_index": e.index})
        a = e.calc_face_angle(0.0)
        if a < math.radians(1.0):
            raise OperationError(f"edge {e.index} is flat (faces are coplanar); nothing to fillet/chamfer",
                                 "flat_edge", {"edge_index": e.index})
        out.append(a)
    return out


@operation(name="cad.fillet", category="cad", side_effects="modifies mesh",
           summary="Round selected edges with an exact radius (circular bevel profile, segments from tolerance).",
           params={"object": OBJ_REF, "select": dict(G.SELECTOR, description="edge selector"),
                   "radius": {"type": "number", "exclusiveMinimum": 0},
                   "tolerance": TOL,
                   "segments": {"type": "integer", "minimum": 2, "maximum": 128, "description": "override tolerance-derived count"},
                   "expected_revision": G.REV},
           required=["object", "select", "radius"], units="meters",
           limitations="Mesh bevel, not a B-rep fillet: the arc is a polyline with vertices on the true radius. All selected "
                       "edges must have the same dihedral angle (call once per angle group); the radius is exact for straight "
                       "edges between planar faces, approximate where three or more filleted edges meet at a vertex. "
                       "Fails instead of clamping when the radius does not fit the adjacent faces.",
           examples=[{"object": "Block", "select": {"sharp_edges": {"min_angle_deg": 80}}, "radius": 0.002, "tolerance": 0.00005}])
def fillet(ctx, p):
    obj, bm = G.bm_open(ctx, p)

    def work():
        edges = G.select(bm, obj, p["select"], "edges")
        angles = _edge_angles(edges)
        if max(angles) - min(angles) > math.radians(0.5):
            raise OperationError(
                f"selected edges have different dihedral angles ({math.degrees(min(angles)):.2f}..{math.degrees(max(angles)):.2f} deg); "
                "fillet one angle group per call", "mixed_angles")
        turn = sum(angles) / len(angles)             # angle between face normals = arc angle of the fillet
        offset = p["radius"] * math.tan(turn / 2.0)  # tangent length from the edge
        nseg = p.get("segments") or max(2, arc_steps(turn, p["radius"], p["tolerance"]))
        if nseg > 128:
            raise OperationError(f"tolerance needs {nseg} segments (> 128); loosen the tolerance", "tolerance_too_fine")
        _edge_setback_check(edges, offset)
        r = G.bevel_edges(bm, edges, offset, nseg, 0.5, False)
        if not r["faces"]:
            raise OperationError("fillet produced no geometry", "no_result")
        _no_degenerate(bm, "radius")
        step = turn / nseg
        return {"filleted_edges": len(edges), "segments": nseg, "radius": p["radius"], "setback": round(offset, 12),
                "arc_angle": round(turn, 9), "max_deviation": round(p["radius"] * (1 - math.cos(step / 2)), 12),
                "tolerance": p["tolerance"]}
    m = G._guard(bm, work)
    return G.bm_close(ctx, obj, bm, m)


@operation(name="cad.chamfer", category="cad", side_effects="modifies mesh",
           summary="Chamfer selected edges with an exact setback distance along both adjacent faces.",
           params={"object": OBJ_REF, "select": dict(G.SELECTOR, description="edge selector"),
                   "distance": {"type": "number", "exclusiveMinimum": 0,
                                "description": "setback from the edge along each adjacent face"},
                   "expected_revision": G.REV},
           required=["object", "select", "distance"], units="meters",
           limitations="Symmetric chamfer only (equal setback on both faces). Exact for straight edges between planar faces; "
                       "fails instead of clamping when the distance does not fit.",
           examples=[{"object": "Block", "select": {"faces_by_normal": {"direction": [0, 0, 1]}}, "distance": 0.001}])
def chamfer(ctx, p):
    obj, bm = G.bm_open(ctx, p)

    def work():
        edges = G.select(bm, obj, p["select"], "edges")
        _edge_angles(edges)
        _edge_setback_check(edges, p["distance"])
        r = G.bevel_edges(bm, edges, p["distance"], 1, 0.5, False)
        if not r["faces"]:
            raise OperationError("chamfer produced no geometry", "no_result")
        _no_degenerate(bm, "distance")
        return {"chamfered_edges": len(edges), "distance": p["distance"]}
    m = G._guard(bm, work)
    return G.bm_close(ctx, obj, bm, m)


def _measure_point(ctx, spec, what):
    if isinstance(spec, list):
        if len(spec) != 3 or any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in spec):
            raise OperationError(f"{what}: point must be [x, y, z]", "invalid_params")
        return Vector(spec), "point"
    if isinstance(spec, str):
        o = ctx.resolve(spec)
        return o.matrix_world.translation.copy(), f"origin of {o.name}"
    if isinstance(spec, dict) and isinstance(spec.get("object"), str) and "select" in spec:
        o = ctx.resolve(spec["object"], expect_type="MESH")
        dom = spec.get("domain", "verts")
        if dom not in G.DOMAINS:
            raise OperationError(f"{what}: bad domain", "invalid_params")
        bm = bmesh.new()
        bm.from_mesh(o.data)
        try:
            bm.normal_update()
            elems = G.select(bm, o, spec["select"], dom)
            st = G._selection_stats(bm, o, elems, dom, "world")
        finally:
            bm.free()
        return Vector(st["centroid"]), f"selection centroid on {o.name}"
    raise OperationError(f"{what}: expected [x,y,z], an object reference, or {{object, select, domain}}", "invalid_params")


@operation(name="cad.measure", category="cad", mutates=False,
           summary="Measure an object (bounds, size, volume, surface area, closedness) and/or the distance between two "
                   "points / object origins / selection centroids.",
           params={"object": dict(OBJ_REF, description="mesh object to measure (any object, read-only)"),
                   "space": {"type": "string", "enum": ["world", "object"], "default": "world"},
                   "evaluated": {"type": "boolean", "default": True, "description": "measure with modifiers applied"},
                   "distance": {"type": "object",
                                "description": "{from, to}: each [x,y,z] (world), an object reference (its origin) or "
                                               "{object, select, domain} (world centroid of the selection)"}},
           units="meters, square meters, cubic meters",
           limitations="Volume is the signed mesh volume (bmesh calc_volume) and is only meaningful for closed manifold meshes "
                       "with consistent normals ('closed_manifold' is reported; a warning is added otherwise). "
                       "Values are those of the tessellated mesh, not of an ideal analytic shape.",
           examples=[{"object": "Plate"}, {"distance": {"from": "Bolt", "to": [0, 0, 0]}}])
def measure(ctx, p):
    if "object" not in p and "distance" not in p:
        raise OperationError("give 'object' and/or 'distance'", "invalid_params")
    out = {}
    if "object" in p:
        obj = ctx.resolve(p["object"], expect_type="MESH")
        bm = bmesh.new()
        try:
            if p["evaluated"]:
                bpy.context.view_layer.update()
                bm.from_object(obj, bpy.context.evaluated_depsgraph_get())
            else:
                bm.from_mesh(obj.data)
            if not bm.verts:
                raise OperationError("mesh has no vertices", "empty_mesh")
            if p["space"] == "world":
                bmesh.ops.transform(bm, matrix=obj.matrix_world, verts=bm.verts)
            bm.normal_update()
            cos = [v.co for v in bm.verts]
            lo = [min(c[i] for c in cos) for i in range(3)]
            hi = [max(c[i] for c in cos) for i in range(3)]
            closed = bool(bm.edges) and all(e.is_manifold for e in bm.edges)
            vol = bm.calc_volume(signed=True)
            if p["space"] == "world" and obj.matrix_world.determinant() < 0:
                vol = -vol
            area = sum(f.calc_area() for f in bm.faces)
            out["measurement"] = {
                "object": obj.name, "space": p["space"], "evaluated": p["evaluated"],
                "bounds": {"min": [round(x, 9) for x in lo], "max": [round(x, 9) for x in hi]},
                "size": [round(hi[i] - lo[i], 9) for i in range(3)],
                "center": [round((hi[i] + lo[i]) / 2, 9) for i in range(3)],
                "volume": round(vol, 12), "surface_area": round(area, 12), "closed_manifold": closed,
                "normals_outward": (vol > 0) if closed else None,
                "vertices": len(bm.verts), "faces": len(bm.faces),
                "triangles": sum(len(f.verts) - 2 for f in bm.faces),
                "revision": int(obj.get(ids.REV_KEY, 0))}
            if not closed:
                ctx.warn(f"'{obj.name}' is not a closed manifold; volume is not meaningful")
        finally:
            bm.free()
    if "distance" in p:
        d = p["distance"]
        if not isinstance(d, dict) or set(d) != {"from", "to"}:
            raise OperationError("distance must be {from, to}", "invalid_params")
        a, da = _measure_point(ctx, d["from"], "distance.from")
        b, db = _measure_point(ctx, d["to"], "distance.to")
        delta = b - a
        out["distance"] = {"from": [round(x, 9) for x in a], "to": [round(x, 9) for x in b],
                           "from_kind": da, "to_kind": db, "delta": [round(x, 9) for x in delta],
                           "distance": round(delta.length, 12)}
    return out
