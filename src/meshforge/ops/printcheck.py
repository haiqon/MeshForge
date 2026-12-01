# SPDX-License-Identifier: GPL-3.0-or-later
"""3D-print checks, print-oriented cleanup and edit helpers (own code; bmesh / mathutils / numpy).

Operations: ``analyze.mesh``, ``cleanup.make_manifold``, ``cleanup.degenerate``, ``cleanup.distorted``,
``edit.hollow``, ``edit.align_xy``, ``edit.scale_to_volume``, ``edit.scale_to_bounds``.

Conventions that differ from classic print-toolbox style tools (on purpose):

* every check runs in WORLD space on the evaluated mesh, and every threshold is in meters / m2 / m3 /
  degrees (no centimetre or scene-unit mixing);
* checks return a verdict (PASS / WARN / FAIL), a count and sample world locations instead of a
  selection in Edit Mode; nothing in the scene is touched (no temporary objects);
* all mutating operations run inside the MeshForge transaction (automatic rollback on failure).
"""
from __future__ import annotations

import math
import random

import bpy
import bmesh
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from ..core import ids
from ..core.registry import operation, OperationError
from ..core.schema import OBJ_REF, VEC3
from . import geometry as G
from . import topology as T

CHECKS = ("non_manifold", "non_contiguous", "self_intersection", "degenerate", "non_planar",
          "thickness", "sharp", "overhang", "small_pieces")
# status of a check that found something. FAIL = the part is not printable / not a valid solid as is;
# WARN = printable but needs attention (supports, slicer settings, cosmetic).
SEVERITY = {"non_manifold": "FAIL", "non_contiguous": "FAIL", "self_intersection": "FAIL",
            "degenerate": "FAIL", "thickness": "FAIL", "non_planar": "WARN", "sharp": "WARN",
            "overhang": "WARN", "small_pieces": "WARN"}
_RANK = {"PASS": 0, "NOT_RUN": 0, "WARN": 1, "FAIL": 2}
SMALL_PIECE_DEFAULT = {"volume": 1e-6, "area": 1e-4, "diagonal": 0.01}   # 1 cm3 / 1 cm2 / 1 cm
SMALL_PIECE_UNIT = {"volume": "m3 (bounding-box volume)", "area": "m2", "diagonal": "m"}
INTERSECT_EPSILON = 1e-5
THICKNESS_SAMPLES = 6
THICKNESS_MARGIN = 0.05
DEFAULTS = {"degenerate_threshold": 1e-4, "nonplanar_angle_deg": 5.0, "thickness_min": 1e-3,
            "sharp_angle_deg": 160.0, "overhang_angle_deg": 45.0}


# --------------------------------------------------------------------------- analysis core
def _world_bm(obj, evaluated: bool):
    """World-space bmesh of *obj*; faces are reversed for mirrored (negative determinant) objects so
    that normals keep pointing where they point in the viewport. Caller frees."""
    bm = T.bm_from_object(obj, evaluated=evaluated, world=True)
    if obj.matrix_world.determinant() < 0 and bm.faces:
        bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
    bm.normal_update()
    return bm


def _tables(bm):
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.verts.index_update()
    bm.edges.index_update()
    bm.faces.index_update()


def _vec(v) -> list:
    return [round(float(c), 6) for c in v]


def _edge_mid(e):
    return (e.verts[0].co + e.verts[1].co) * 0.5


def statistics(bm) -> dict:
    nf = len(bm.faces)
    closed = nf > 0 and all(e.is_manifold and e.is_contiguous for e in bm.edges) \
        and all(v.link_edges for v in bm.verts)
    out = {"verts": len(bm.verts), "edges": len(bm.edges), "faces": nf,
           "triangles": sum(len(f.verts) - 2 for f in bm.faces),
           "area": float(sum(f.calc_area() for f in bm.faces)),
           "volume": abs(float(bm.calc_volume(signed=True))) if nf else 0.0,
           "volume_reliable": bool(closed), "closed": bool(closed)}
    if bm.verts:
        co = np.array([v.co[:] for v in bm.verts], dtype=np.float64)
        lo, hi = co.min(axis=0), co.max(axis=0)
    else:
        lo = hi = np.zeros(3)
    out["bbox_min"] = _vec(lo)
    out["bbox_max"] = _vec(hi)
    out["dimensions"] = _vec(hi - lo)
    out["bbox_diagonal"] = float(np.linalg.norm(hi - lo))
    return out


def _result(name, count, elements, items, locate, max_samples, **extra) -> dict:
    """items: sorted element indices (or piece records); locate(i) -> world location."""
    head = list(items)[:max_samples]
    d = {"count": int(count), "status": SEVERITY[name] if count else "PASS", "elements": elements,
         "indices": [int(i) for i in head], "samples": [_vec(locate(i)) for i in head]}
    d.update(extra)
    return d


def _nonplanar_faces(bm, limit: float) -> list:
    """Faces with a corner whose normal deviates from the face normal by more than limit/2 (radians)."""
    bad = []
    half = limit * 0.5
    for f in bm.faces:
        if len(f.verts) < 4 or f.normal.length_squared < 1e-20:
            continue
        for lp in f.loops:
            n = lp.calc_normal()
            if n.length_squared < 1e-20:
                continue
            if n.dot(f.normal) < 0.0:
                n = -n
            if n.angle(f.normal, 0.0) > half:
                bad.append(f.index)
                break
    return bad


def _triangles(bm):
    """(points, triangle vertex indices, face index per triangle) with zero-area triangles dropped."""
    pts = [v.co.copy() for v in bm.verts]
    tris, tri_face = [], []
    for lt in bm.calc_loop_triangles():
        a, b, c = lt[0].vert.index, lt[1].vert.index, lt[2].vert.index
        if (pts[b] - pts[a]).cross(pts[c] - pts[a]).length_squared <= 1e-24:
            continue
        tris.append((a, b, c))
        tri_face.append(lt[0].face.index)
    return pts, tris, tri_face


def _self_intersections(pts, tris, tri_face, max_triangles: int, seed: int):
    if not tris:
        return set(), 0, False
    tree = BVHTree.FromPolygons(pts, tris, all_triangles=True, epsilon=INTERSECT_EPSILON)
    sampled = len(tris) > max_triangles
    if sampled:
        pick = sorted(random.Random(seed).sample(range(len(tris)), max_triangles))
        sub = BVHTree.FromPolygons(pts, [tris[i] for i in pick], all_triangles=True, epsilon=INTERSECT_EPSILON)
        raw = [(i, pick[j]) for i, j in tree.overlap(sub)]
    else:
        raw = tree.overlap(tree)
    faces, pairs = set(), set()
    for i, j in raw:
        fa, fb = tri_face[i], tri_face[j]
        if fa == fb or set(tris[i]) & set(tris[j]):     # same polygon / neighbours sharing a vertex
            continue
        pairs.add((fa, fb) if fa < fb else (fb, fa))
        faces.add(fa)
        faces.add(fb)
    return faces, len(pairs), sampled


