# SPDX-License-Identifier: GPL-3.0-or-later
"""Surface operations: 2D profiles, loft, sweep (rotation-minimizing frames), revolve,
thickness (shell), patch (Coons grid fill), curve creation and curve -> mesh.

Conventions: profiles are closed CCW loops in a local XY plane; a loft/sweep travels along
local +Z of the section, so side faces point outward. Every closed result is checked with
its signed volume and flipped if needed, results report measured metrics.
"""
from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector, geometry as mgeo

from ..core import ids
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF, VEC2, VEC3
from . import _profiles as P

CAPS = {"type": "string", "enum": ["none", "ngon", "fan", "grid"], "default": "ngon",
        "description": "end caps: ngon, fan (center vertex) or grid (Coons quad patch, even point count)."}
SHARP = {"type": "number", "minimum": 0, "maximum": math.pi, "default": round(P.DEFAULT_SHARP, 6),
         "description": "smooth shading with edges sharper than this angle marked sharp (radians)."}
POINTS3 = {"type": "array", "items": VEC3, "minItems": 2, "maxItems": 20000}
MAX_RING = 2048


def _cap_mode(mode: str, n: int, ctx) -> str:
    if mode == "grid" and (n % 2 or n < 4):
        raise OperationError(f"caps='grid' needs an even profile point count >= 4 (got {n}); "
                             "set 'count' or use ngon/fan", "bad_profile")
    return mode


def _finish(ctx, name, verts, faces, p, opname, closed_solid: bool, extra_metrics=None, sharp=None):
    if closed_solid:
        faces = P.orient_outward(verts, faces)
    me = P.build_mesh(name, verts, faces, p.get("sharp_angle", P.DEFAULT_SHARP) if sharp is None else sharp)
    obj = ctx.new_object(name, me)
    P.stamp(obj, opname, p, ctx.seed)
    m = P.mesh_metrics(me)
    if extra_metrics:
        m.update(extra_metrics)
    if closed_solid and not m["manifold"]:
        raise OperationError("result is not a closed manifold (self-touching profile or degenerate section)",
                             "invalid_geometry", m)
    return obj, m


# ----------------------------------------------------------------------------- profile
@operation(name="surface.profile", category="surfaces", mutates=False, side_effects="none",
           summary="Evaluate a named 2D profile (rect, rounded_rect, chamfered_rect, circle, ellipse, polygon, "
                   "superellipse, i_beam, t_beam, l_beam, c_channel, custom) into a closed CCW point list.",
           params=P.PROFILE_PROPS,
           limitations="Profiles are centered on their bounding box. 'corners' resampling keeps original vertices "
                       "(curved profiles get chord subdivisions); circle/ellipse/superellipse use 'count' analytically.",
           examples=[{"type": "rounded_rect", "width": 0.2, "height": 0.1, "radius": 0.02, "segments": 6, "count": 64},
                     {"type": "i_beam", "width": 0.1, "height": 0.2, "flange": 0.012, "web": 0.008}])
def profile(ctx, p):
    pts = P.profile_points(p)
    xs, ys = [q[0] for q in pts], [q[1] for q in pts]
    return {"points": [[round(x, 9), round(y, 9)] for x, y in pts],
            "metrics": {"count": len(pts), "area": round(P.signed_area(pts), 9),
                        "perimeter": round(P.perimeter(pts), 9), "winding": "CCW",
                        "bounds_min": [min(xs), min(ys)], "bounds_max": [max(xs), max(ys)]}}


# ----------------------------------------------------------------------------- loft
SECTION = {"type": "object", "additionalProperties": False,
           "properties": {
               "profile": P.PROFILE_SCHEMA,
               "points": dict(P.PROFILE_PROPS["points"], description="explicit closed section [[x,y],...] instead of 'profile'"),
               "position": dict(VEC3, default=[0, 0, 0]),
               "rotation": dict(VEC3, default=[0, 0, 0], description="XYZ euler, radians; section normal is local +Z"),
               "scale": {"anyOf": [{"type": "number", "exclusiveMinimum": 0}, VEC2], "default": 1.0}}}


def _newell(ring):
    n = Vector((0, 0, 0))
    for i in range(len(ring)):
        a, b = ring[i], ring[(i + 1) % len(ring)]
        n += Vector(((a.y - b.y) * (a.z + b.z), (a.z - b.z) * (a.x + b.x), (a.x - b.x) * (a.y + b.y)))
    return n


