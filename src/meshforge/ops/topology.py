# SPDX-License-Identifier: GPL-3.0-or-later
"""Topology inspection, selective repair, remeshing and surface deviation.

All metrics are computed from the actual mesh (bmesh / numpy / mathutils BVH); nothing is
estimated unless the result says so (``self_intersection_sampled``).
"""
from __future__ import annotations

import math
import random

import bpy
import bmesh
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from ..core import ids
from ..core.registry import operation, OperationError
from ..core.schema import NAME, OBJ_REF

REL_TOLERANCE = 1e-6          # duplicate/zero-length tolerance as a fraction of the bbox diagonal
DEFAULT_MAX_SAMPLES = 20
DEFAULT_INTERSECTION_TRI_CAP = 100_000


# --------------------------------------------------------------------------- helpers
class _UF:
    """Union-find over integer ids."""

    def __init__(self, n: int):
        self.p = list(range(n))

    def find(self, a: int) -> int:
        p = self.p
        while p[a] != a:
            p[a] = p[p[a]]
            a = p[a]
        return a

    def union(self, a: int, b: int):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.p[rb] = ra
            else:
                self.p[ra] = rb


def require_object_mode(obj):
    if obj.mode != "OBJECT":
        raise OperationError(f"object '{obj.name}' is in {obj.mode} mode; switch to Object mode first",
                             "wrong_mode")


def bm_from_object(obj, evaluated: bool = False, world: bool = True) -> bmesh.types.BMesh:
    """New bmesh from an object's mesh (optionally with modifiers), optionally in world space.
    The caller owns the bmesh and must free it."""
    require_object_mode(obj)
    bm = bmesh.new()
    if evaluated:
        bm.from_object(obj, bpy.context.evaluated_depsgraph_get())
    else:
        bm.from_mesh(obj.data)
    if world:
        bm.transform(obj.matrix_world)
    return bm


def _stats(arr) -> dict:
    a = np.asarray(arr, dtype=float)
    if a.size == 0:
        return {"count": 0, "min": None, "mean": None, "max": None, "std": None, "p95": None}
    return {"count": int(a.size), "min": float(a.min()), "mean": float(a.mean()), "max": float(a.max()),
            "std": float(a.std()), "p95": float(np.percentile(a, 95))}


def _face_signed_volume(f) -> float:
    vs = [v.co for v in f.verts]
    v0 = vs[0]
    vol = 0.0
    for i in range(1, len(vs) - 1):
        vol += v0.dot(vs[i].cross(vs[i + 1]))
    return vol / 6.0


def _shell_labels(bm):
    """Connected components by vertex connectivity. Returns (uf over verts, {root: [faces]})."""
    uf = _UF(len(bm.verts))
    for e in bm.edges:
        uf.union(e.verts[0].index, e.verts[1].index)
    shells: dict[int, list] = {}
    for f in bm.faces:
        shells.setdefault(uf.find(f.verts[0].index), []).append(f)
    return uf, shells


def _shell_is_closed(faces) -> bool:
    for f in faces:
        for e in f.edges:
            if len(e.link_faces) != 2 or not e.is_contiguous:
                return False
    return True