def _thin_faces(pts, tris, tri_face, thickness: float, max_triangles: int, seed: int, check_cancel=None):
    """Ray casts from just below the surface along the inward normal; a hit closer than *thickness*
    flags the source face and the face that was hit. Returns (faces, min distance, sampled)."""
    if not tris or thickness <= 0.0:
        return set(), None, False
    tree = BVHTree.FromPolygons(pts, tris, all_triangles=True, epsilon=0.0)
    order = list(range(len(tris)))
    sampled = len(tris) > max_triangles
    if sampled:
        order = sorted(random.Random(seed).sample(order, max_triangles))
    rng = np.random.RandomState(seed & 0x7FFFFFFF)
    uv = rng.random_sample((len(order), THICKNESS_SAMPLES, 2))
    fold = uv.sum(axis=2) > 1.0
    uv[fold] = 1.0 - uv[fold]
    # shrink towards the centroid: samples keep a margin from the triangle border
    uv = (uv - 1.0 / 3.0) * (1.0 - THICKNESS_MARGIN) + 1.0 / 3.0
    skin = max(1e-7, min(1e-4, thickness * 0.1))
    faces = set()
    dmin = None
    for n, ti in enumerate(order):
        if check_cancel and n % 20000 == 0:
            check_cancel()
        a, b, c = (pts[i] for i in tris[ti])
        ab, ac = b - a, c - a
        nrm = ab.cross(ac)
        nrm.normalize()
        inward = -nrm
        for u, v in uv[n]:
            p = a + ab * float(u) + ac * float(v)
            loc, _n, idx, dist = tree.ray_cast(p + inward * skin, inward, thickness)
            if idx is None or idx == ti:
                continue
            d = dist + skin
            if d < thickness:
                faces.add(tri_face[ti])
                faces.add(tri_face[idx])
                dmin = d if dmin is None else min(dmin, d)
    return faces, dmin, sampled


def _pieces(bm) -> list:
    """Connected components (vertex/edge connectivity, loose vertices included) with size metrics."""
    uf = T._UF(len(bm.verts))
    for e in bm.edges:
        uf.union(e.verts[0].index, e.verts[1].index)
    comp: dict[int, dict] = {}
    for v in bm.verts:
        r = uf.find(v.index)
        c = comp.get(r)
        if c is None:
            c = comp[r] = {"verts": 0, "faces": 0, "area": 0.0, "lo": v.co.copy(), "hi": v.co.copy()}
        c["verts"] += 1
        for k in range(3):
            if v.co[k] < c["lo"][k]:
                c["lo"][k] = v.co[k]
            if v.co[k] > c["hi"][k]:
                c["hi"][k] = v.co[k]
    for f in bm.faces:
        c = comp[uf.find(f.verts[0].index)]
        c["faces"] += 1
        c["area"] += f.calc_area()
    out = []
    for c in comp.values():
        d = c["hi"] - c["lo"]
        out.append({"verts": c["verts"], "faces": c["faces"], "area": float(c["area"]),
                    "volume": float(d.x * d.y * d.z), "diagonal": float(d.length),
                    "center": (c["lo"] + c["hi"]) * 0.5})
    return out


def analyze_bmesh(bm, *, checks=CHECKS, th: dict | None = None, max_samples: int = 10,
                  max_triangles: int = 200_000, seed: int = 0, check_cancel=None) -> tuple[dict, dict]:
    """Run *checks* on a WORLD-space bmesh. Returns (statistics, {check: result})."""
    th = {**DEFAULTS, **{k: v for k, v in (th or {}).items() if v is not None}}
    _tables(bm)
    bm.normal_update()
    stats = statistics(bm)
    out: dict[str, dict] = {}
    want = set(checks)
    cancel = check_cancel or (lambda: None)

    if "non_manifold" in want:
        bad = [e.index for e in bm.edges if not e.is_manifold]
        out["non_manifold"] = _result(
            "non_manifold", len(bad), "edges", bad, lambda i: _edge_mid(bm.edges[i]), max_samples,
            boundary_edges=sum(1 for e in bm.edges if e.is_boundary),
            wire_edges=sum(1 for e in bm.edges if e.is_wire),
            multi_face_edges=sum(1 for e in bm.edges if len(e.link_faces) > 2),
            rule="edge is not shared by exactly two faces")
    if "non_contiguous" in want:
        bad = [e.index for e in bm.edges if e.is_manifold and not e.is_contiguous]
        out["non_contiguous"] = _result(
            "non_contiguous", len(bad), "edges", bad, lambda i: _edge_mid(bm.edges[i]), max_samples,
            rule="two-face edge whose faces have opposite winding (inconsistent normals)")
    tri_cache = None
    if want & {"self_intersection", "thickness"}:
        tri_cache = _triangles(bm)
    if "self_intersection" in want:
        cancel()
        faces, pairs, sampled = _self_intersections(*tri_cache, max_triangles, seed)
        bad = sorted(faces)
        out["self_intersection"] = _result(
            "self_intersection", len(bad), "faces", bad, lambda i: bm.faces[i].calc_center_median(),
            max_samples, face_pairs=pairs, sampled=sampled, epsilon=INTERSECT_EPSILON,
            rule="faces whose triangles overlap another face that shares no vertex with them")
    if "degenerate" in want:
        t = float(th["degenerate_threshold"])
        zf = [f.index for f in bm.faces if f.calc_area() <= t * t]
        ze = [e.index for e in bm.edges if e.calc_length() <= t]
        locs = [("f", i) for i in zf] + [("e", i) for i in ze]
        head = locs[:max_samples]
        out["degenerate"] = {
            "count": len(zf) + len(ze), "status": SEVERITY["degenerate"] if locs else "PASS",
            "elements": "faces+edges", "zero_faces": len(zf), "zero_edges": len(ze),
            "face_indices": zf[:max_samples], "edge_indices": ze[:max_samples],
            "samples": [_vec(bm.faces[i].calc_center_median() if k == "f" else _edge_mid(bm.edges[i]))
                        for k, i in head],
            "threshold": {"degenerate_threshold": t},
            "rule": "face area <= threshold^2 or edge length <= threshold (meters)"}
    if "non_planar" in want:
        bad = _nonplanar_faces(bm, math.radians(th["nonplanar_angle_deg"]))
        out["non_planar"] = _result(
            "non_planar", len(bad), "faces", bad, lambda i: bm.faces[i].calc_center_median(), max_samples,
            threshold={"nonplanar_angle_deg": th["nonplanar_angle_deg"]},
            rule="quad/n-gon with a corner where 2 x angle(corner normal, face normal) > threshold")
    if "thickness" in want:
        cancel()
        faces, dmin, sampled = _thin_faces(*tri_cache, float(th["thickness_min"]), max_triangles, seed, check_cancel)
        bad = sorted(faces)
        out["thickness"] = _result(
            "thickness", len(bad), "faces", bad, lambda i: bm.faces[i].calc_center_median(), max_samples,
            threshold={"thickness_min": th["thickness_min"]}, min_thickness=dmin, sampled=sampled,
            samples_per_triangle=THICKNESS_SAMPLES,
            rule="inward ray from the surface hits another face closer than thickness_min "
                 "(source and hit face are both counted)")
    if "sharp" in want:
        lim = math.radians(th["sharp_angle_deg"])
        bad = [e.index for e in bm.edges
               if e.is_manifold and len(e.link_faces) == 2 and e.calc_face_angle_signed(0.0) > lim]
        out["sharp"] = _result(
            "sharp", len(bad), "edges", bad, lambda i: _edge_mid(bm.edges[i]), max_samples,
            threshold={"sharp_angle_deg": th["sharp_angle_deg"]},
            rule="convex two-face edge whose angle between face normals > threshold (0 = flat, 180 = knife edge)")
    if "overhang" in want:
        d = Vector(th.get("support_direction") or (0.0, 0.0, -1.0))
        if d.length < 1e-12:
            raise OperationError("support_direction must be a non-zero vector", "invalid_params")
        d.normalize()
        lim = math.radians(90.0 - th["overhang_angle_deg"])
        base = set()
        if th.get("ignore_base", True) and bm.verts:
            h = [-v.co.dot(d) for v in bm.verts]            # height above the build plate
            tol = 1e-6 * stats["bbox_diagonal"] + 1e-9
            floor = min(h) + tol
            base = {f.index for f in bm.faces if all(h[v.index] <= floor for v in f.verts)}
        bad = [f.index for f in bm.faces
               if f.index not in base and f.normal.length_squared > 1e-20 and f.normal.angle(d) < lim]
        out["overhang"] = _result(
            "overhang", len(bad), "faces", bad, lambda i: bm.faces[i].calc_center_median(), max_samples,
            threshold={"overhang_angle_deg": th["overhang_angle_deg"]}, support_direction=_vec(d),
            base_faces_ignored=len(base), area=float(sum(bm.faces[i].calc_area() for i in bad)),
            rule="angle(face normal, support_direction) < 90 - overhang_angle_deg; faces lying on the "
                 "build plate (lowest plane along support_direction) are ignored unless ignore_base=false")
    if "small_pieces" in want:
        mode = th.get("small_piece_mode") or "volume"
        limit = th.get("small_piece_threshold")
        limit = SMALL_PIECE_DEFAULT[mode] if limit is None else float(limit)
        pieces = _pieces(bm)
        small = [p for p in pieces if p[mode] < limit] if len(pieces) > 1 else []
        head = small[:max_samples]
        out["small_pieces"] = {
            "count": len(small), "status": SEVERITY["small_pieces"] if small else "PASS",
            "elements": "pieces", "total_pieces": len(pieces),
            "samples": [_vec(p["center"]) for p in head],
            "pieces": [{"verts": p["verts"], "faces": p["faces"], "size": p[mode]} for p in head],
            "threshold": {"small_piece_mode": mode, "small_piece_threshold": limit,
                          "unit": SMALL_PIECE_UNIT[mode]},
            "rule": "connected piece (of a mesh with 2+ pieces) whose size is below the threshold"}
    return stats, out