def _reversed_fits_better(prev, ring) -> bool:
    """True when the ring travels the opposite way around the loft axis (prev centroid -> ring centroid)."""
    n = len(ring)
    cp = sum(prev, Vector((0, 0, 0))) / n
    cr = sum(ring, Vector((0, 0, 0))) / n
    d = cr - cp
    if d.length < 1e-12:
        return True
    return _newell(ring).dot(d) * _newell(prev).dot(d) < 0


def _align_ring(prev, ring):
    """Cyclic shift of `ring` minimizing squared distance to `prev` (centroid-relative)."""
    n = len(ring)
    cp = sum(prev, Vector((0, 0, 0))) / n
    cr = sum(ring, Vector((0, 0, 0))) / n
    a = [q - cp for q in prev]
    b = [q - cr for q in ring]
    best, shift = None, 0
    for s in range(n):
        cost = 0.0
        for i in range(n):
            cost += (b[(i + s) % n] - a[i]).length_squared
            if best is not None and cost >= best:
                break
        else:
            if best is None or cost < best - 1e-12:
                best, shift = cost, s
    return ring[shift:] + ring[:shift], shift


def _pchip_slopes(y: list, h: list, closed: bool) -> list:
    """Fritsch-Carlson / Fritsch-Butland monotone slopes for values y over span lengths h (len(h) spans)."""
    n = len(y)
    delta = [(y[(i + 1) % n] - y[i]) / h[i] for i in range(len(h))]
    d = [0.0] * n
    for k in range(n):
        if not closed and k == 0:
            d[k] = delta[0]
        elif not closed and k == n - 1:
            d[k] = delta[-1]
        else:
            a, b = delta[k - 1], delta[k % len(delta)]
            ha, hb = h[k - 1], h[k % len(h)]
            if a * b > 0.0:
                w1, w2 = 2.0 * hb + ha, hb + 2.0 * ha
                d[k] = (w1 + w2) / (w1 / a + w2 / b)       # weighted harmonic mean: never overshoots
    return d


def monotone_interp(pts: list, subdiv: int, closed: bool = False, h: list | None = None) -> list:
    """Shape-preserving C1 interpolation through *pts* (list of Vector): chord-length parameter, monotone
    cubic Hermite (PCHIP) per coordinate. Every inserted point lies inside the axis-aligned box of the two
    points of its span (no overshoot); collinear input stays on its line; a span between two equal
    coordinates keeps that coordinate constant. *h* = span parameter lengths shared by several columns
    (default: this column's chord lengths). Returns the points with *subdiv* extra points per span."""
    n = len(pts)
    if subdiv <= 0 or n < 3:
        return list(pts)
    spans = n if closed else n - 1
    h = list(h) if h is not None else [(pts[(i + 1) % n] - pts[i]).length for i in range(spans)]
    tot = sum(h)
    if tot <= 1e-12:
        h = [1.0] * spans
    else:
        h = [max(x, tot * 1e-9) for x in h]                 # coincident neighbours: tiny positive span
    slopes = [_pchip_slopes([q[c] for q in pts], h, closed) for c in range(3)]
    out = []
    for i in range(spans):
        a, b = pts[i], pts[(i + 1) % n]
        out.append(a.copy())
        lo = [min(a[c], b[c]) for c in range(3)]
        hi = [max(a[c], b[c]) for c in range(3)]
        for j in range(1, subdiv + 1):
            t = j / (subdiv + 1)
            t2, t3 = t * t, t * t * t
            h00, h10, h01, h11 = 2 * t3 - 3 * t2 + 1, t3 - 2 * t2 + t, -2 * t3 + 3 * t2, t3 - t2
            q = [h00 * a[c] + h10 * h[i] * slopes[c][i] + h01 * b[c] + h11 * h[i] * slopes[c][(i + 1) % n]
                 for c in range(3)]
            out.append(Vector([min(max(q[c], lo[c]), hi[c]) for c in range(3)]))   # guard float round-off only
    if not closed:
        out.append(pts[-1].copy())
    return out


