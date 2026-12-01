# SPDX-License-Identifier: GPL-3.0-or-later
"""scene.measure: read-only measurements on ANY object (managed or user): distance, bounds,
surface area / volume, angle. World space, meters. Nothing in the scene is modified: objects are
looked up without tagging them, geometry is read from the evaluated depsgraph copy."""
from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from ..core import ids
from ..core.registry import OperationError, operation
from ..core.schema import VEC3

_GEOM = {"MESH", "CURVE", "SURFACE", "FONT", "META"}
_MAX_SURFACE_SEEDS = 20000
TARGET = {"anyOf": [{"type": "string", "minLength": 1, "maxLength": 128}, VEC3],
          "description": "World-space point [x, y, z] in meters, or an object reference (name or mf UUID; any "
                         "object, never modified)."}


def _lookup(ref: str):
    """Find an object by mf UUID or name WITHOUT writing an id property onto it (read-only on user objects)."""
    obj = ids.find_by_uuid(ref) if len(ref) == 32 else None
    if obj is None:
        obj = bpy.data.objects.get(ref)
    if obj is None:
        raise OperationError(f"object '{ref}' not found", "not_found")
    return obj


def _r(v, nd: int = 9):
    if isinstance(v, (float, int)):
        return round(float(v), nd)
    return [round(float(x), nd) for x in v]


class _Geo:
    """World-space evaluated geometry of one object (vertices, polygons), built once per call."""

    def __init__(self, obj, dg):
        if obj.type not in _GEOM:
            raise OperationError(f"'{obj.name}' is {obj.type}: no surface geometry to measure", "wrong_type")
        ev = obj.evaluated_get(dg)
        try:
            me = ev.to_mesh()
        except RuntimeError as e:
            raise OperationError(f"cannot evaluate '{obj.name}' to a mesh: {e}", "evaluation_failed")
        try:
            mw = ev.matrix_world.copy()
            self.verts = [mw @ v.co for v in me.vertices]
            self.polys = [tuple(p.vertices) for p in me.polygons]
            bm = bmesh.new()
            try:
                bm.from_mesh(me)
                bm.transform(mw)
                self.area = sum(f.calc_area() for f in bm.faces)
                self.volume = abs(bm.calc_volume(signed=True)) if bm.faces else 0.0
                self.closed = bool(bm.faces) and all(e.is_manifold for e in bm.edges)
                self.counts = {"vertices": len(bm.verts), "edges": len(bm.edges), "faces": len(bm.faces)}
            finally:
                bm.free()
        finally:
            ev.to_mesh_clear()
        self.name = obj.name
        self._bvh = None

    @property
    def bvh(self):
        if self._bvh is None:
            if not self.polys:
                raise OperationError(f"'{self.name}' has no faces: surface distance is undefined", "invalid_geometry")
            self._bvh = BVHTree.FromPolygons(self.verts, self.polys, all_triangles=False, epsilon=0.0)
        return self._bvh


class _Target:
    """A measurement end point: a world point or an object."""

    def __init__(self, spec, dg):
        self.dg = dg
        self._geo = None
        if isinstance(spec, str):
            self.obj = _lookup(spec)
            self.point = self.obj.evaluated_get(dg).matrix_world.translation.copy()
            self.label = self.obj.name
            self.exact = tuple(float(v) for v in self.point)
        else:
            self.obj = None
            self.point = Vector(spec)
            self.label = "point"
            self.exact = tuple(float(v) for v in spec)

    @property
    def is_point(self) -> bool:
        """A literal point, or an object without surface geometry (empty, camera, armature...): its origin."""
        return self.obj is None or self.obj.type not in _GEOM

    @property
    def geo(self) -> _Geo:
        if self._geo is None:
            self._geo = _Geo(self.obj, self.dg)
        return self._geo

    def bounds(self):
        """World AABB (min, max). A point is a zero-size box; an object without geometry uses its
        bound_box corners (empties, armatures, lights: the origin-centred display box)."""
        if self.obj is None:
            return self.point.copy(), self.point.copy()
        if self.obj.type in _GEOM:
            pts = self.geo.verts
        else:
            pts = []
        if not pts:
            ev = self.obj.evaluated_get(self.dg)
            pts = [ev.matrix_world @ Vector(c) for c in ev.bound_box] if self.obj.type == "ARMATURE" \
                else [ev.matrix_world.translation.copy()]
        lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
        hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
        return lo, hi

    def describe(self) -> dict:
        if self.obj is None:
            return {"point": _r(self.point)}
        return {"object": self.obj.name, "type": self.obj.type, "managed": ids.is_managed(self.obj),
                "origin": _r(self.point)}