def analyze_object(obj, *, evaluated: bool = True, **kw) -> tuple[dict, dict]:
    bm = _world_bm(obj, evaluated)
    try:
        return analyze_bmesh(bm, **kw)
    finally:
        bm.free()


def _worst(checks: dict) -> str:
    return max((c["status"] for c in checks.values()), key=lambda s: _RANK[s], default="PASS")


def _counts(obj, checks=("non_manifold", "non_contiguous", "degenerate", "self_intersection"), **kw) -> dict:
    """Compact before/after record used by the cleanup operations."""
    stats, res = analyze_object(obj, checks=checks, max_samples=0, **kw)
    d = {k: stats[k] for k in ("verts", "edges", "faces", "triangles", "area", "volume", "closed")}
    d.update({k: v["count"] for k, v in res.items()})
    return d


def _delta(before: dict, after: dict) -> dict:
    return {k: after[k] - before[k] for k in ("verts", "edges", "faces", "triangles")}


_THRESHOLDS = {
    "type": "object", "additionalProperties": False,
    "description": "Per-check limits; all lengths in METERS (world space), angles in DEGREES.",
    "properties": {
        "degenerate_threshold": {"type": "number", "minimum": 0, "maximum": 0.2, "default": 1e-4,
                                 "description": "degenerate: edge length <= t or face area <= t^2. "
                                                "Default 1e-4 m (0.01 cm)."},
        "nonplanar_angle_deg": {"type": "number", "minimum": 0, "maximum": 180, "default": 5.0,
                                "description": "non_planar: max 2 x angle(corner normal, face normal)."},
        "thickness_min": {"type": "number", "minimum": 0, "maximum": 10, "default": 1e-3,
                          "description": "thickness: minimum wall thickness. Default 0.001 m (1 mm)."},
        "sharp_angle_deg": {"type": "number", "minimum": 0, "maximum": 180, "default": 160.0,
                            "description": "sharp: signed angle between the two face normals of an edge."},
        "overhang_angle_deg": {"type": "number", "minimum": 0, "maximum": 90, "default": 45.0,
                               "description": "overhang: faces steeper than this (measured from the support "
                                              "direction's perpendicular) need support."},
        "support_direction": dict(VEC3, description="overhang: direction towards the build plate (world). "
                                                    "Default [0,0,-1]."),
        "ignore_base": {"type": "boolean", "default": True,
                        "description": "overhang: do not count faces resting on the build plate."},
        "small_piece_mode": {"type": "string", "enum": ["volume", "area", "diagonal"], "default": "volume",
                             "description": "small_pieces size metric: bounding-box volume (m3), surface area "
                                            "(m2) or bounding-box diagonal (m)."},
        "small_piece_threshold": {"type": "number", "minimum": 0,
                                  "description": "small_pieces: size below which a piece is small. Default per "
                                                 "mode: 1e-6 m3 (1 cm3) / 1e-4 m2 (1 cm2) / 0.01 m."},
    }}


@operation(name="analyze.mesh", category="printcheck",
           summary="3D-print analysis: volume/area/bbox statistics and manifold, normals, self-intersection, "
                   "degenerate, non-planar, thickness, sharp, overhang and small-piece checks with verdicts",
           params={
               "object": OBJ_REF,
               "objects": {"type": "array", "items": OBJ_REF, "maxItems": 256,
                           "description": "Several meshes; each gets its own report."},
               "checks": {"type": "array", "items": {"type": "string", "enum": list(CHECKS)}, "uniqueItems": True,
                          "description": "Subset of checks to run. Default: all."},
               "thresholds": _THRESHOLDS,
               "evaluated": {"type": "boolean", "default": True,
                             "description": "Analyze the mesh with modifiers applied (what would be printed)."},
               "max_samples": {"type": "integer", "minimum": 0, "maximum": 1000, "default": 10,
                               "description": "Max sample locations / element indices per check."},
               "max_triangles": {"type": "integer", "minimum": 100, "default": 200_000,
                                 "description": "Above this triangle count self_intersection and thickness test a "
                                                "seeded random subset and set sampled=true."},
           },
           side_effects="none (read-only; no temporary objects)", units="meters, m2, m3 (world space); degrees",
           limitations="Status per check: FAIL for non_manifold, non_contiguous, self_intersection, degenerate, "
                       "thickness; WARN for non_planar, sharp, overhang, small_pieces; overall status is the worst. "
                       "volume is |signed volume| and only reliable when statistics.closed is true. "
                       "self_intersection ignores face pairs sharing a vertex index and uses epsilon 1e-5 m, so "
                       "unwelded coincident seams are reported too. thickness is a seeded sampling (6 rays per "
                       "triangle): thin spots smaller than the sampling can be missed, and a sharp wedge is "
                       "reported as thin near its edge. small_pieces 'volume' is the bounding-box volume (0 for "
                       "axis-aligned flat pieces) and a mesh with a single piece is never reported. Indices refer "
                       "to the evaluated mesh (or base mesh with evaluated=false). Not checked here: UVs, poles, "
                       "duplicates (topology.inspect / quality.validate).",
           examples=[{"object": "Part"},
                     {"object": "Part", "checks": ["thickness", "overhang"],
                      "thresholds": {"thickness_min": 0.0012, "overhang_angle_deg": 50}}],
           mutates=False)