# --------------------------------------------------------------------------- inspection core
def inspect_bmesh(bm, *, merge_tolerance: float | None = None, rel_tolerance: float = REL_TOLERANCE,
                  max_samples: int = DEFAULT_MAX_SAMPLES, self_intersection: bool = True,
                  max_intersection_tris: int = DEFAULT_INTERSECTION_TRI_CAP,
                  aspect_threshold: float = 20.0, seed: int = 0, mirrored: bool = False,
                  check_cancel=None) -> tuple[dict, dict]:
    """Compute topology metrics for *bm*. Returns (metrics, samples).

    ``mirrored``: the bmesh was transformed by a negative-determinant matrix (signed volumes
    are negated so that an object mirrored by negative scale is not reported as inside-out)."""
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.verts.index_update()
    bm.edges.index_update()
    bm.faces.index_update()
    nv, ne, nf = len(bm.verts), len(bm.edges), len(bm.faces)
    samples: dict[str, list] = {}

    def keep(key, seq):
        samples[key] = [int(i) for i in list(seq)[:max_samples]]

    co = np.array([v.co[:] for v in bm.verts], dtype=np.float64).reshape(-1, 3)
    finite = np.isfinite(co).all(axis=1) if nv else np.zeros(0, dtype=bool)
    nan_idx = np.nonzero(~finite)[0]
    keep("nan_verts", nan_idx)
    if finite.any():
        bb_min = co[finite].min(axis=0)
        bb_max = co[finite].max(axis=0)
        diag = float(np.linalg.norm(bb_max - bb_min))
    else:
        bb_min = bb_max = np.zeros(3)
        diag = 0.0
    tol = float(merge_tolerance) if merge_tolerance is not None else rel_tolerance * diag
    area_eps = tol * tol

    # ---- duplicate vertices (clusters within tol)
    uf_dup = _UF(nv)
    fin_idx = np.nonzero(finite)[0]
    if len(fin_idx) > 1:
        kd = KDTree(len(fin_idx))
        for i in fin_idx:
            kd.insert(co[i], int(i))
        kd.balance()
        for n, i in enumerate(fin_idx):
            if check_cancel and n % 20000 == 0:
                check_cancel()
            for _c, j, _d in kd.find_range(co[i], tol):
                if j > i:
                    uf_dup.union(int(i), j)
    cluster = [uf_dup.find(i) for i in range(nv)]
    dup_members = [i for i in fin_idx if cluster[i] != i]
    dup_groups = len({cluster[i] for i in dup_members})
    keep("duplicate_verts", dup_members)

    # ---- edges
    loose_edges, boundary, multi, inconsistent, zero_len = [], [], [], [], []
    edge_len = []
    for e in bm.edges:
        a, b = e.verts[0].index, e.verts[1].index
        nlf = len(e.link_faces)
        if nlf == 0:
            loose_edges.append(e.index)
        elif nlf == 1:
            boundary.append(e.index)
        elif nlf > 2:
            multi.append(e.index)
        elif not e.is_contiguous:
            inconsistent.append(e.index)
        if finite[a] and finite[b]:
            ln = float(np.linalg.norm(co[a] - co[b]))
            edge_len.append(ln)
            if ln <= tol:
                zero_len.append(e.index)
    keep("loose_edges", loose_edges)
    keep("boundary_edges", boundary)
    keep("multi_face_edges", multi)
    keep("inconsistent_normal_edges", inconsistent)
    keep("zero_length_edges", zero_len)

    # ---- vertices
    loose_verts = [v.index for v in bm.verts if not v.link_edges]
    keep("loose_verts", loose_verts)
    bowtie = []
    poles3, poles5 = [], []
    for v in bm.verts:
        if not v.link_edges:
            continue
        if not v.is_manifold:
            if all(len(e.link_faces) in (1, 2) for e in v.link_edges):
                bowtie.append(v.index)
            continue
        lf = v.link_faces
        if lf and not v.is_boundary and all(len(f.verts) == 4 for f in lf):
            val = len(v.link_edges)
            if val == 3:
                poles3.append(v.index)
            elif val >= 5:
                poles5.append(v.index)
    keep("non_manifold_verts", bowtie)
    keep("poles_3", poles3)
    keep("poles_5plus", poles5)

    # ---- boundary loops
    bset = set(boundary)
    uf_b = _UF(nv)
    for ei in boundary:
        e = bm.edges[ei]
        uf_b.union(e.verts[0].index, e.verts[1].index)
    loop_sizes: dict[int, int] = {}
    for ei in boundary:
        r = uf_b.find(bm.edges[ei].verts[0].index)
        loop_sizes[r] = loop_sizes.get(r, 0) + 1
    del bset

    # ---- faces
    tris = quads = ngons = total_tris = 0
    zero_area, nan_faces, aspect, aspect_bad = [], [], [], []
    area_total = 0.0
    face_ok = [False] * nf        # finite and non-degenerate
    dup_keys: dict[tuple, int] = {}
    dup_faces = []
    face_clusters = []
    for f in bm.faces:
        n = len(f.verts)
        total_tris += n - 2
        if n == 3:
            tris += 1
        elif n == 4:
            quads += 1
        else:
            ngons += 1
        vidx = [v.index for v in f.verts]
        cl = frozenset(cluster[i] for i in vidx)
        face_clusters.append(cl)
        if not all(finite[i] for i in vidx):
            nan_faces.append(f.index)
            continue
        if len(cl) >= 3:
            key = tuple(sorted(cl))
            if key in dup_keys:
                dup_faces.append(f.index)
            else:
                dup_keys[key] = f.index
        area = f.calc_area()
        if not math.isfinite(area) or area <= area_eps:
            zero_area.append(f.index)
            continue
        face_ok[f.index] = True
        area_total += area
        lens = [float(np.linalg.norm(co[vidx[i]] - co[vidx[(i + 1) % n]])) for i in range(n)]
        longest = max(lens)
        if n == 3:
            ar = longest * longest * 0.4330127018922193 / area      # equilateral -> 1
        elif n == 4:
            ar = longest * longest / area                             # square -> 1, a x b rectangle -> a/b
        else:
            shortest = min(lens)
            ar = longest / shortest if shortest > 0 else float("inf")
        if math.isfinite(ar):
            aspect.append(ar)
        if ar > aspect_threshold:
            aspect_bad.append(f.index)
    keep("zero_area_faces", zero_area)
    keep("nan_faces", nan_faces)
    keep("duplicate_faces", dup_faces)
    keep("high_aspect_faces", aspect_bad)

    # ---- shells (connected components that contain faces)
    uf_v, shells = _shell_labels(bm)
    closed = open_ = 0
    inverted = []
    volume = 0.0
    sign = -1.0 if mirrored else 1.0
    for root, faces in shells.items():
        if any(not finite[v.index] for f in faces for v in f.verts):
            open_ += 1
            continue
        if _shell_is_closed(faces):
            closed += 1
            vol = sign * sum(_face_signed_volume(f) for f in faces)
            volume += vol
            if vol < 0.0:
                inverted.append(faces[0].index)
        else:
            open_ += 1
    keep("inverted_shells_first_face", inverted)
    # duplicate vertices that only coincide BETWEEN different closed shells (touching / overlapping solids):
    # every member of the cluster sits in its own closed shell. Not a weld defect - an assembly overlap.
    closed_roots = {root for root, faces in shells.items()
                    if all(finite[v.index] for f in faces for v in f.verts) and _shell_is_closed(faces)}
    by_cluster: dict[int, list] = {}
    for i in fin_idx:
        by_cluster.setdefault(cluster[i], []).append(int(i))
    dup_between = []
    for members in by_cluster.values():
        if len(members) < 2:
            continue
        roots = [uf_v.find(i) for i in members]
        if len(set(roots)) == len(roots) and all(r in closed_roots for r in roots):
            dup_between += [i for i in members if cluster[i] != i]
    keep("duplicate_verts_between_shells", dup_between)
    all_roots = {uf_v.find(i) for i in range(nv)}
    loose_components = len(all_roots) - len(shells)

    # ---- self-intersections
    si_pairs: set[tuple[int, int]] = set()
    si_sampled = False
    si_fraction = 1.0
    si_run = False
    if self_intersection and nf > 0:
        si_run = True
        tri_list, tri_face = [], []
        for lt in bm.calc_loop_triangles():
            fi = lt[0].face.index
            if not face_ok[fi]:
                continue
            a, b, c = lt[0].vert.index, lt[1].vert.index, lt[2].vert.index
            # skip degenerate triangles of an otherwise valid ngon
            if float(np.linalg.norm(np.cross(co[b] - co[a], co[c] - co[a]))) <= 2.0 * area_eps:
                continue
            tri_list.append((a, b, c))
            tri_face.append(fi)
        if tri_list:
            safe = np.where(finite[:, None], co, 0.0)
            pts = [tuple(p) for p in safe]
            tree = BVHTree.FromPolygons(pts, tri_list, all_triangles=True, epsilon=0.0)
            if len(tri_list) > max_intersection_tris:
                si_sampled = True
                rng = random.Random(seed)
                pick = sorted(rng.sample(range(len(tri_list)), max_intersection_tris))
                si_fraction = len(pick) / len(tri_list)
                sub = BVHTree.FromPolygons(pts, [tri_list[i] for i in pick], all_triangles=True, epsilon=0.0)
                raw = [(i, pick[j]) for i, j in tree.overlap(sub)]
            else:
                raw = tree.overlap(tree)
            if check_cancel:
                check_cancel()
            for i, j in raw:
                fa, fb = tri_face[i], tri_face[j]
                if fa == fb:
                    continue
                # adjacent faces (sharing a vertex, also through unwelded duplicates) touch by design
                if face_clusters[fa] & face_clusters[fb]:
                    continue
                si_pairs.add((fa, fb) if fa < fb else (fb, fa))
    si_faces = sorted({f for pr in si_pairs for f in pr})
    samples["self_intersecting_face_pairs"] = [list(p) for p in sorted(si_pairs)[:max_samples]]

    el = _stats(edge_len)
    non_manifold = len(boundary) + len(multi)
    metrics = {
        "verts": nv, "edges": ne, "faces": nf, "triangles": total_tris,
        "tri_faces": tris, "quad_faces": quads, "ngon_faces": ngons,
        "nan_verts": int(len(nan_idx)), "nan_faces": len(nan_faces),
        "zero_area_faces": len(zero_area), "zero_length_edges": len(zero_len),
        "duplicate_verts": len(dup_members), "duplicate_vert_groups": dup_groups,
        "duplicate_verts_between_shells": len(dup_between),
        "duplicate_faces": len(dup_faces),
        "loose_verts": len(loose_verts), "loose_edges": len(loose_edges),
        "boundary_edges": len(boundary), "multi_face_edges": len(multi),
        "non_manifold_edges": non_manifold, "non_manifold_verts": len(bowtie),
        "boundary_loops": len(loop_sizes),
        "boundary_loop_sizes": sorted(loop_sizes.values(), reverse=True)[:max_samples],
        "inconsistent_normal_edges": len(inconsistent),
        "shells": len(shells), "closed_shells": closed, "open_shells": open_,
        "inverted_shells": len(inverted), "loose_components": loose_components,
        "self_intersection_checked": si_run,
        "self_intersecting_face_pairs": len(si_pairs), "self_intersecting_faces": len(si_faces),
        "self_intersection_sampled": si_sampled, "self_intersection_sample_fraction": si_fraction,
        "poles_3": len(poles3), "poles_5plus": len(poles5),
        "face_aspect": {**_stats(aspect), "threshold": aspect_threshold, "over_threshold": len(aspect_bad)},
        "edge_length": el,
        "surface_area": area_total, "closed_volume": volume,
        "density": {"faces_per_m2": (nf / area_total) if area_total > 0 else None,
                    "verts_per_m2": (nv / area_total) if area_total > 0 else None},
        "bbox_min": [float(x) for x in bb_min], "bbox_max": [float(x) for x in bb_max],
        "bbox_diagonal": diag, "tolerance": tol,
        "is_manifold": non_manifold == 0 and not loose_edges and not loose_verts and not bowtie and nf > 0,
        "is_watertight": (non_manifold == 0 and not loose_edges and not loose_verts and not bowtie
                          and not inconsistent and nf > 0 and len(nan_idx) == 0),
    }
    return metrics, samples