def _box_closest(a: _Target, b: _Target):
    alo, ahi = a.bounds()
    blo, bhi = b.bounds()
    pa, pb = Vector(), Vector()
    for i in range(3):
        if ahi[i] < blo[i]:
            pa[i], pb[i] = ahi[i], blo[i]
        elif bhi[i] < alo[i]:
            pa[i], pb[i] = alo[i], bhi[i]
        else:                                   # intervals overlap on this axis: no gap
            pa[i] = pb[i] = 0.5 * (max(alo[i], blo[i]) + min(ahi[i], bhi[i]))
    return pa, pb


def _seeds(verts):
    step = max(1, math.ceil(len(verts) / _MAX_SURFACE_SEEDS))
    return verts[::step], step


def _surface_closest(ctx, a: _Target, b: _Target) -> dict:
    """Closest points between the surfaces of two targets (a point target is the point itself)."""
    for t in (a, b):
        if t.obj is not None and t.is_point:
            ctx.warn(f"'{t.label}' ({t.obj.type}) has no surface: its origin is used")
    if a.is_point and b.is_point:
        return {"pa": a.point, "pb": b.point, "exact": True}
    if a.is_point or b.is_point:
        pt, tg = (a, b) if a.is_point else (b, a)
        co, _n, _i, _d = tg.geo.bvh.find_nearest(pt.point)
        if co is None:
            raise OperationError(f"no surface point found on '{tg.label}'", "invalid_geometry")
        return {"pa": pt.point if a.is_point else co, "pb": co if a.is_point else pt.point, "exact": True}
    ga, gb = a.geo, b.geo
    if ga.bvh.overlap(gb.bvh):
        return {"pa": None, "pb": None, "intersecting": True, "exact": True}
    best = None
    stride = 1
    for src, dst, flip in ((ga, gb, False), (gb, ga, True)):
        seeds, st = _seeds(src.verts)
        stride = max(stride, st)
        for i, v in enumerate(seeds):
            if i % 4096 == 0:
                ctx.check_cancel()
            co, _n, _i, d = dst.bvh.find_nearest(v)
            if co is not None and (best is None or d < best[0]):
                best = (d, co, v) if flip else (d, v, co)
    if best is None:
        raise OperationError("no surface points found", "invalid_geometry")
    d, pa, pb = best
    for _ in range(64):            # alternating projection: reaches edge-edge / face-interior minima
        nb = gb.bvh.find_nearest(pa)[0]
        na = ga.bvh.find_nearest(nb)[0]
        nd = (na - nb).length
        if nd >= d - 1e-12:
            if nd < d:
                d, pa, pb = nd, na, nb
            break
        d, pa, pb = nd, na, nb
    if stride > 1:
        ctx.warn(f"surface distance seeded from every {stride}th vertex (meshes over {_MAX_SURFACE_SEEDS} "
                 "vertices): result is an upper bound")
    return {"pa": pa, "pb": pb, "exact": False, "seed_stride": stride}


@operation(name="scene.measure", category="scene", mutates=False, side_effects="none",
           summary="Read-only measurements on any object (managed or user): distance between points/objects "
                   "(origins, bounding boxes or closest surface points), bounding-box dimensions, surface "
                   "area / volume, angle between three points.",
           params={"mode": {"type": "string", "enum": ["distance", "bbox", "mesh", "angle"],
                            "description": "distance: needs a, b. bbox: needs objects (world AABB per object and "
                                           "combined). mesh: needs objects (area, volume). angle: needs a, b, c "
                                           "(angle at b between b->a and b->c)."},
                   "a": TARGET, "b": TARGET, "c": TARGET,
                   "method": {"type": "string", "enum": ["origin", "bbox", "surface"], "default": "origin",
                              "description": "distance only. origin = object origins; bbox = closest points of the "
                                             "world axis-aligned bounding boxes (0 when they overlap); surface = "
                                             "closest points on the evaluated surfaces (BVH)."},
                   "objects": {"type": "array", "minItems": 1, "maxItems": 200,
                               "items": {"type": "string", "minLength": 1, "maxLength": 128},
                               "description": "bbox / mesh: objects to measure (any object, never modified)."}},
           required=["mode"], units="meters, square meters, cubic meters, radians (+ degrees)",
           limitations="World space, evaluated geometry (modifiers applied, object scale included); an object in Edit "
                       "Mode is measured as of its last synced state. bbox is the axis-aligned world box of the "
                       "evaluated vertices, not the rotated local box (local 'dimensions' are reported separately). "
                       "surface distance between two meshes is seeded from vertices (every k-th above 20000) and "
                       "refined by alternating closest-point projection: exact for vertex-face and parallel-face "
                       "cases, a tight upper bound otherwise; intersecting surfaces report 0. Volume is the signed "
                       "mesh volume and only meaningful for closed manifold meshes ('closed' is reported). "
                       "Angle/origin modes accept objects without geometry (empties, cameras, armatures).",
           examples=[{"mode": "distance", "a": "CubeA", "b": "CubeB", "method": "surface"},
                     {"mode": "distance", "a": [0, 0, 0], "b": "CubeB", "method": "bbox"},
                     {"mode": "bbox", "objects": ["CubeA", "CubeB"]},
                     {"mode": "mesh", "objects": ["CubeA"]},
                     {"mode": "angle", "a": [1, 0, 0], "b": [0, 0, 0], "c": [0, 1, 0]}])