@operation(name="surface.loft", category="surfaces", side_effects="creates object",
           summary="Loft through sections (profile spec or explicit points + transform) with matched rings, "
                   "twist-minimizing start alignment, optional shape-preserving smoothing, caps or closed loop.",
           params={"sections": {"type": "array", "items": SECTION, "minItems": 2, "maxItems": 512},
                   "count": {"type": "integer", "minimum": 3, "maximum": MAX_RING,
                             "description": "points per ring (default: largest section point count)"},
                   "resample": P.PROFILE_PROPS["resample"],
                   "align": {"type": "boolean", "default": True,
                             "description": "rotate ring start points to minimize twist between sections"},
                   "caps": CAPS, "closed": {"type": "boolean", "default": False,
                                            "description": "connect last section back to the first (no caps)"},
                   "subdivisions": {"type": "integer", "minimum": 0, "maximum": 64, "default": 0,
                                    "description": "interpolated rings inserted between sections (see interpolation)"},
                   "interpolation": {"type": "string", "enum": ["monotone", "catmull_rom"], "default": "monotone",
                                     "description": "How subdivision rings are interpolated. monotone (default): "
                                                    "shape-preserving monotone cubic (Fritsch-Carlson PCHIP per "
                                                    "coordinate, mean chord-length parameter per span) - never leaves the bounds of "
                                                    "the two neighbouring sections, collinear sections give flat "
                                                    "sides, equal consecutive sections give an exactly straight "
                                                    "wall. catmull_rom: rounder uniform Catmull-Rom that OVERSHOOTS "
                                                    "(bulges past the sections, bows flat sides)."},
                   "name": dict(NAME, default="Loft"), "sharp_angle": SHARP},
           required=["sections"],
           limitations="Rings are matched by index after arc-length resampling; very different section shapes may "
                       "shear. Smoothing interpolates matched points (not a NURBS skin). The monotone interpolation "
                       "is per world axis (not rotation invariant) and only C1; tangents flatten at sections that "
                       "are local extremes. No self-intersection test. "
                       "Capped/closed results must be manifold or the operation fails.",
           examples=[{"sections": [{"profile": {"type": "rect", "width": 1, "height": 1}},
                                   {"profile": {"type": "circle", "radius": 0.4}, "position": [0, 0, 1]}],
                      "count": 32, "caps": "ngon"}])
def loft(ctx, p):
    secs = p["sections"]
    if p["closed"] and len(secs) < 3:
        raise OperationError("closed loft needs at least 3 sections", "invalid_params")
    loops = []
    for i, s in enumerate(secs):
        if ("profile" in s) == ("points" in s):
            raise OperationError(f"section {i}: give exactly one of 'profile' or 'points'", "invalid_params")
        loops.append(P.profile_points(s["profile"]) if "profile" in s else P.clean_loop(s["points"]))
    n = p.get("count") or max(len(lp) for lp in loops)
    rings = []
    reversed_sections = []
    shifts = []
    for i, (s, lp) in enumerate(zip(secs, loops)):
        lp = P.resample_closed(lp, n, p["resample"])
        sc = s["scale"]
        sx, sy = (sc, sc) if isinstance(sc, (int, float)) else sc
        if sx <= 0 or sy <= 0:
            raise OperationError(f"section {i}: scale must be > 0", "invalid_params")
        m = Matrix.Translation(Vector(s["position"])) @ Euler(s["rotation"], "XYZ").to_matrix().to_4x4()
        ring = [m @ Vector((x * sx, y * sy, 0.0)) for x, y in lp]
        if rings:
            na, nb = _newell(ring), _newell(rings[-1])
            if na.dot(nb) < -1e-6 * na.length * nb.length and _reversed_fits_better(rings[-1], ring):
                ring.reverse()
                reversed_sections.append(i)
            if p["align"]:
                ring, sh = _align_ring(rings[-1], ring)
                shifts.append(sh)
        rings.append(ring)
        ctx.check_cancel()
    if reversed_sections:
        ctx.warn(f"sections {reversed_sections} faced the opposite way and were reversed to avoid an hourglass twist")
    sub = p["subdivisions"]
    if sub > 0 and len(rings) >= 3:
        if p["interpolation"] == "monotone":
            # one parameterization for all columns (mean chord length per span) so inserted rings stay coherent
            nr = len(rings)
            hs = [sum((rings[(k + 1) % nr][i] - rings[k][i]).length for i in range(n)) / n
                  for k in range(nr if p["closed"] else nr - 1)]
            cols = [monotone_interp([r[i] for r in rings], sub, p["closed"], hs) for i in range(n)]
        else:
            cols = [P.catmull_rom([r[i] for r in rings], sub, p["closed"]) for i in range(n)]
        rings = [[cols[i][j] for i in range(n)] for j in range(len(cols[0]))]
    elif sub > 0:
        ctx.warn("subdivisions ignored: smoothing needs at least 3 sections")
    cap = "none" if p["closed"] else _cap_mode(p["caps"], n, ctx)
    verts, faces = P.rings_to_mesh(rings, p["closed"], cap, cap)
    solid = p["closed"] or cap != "none"
    if not solid:  # orient open tube using the virtually capped volume
        v2, f2 = P.rings_to_mesh(rings, False, "fan", "fan")
        if P.signed_volume(v2, f2) < 0:
            faces = P.flip_faces(faces)
    obj, m = _finish(ctx, p["name"], verts, faces, p, "surface.loft", solid,
                     {"rings": len(rings), "points_per_ring": n, "start_shifts": shifts})
    return {"objects": [ctx.describe(obj)], "metrics": m}