def make_verdicts(m: dict, *, allow_open_boundaries: bool = False,
                  allow_self_intersections: bool = False) -> list[dict]:
    """QUALITY_STANDARD geometry gates as (gate, threshold, observed, status) rows."""
    out = []

    def gate(name, observed, threshold=0, status=None, note=None):
        st = status or ("PASS" if observed <= threshold else "FAIL")
        row = {"gate": name, "threshold": threshold, "observed": observed, "status": st}
        if note:
            row["note"] = note
        out.append(row)

    gate("nan_inf", m["nan_verts"])
    gate("zero_area_faces", m["zero_area_faces"])
    gate("zero_length_edges", m["zero_length_edges"])
    between = m.get("duplicate_verts_between_shells", 0)
    if allow_self_intersections and between:
        gate("duplicate_verts", m["duplicate_verts"] - between,
             note=f"{between} coincident vertices between separate closed shells permitted (declared overlaps)")
    else:
        gate("duplicate_verts", m["duplicate_verts"],
             note=(f"{between} of them only coincide between separate closed shells: declare the overlap "
                   "(allow_self_intersections) instead of welding") if between else None)
    gate("duplicate_faces", m["duplicate_faces"])
    gate("loose_geometry", m["loose_verts"] + m["loose_edges"])
    if allow_open_boundaries:
        gate("non_manifold_edges", m["multi_face_edges"] + m["non_manifold_verts"],
             note=f"open boundaries declared; {m['boundary_edges']} boundary edges permitted")
    else:
        gate("non_manifold_edges", m["non_manifold_edges"] + m["non_manifold_verts"])
    gate("inconsistent_normals", m["inconsistent_normal_edges"])
    gate("inverted_shells", m["inverted_shells"])
    if not m["self_intersection_checked"]:
        gate("self_intersections", None, status="NOT_RUN", note="check disabled or mesh has no faces")
    elif allow_self_intersections:
        gate("self_intersections", m["self_intersecting_face_pairs"], status="PASS",
             note="intersections declared as intended assembled overlaps")
    else:
        gate("self_intersections", m["self_intersecting_face_pairs"],
             note="sampled subset" if m["self_intersection_sampled"] else None)
    return out


def inspect_object(obj, *, evaluated: bool = False, world: bool = True, **kw) -> tuple[dict, dict]:
    bm = bm_from_object(obj, evaluated=evaluated, world=world)
    try:
        mirrored = world and obj.matrix_world.determinant() < 0
        metrics, samples = inspect_bmesh(bm, mirrored=mirrored, **kw)
    finally:
        bm.free()
    me = obj.data
    metrics["uv_layers"] = [uv.name for uv in me.uv_layers]
    metrics["uv_active"] = me.uv_layers.active.name if me.uv_layers.active else None
    return metrics, samples


def _object_list(ctx, p, managed=False):
    refs = []
    if p.get("object"):
        refs.append(p["object"])
    refs += p.get("objects") or []
    if not refs:
        raise OperationError("give 'object' or a non-empty 'objects' list", "invalid_params")
    seen, out = set(), []
    for r in refs:
        o = ctx.resolve(r, expect_type="MESH", managed=managed)
        if o.name not in seen:
            seen.add(o.name)
            out.append(o)
    return out