def scene_measure(ctx, p):
    mode = p["mode"]

    def need(*keys):
        missing = [k for k in keys if k not in p]
        if missing:
            raise OperationError(f"mode '{mode}' requires {missing}", "invalid_params")

    dg = bpy.context.evaluated_depsgraph_get()
    if mode == "distance":
        need("a", "b")
        a, b = _Target(p["a"], dg), _Target(p["b"], dg)
        method = p["method"]
        out = {"mode": mode, "method": method, "a": a.describe(), "b": b.describe()}
        if method == "origin":
            pa, pb = a.point, b.point
        elif method == "bbox":
            pa, pb = _box_closest(a, b)
        else:
            s = _surface_closest(ctx, a, b)
            out["exact"] = s["exact"]
            if s.get("intersecting"):
                out.update(distance=0.0, intersecting=True, point_a=None, point_b=None, delta=[0.0, 0.0, 0.0])
                return out
            out["intersecting"] = False
            pa, pb = s["pa"], s["pb"]
        d = pb - pa
        out.update(distance=_r(d.length), point_a=_r(pa), point_b=_r(pb), delta=_r(d))
        if method == "bbox":
            out["overlapping"] = d.length == 0.0
        return out
    if mode == "angle":
        need("a", "b", "c")
        a, b, c = (_Target(p[k], dg) for k in "abc")
        # double precision (mathutils vectors are single precision)
        v1 = [x - y for x, y in zip(a.exact, b.exact)]
        v2 = [x - y for x, y in zip(c.exact, b.exact)]
        l1, l2 = math.sqrt(sum(x * x for x in v1)), math.sqrt(sum(x * x for x in v2))
        if l1 < 1e-12 or l2 < 1e-12:
            raise OperationError("angle is undefined: a or c coincides with the vertex b", "degenerate")
        cross = (v1[1] * v2[2] - v1[2] * v2[1], v1[2] * v2[0] - v1[0] * v2[2], v1[0] * v2[1] - v1[1] * v2[0])
        ang = math.atan2(math.sqrt(sum(x * x for x in cross)), sum(x * y for x, y in zip(v1, v2)))
        return {"mode": mode, "angle": _r(ang, 12), "angle_degrees": _r(math.degrees(ang)),
                "a": a.describe(), "b": b.describe(), "c": c.describe(),
                "lengths": {"ba": _r(l1), "bc": _r(l2)}}
    need("objects")
    targets = [_Target(r, dg) for r in p["objects"]]
    if mode == "bbox":
        items = []
        lo = hi = None
        for t in targets:
            ctx.check_cancel()
            tlo, thi = t.bounds()
            if t.obj.type not in _GEOM and t.obj.type != "ARMATURE":
                ctx.warn(f"'{t.obj.name}' ({t.obj.type}) has no geometry: its box is its origin")
            items.append({"object": t.obj.name, "type": t.obj.type, "min": _r(tlo), "max": _r(thi),
                          "dimensions": _r(thi - tlo), "center": _r((tlo + thi) * 0.5),
                          "local_dimensions": _r(t.obj.evaluated_get(dg).dimensions)})
            lo = tlo if lo is None else Vector(map(min, lo, tlo))
            hi = thi if hi is None else Vector(map(max, hi, thi))
        return {"mode": mode, "objects": items, "min": _r(lo), "max": _r(hi), "dimensions": _r(hi - lo),
                "center": _r((lo + hi) * 0.5), "diagonal": _r((hi - lo).length)}
    items = []
    for t in targets:
        ctx.check_cancel()
        g = t.geo
        if not g.closed:
            ctx.warn(f"'{t.obj.name}' is not a closed manifold mesh: volume is not meaningful")
        items.append({"object": t.obj.name, "area": _r(g.area), "volume": _r(g.volume), "closed": g.closed,
                      "volume_valid": g.closed, **g.counts})
    return {"mode": mode, "objects": items, "total_area": _r(sum(i["area"] for i in items)),
            "total_volume": _r(sum(i["volume"] for i in items if i["closed"]))}