# ----------------------------------------------------------------------------- curves
def sample_curve(obj, ctx=None):
    """World-space polyline of the first spline of a curve object. Returns (points, cyclic)."""
    cu = obj.data
    if not len(cu.splines):
        raise OperationError(f"curve '{obj.name}' has no splines", "bad_path")
    if len(cu.splines) > 1 and ctx is not None:
        ctx.warn(f"curve '{obj.name}' has {len(cu.splines)} splines; only the first is used")
    sp = cu.splines[0]
    mw = obj.matrix_world
    cyclic = bool(sp.use_cyclic_u)
    if sp.type == "POLY":
        pts = [Vector(q.co[:3]) for q in sp.points]
    elif sp.type == "BEZIER":
        bp = list(sp.bezier_points)
        res = max(1, sp.resolution_u or cu.resolution_u)
        pts = []
        for i in range(len(bp) if cyclic else len(bp) - 1):
            a, b = bp[i], bp[(i + 1) % len(bp)]
            seg = mgeo.interpolate_bezier(a.co, a.handle_right, b.handle_left, b.co, res + 1)
            pts.extend(seg[:-1])
        if not cyclic:
            pts.append(bp[-1].co.copy())
    else:  # NURBS: let Blender evaluate a bevel-free copy of the first spline
        tmp = cu.copy()
        tmp_obj = None
        try:
            tmp.bevel_depth = 0.0
            tmp.extrude = 0.0
            tmp.bevel_object = None
            tmp.taper_object = None
            while len(tmp.splines) > 1:
                tmp.splines.remove(tmp.splines[-1])
            tmp_obj = bpy.data.objects.new("mf_tmp_curve", tmp)
            me = tmp_obj.to_mesh()
            pts = [v.co.copy() for v in me.vertices]
            tmp_obj.to_mesh_clear()
        finally:
            if tmp_obj is not None:
                bpy.data.objects.remove(tmp_obj)
            bpy.data.curves.remove(tmp)
    return [mw @ q for q in pts], cyclic


@operation(name="surface.curve", category="surfaces", side_effects="creates curve object",
           summary="Create a managed curve object (POLY, BEZIER with smooth handles, or NURBS) from points; "
                   "usable as a sweep path.",
           params={"points": POINTS3, "type": {"type": "string", "enum": ["POLY", "BEZIER", "NURBS"], "default": "POLY"},
                   "cyclic": {"type": "boolean", "default": False},
                   "resolution": {"type": "integer", "minimum": 1, "maximum": 64, "default": 12},
                   "name": dict(NAME, default="Curve")},
           required=["points"],
           limitations="Bezier handles are set to Catmull-Rom tangents (aligned); NURBS uses order min(4, n) with "
                       "endpoint clamping, so it approximates rather than interpolates interior points.",
           examples=[{"points": [[0, 0, 0], [1, 0, 0.5], [2, 1, 0.5]], "type": "BEZIER"}])