_INSPECT_PARAMS = {
    "object": OBJ_REF,
    "objects": {"type": "array", "items": OBJ_REF, "maxItems": 256,
                "description": "Several meshes; each gets its own report."},
    "evaluated": {"type": "boolean", "default": False,
                  "description": "Inspect the mesh with modifiers applied instead of the base mesh."},
    "merge_tolerance": {"type": "number", "minimum": 0,
                        "description": "Absolute duplicate/zero-length tolerance in meters. "
                                       "Default: 1e-6 x bbox diagonal (scale-aware)."},
    "max_samples": {"type": "integer", "minimum": 0, "maximum": 1000, "default": DEFAULT_MAX_SAMPLES,
                    "description": "Max element indices returned per defect type."},
    "self_intersection": {"type": "boolean", "default": True},
    "max_intersection_tris": {"type": "integer", "minimum": 100, "default": DEFAULT_INTERSECTION_TRI_CAP,
                              "description": "Above this triangle count a seeded random subset is tested "
                                             "against the whole mesh and the result is flagged as sampled."},
    "aspect_threshold": {"type": "number", "exclusiveMinimum": 1, "default": 20.0,
                         "description": "Faces with a normalized aspect ratio above this are listed."},
    "allow_open_boundaries": {"type": "boolean", "default": False,
                              "description": "Declare the mesh an open sheet: boundary edges do not fail the gate."},
    "allow_self_intersections": {"type": "boolean", "default": False,
                                 "description": "Declare intersections as intended assembled overlaps; coincident "
                                                "vertices BETWEEN separate closed shells "
                                                "(duplicate_verts_between_shells) then do not fail duplicate_verts."},
}


@operation(name="topology.inspect", category="topology",
           summary="Measure mesh topology defects and statistics with PASS/FAIL verdicts",
           params=_INSPECT_PARAMS, side_effects="none (read-only)", units="meters (world space)",
           limitations="Self-intersection ignores face pairs that share a vertex (also through unwelded "
                       "duplicates) and coplanar overlaps; above max_intersection_tris only a sampled subset "
                       "is tested. Inverted-shell detection needs a closed, consistently wound shell; open "
                       "shells are only counted. Indices refer to the base mesh (or the evaluated mesh when "
                       "evaluated=true). Shading artifacts are not measured here - render to judge them.",
           examples=[{"object": "Body"}, {"objects": ["Body", "Lid"], "evaluated": True}], mutates=False)
def inspect(ctx, p):
    objs = _object_list(ctx, p)
    reports = []
    for i, obj in enumerate(objs):
        ctx.check_cancel()
        ctx.progress(i / len(objs), f"inspect {obj.name}")
        metrics, samples = inspect_object(
            obj, evaluated=p["evaluated"], merge_tolerance=p.get("merge_tolerance"),
            max_samples=p["max_samples"], self_intersection=p["self_intersection"],
            max_intersection_tris=p["max_intersection_tris"], aspect_threshold=p["aspect_threshold"],
            seed=ctx.seed, check_cancel=ctx.check_cancel)
        verdicts = make_verdicts(metrics, allow_open_boundaries=p["allow_open_boundaries"],
                                 allow_self_intersections=p["allow_self_intersections"])
        reports.append({"object": obj.name, "uuid": ids.ensure_uuid(obj), "metrics": metrics,
                        "samples": samples, "verdicts": verdicts,
                        "passed": all(v["status"] in ("PASS", "NOT_RUN") for v in verdicts)})
    out = {"reports": reports, "passed": all(r["passed"] for r in reports)}
    if len(reports) == 1:
        out["metrics"] = reports[0]["metrics"]
        out["samples"] = reports[0]["samples"]
        out["verdicts"] = reports[0]["verdicts"]
    return out


# --------------------------------------------------------------------------- repair
def _local_tolerance(bm, p_tol):
    if p_tol is not None:
        return float(p_tol)
    pts = [v.co for v in bm.verts if all(math.isfinite(c) for c in v.co)]
    if not pts:
        return 0.0
    mn = Vector((min(v.x for v in pts), min(v.y for v in pts), min(v.z for v in pts)))
    mx = Vector((max(v.x for v in pts), max(v.y for v in pts), max(v.z for v in pts)))
    return REL_TOLERANCE * (mx - mn).length


def orient_shells_outward(bm) -> int:
    """Make winding consistent per component and closed shells outward. Returns flipped face count."""
    if not bm.faces:
        return 0
    bm.normal_update()
    before = [f.normal.copy() for f in bm.faces]
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.verts.index_update()
    _uf, shells = _shell_labels(bm)
    for faces in shells.values():
        if _shell_is_closed(faces) and sum(_face_signed_volume(f) for f in faces) < 0.0:
            bmesh.ops.reverse_faces(bm, faces=faces)
    bm.normal_update()
    return sum(1 for f, n0 in zip(bm.faces, before) if f.normal.dot(n0) < 0.0)


def _weld_targets(bm, dist: float, across_shells: bool = False):
    """find_doubles target map that never welds two different CLOSED shells together (unless across_shells).

    Closed shells (connected components whose every edge has exactly two faces) that merely touch are an
    intended assembly: welding their coincident vertices turns the shared edges into 3+-face (non-manifold)
    edges. Everything else is still welded - open patches / face soup to each other and onto a closed shell,
    and duplicates inside one shell. Returns (targetmap, coincident vertices left apart)."""
    everything = bmesh.ops.find_doubles(bm, verts=list(bm.verts), dist=dist)["targetmap"]
    if across_shells or not everything or not bm.faces:
        return everything, 0
    bm.verts.index_update()
    uf = _UF(len(bm.verts))
    for e in bm.edges:
        uf.union(e.verts[0].index, e.verts[1].index)
    has_face, is_open = set(), set()
    for e in bm.edges:
        r = uf.find(e.verts[0].index)
        if e.link_faces:
            has_face.add(r)
        if len(e.link_faces) != 2:
            is_open.add(r)
    closed_roots = has_face - is_open
    if len(closed_roots) < 2:
        return everything, 0
    clusters: dict = {}
    for v, t in everything.items():
        clusters.setdefault(t, [t]).append(v)
    targetmap, kept_apart = {}, 0
    for members in clusters.values():
        closed: dict[int, list] = {}
        loose = []
        for v in sorted(members, key=lambda q: q.index):
            r = uf.find(v.index)
            if r in closed_roots:
                closed.setdefault(r, []).append(v)
            else:
                loose.append(v)
        groups = list(closed.values()) or [[]]
        groups[0] = groups[0] + loose           # open geometry joins the first shell it coincides with
        kept_apart += len(groups) - 1
        for g in groups:
            for v in g[1:]:
                targetmap[v] = g[0]
    return targetmap, kept_apart