def analyze_mesh(ctx, p):
    objs = T._object_list(ctx, p)
    checks = tuple(c for c in CHECKS if c in (p.get("checks") or CHECKS))
    reports = []
    for i, obj in enumerate(objs):
        ctx.check_cancel()
        ctx.progress(i / len(objs), f"analyze {obj.name}")
        stats, res = analyze_object(obj, evaluated=p["evaluated"], checks=checks, th=p.get("thresholds"),
                                    max_samples=p["max_samples"], max_triangles=p["max_triangles"],
                                    seed=ctx.seed, check_cancel=ctx.check_cancel)
        status = _worst(res)
        if not stats["closed"] and stats["faces"]:
            ctx.warn(f"'{obj.name}' is not a closed solid: volume {stats['volume']:.6g} m3 is not reliable")
        reports.append({"object": obj.name, "uuid": ids.ensure_uuid(obj), "statistics": stats, "checks": res,
                        "status": status, "failed": [k for k, v in res.items() if v["status"] == "FAIL"],
                        "warned": [k for k, v in res.items() if v["status"] == "WARN"]})
    out = {"reports": reports, "status": max((r["status"] for r in reports), key=lambda s: _RANK[s]),
           "passed": all(r["status"] != "FAIL" for r in reports), "checks_run": list(checks)}
    if len(reports) == 1:
        out["statistics"] = reports[0]["statistics"]
        out["checks"] = reports[0]["checks"]
    return out


# --------------------------------------------------------------------------- cleanup
def _local_dist(obj, world_dist: float) -> float:
    s = T._mean_scale(obj)
    return world_dist / s if s > 1e-12 else world_dist


def _edit_mesh(obj, fn):
    """Run fn(bm) on the object's base mesh and write it back. fn may raise before anything is written."""
    T.require_object_mode(obj)
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        r = fn(bm)
        bm.to_mesh(obj.data)
    finally:
        bm.free()
    obj.data.update()
    ids.bump(obj)
    return r


def _delete_loose(bm) -> dict:
    faces = [f for f in bm.faces if all(len(e.link_faces) == 1 for e in f.edges)]
    if faces:
        bmesh.ops.delete(bm, geom=faces, context="FACES")
    edges = [e for e in bm.edges if not e.link_faces]
    if edges:
        bmesh.ops.delete(bm, geom=edges, context="EDGES")
    verts = [v for v in bm.verts if not v.link_edges]
    if verts:
        bmesh.ops.delete(bm, geom=verts, context="VERTS")
    return {"loose_faces": len(faces), "loose_edges": len(edges), "loose_verts": len(verts)}


def make_manifold_bmesh(bm, *, merge_distance: float, fill_holes: bool, max_hole_sides: int,
                        delete_interior: bool, check_cancel=None) -> dict:
    ch = {"deleted": _delete_loose(bm)}
    interior = [f for f in bm.faces if all(len(e.link_faces) > 2 for e in f.edges)] if delete_interior else []
    if interior:
        bmesh.ops.delete(bm, geom=interior, context="FACES")
    ch["interior_faces_deleted"] = len(interior)
    nv = len(bm.verts)
    if merge_distance > 0 and bm.verts:
        bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=merge_distance)
    ch["verts_merged"] = nv - len(bm.verts)
    filled = removed = rounds = 0
    if fill_holes:
        seen = set()
        while any(not v.is_manifold or v.is_boundary for v in bm.verts):
            state = (len(bm.verts), len(bm.edges), len(bm.faces))
            if state in seen:
                break
            seen.add(state)
            if check_cancel:
                check_cancel()
            rounds += 1
            nf = len(bm.faces)
            boundary = [e for e in bm.edges if e.is_boundary]
            if boundary:
                bmesh.ops.holes_fill(bm, edges=boundary, sides=max_hole_sides)
            filled += len(bm.faces) - nf
            bad = [v for v in bm.verts if not v.is_manifold]
            if bad:
                removed += len(bad)
                bmesh.ops.delete(bm, geom=bad, context="VERTS")
    ch.update(holes_filled=filled, non_manifold_verts_deleted=removed, fill_rounds=rounds)
    ch["faces_flipped"] = T.orient_shells_outward(bm) if bm.faces else 0
    return ch


@operation(name="cleanup.make_manifold", category="printcheck",
           summary="Make a mesh a printable solid: delete loose -> delete interior faces -> merge by distance "
                   "-> fill holes (deleting non-manifold leftovers) -> normals outward; before/after counts",
           params={
               "object": OBJ_REF,
               "merge_distance": {"type": "number", "minimum": 0, "default": 1e-4,
                                  "description": "Weld distance in meters (converted to local space with the "
                                                 "object's mean scale). 0 = no merge."},
               "fill_holes": {"type": "boolean", "default": True,
                              "description": "Fill boundary loops and delete non-manifold vertices until the mesh "
                                             "stops changing. false: skip that whole step."},
               "max_hole_sides": {"type": "integer", "minimum": 0, "default": 0,
                                  "description": "Largest hole (boundary edges) to fill; 0 = any size."},
               "delete_interior": {"type": "boolean", "default": True,
                                   "description": "Delete faces whose every edge is shared by 3+ faces "
                                                  "(partitions inside a solid)."},
           },
           required=["object"], side_effects="modifies mesh data of the object (inside the transaction: any "
                                             "failure rolls the scene back)",
           units="meters",
           limitations="Heuristic and destructive: the fill step deletes every non-manifold vertex (wire, bow-tie, "
                       "3+ face edges), which can remove large regions that are then capped by a flat n-gon - "
                       "compare before/after and volume. Interior faces are detected by the 'all edges shared by "
                       "3+ faces' rule only. A filled hole is one n-gon without UVs; custom normals and UV seams "
                       "near edits are not preserved. Self-intersections are not resolved (reported in after). "
                       "Fails with empty_result (nothing written) if no faces would remain.",
           examples=[{"object": "Scan"}, {"object": "Scan", "merge_distance": 0.0005, "max_hole_sides": 32}],
           mutates=True)