def curve(ctx, p):
    pts = P.clean_path(p["points"], p["cyclic"])
    cu = bpy.data.curves.new(p["name"], "CURVE")
    cu.dimensions = "3D"
    cu.resolution_u = p["resolution"]
    n = len(pts)
    if p["type"] == "BEZIER":
        sp = cu.splines.new("BEZIER")
        sp.bezier_points.add(n - 1)
        for i, bp in enumerate(sp.bezier_points):
            prev = pts[(i - 1) % n] if (p["cyclic"] or i > 0) else pts[i]
            nxt = pts[(i + 1) % n] if (p["cyclic"] or i < n - 1) else pts[i]
            t = (nxt - prev) * (0.5 if (prev is not pts[i] and nxt is not pts[i]) else 1.0)
            bp.co = pts[i]
            bp.handle_left_type = bp.handle_right_type = "ALIGNED"
            bp.handle_left = pts[i] - t / 3.0
            bp.handle_right = pts[i] + t / 3.0
    else:
        sp = cu.splines.new(p["type"])
        sp.points.add(n - 1)
        for q, pt in zip(pts, sp.points):
            pt.co = (q.x, q.y, q.z, 1.0)
        if p["type"] == "NURBS":
            sp.order_u = min(4, n)
            sp.use_endpoint_u = not p["cyclic"]
    sp.use_cyclic_u = p["cyclic"]
    obj = ctx.new_object(p["name"], cu)
    P.stamp(obj, "surface.curve", p, ctx.seed)
    sampled, _ = sample_curve(obj)
    length = sum((sampled[i + 1] - sampled[i]).length for i in range(len(sampled) - 1))
    if p["cyclic"]:
        length += (sampled[0] - sampled[-1]).length
    return {"objects": [ctx.describe(obj)], "metrics": {"control_points": n, "sampled_points": len(sampled),
                                                        "length": round(length, 6)}}


# ----------------------------------------------------------------------------- sweep
def _sweep_core(ctx, name, prof, path, closed, p, opname, scale=(1.0,), twist=0.0, caps="ngon", up=None,
                miter=True, extra=None):
    if closed and abs(math.remainder(twist, 2 * math.pi)) > 1e-6:
        ctx.warn("closed sweep with twist that is not a multiple of 2*pi leaves a visible seam mismatch")
    rings, frames = P.sweep_rings(prof, path, closed, twist, scale, up, miter)
    cap = "none" if closed else _cap_mode(caps, len(prof), ctx)
    verts, faces = P.rings_to_mesh(rings, closed, cap, cap)
    solid = closed or cap != "none"
    if not solid:
        v2, f2 = P.rings_to_mesh(rings, False, "fan", "fan")
        if P.signed_volume(v2, f2) < 0:
            faces = P.flip_faces(faces)
    steps = P.frame_step_angles(frames, closed)
    length = sum((path[i + 1] - path[i]).length for i in range(len(path) - 1))
    if closed:
        length += (path[0] - path[-1]).length
    metrics = {"rings": len(rings), "points_per_ring": len(prof), "path_length": round(length, 6),
               "max_frame_step_angle": round(max(steps), 6) if steps else 0.0}
    if extra:
        metrics.update(extra)
    obj, m = _finish(ctx, name, verts, faces, p, opname, solid, metrics)
    return obj, m, frames


@operation(name="surface.sweep", category="surfaces", side_effects="creates object",
           summary="Sweep a profile along a polyline or curve object using rotation-minimizing (parallel "
                   "transport) frames, with twist, scale along the path, caps and closed-path support.",
           params={"profile": P.PROFILE_SCHEMA,
                   "path": dict(POINTS3, description="polyline points (world space); alternative to 'curve'"),
                   "curve": dict(OBJ_REF, description="curve object whose first spline is the path"),
                   "closed": {"type": "boolean", "default": False, "description": "closed path (curve: taken from spline)"},
                   "smooth": {"type": "integer", "minimum": 0, "maximum": 32, "default": 0,
                              "description": "Catmull-Rom points inserted per path span (polyline paths)"},
                   "twist": {"type": "number", "default": 0.0, "description": "total extra twist along the path, radians"},
                   "scale": {"type": "array", "items": {"type": "number", "exclusiveMinimum": 0}, "minItems": 1,
                             "maxItems": 256, "default": [1.0],
                             "description": "profile scale keys spread evenly along arc length (linear interpolation)"},
                   "up": dict(VEC3, description="reference up vector for the first frame (profile Y ~ up); default +Z"),
                   "miter": {"type": "boolean", "default": True,
                             "description": "stretch sections at bends so the cross-section stays constant"},
                   "caps": CAPS, "return_frames": {"type": "boolean", "default": False},
                   "name": dict(NAME, default="Sweep"), "sharp_angle": SHARP},
           required=["profile"],
           limitations="Profile X maps to the frame normal, Y to the binormal. Tight bends with radius smaller than "
                       "the profile self-intersect (not detected). Curve tilt/radius are ignored. Miter stretch is "
                       "capped at 3x. Exact 180-degree path reversals are degenerate.",
           examples=[{"profile": {"type": "circle", "radius": 0.02, "segments": 12},
                      "path": [[0, 0, 0], [0.5, 0, 0], [0.5, 0.5, 0.2]], "smooth": 6}])