def repair_bmesh(bm, p: dict) -> dict:
    """Apply the selected fixes in a fixed order. Returns counts of what changed."""
    ch: dict = {}
    if p["fix_nan"]:
        bad = [v for v in bm.verts if not all(math.isfinite(c) for c in v.co)]
        ch["nan_verts_deleted"] = len(bad)
        if bad:
            bmesh.ops.delete(bm, geom=bad, context="VERTS")
    tol = _local_tolerance(bm, p.get("merge_distance"))
    ch["tolerance_local"] = tol
    weld_dups = 0
    if p["merge_duplicates"]:
        n0, f0 = len(bm.verts), len(bm.faces)
        # remove_doubles == find_doubles + weld_verts; done in two steps so that faces the weld itself deletes
        # (faces that become identical to another face once their vertices are merged) can be attributed
        dist = max(tol, 1e-12)
        mf_before = sum(1 for e in bm.edges if len(e.link_faces) > 2)
        targetmap, kept_apart = _weld_targets(bm, dist, p.get("merge_across_shells", False))
        ch["coincident_verts_kept_between_shells"] = kept_apart
        seen, collapsed, dups = set(), 0, 0
        for f in bm.faces:
            key = frozenset(targetmap.get(v, v) for v in f.verts)
            if len(key) < 3:
                collapsed += 1          # degenerates to an edge/point, not a duplicate
            elif key in seen:
                dups += 1
            else:
                seen.add(key)
        del seen
        bmesh.ops.weld_verts(bm, targetmap=targetmap)
        ch["verts_merged"] = n0 - len(bm.verts)
        ch["non_manifold_edges_created_by_weld"] = max(
            0, sum(1 for e in bm.edges if len(e.link_faces) > 2) - mf_before)
        lost = f0 - len(bm.faces)
        weld_dups = max(0, min(dups, lost - min(collapsed, lost)))
        ch["duplicate_faces_removed_by_weld"] = weld_dups
        ch["duplicate_faces_removed"] = weld_dups
    if p["remove_duplicate_faces"]:
        seen, extra = set(), []
        bm.verts.index_update()
        for f in bm.faces:
            key = frozenset(v.index for v in f.verts)
            if key in seen:
                extra.append(f)
            else:
                seen.add(key)
        ch["duplicate_faces_removed"] = weld_dups + len(extra)      # welded-away duplicates count too
        if extra:
            bmesh.ops.delete(bm, geom=extra, context="FACES_ONLY")
    if p["remove_degenerate"]:
        mode = p["fix_new_ngons"]
        # remember each face's side count: dissolving a sliver can leave its apex on a neighbour's edge, turning a
        # tri/quad into an n-gon. Faces that already were n-gons are the author's business and stay untouched.
        sides = bm.faces.layers.int.new("_mf_sides")
        for f in bm.faces:
            f[sides] = len(f.verts)
        n0f, n0e = len(bm.faces), len(bm.edges)
        bmesh.ops.dissolve_degenerate(bm, dist=max(tol, 1e-12), edges=list(bm.edges))
        left = [f for f in bm.faces if f.calc_area() <= tol * tol]
        if left:
            bmesh.ops.delete(bm, geom=left, context="FACES_ONLY")
        ch["degenerate_faces_removed"] = n0f - len(bm.faces)
        ch["degenerate_edges_removed"] = n0e - len(bm.edges)

        def new_ngons():
            return [f for f in bm.faces if len(f.verts) > 4 and len(f.verts) > f[sides]]
        grown = new_ngons()
        ch["ngons_created_by_degenerate_removal"] = len(grown)
        if grown and mode != "none":
            # 1) a leftover vertex with only two edges that lies on a straight boundary is pure noise: removing
            #    it restores the original face without changing the shape
            stray = set()
            for f in grown:
                for v in f.verts:
                    if len(v.link_edges) != 2:
                        continue
                    a, b = (e.other_vert(v).co - v.co for e in v.link_edges)
                    if a.length > 0.0 and b.length > 0.0 and a.angle(b) > math.pi - 1e-3:
                        stray.add(v)
            if stray:
                bmesh.ops.dissolve_verts(bm, verts=list(stray))
            ch["ngon_stray_verts_dissolved"] = len(stray)
            # 2) a real T-junction (the vertex is used by other faces) cannot be removed: split the n-gon
            grown = new_ngons()
            ch["ngons_triangulated"] = len(grown)
            if grown:
                tris = bmesh.ops.triangulate(bm, faces=grown)["faces"]
                if mode == "quads":
                    q0 = sum(1 for f in bm.faces if len(f.verts) == 4)
                    bmesh.ops.join_triangles(bm, faces=tris, cmp_seam=True, cmp_sharp=True, cmp_uvs=True,
                                             cmp_materials=True, angle_face_threshold=math.radians(1.0),
                                             angle_shape_threshold=math.radians(60.0))
                    ch["ngon_tris_joined_to_quads"] = sum(1 for f in bm.faces if len(f.verts) == 4) - q0
        ch["new_ngons_remaining"] = len(new_ngons())
        bm.faces.layers.int.remove(sides)
    if p["delete_loose"]:
        wires = [e for e in bm.edges if not e.link_faces]
        if wires:
            bmesh.ops.delete(bm, geom=wires, context="EDGES")
        lone = [v for v in bm.verts if not v.link_edges]
        if lone:
            bmesh.ops.delete(bm, geom=lone, context="VERTS")
        ch["loose_edges_deleted"] = len(wires)
        ch["loose_verts_deleted"] = len(lone)
    if p["fill_holes"]:
        n0 = len(bm.faces)
        be = [e for e in bm.edges if len(e.link_faces) == 1]
        if be:
            bmesh.ops.holes_fill(bm, edges=be, sides=p["fill_holes_max_edges"])
        ch["holes_filled_faces"] = len(bm.faces) - n0
    if p["triangulate_nonplanar"]:
        ptol = p.get("planar_tolerance")
        if ptol is None:
            ptol = 100.0 * tol        # 1e-4 x bbox diagonal by default
        bm.normal_update()
        warped = []
        for f in bm.faces:
            if len(f.verts) < p["nonplanar_min_sides"]:
                continue
            c = f.calc_center_median()
            if max(abs((v.co - c).dot(f.normal)) for v in f.verts) > ptol:
                warped.append(f)
        ch["nonplanar_faces_triangulated"] = len(warped)
        if warped:
            bmesh.ops.triangulate(bm, faces=warped)
    if p["recalc_normals"]:
        ch["faces_flipped"] = orient_shells_outward(bm)
    return ch