def make_manifold(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    T.require_object_mode(obj)
    before = _counts(obj, seed=ctx.seed)

    def work(bm):
        ch = make_manifold_bmesh(bm, merge_distance=_local_dist(obj, p["merge_distance"]),
                                 fill_holes=p["fill_holes"], max_hole_sides=p["max_hole_sides"],
                                 delete_interior=p["delete_interior"], check_cancel=ctx.check_cancel)
        if not bm.faces:
            raise OperationError(f"make_manifold would delete all geometry of '{obj.name}' (only loose or "
                                 "non-manifold parts); nothing was changed", "empty_result", ch)
        return ch

    changes = _edit_mesh(obj, work)
    after = _counts(obj, seed=ctx.seed)
    if after["non_manifold"]:
        ctx.warn(f"{after['non_manifold']} non-manifold edges remain"
                 + ("" if p["fill_holes"] and not p["max_hole_sides"] else " (hole filling was limited or off)"))
    if after["self_intersection"]:
        ctx.warn(f"{after['self_intersection']} self-intersecting faces remain (not repaired here)")
    if changes["non_manifold_verts_deleted"]:
        ctx.warn(f"{changes['non_manifold_verts_deleted']} non-manifold vertices were deleted with their faces; "
                 "check the shape (render / volume before vs after)")
    return {"objects": [ctx.describe(obj)], "changes": changes, "before": before, "after": after,
            "delta": _delta(before, after),
            "is_manifold": after["non_manifold"] == 0 and after["non_contiguous"] == 0 and after["faces"] > 0}


@operation(name="cleanup.degenerate", category="printcheck",
           summary="Dissolve zero-length edges and zero-area faces below a threshold; before/after counts",
           params={"object": OBJ_REF,
                   "threshold": {"type": "number", "minimum": 0, "maximum": 0.2, "default": 1e-4,
                                 "description": "Meters (converted to local space with the mean scale); same "
                                                "meaning as analyze.mesh thresholds.degenerate_threshold."}},
           required=["object"], side_effects="modifies mesh data of the object", units="meters",
           limitations="Collapses short edges and removes the faces that become degenerate, so neighbouring "
                       "faces can gain or lose a vertex; UVs at collapsed vertices are merged. Counts before/"
                       "after are measured in world space on the evaluated mesh.",
           examples=[{"object": "Scan"}, {"object": "Scan", "threshold": 0.0005}], mutates=True)
def cleanup_degenerate(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    T.require_object_mode(obj)
    th = {"degenerate_threshold": p["threshold"]}
    before = _counts(obj, checks=("degenerate", "non_manifold"), th=th)
    _edit_mesh(obj, lambda bm: bmesh.ops.dissolve_degenerate(bm, dist=_local_dist(obj, p["threshold"]),
                                                             edges=list(bm.edges)))
    after = _counts(obj, checks=("degenerate", "non_manifold"), th=th)
    if after["degenerate"]:
        ctx.warn(f"{after['degenerate']} degenerate elements remain")
    return {"objects": [ctx.describe(obj)], "before": before, "after": after, "delta": _delta(before, after),
            "threshold": p["threshold"]}


@operation(name="cleanup.distorted", category="printcheck",
           summary="Triangulate non-planar (distorted) quads/n-gons above an angle; before/after counts",
           params={"object": OBJ_REF,
                   # TODO(assumption): the reference spec gives no default for this operator; the analyze
                   # non_planar default (5 deg) is used so that the cleanup fixes exactly what the check reports.
                   "angle_deg": {"type": "number", "minimum": 0, "maximum": 180, "default": 5.0,
                                 "description": "Degrees; same measure as analyze.mesh non_planar "
                                                "(2 x angle between a corner normal and the face normal)."}},
           required=["object"], side_effects="modifies mesh data of the object", units="degrees",
           limitations="Only splits the offending faces into triangles (BEAUTY method); it does not flatten "
                       "them, and all-quad topology is lost on those faces. The measure is evaluated on the base "
                       "mesh in local space (non-uniform object scale changes the angles seen in world space).",
           examples=[{"object": "Hull"}, {"object": "Hull", "angle_deg": 15}], mutates=True)
def cleanup_distorted(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    T.require_object_mode(obj)
    th = {"nonplanar_angle_deg": p["angle_deg"]}
    before = _counts(obj, checks=("non_planar",), th=th, evaluated=False)

    def work(bm):
        _tables(bm)
        bm.normal_update()
        faces = [bm.faces[i] for i in _nonplanar_faces(bm, math.radians(p["angle_deg"]))]
        if faces:
            bmesh.ops.triangulate(bm, faces=faces, quad_method="BEAUTY", ngon_method="BEAUTY")
        return len(faces)

    n = _edit_mesh(obj, work)
    after = _counts(obj, checks=("non_planar",), th=th, evaluated=False)
    return {"objects": [ctx.describe(obj)], "faces_triangulated": n, "before": before, "after": after,
            "delta": _delta(before, after), "angle_deg": p["angle_deg"]}


# --------------------------------------------------------------------------- hollow
MAX_VOXELS_PER_AXIS = 1024


def openvdb_module():
    """The OpenVDB python module shipped with Blender (``openvdb`` since 4.4, ``pyopenvdb`` before) or None."""
    for name in ("openvdb", "pyopenvdb"):
        try:
            mod = __import__(name)
        except Exception:  # noqa: BLE001 - missing module or broken binary both mean 'not available'
            continue
        if hasattr(getattr(mod, "FloatGrid", None), "createLevelSetFromPolygons"):
            return mod
    return None


def _baked_bm(obj):
    """Evaluated mesh with rotation/scale applied, origin kept at the object's world location."""
    bm = _world_bm(obj, True)
    bmesh.ops.translate(bm, verts=list(bm.verts), vec=-obj.matrix_world.translation)
    return bm


def _offset_openvdb(vdb, bm, signed_offset: float, voxel: float) -> tuple[np.ndarray, np.ndarray]:
    """Iso-surface of the mesh's signed distance field at *signed_offset* (negative = inside)."""
    tri = bm.copy()
    try:
        bmesh.ops.triangulate(tri, faces=list(tri.faces))
        tri.verts.index_update()
        pts = np.array([v.co[:] for v in tri.verts], dtype=np.float32)
        idx = np.array([[v.index for v in f.verts] for f in tri.faces], dtype=np.uint32)
    finally:
        tri.free()
    half = float(max(3, math.ceil(abs(signed_offset) / voxel) + 2))
    xf = vdb.createLinearTransform(voxel)
    try:
        grid = vdb.FloatGrid.createLevelSetFromPolygons(pts, triangles=idx, transform=xf, halfWidth=half)
    except TypeError:
        grid = vdb.FloatGrid.createLevelSetFromPolygons(pts, triangles=idx, transform=xf,
                                                        exBandWidth=half, inBandWidth=half)
    verts, quads = grid.convertToQuads(isovalue=float(signed_offset))
    return np.asarray(verts, dtype=np.float64), np.asarray(quads, dtype=np.int64)


def _evaluated_copy(obj, name: str):
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    ev = obj.evaluated_get(dg)
    if not ev.is_evaluated:
        raise OperationError("temporary object was not evaluated (MESHFORGE collection excluded from the view "
                             "layer?)", "not_evaluated")
    me = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=False, depsgraph=dg)
    me.name = name
    return me


def _offset_modifiers(bm, offset: float, inside: bool, voxel: float):
    """Offset surface without the OpenVDB python module, from Blender's own modifiers.

    # TODO(assumption): used only when ``openvdb`` / ``pyopenvdb`` cannot be imported (or method='modifiers').
    # inside : Mesh to Volume (fog density rises linearly from 0 at the surface to 1 at interior_band_width
    #          = offset + 2 voxels) + Volume to Mesh at threshold offset / band -> the surface at depth =
    #          offset. Blender normalises the fog by the deepest interior distance when the part is shallower
    #          than the band, which would put the iso-surface at the wrong depth; the depth of the result is
    #          therefore measured against the source and a too shallow surface is rejected (empty result).
    # outside: Solidify (even thickness, outwards) + voxel Remesh -> outer skin of the thickened solid.
    #          Convex edges stay mitred (sharp) instead of rounded like a true distance offset, so the wall
    #          is thicker than `offset` at corners, never thinner.
    Returns (verts Nx3, polygons) in the bmesh's space.
    """
    col = ids.managed_collection()
    src_me = bpy.data.meshes.new("mf_tmp_hollow_src")
    made_objs, made_data, result = [], [(bpy.data.meshes, src_me)], None
    try:
        bm.to_mesh(src_me)
        src = bpy.data.objects.new("mf_tmp_hollow_src", src_me)
        made_objs.append(src)
        col.objects.link(src)
        if inside:
            vol_data = bpy.data.volumes.new("mf_tmp_hollow_vol")
            made_data.append((bpy.data.volumes, vol_data))
            vol = bpy.data.objects.new("mf_tmp_hollow_vol", vol_data)
            made_objs.append(vol)
            col.objects.link(vol)
            m = vol.modifiers.new("mf_m2v", "MESH_TO_VOLUME")
            m.object = src
            m.resolution_mode = "VOXEL_SIZE"
            m.voxel_size = voxel
            band = offset + 2.0 * voxel
            m.interior_band_width = band
            m.density = 1.0
            out_me = bpy.data.meshes.new("mf_tmp_hollow_iso")
            made_data.append((bpy.data.meshes, out_me))
            out = bpy.data.objects.new("mf_tmp_hollow_iso", out_me)
            made_objs.append(out)
            col.objects.link(out)
            v = out.modifiers.new("mf_v2m", "VOLUME_TO_MESH")
            v.object = vol
            v.resolution_mode = "GRID"
            v.threshold = offset / band
            v.adaptivity = 0.0
            result = _evaluated_copy(out, "mf_tmp_hollow_result")
        else:
            s = src.modifiers.new("mf_thicken", "SOLIDIFY")
            s.thickness = offset
            s.offset = 1.0
            s.use_even_offset = True
            s.use_quality_normals = True
            s.use_rim = False
            r = src.modifiers.new("mf_voxel", "REMESH")
            r.mode = "VOXEL"
            r.voxel_size = voxel
            r.adaptivity = 0.0
            r.use_smooth_shade = False
            result = _evaluated_copy(src, "mf_tmp_hollow_result")
        made_data.append((bpy.data.meshes, result))
        tmp = bmesh.new()
        try:
            tmp.from_mesh(result)
            tmp.verts.index_update()
            verts = np.array([v.co[:] for v in tmp.verts], dtype=np.float64).reshape(-1, 3)
            polys = [[v.index for v in f.verts] for f in tmp.faces]
        finally:
            tmp.free()
        if inside and len(verts):
            tree = BVHTree.FromBMesh(bm)
            depth = np.array([tree.find_nearest(Vector(c))[3] for c in verts[:: max(1, len(verts) // 2000)]])
            if float(np.median(depth)) < offset - voxel:
                verts, polys = np.zeros((0, 3)), []
    finally:
        for o in made_objs:
            bpy.data.objects.remove(o)
        for coll, d in made_data:
            if d.users == 0:
                coll.remove(d)
    return verts, polys


def _add_polys(bm, verts, polys, *, outward: bool) -> int:
    """Append an offset surface to *bm* as closed shells oriented outward (or inward for a cavity)."""
    shell = bmesh.new()
    try:
        bvs = [shell.verts.new(Vector(v)) for v in verts]
        for q in polys:
            try:
                shell.faces.new([bvs[int(i)] for i in q])
            except ValueError:      # duplicate / degenerate polygon from the iso-surface extraction
                continue
        T.orient_shells_outward(shell)
        if not outward and shell.faces:
            bmesh.ops.reverse_faces(shell, faces=list(shell.faces))
        me = bpy.data.meshes.new("mf_tmp_hollow_shell")
        try:
            shell.to_mesh(me)
            n = len(shell.faces)
            bm.from_mesh(me)
        finally:
            bpy.data.meshes.remove(me)
    finally:
        shell.free()
    return n


@operation(name="edit.hollow", category="printcheck",
           summary="Hollow a closed mesh: offset surface (inside or outside) by a wall thickness, as a hollow "
                   "solid (original + offset shell) or the offset shell alone",
           params={
               "object": OBJ_REF,
               "offset": {"type": "number", "exclusiveMinimum": 0, "maximum": 10,
                          "description": "Wall thickness / offset distance in meters."},
               "direction": {"type": "string", "enum": ["inside", "outside"], "default": "inside",
                             "description": "inside: cavity surface offset inwards (outer size kept). outside: "
                                            "new outer skin offset outwards (the original becomes the cavity)."},
               "voxel_size": {"type": "number", "minimum": 1e-4,
                              "description": "Voxel edge in meters. Default: max(offset / 3, largest dimension / "
                                             "256). The offset surface is accurate to about one voxel."},
               "keep_original": {"type": "boolean", "default": True,
                                 "description": "true: result is a new object '<name>_hollow' / '<name>_offset' and "
                                                "the source is untouched. false: the source object's mesh is "
                                                "replaced by the result (modifiers removed, rotation/scale baked)."},
               "output": {"type": "string", "enum": ["hollow", "shell"], "default": "hollow",
                          "description": "hollow: closed solid with a cavity (source surface + offset shell, "
                                         "normals consistent). shell: only the offset surface (cavity shells "
                                         "face inwards)."},
               "method": {"type": "string", "enum": ["auto", "openvdb", "modifiers"], "default": "auto",
                          "description": "openvdb: level set from Blender's bundled OpenVDB python module. "
                                         "modifiers: pure-bpy fallback (inside: Mesh to Volume + Volume to "
                                         "Mesh; outside: Solidify + voxel Remesh). auto: openvdb when "
                                         "importable, else modifiers."},
           },
           required=["object", "offset"],
           side_effects="creates one mesh object (keep_original=true) or replaces the object's mesh data",
           units="meters (world space)",
           limitations="The source must be a closed, consistently oriented manifold (fails with not_closed "
                       "otherwise; run cleanup.make_manifold). Works on the evaluated mesh; the result has "
                       "rotation/scale baked and its origin at the source's world location. The offset surface "
                       "is a uniform voxel quad mesh without UVs or materials on the new shell; features smaller "
                       "than a voxel are lost. An inside offset larger than half the local thickness leaves no "
                       "cavity there, and none at all fails with empty_offset. No drain holes are made. "
                       "method=modifiers with direction=outside keeps convex edges mitred instead of rounded. Grids above "
                       "1024 voxels per axis are refused.",
           examples=[{"object": "Statue", "offset": 0.002},
                     {"object": "Statue", "offset": 0.003, "direction": "outside", "output": "shell",
                      "voxel_size": 0.001}],
           mutates=True)
def hollow(ctx, p):
    keep = p["keep_original"]
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=not keep)
    T.require_object_mode(obj)
    offset, inside = float(p["offset"]), p["direction"] == "inside"
    vdb = openvdb_module() if p["method"] in ("auto", "openvdb") else None
    if p["method"] == "openvdb" and vdb is None:
        raise OperationError("the OpenVDB python module (openvdb / pyopenvdb) is not importable in this Blender; "
                             "use method='modifiers' or 'auto'", "openvdb_unavailable")
    bm = _baked_bm(obj)
    try:
        stats = statistics(bm)
        if not stats["closed"]:
            _tables(bm)
            nm = sum(1 for e in bm.edges if not e.is_manifold)
            nc = sum(1 for e in bm.edges if e.is_manifold and not e.is_contiguous)
            raise OperationError(f"'{obj.name}' is not a closed solid ({nm} non-manifold edges, {nc} edges with "
                                 "inconsistent normals); hollowing needs a watertight mesh - run "
                                 "cleanup.make_manifold first", "not_closed",
                                 {"non_manifold_edges": nm, "non_contiguous_edges": nc})
        longest = max(stats["dimensions"]) + (0.0 if inside else 2.0 * offset)
        voxel = float(p.get("voxel_size") or max(offset / 3.0, longest / 256.0, 1e-4))
        if longest / voxel > MAX_VOXELS_PER_AXIS:
            raise OperationError(f"voxel_size {voxel:g} m gives {longest / voxel:.0f} voxels along the longest "
                                 f"axis (limit {MAX_VOXELS_PER_AXIS}); use voxel_size >= "
                                 f"{longest / MAX_VOXELS_PER_AXIS:.6g}", "voxel_size_too_small")
        if voxel > offset:
            ctx.warn(f"voxel_size {voxel:g} m is larger than the offset {offset:g} m: wall thickness error can "
                     "reach one voxel")
        ctx.check_cancel()
        ctx.progress(0.2, "offset surface")
        if vdb is not None:
            verts, polys = _offset_openvdb(vdb, bm, -offset if inside else offset, voxel)
            method = "openvdb"
        else:
            verts, polys = _offset_modifiers(bm, offset, inside, voxel)
            method = "modifiers"
        if len(polys) == 0:
            raise OperationError(f"offset of {offset:g} m {p['direction']} '{obj.name}' produced no surface "
                                 "(offset larger than half the part thickness, or voxel_size too coarse)",
                                 "empty_offset")
        ctx.progress(0.7, "build mesh")
        T.orient_shells_outward(bm)
        if p["output"] == "shell":
            bm.clear()
            n_shell = _add_polys(bm, verts, polys, outward=not inside)
        else:
            if not inside:      # the source surface becomes the cavity wall
                bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
            n_shell = _add_polys(bm, verts, polys, outward=not inside)
        lo, hi = verts.min(axis=0), verts.max(axis=0)
        origin = obj.matrix_world.translation.copy()
        suffix = "_hollow" if p["output"] == "hollow" else "_offset"
        me = bpy.data.meshes.new(obj.name + suffix)
        bm.to_mesh(me)
        for m in obj.data.materials:
            me.materials.append(m)
    finally:
        bm.free()
    if keep:
        col = obj.users_collection[0] if ids.is_managed(obj) and obj.users_collection else None
        res = ctx.new_object(obj.name + suffix, me, col)
        res.matrix_world = Matrix.Translation(origin)
    else:
        res = obj
        res.modifiers.clear()
        T._swap_mesh(res, me)
        res.matrix_world = Matrix.Translation(origin)
        ids.bump(res)
    bpy.context.view_layer.update()
    out_stats, checks = analyze_object(res, evaluated=False, checks=("non_manifold", "non_contiguous"),
                                       max_samples=0)
    if checks["non_manifold"]["count"] or checks["non_contiguous"]["count"]:
        ctx.warn("result is not a clean closed solid (non-manifold or inconsistent edges); inspect it with "
                 "analyze.mesh")
    return {"objects": [ctx.describe(res)], "method": method, "openvdb_available": openvdb_module() is not None,
            "direction": p["direction"], "offset": offset, "voxel_size": voxel, "output": p["output"],
            "source": {"object": obj.name if keep else None, "volume": stats["volume"],
                       "dimensions": stats["dimensions"]},
            "offset_shell": {"faces": n_shell, "bbox_min": _vec(lo + np.array(origin)),
                             "bbox_max": _vec(hi + np.array(origin)), "dimensions": _vec(hi - lo)},
            "result": {"volume": out_stats["volume"], "area": out_stats["area"], "closed": out_stats["closed"],
                       "faces": out_stats["faces"], "triangles": out_stats["triangles"],
                       "non_manifold": checks["non_manifold"]["count"],
                       "non_contiguous": checks["non_contiguous"]["count"]}}


# --------------------------------------------------------------------------- align / scale
@operation(name="edit.align_xy", category="printcheck",
           summary="Rotate an object so the average normal of chosen faces points to -Z (lay it flat on the "
                   "build plate); location and scale are kept",
           params={
               "object": OBJ_REF,
               "faces": dict(G.SELECTOR, description="Face selector (see geometry selectors). Default: faces "
                                                     "flagged selected in the mesh data."),
               "use_face_area": {"type": "boolean", "default": True,
                                 "description": "Weight each face normal by its area."},
           },
           required=["object"], side_effects="changes the object's rotation only (mesh data untouched)",
           units="meters, radians",
           limitations="Only the rotation is solved: the object is not moved onto Z=0 and the rotation about Z is "
                       "the shortest-arc one. Normals come from the base mesh (modifiers ignored). Fails with "
                       "empty_selection when no faces are chosen and with degenerate_normal when the chosen "
                       "normals cancel out.",
           examples=[{"object": "Part", "faces": {"index": [12]}},
                     {"object": "Part", "faces": {"faces_by_normal": {"direction": [1, 0, 0], "max_angle_deg": 5}}}],
           mutates=True)
def align_xy(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    T.require_object_mode(obj)
    mw = obj.matrix_world.copy()
    nmat = mw.to_3x3().inverted_safe().transposed()
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bm.normal_update()
        if p.get("faces") is not None:
            faces = G.select(bm, obj, p["faces"], "faces")
        else:
            faces = [f for f in bm.faces if f.select]
            if not faces:
                raise OperationError(f"no faces selected on '{obj.name}'; pass a 'faces' selector",
                                     "empty_selection")
        total = Vector((0.0, 0.0, 0.0))
        for f in faces:
            n = (nmat @ f.normal)
            if n.length_squared < 1e-20:
                continue
            n.normalize()
            # world-space area weight: local area scaled like the face (exact for uniform scale)
            total += n * (f.calc_area() if p["use_face_area"] else 1.0)
        n_faces = len(faces)
    finally:
        bm.free()
    if total.length < 1e-12:
        raise OperationError("the chosen face normals cancel out (no average direction)", "degenerate_normal")
    avg = total.normalized()
    if mw.determinant() < 0:
        avg = -avg
    q = avg.rotation_difference(Vector((0.0, 0.0, -1.0)))
    rot = q.to_matrix().to_4x4()
    loc = mw.translation.copy()
    lin = mw.copy()
    lin.translation = (0.0, 0.0, 0.0)
    obj.matrix_world = Matrix.Translation(loc) @ rot @ lin
    bpy.context.view_layer.update()
    ids.bump(obj)
    after = (q @ avg).normalized()
    return {"objects": [ctx.describe(obj)], "faces_used": n_faces, "normal_before": _vec(avg),
            "normal_after": _vec(after), "rotation_angle": float(q.angle),
            "error_deg": math.degrees(after.angle(Vector((0.0, 0.0, -1.0)), 0.0))}


def _world_stats(objs) -> dict:
    """Combined evaluated world statistics of several mesh objects."""
    vol = 0.0
    lo = np.full(3, np.inf)
    hi = np.full(3, -np.inf)
    open_objs = []
    for o in objs:
        bm = _world_bm(o, True)
        try:
            st = statistics(bm)
        finally:
            bm.free()
        if not st["verts"]:
            continue
        vol += st["volume"]
        if not st["closed"]:
            open_objs.append(o.name)
        lo = np.minimum(lo, st["bbox_min"])
        hi = np.maximum(hi, st["bbox_max"])
    if not np.isfinite(lo).all():
        raise OperationError("the objects have no geometry", "empty_mesh")
    return {"volume": vol, "bbox_min": lo, "bbox_max": hi, "dimensions": hi - lo, "open": open_objs}


_PIVOT = {"type": "string", "enum": ["bbox_center", "bbox_bottom", "world_origin", "individual_origins"],
          "default": "bbox_center",
          "description": "Fixed point of the scaling: centre of the combined world bounding box, centre of its "
                         "bottom face (keeps the part on the build plate), the world origin, or each object's "
                         "own origin (objects keep their locations)."}


def _scale_objects(objs, factor: float, pivot: str, st: dict) -> list:
    if pivot == "individual_origins":
        roots = objs
    else:       # children of a scaled object follow their parent; scaling them too would apply the factor twice
        chosen = set(objs)
        roots = []
        for o in objs:
            par = o.parent
            while par is not None and par not in chosen:
                par = par.parent
            if par is None:
                roots.append(o)
    if pivot == "individual_origins":
        for o in roots:
            o.scale = [s * factor for s in o.scale]
        piv = None
    else:
        if pivot == "world_origin":
            piv = Vector((0.0, 0.0, 0.0))
        else:
            piv = Vector((st["bbox_min"] + st["bbox_max"]) * 0.5)
            if pivot == "bbox_bottom":
                piv.z = float(st["bbox_min"][2])
        m = Matrix.Translation(piv) @ Matrix.Scale(factor, 4) @ Matrix.Translation(-piv)
        mats = [(o, m @ o.matrix_world) for o in roots]
        for o, mat in mats:
            o.matrix_world = mat
    bpy.context.view_layer.update()
    for o in objs:
        ids.bump(o)
    return None if piv is None else _vec(piv)


def _scale_targets(ctx, p):
    objs = T._object_list(ctx, p, managed=True)
    for o in objs:
        T.require_object_mode(o)
    return objs


def _scale_report(ctx, objs, factor, pivot, before, after) -> dict:
    return {"objects": [ctx.describe(o) for o in objs], "factor": factor, "pivot": pivot,
            "before": {"volume": before["volume"], "dimensions": _vec(before["dimensions"])},
            "after": {"volume": after["volume"], "dimensions": _vec(after["dimensions"])}}


@operation(name="edit.scale_to_volume", category="printcheck",
           summary="Uniformly scale objects so their total volume equals a target in m3; reports the factor",
           params={"object": OBJ_REF,
                   "objects": {"type": "array", "items": OBJ_REF, "maxItems": 256,
                               "description": "Meshes scaled together by one factor (volumes are summed)."},
                   "volume": {"type": "number", "exclusiveMinimum": 0, "maximum": 1e5,
                              "description": "Target total volume in cubic meters (1 cm3 = 1e-6)."},
                   "pivot": _PIVOT},
           required=["volume"], side_effects="changes object scale (and location relative to the pivot); mesh "
                                             "data untouched",
           units="m3, meters (world space)",
           limitations="factor = cbrt(target / current) with the current volume measured on the evaluated meshes "
                       "(modifiers applied) as the sum of |signed volume| per object: open meshes give an "
                       "unreliable volume (warning) and overlapping objects are counted twice. Modifier "
                       "parameters in absolute units (bevel width, solidify thickness) do not scale, so the "
                       "result can deviate; 'after' is re-measured. Fails with zero_volume for flat meshes.",
           examples=[{"object": "Part", "volume": 2.5e-5}, {"objects": ["A", "B"], "volume": 1e-4,
                                                            "pivot": "bbox_bottom"}],
           mutates=True)
def scale_to_volume(ctx, p):
    objs = _scale_targets(ctx, p)
    before = _world_stats(objs)
    if before["open"]:
        ctx.warn("not closed, volume unreliable: " + ", ".join(before["open"]))
    if before["volume"] <= 1e-18:
        raise OperationError("current volume is zero (flat or empty mesh); cannot scale to a volume",
                             "zero_volume")
    factor = (p["volume"] / before["volume"]) ** (1.0 / 3.0)
    piv = _scale_objects(objs, factor, p["pivot"], before)
    after = _world_stats(objs)
    out = _scale_report(ctx, objs, factor, piv, before, after)
    out["target_volume"] = p["volume"]
    out["relative_error"] = abs(after["volume"] - p["volume"]) / p["volume"]
    if out["relative_error"] > 5e-3:
        ctx.warn(f"volume after scaling is {after['volume']:.6g} m3 ({out['relative_error'] * 100:.2f}% off "
                 "target); modifiers with absolute sizes do not scale with the object")
    return out


@operation(name="edit.scale_to_bounds", category="printcheck",
           summary="Uniformly scale objects so the combined bounding box measures a target length along its "
                   "longest (or a given) axis; reports the factor and axis",
           params={"object": OBJ_REF,
                   "objects": {"type": "array", "items": OBJ_REF, "maxItems": 256,
                               "description": "Meshes scaled together by one factor (combined world bounds)."},
                   "length": {"type": "number", "exclusiveMinimum": 0, "maximum": 1e5,
                              "description": "Target extent in meters."},
                   "axis": {"type": "string", "enum": ["x", "y", "z"],
                            "description": "World axis to fit. Default: the longest axis of the bounding box."},
                   "pivot": _PIVOT},
           required=["length"], side_effects="changes object scale (and location relative to the pivot); mesh "
                                             "data untouched",
           units="meters (world space)",
           limitations="Bounds are world axis-aligned bounds of the evaluated meshes. Modifier parameters in "
                       "absolute units do not scale; 'after' is re-measured. Fails with zero_extent when the "
                       "chosen axis has no extent.",
           examples=[{"object": "Part", "length": 0.12}, {"objects": ["A", "B"], "length": 0.2, "axis": "z"}],
           mutates=True)
def scale_to_bounds(ctx, p):
    objs = _scale_targets(ctx, p)
    before = _world_stats(objs)
    dims = [float(d) for d in before["dimensions"]]
    ax = "xyz".index(p["axis"]) if p.get("axis") else int(np.argmax(dims))
    if dims[ax] <= 1e-12:
        raise OperationError(f"bounding box has no extent along {'xyz'[ax]}", "zero_extent")
    factor = p["length"] / dims[ax]
    piv = _scale_objects(objs, factor, p["pivot"], before)
    after = _world_stats(objs)
    out = _scale_report(ctx, objs, factor, piv, before, after)
    out.update(axis="xyz"[ax], target_length=p["length"], length_before=dims[ax],
               length_after=float(after["dimensions"][ax]))
    return out