def sweep(ctx, p):
    if ("path" in p) == ("curve" in p):
        raise OperationError("give exactly one of 'path' or 'curve'", "invalid_params")
    closed = p["closed"]
    if "curve" in p:
        cobj = ctx.resolve(p["curve"], expect_type="CURVE")
        raw, closed = sample_curve(cobj, ctx)
        path = P.clean_path(raw, closed)
    else:
        path = P.clean_path(p["path"], closed)
        if p["smooth"]:
            path = P.clean_path(P.catmull_rom(path, p["smooth"], closed), closed)
    prof = P.profile_points(p["profile"])
    if len(path) * len(prof) > 2_000_000:
        raise OperationError("sweep would exceed 2M vertices", "too_large")
    obj, m, frames = _sweep_core(ctx, p["name"], prof, path, closed, p, "surface.sweep", p["scale"], p["twist"],
                                 p["caps"], p.get("up"), p["miter"])
    out = {"objects": [ctx.describe(obj)], "metrics": m}
    if p["return_frames"]:
        out["frames"] = [{"tangent": [round(c, 6) for c in T], "normal": [round(c, 6) for c in N],
                          "binormal": [round(c, 6) for c in B]} for T, N, B in frames]
    return out


@operation(name="surface.curve_to_mesh", category="surfaces", side_effects="creates object",
           summary="Convert a curve object to a tube mesh: round bevel (bevel_depth = radius) or any profile, "
                   "swept with rotation-minimizing frames and capped.",
           params={"curve": OBJ_REF,
                   "bevel_depth": {"type": "number", "exclusiveMinimum": 0, "description": "tube radius (round bevel)"},
                   "bevel_resolution": {"type": "integer", "minimum": 3, "maximum": 128, "default": 12,
                                        "description": "points around the round bevel"},
                   "profile": dict(P.PROFILE_SCHEMA, description="custom cross-section instead of bevel_depth"),
                   "twist": {"type": "number", "default": 0.0}, "caps": CAPS,
                   "name": dict(NAME, default="CurveMesh"), "sharp_angle": SHARP},
           required=["curve"],
           limitations="Uses MESH FORGE's own sweep (first spline only); the curve's own bevel/taper/tilt settings "
                       "are ignored. The curve object is left untouched.",
           examples=[{"curve": "Curve", "bevel_depth": 0.01, "bevel_resolution": 12}])
def curve_to_mesh(ctx, p):
    if ("bevel_depth" in p) == ("profile" in p):
        raise OperationError("give exactly one of 'bevel_depth' or 'profile'", "invalid_params")
    cobj = ctx.resolve(p["curve"], expect_type="CURVE")
    raw, closed = sample_curve(cobj, ctx)
    path = P.clean_path(raw, closed)
    prof = (P.circle_pts(p["bevel_depth"], p["bevel_resolution"]) if "bevel_depth" in p
            else P.profile_points(p["profile"]))
    obj, m, _ = _sweep_core(ctx, p["name"], prof, path, closed, p, "surface.curve_to_mesh", (1.0,), p["twist"],
                            p["caps"])
    return {"objects": [ctx.describe(obj)], "metrics": m}