_REPAIR_FLAGS = {
    "fix_nan": (True, "Delete vertices with NaN/Inf coordinates together with their faces."),
    "merge_duplicates": (True, "Weld vertices closer than merge_distance. Two different closed shells are never "
                               "welded to each other (see merge_across_shells)."),
    "merge_across_shells": (False, "merge_duplicates also welds coincident vertices of separate CLOSED shells "
                                   "(touching solids). This usually creates non-manifold edges; they are "
                                   "counted in changes.non_manifold_edges_created_by_weld and warned about."),
    "remove_duplicate_faces": (True, "Delete faces that use exactly the same vertices as an earlier face."),
    "remove_degenerate": (True, "Dissolve zero-length edges and zero-area faces."),
    "delete_loose": (True, "Delete edges without faces and vertices without edges."),
    "fill_holes": (False, "Fill open boundary loops of at most fill_holes_max_edges edges."),
    "triangulate_nonplanar": (False, "Triangulate faces with >= nonplanar_min_sides that are warped "
                                     "beyond planar_tolerance."),
    "recalc_normals": (True, "Make winding consistent; closed shells are oriented outward (signed volume)."),
}


@operation(name="topology.repair", category="topology",
           summary="Selective mesh repair with before/after metrics",
           params={
               "object": OBJ_REF,
               **{k: {"type": "boolean", "default": d, "description": doc} for k, (d, doc) in _REPAIR_FLAGS.items()},
               "fix_new_ngons": {"type": "string", "enum": ["quads", "triangulate", "none"], "default": "quads",
                                 "description": "What to do with faces that remove_degenerate turned into n-gons "
                                                "(a dissolved sliver leaves its apex on a neighbour's edge): "
                                                "'quads' = dissolve stray 2-edge vertices, triangulate the rest "
                                                "and re-join coplanar triangle pairs into quads; 'triangulate' = "
                                                "same without the re-join; 'none' = leave them. Faces that were "
                                                "n-gons before the repair are never touched."},
               "merge_distance": {"type": "number", "minimum": 0,
                                  "description": "Local-space distance; default 1e-6 x bbox diagonal."},
               "fill_holes_max_edges": {"type": "integer", "minimum": 0, "default": 32,
                                        "description": "Largest hole (in boundary edges) to fill; 0 = any size."},
               "nonplanar_min_sides": {"type": "integer", "minimum": 4, "default": 5},
               "planar_tolerance": {"type": "number", "minimum": 0,
                                    "description": "Max vertex distance from the face plane in local units; "
                                                   "default 1e-4 x bbox diagonal."},
           },
           required=["object"], side_effects="modifies mesh data of the object", units="meters (object local space)",
           limitations="Does not resolve self-intersections (reported in 'after' metrics; use topology.remesh "
                       "voxel or booleans). fix_new_ngons only handles n-gons created by remove_degenerate in this "
                       "call; a 5-gon at a T-junction becomes a quad + a triangle, not all quads. Hole filling creates an n-gon per hole without matching surrounding "
                       "curvature and gives the new face no UVs. Open shells get consistent winding but the "
                       "outward direction is Blender's heuristic. Merging can change UV seams at welded "
                       "vertices only if their UVs differed. Custom split normals are not preserved.",
           examples=[{"object": "Scan"}, {"object": "Scan", "fill_holes": True, "fill_holes_max_edges": 16}],
           mutates=True)
def repair(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    require_object_mode(obj)
    before, _ = inspect_object(obj, seed=ctx.seed, check_cancel=ctx.check_cancel)
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        changes = repair_bmesh(bm, p)
        bm.to_mesh(obj.data)
    finally:
        bm.free()
    obj.data.update()
    ids.bump(obj)
    after, samples = inspect_object(obj, seed=ctx.seed, check_cancel=ctx.check_cancel)
    keys = ("verts", "edges", "faces", "triangles", "nan_verts", "zero_area_faces", "zero_length_edges",
            "duplicate_verts", "duplicate_faces", "loose_verts", "loose_edges", "boundary_edges",
            "multi_face_edges", "non_manifold_edges", "non_manifold_verts", "boundary_loops",
            "inconsistent_normal_edges", "shells", "inverted_shells", "self_intersecting_face_pairs")
    delta = {k: {"before": before[k], "after": after[k]} for k in keys if before[k] != after[k]}
    if after["self_intersecting_face_pairs"]:
        ctx.warn(f"{after['self_intersecting_face_pairs']} self-intersecting face pairs remain (not repaired)")
    if after["non_manifold_edges"]:
        ctx.warn(f"{after['non_manifold_edges']} non-manifold/boundary edges remain")
    made = changes.get("non_manifold_edges_created_by_weld", 0)
    if made:
        ctx.warn(f"merge_duplicates CREATED {made} non-manifold (3+ face) edges by welding coincident vertices "
                 "of separate shells; re-run without merge_across_shells or separate the shells")
    apart = changes.get("coincident_verts_kept_between_shells", 0)
    if apart:
        ctx.warn(f"{apart} coincident vertices of separate closed shells were NOT welded (welding touching "
                 "solids makes non-manifold edges); they still count as duplicate_verts unless the overlap is "
                 "declared (allow_self_intersections), or pass merge_across_shells=true to force the weld")
    return {"objects": [ctx.describe(obj)], "changes": changes, "delta": delta,
            "before": before, "after": after, "samples_after": samples,
            "verdicts_after": make_verdicts(after),
            "introduced_non_manifold": bool(made) or after["multi_face_edges"] > before["multi_face_edges"]}


# --------------------------------------------------------------------------- remesh
def mesh_with_modifier(src_mesh, setup, name: str):
    """Evaluate one modifier on *src_mesh* through a temporary object and return a NEW mesh datablock.
    ``setup(tmp_object)`` must add the modifier. The source mesh is not modified."""
    tmp = bpy.data.objects.new("mf_tmp_modifier", src_mesh)
    ids.managed_collection().objects.link(tmp)
    try:
        setup(tmp)
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        ev = tmp.evaluated_get(dg)
        if not ev.is_evaluated:
            raise OperationError("temporary object was not evaluated (MESHFORGE collection excluded from "
                                 "the view layer?)", "not_evaluated")
        new = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
    finally:
        bpy.data.objects.remove(tmp)
    new.name = name
    return new


def decimate_mesh(src_mesh, name: str, *, ratio: float | None = None, planar_angle: float | None = None,
                  triangulate: bool = False):
    def setup(tmp):
        m = tmp.modifiers.new("mf_decimate", "DECIMATE")
        if planar_angle is not None:
            m.decimate_type = "DISSOLVE"
            m.angle_limit = planar_angle
        else:
            m.decimate_type = "COLLAPSE"
            m.ratio = ratio
            m.use_collapse_triangulate = triangulate
    return mesh_with_modifier(src_mesh, setup, name)


def _swap_mesh(obj, new_me):
    old = obj.data
    name = old.name
    obj.data = new_me
    if old.users == 0:
        bpy.data.meshes.remove(old)
    new_me.name = name


def mesh_tri_count(me) -> int:
    return sum(len(pl.vertices) - 2 for pl in me.polygons)


def _mean_scale(obj) -> float:
    s = obj.matrix_world.to_scale()
    return (abs(s.x) + abs(s.y) + abs(s.z)) / 3.0


def _quadriflow(ctx, obj, p):
    vl = bpy.context.view_layer
    if obj.name not in vl.objects:
        vl.update()                      # objects linked in this same operation are not synced yet
    if obj.name not in vl.objects:
        raise OperationError(f"'{obj.name}' is not in the active view layer", "not_in_view_layer")
    prev_active = vl.objects.active
    prev_sel = [o for o in vl.objects if o.select_get()]
    n_before = (len(obj.data.vertices), len(obj.data.polygons))
    try:
        for o in prev_sel:
            o.select_set(False)
        obj.select_set(True)
        vl.objects.active = obj
        try:
            with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):
                res = bpy.ops.object.quadriflow_remesh(
                    use_mesh_symmetry=False, use_preserve_sharp=p["preserve_sharp"],
                    use_preserve_boundary=p["preserve_boundary"], smooth_normals=False,
                    mode="FACES", target_faces=p["target_faces"], seed=ctx.seed)
        except RuntimeError as e:
            raise OperationError(f"QuadriFlow is unavailable or refused the mesh: {e}", "quadriflow_unavailable")
    finally:
        obj.select_set(False)
        for o in prev_sel:
            try:
                o.select_set(True)
            except ReferenceError:
                pass
        vl.objects.active = prev_active
    if "FINISHED" not in res:
        raise OperationError(f"QuadriFlow did not finish ({sorted(res)}); it needs a manifold mesh with "
                             "consistent normals", "quadriflow_failed")
    me = obj.data
    if (len(me.vertices), len(me.polygons)) == n_before or not len(me.polygons):
        raise OperationError("QuadriFlow left the mesh unchanged (it needs a manifold mesh with consistent "
                             "normals; run topology.repair or a voxel remesh first)", "quadriflow_failed")