# ----------------------------------------------------------------------------- revolve
@operation(name="surface.revolve", category="surfaces", side_effects="creates object",
           summary="Revolve a (radius, height) profile around an axis; full turns weld the seam, on-axis points "
                   "become poles, partial turns can be capped.",
           params={"profile": {"type": "array", "items": VEC2, "minItems": 2, "maxItems": 4096,
                               "description": "[[radius, height], ...] with radius >= 0"},
                   "closed_profile": {"type": "boolean", "default": False,
                                      "description": "connect last profile point to the first"},
                   "axis": {"type": "string", "enum": ["X", "Y", "Z"], "default": "Z"},
                   "angle": {"type": "number", "exclusiveMinimum": 0, "maximum": 6.2831854, "default": 6.283185307179586},
                   "segments": {"type": "integer", "minimum": 3, "maximum": 1024, "default": 32},
                   "caps": {"type": "boolean", "default": True, "description": "cap the two ends of a partial turn"},
                   "location": dict(VEC3, default=[0, 0, 0]),
                   "name": dict(NAME, default="Revolve"), "sharp_angle": SHARP},
           required=["profile"],
           limitations="Volume of an N-segment revolve is smaller than the analytic solid by sin(2pi/N)/(2pi/N). "
                       "Open profiles that do not start and end on the axis give an open sheet (oriented away "
                       "from the axis on average). Partial-turn caps are n-gons of the profile.",
           examples=[{"profile": [[1, 0], [2, 0], [2, 1], [1, 1]], "closed_profile": True, "segments": 64}])
def revolve(ctx, p):
    verts, faces, full = P.revolve_data(p["profile"], p["segments"], p["angle"], p["closed_profile"], p["caps"],
                                        p["axis"])
    if not faces:
        raise OperationError("profile lies entirely on the axis; nothing to revolve", "bad_profile")
    prof = p["profile"]
    on_axis = abs(prof[0][0]) < 1e-9 and abs(prof[-1][0]) < 1e-9
    solid = (p["closed_profile"] or on_axis) and (full or p["caps"])
    if not solid:
        ax = {"X": Vector((1, 0, 0)), "Y": Vector((0, 1, 0)), "Z": Vector((0, 0, 1))}[p["axis"]]
        score = 0.0
        for f in faces:
            c = sum((verts[i] for i in f), Vector((0, 0, 0))) / len(f)
            nrm = Vector((0, 0, 0))
            for k in range(1, len(f) - 1):
                nrm += (verts[f[k]] - verts[f[0]]).cross(verts[f[k + 1]] - verts[f[0]])
            radial = c - ax * c.dot(ax)
            if radial.length > 1e-12:
                score += nrm.dot(radial.normalized())
        if score < 0:
            faces = P.flip_faces(faces)
    obj, m = _finish(ctx, p["name"], verts, faces, p, "surface.revolve", solid,
                     {"full_turn": full, "segments": p["segments"]})
    obj.location = p["location"]
    return {"objects": [ctx.describe(obj)], "metrics": m}


# ----------------------------------------------------------------------------- thickness
@operation(name="surface.thickness", category="surfaces", side_effects="modifies mesh",
           summary="Shell a sheet mesh: consistent offset along vertex normals, boundaries closed with rim faces "
                   "(open sheet -> closed solid).",
           params={"object": OBJ_REF, "thickness": {"type": "number", "exclusiveMinimum": 0},
                   "direction": {"type": "string", "enum": ["outward", "inward", "centered"], "default": "outward",
                                 "description": "side of the existing surface that receives the new skin"},
                   "even": {"type": "boolean", "default": True,
                            "description": "compensate offset at creases for even wall thickness (factor capped at 4)"}},
           required=["object", "thickness"],
           limitations="No self-intersection handling when thickness exceeds local curvature radius. Inconsistent "
                       "face winding is repaired first (reported as warning). Non-manifold edges are rejected. "
                       "UVs/attributes of new faces are copied from their source faces; rim faces get none.",
           examples=[{"object": "Sheet", "thickness": 0.01, "direction": "inward"}])