@operation(name="topology.remesh", category="topology",
           summary="Voxel remesh, QuadriFlow quad remesh, or decimate (collapse / planar)",
           params={
               "object": OBJ_REF,
               "mode": {"enum": ["voxel", "quadriflow", "decimate_collapse", "decimate_planar"]},
               "voxel_size": {"type": "number", "exclusiveMinimum": 0, "default": 0.05,
                              "description": "World-space voxel edge in meters (mode voxel)."},
               "adaptivity": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.0,
                              "description": "Voxel mode: >0 reduces faces in flat areas (output gets triangles)."},
               "target_faces": {"type": "integer", "minimum": 4, "maximum": 2000000, "default": 2000,
                                "description": "QuadriFlow target quad count (approximate)."},
               "preserve_sharp": {"type": "boolean", "default": False},
               "preserve_boundary": {"type": "boolean", "default": False},
               "ratio": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "default": 0.5,
                         "description": "decimate_collapse: fraction of faces to keep."},
               "planar_angle": {"type": "number", "exclusiveMinimum": 0, "maximum": math.pi,
                                "default": math.radians(5.0),
                                "description": "decimate_planar: dissolve angle limit in radians."},
               "keep_original": {"type": "boolean", "default": False,
                                 "description": "Work on a copy and leave the source object untouched."},
               "output_name": NAME,
               "measure_deviation": {"type": "boolean", "default": True,
                                     "description": "Report surface deviation between the result and the input."},
           },
           required=["object", "mode"], side_effects="replaces mesh data (or creates a new object with keep_original)",
           units="meters, radians",
           limitations="Voxel and QuadriFlow discard UVs, vertex groups, sharp/seam marks and material slots "
                       "per face (first material kept by Blender where possible). Voxel remesh rounds features "
                       "smaller than the voxel size and merges intersecting shells. QuadriFlow requires a "
                       "manifold, consistently oriented input and its face count is approximate; it runs "
                       "blocking. Only the remesh is baked: other modifiers on the object stay on the stack. "
                       "With non-uniform object scale the voxel size is converted using the mean scale.",
           examples=[{"object": "Sculpt", "mode": "voxel", "voxel_size": 0.02},
                     {"object": "Sculpt", "mode": "quadriflow", "target_faces": 3000},
                     {"object": "Scan", "mode": "decimate_collapse", "ratio": 0.25}], mutates=True)
def remesh(ctx, p):
    src = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    require_object_mode(src)
    if not len(src.data.polygons):
        raise OperationError(f"'{src.name}' has no faces", "empty_mesh")
    mode = p["mode"]
    before = {"verts": len(src.data.vertices), "faces": len(src.data.polygons),
              "triangles": mesh_tri_count(src.data)}
    ref_tris = world_triangles(src) if p["measure_deviation"] else None

    if p["keep_original"]:
        obj = ctx.new_object(p.get("output_name") or f"{src.name}_{mode}", src.data.copy())
        obj.matrix_world = src.matrix_world.copy()
    else:
        obj = src
        if p.get("output_name"):
            obj.name = p["output_name"]

    if mode == "voxel":
        sc = _mean_scale(obj)
        if sc <= 0:
            raise OperationError("object has zero scale", "bad_transform")
        s = obj.matrix_world.to_scale()
        if max(abs(s.x), abs(s.y), abs(s.z)) - min(abs(s.x), abs(s.y), abs(s.z)) > 1e-4 * sc:
            ctx.warn("non-uniform object scale: voxel size converted with the mean scale")

        dims = [d for d in obj.dimensions]
        if p["voxel_size"] > min(dims):
            ctx.warn(f"voxel_size {p['voxel_size']} is larger than the object's thinnest dimension "
                     f"({min(dims):.4g} m): the result will not resemble the input")

        def setup(tmp):
            m = tmp.modifiers.new("mf_remesh", "REMESH")
            m.mode = "VOXEL"
            m.voxel_size = p["voxel_size"] / sc
            m.adaptivity = p["adaptivity"]
            m.use_smooth_shade = False
        new = mesh_with_modifier(obj.data, setup, obj.data.name + "_voxel")
        if not len(new.polygons):
            bpy.data.meshes.remove(new)
            raise OperationError("voxel remesh produced no geometry (voxel_size too large for the object, "
                                 "or the input is not a volume)", "remesh_empty")
        _swap_mesh(obj, new)
    elif mode == "quadriflow":
        _quadriflow(ctx, obj, p)
    else:
        if mode == "decimate_collapse":
            new = decimate_mesh(obj.data, obj.data.name + "_dec", ratio=p["ratio"])
        else:
            new = decimate_mesh(obj.data, obj.data.name + "_dec", planar_angle=p["planar_angle"])
        if not len(new.polygons):
            bpy.data.meshes.remove(new)
            raise OperationError("decimate removed all faces", "remesh_empty")
        _swap_mesh(obj, new)

    ids.bump(obj)
    me = obj.data
    after = {"verts": len(me.vertices), "faces": len(me.polygons), "triangles": mesh_tri_count(me),
             "quads": sum(1 for pl in me.polygons if len(pl.vertices) == 4),
             "tri_faces": sum(1 for pl in me.polygons if len(pl.vertices) == 3),
             "ngons": sum(1 for pl in me.polygons if len(pl.vertices) > 4)}
    out = {"objects": [ctx.describe(obj)], "mode": mode, "before": before, "after": after}
    if ref_tris is not None:
        out["deviation"] = deviation_between(ref_tris, world_triangles(obj), seed=ctx.seed)
    return out