def thickness(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        if not bm.faces:
            raise OperationError("mesh has no faces", "empty_mesh")
        if P.ensure_consistent_normals(bm):
            ctx.warn("face winding was inconsistent and has been recalculated before shelling")
        was_open = any(len(e.link_faces) == 1 for e in bm.edges)
        P.track_edges(bm)
        r = P.shell_bm(bm, p["thickness"], p["direction"], p["even"])
        m = P.bm_metrics(bm)
        P.finish_edit_shading(bm)
        bm.to_mesh(obj.data)
    finally:
        bm.free()
    P.refresh_normals(obj.data)
    obj.data.update()
    ids.bump(obj)
    m.update({"rim_faces": len(r["rim"]), "was_open_sheet": was_open})
    return {"objects": [ctx.describe(obj)], "metrics": m}


# ----------------------------------------------------------------------------- patch
@operation(name="surface.patch", category="surfaces", side_effects="modifies mesh or creates object",
           summary="Fill a boundary loop with a grid (Coons) patch, fan or n-gon: either a hole of an existing "
                   "mesh or an explicit closed 3D point loop (new object).",
           params={"object": dict(OBJ_REF, description="mesh with an open boundary loop to fill"),
                   "loop_index": {"type": "integer", "minimum": 0, "default": 0,
                                  "description": "which boundary loop (sorted by vertex count, largest first)"},
                   "points": dict(POINTS3, minItems=3, description="closed loop of 3D points (creates a new object)"),
                   "mode": {"type": "string", "enum": ["auto", "grid", "fan", "ngon"], "default": "auto",
                            "description": "auto = grid when the loop has an even count >= 4, else fan"},
                   "span": {"type": "integer", "minimum": 1, "description": "grid: points along the first side"},
                   "offset": {"type": "integer", "minimum": 0,
                              "description": "grid: loop index of the first corner (default: sharpest 4 corners)"},
                   "name": dict(NAME, default="Patch")},
           limitations="Grid fill is a bilinearly blended Coons patch: interior follows the boundary only (no "
                       "tangent continuity with neighbouring faces). Needs an even vertex count; fan otherwise.",
           examples=[{"object": "Body", "mode": "grid"}])
def patch(ctx, p):
    if ("object" in p) == ("points" in p):
        raise OperationError("give exactly one of 'object' or 'points'", "invalid_params")

    def fill(pts):
        mode = p["mode"]
        n = len(pts)
        if mode == "auto":
            mode = "grid" if (n % 2 == 0 and n >= 4) else "fan"
        if mode == "grid":
            new_pts, faces = P.coons_patch(pts, p.get("span"), p.get("offset"))
        elif mode == "fan":
            c = sum(pts, Vector((0, 0, 0))) / n
            new_pts, faces = [c], [(i, (i + 1) % n, n) for i in range(n)]
        else:
            new_pts, faces = [], [tuple(range(n))]
        return mode, new_pts, faces

    if "points" in p:
        pts = P.clean_path(p["points"], True)
        mode, new_pts, faces = fill(pts)
        me = P.build_mesh(p["name"], pts + new_pts, faces, None)
        obj = ctx.new_object(p["name"], me)
        P.stamp(obj, "surface.patch", p, ctx.seed)
        m = P.mesh_metrics(me)
    else:
        obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            P.track_edges(bm)
            loops = sorted(P.open_boundary_loops(bm), key=lambda lp: (-len(lp), lp[0].index))
            if not loops:
                raise OperationError("mesh has no open boundary loop to patch", "no_boundary")
            if p["loop_index"] >= len(loops):
                raise OperationError(f"loop_index {p['loop_index']} out of range ({len(loops)} loops)", "invalid_params")
            loop = loops[p["loop_index"]]
            mode, new_pts, faces = fill([v.co.copy() for v in loop])
            bverts = list(loop) + [bm.verts.new(q) for q in new_pts]
            ref = loop[0].link_faces[0] if loop[0].link_faces else None
            for f in faces:
                nf = bm.faces.new([bverts[i] for i in f])
                if ref is not None:
                    nf.material_index = ref.material_index
                    nf.smooth = ref.smooth
            bm.normal_update()
            m = P.bm_metrics(bm)
            m["boundary_loops_before"] = len(loops)
            P.finish_edit_shading(bm)
            bm.to_mesh(obj.data)
        finally:
            bm.free()
        P.refresh_normals(obj.data)
        obj.data.update()
        ids.bump(obj)
    m.update({"mode": mode, "patch_faces": len(faces), "new_vertices": len(new_pts)})
    return {"objects": [ctx.describe(obj)], "metrics": m}