# --------------------------------------------------------------------------- surface deviation
def world_triangles(obj, evaluated: bool = False):
    """(verts Nx3 float64 world space, tris Mx3 int) of the object's triangulated mesh."""
    bm = bm_from_object(obj, evaluated=evaluated, world=True)
    try:
        bm.verts.index_update()
        co = np.array([v.co[:] for v in bm.verts], dtype=np.float64).reshape(-1, 3)
        tris = np.array([[l.vert.index for l in lt] for lt in bm.calc_loop_triangles()],
                        dtype=np.int64).reshape(-1, 3)
    finally:
        bm.free()
    return co, tris


def _sample_points(co, tris, extra: int, rng: random.Random):
    """Vertices + triangle centroids + *extra* area-weighted random surface points."""
    pts = [co]
    if len(tris):
        a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
        pts.append((a + b + c) / 3.0)
        if extra > 0:
            area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
            tot = float(area.sum())
            if tot > 0:
                cum = np.cumsum(area) / tot
                r = np.array([[rng.random(), rng.random(), rng.random()] for _ in range(extra)])
                ti = np.minimum(np.searchsorted(cum, r[:, 0]), len(tris) - 1)
                s = np.sqrt(r[:, 1])
                u, v = 1.0 - s, s * (1.0 - r[:, 2])
                w = 1.0 - u - v
                pts.append(a[ti] * u[:, None] + b[ti] * v[:, None] + c[ti] * w[:, None])
    p = np.concatenate(pts, axis=0)
    return p[np.isfinite(p).all(axis=1)]


def _bvh(co, tris):
    if not len(tris):
        raise OperationError("mesh has no faces to measure against", "empty_mesh")
    safe = np.where(np.isfinite(co), co, 0.0)
    return BVHTree.FromPolygons([tuple(x) for x in safe], [tuple(int(i) for i in t) for t in tris],
                                all_triangles=True)


def _one_way(points, tree) -> dict:
    d = np.empty(len(points))
    for i, pt in enumerate(points):
        hit = tree.find_nearest(Vector(pt))
        d[i] = hit[3] if hit[0] is not None else float("nan")
    d = d[np.isfinite(d)]
    if not d.size:
        return {"samples": 0, "mean": None, "max": None, "rms": None}
    return {"samples": int(d.size), "mean": float(d.mean()), "max": float(d.max()),
            "rms": float(math.sqrt(float((d * d).mean())))}


def deviation_between(a, b, *, extra_samples: int = 2000, max_points: int = 200_000, seed: int = 0) -> dict:
    """Two-sided distance statistics between triangle soups a=(co,tris), b=(co,tris) in world space."""
    rng = random.Random(seed)
    pa = _sample_points(a[0], a[1], extra_samples, rng)
    pb = _sample_points(b[0], b[1], extra_samples, rng)
    sub = False
    if len(pa) > max_points:
        pa = pa[np.array(sorted(rng.sample(range(len(pa)), max_points)))]
        sub = True
    if len(pb) > max_points:
        pb = pb[np.array(sorted(rng.sample(range(len(pb)), max_points)))]
        sub = True
    ab = _one_way(pa, _bvh(*b))
    ba = _one_way(pb, _bvh(*a))
    mx = [x["max"] for x in (ab, ba) if x["max"] is not None]
    allp = np.concatenate([a[0][np.isfinite(a[0]).all(axis=1)], b[0][np.isfinite(b[0]).all(axis=1)]])
    diag = float(np.linalg.norm(allp.max(axis=0) - allp.min(axis=0))) if len(allp) else 0.0
    h = max(mx) if mx else None
    return {"a_to_b": ab, "b_to_a": ba, "hausdorff": h,
            "hausdorff_relative": (h / diag) if (h is not None and diag > 0) else None,
            "bbox_diagonal": diag, "points_subsampled": sub}


@operation(name="topology.surface_deviation", category="topology",
           summary="Distance statistics (mean/max/RMS, Hausdorff) between two mesh surfaces",
           params={
               "a": OBJ_REF, "b": OBJ_REF,
               "evaluated": {"type": "boolean", "default": True,
                             "description": "Use meshes with modifiers applied."},
               "extra_samples": {"type": "integer", "minimum": 0, "maximum": 1000000, "default": 2000,
                                 "description": "Area-weighted random surface points added to vertices and "
                                                "triangle centroids (seeded)."},
               "max_points": {"type": "integer", "minimum": 100, "default": 200000},
           },
           required=["a", "b"], side_effects="none (read-only)", units="meters (world space)",
           limitations="Sampled, not exact: distances are measured from vertices, triangle centroids and "
                       "random surface points of one mesh to the nearest surface point of the other, so the "
                       "true Hausdorff distance can be slightly larger than reported. Unsigned distances.",
           examples=[{"a": "Body_LOD0", "b": "Body_LOD2"}], mutates=False)
def surface_deviation(ctx, p):
    a = ctx.resolve(p["a"], expect_type="MESH")
    b = ctx.resolve(p["b"], expect_type="MESH")
    ta = world_triangles(a, p["evaluated"])
    tb = world_triangles(b, p["evaluated"])
    ctx.check_cancel()
    m = deviation_between(ta, tb, extra_samples=p["extra_samples"], max_points=p["max_points"], seed=ctx.seed)
    return {"a": a.name, "b": b.name, "metrics": m}
