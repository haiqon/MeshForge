# SPDX-License-Identifier: GPL-3.0-or-later
"""Professional automatic UV pipeline (own code, bmesh/bpy/numpy only - no third-party packer):
automatic seams (sharp edges + topology cuts + distortion-driven splits along low-visibility paths),
quad-grid straightening, minimal-bounding-box orientation, texel-density normalisation, a shape-aware
raster packer with pixel margins and a one-shot ``uv.auto`` pipeline with checker render + UV layout image.

Packer in short: every island is rasterised conservatively (every grid cell it touches) on a working grid,
placed islands are stored dilated by the margin (chessboard metric) in one big-integer bitset, a candidate
is tested against ALL positions at once by eroding the free-space bitset with the candidate's runs
(shift/and on Python integers), the lowest-leftmost free position wins (exact bottom-left, fills holes and
concavities), and a search over one global scale factor finds the largest scale at which everything fits.
"""
from __future__ import annotations

import heapq
import math
import random
import time

import bpy
import bmesh
import numpy as np

from ..core import ids, paths, registry
from ..core.registry import operation, OperationError
from ..core.schema import OBJ_REF
from . import uv as uvmod

_LAYER = {"type": "string", "minLength": 1, "maxLength": 63, "description": "UV layer name. Default: active layer."}
_TEX = {"type": "integer", "minimum": 16, "maximum": 16384, "default": 2048,
        "description": "Square texture size in pixels used to convert pixel margins / densities."}
WELD_TOL = 1e-5
TRIAL_LAYER = "MF_seam_trial"


# =========================================================================== UV data access
class _UVData:
    """Numpy view of one UV layer: welded UV points, islands (same definition as uv.analyze), triangles."""

    def __init__(self, obj, layer_name=None):
        uvmod._require_object_mode(obj)
        me = obj.data
        if not len(me.polygons):
            raise OperationError(f"'{obj.name}' has no faces", "empty_mesh")
        if layer_name and me.uv_layers.get(layer_name) is None:
            raise OperationError(f"UV layer '{layer_name}' not found", "no_uv")
        layer = uvmod.ensure_uv_layer(me, layer_name, create=False)
        self.obj, self.me, self.layer_name = obj, me, layer.name
        n_poly, n_loop = len(me.polygons), len(me.loops)
        uv = np.empty(n_loop * 2, dtype=np.float32)
        layer.data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2).astype(np.float64)
        if not np.isfinite(uv).all():
            raise OperationError("UV layer contains NaN/Inf values", "uv_not_finite")
        self.loop_vert = np.empty(n_loop, dtype=np.int32)
        me.loops.foreach_get("vertex_index", self.loop_vert)
        self.loop_start = np.empty(n_poly, dtype=np.int32)
        self.loop_total = np.empty(n_poly, dtype=np.int32)
        me.polygons.foreach_get("loop_start", self.loop_start)
        me.polygons.foreach_get("loop_total", self.loop_total)
        co = np.empty(len(me.vertices) * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        M = np.array(obj.matrix_world, dtype=np.float64)
        self.co = co.reshape(-1, 3).astype(np.float64) @ M[:3, :3].T + M[:3, 3]
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        tri_loops = np.empty(nt * 3, dtype=np.int32)
        me.loop_triangles.foreach_get("loops", tri_loops)
        self.tri_loops = tri_loops.reshape(-1, 3)
        self.tri_poly = np.empty(nt, dtype=np.int32)
        me.loop_triangles.foreach_get("polygon_index", self.tri_poly)
        self.n_poly, self.n_loop = n_poly, n_loop
        self.poly_island = uvmod._islands(n_poly, self.loop_start, self.loop_total, self.loop_vert, uv)
        self.n_isl = int(self.poly_island.max()) + 1
        self.loop_poly = np.empty(n_loop, dtype=np.int64)
        self.loop_poly[:] = -1
        idx = np.repeat(self.loop_start.astype(np.int64), self.loop_total) + (
            np.arange(int(self.loop_total.sum())) - np.repeat(np.cumsum(self.loop_total) - self.loop_total,
                                                               self.loop_total))
        self.loop_poly[idx] = np.repeat(np.arange(n_poly), self.loop_total)
        used = self.loop_poly >= 0
        self.loop_island = np.where(used, self.poly_island[np.maximum(self.loop_poly, 0)], self.n_isl)
        self._raw_uv = uv
        self._weld(uv)
        self.tri_pts = self.pt_of_loop[self.tri_loops]
        self.tri_isl = self.poly_island[self.tri_poly]
        t_co = self.co[self.loop_vert[self.tri_loops]]
        a3 = 0.5 * np.linalg.norm(np.cross(t_co[:, 1] - t_co[:, 0], t_co[:, 2] - t_co[:, 0]), axis=1)
        self.tri_a3d = np.where(np.isfinite(a3), a3, 0.0)
        self.poly_a3d = np.bincount(self.tri_poly, self.tri_a3d, minlength=n_poly)
        self.isl_a3d = np.bincount(self.tri_isl, self.tri_a3d, minlength=self.n_isl)
        self.isl_pts = _group_indices(self.pt_isl, self.n_isl + 1)[:self.n_isl]
        self.isl_tris = _group_indices(self.tri_isl, self.n_isl)
        self.isl_polys = _group_indices(self.poly_island, self.n_isl)

    def _weld(self, uv):
        """Cluster loops of one (island, vertex) whose UVs agree within WELD_TOL into one UV point, so rigid
        island transforms keep them bit-identical (the analyser would otherwise split scaled islands)."""
        li, lv = self.loop_island, self.loop_vert
        order = np.lexsort((uv[:, 1], uv[:, 0], lv, li))
        gi, gv, su = li[order], lv[order], uv[order]
        new = np.ones(len(order), dtype=bool)
        new[1:] = (gi[1:] != gi[:-1]) | (gv[1:] != gv[:-1])
        starts = np.flatnonzero(new)
        cid = np.cumsum(new) - 1
        n = len(starts)
        spread = np.maximum(np.maximum.reduceat(su[:, 0], starts) - np.minimum.reduceat(su[:, 0], starts),
                            np.maximum.reduceat(su[:, 1], starts) - np.minimum.reduceat(su[:, 1], starts))
        ends = np.r_[starts[1:], len(order)]
        for g in np.flatnonzero(spread > WELD_TOL).tolist():
            reps = []
            for k in range(int(starts[g]), int(ends[g])):
                u, v = su[k]
                for ru, rv, rid in reps:
                    if abs(ru - u) <= WELD_TOL and abs(rv - v) <= WELD_TOL:
                        cid[k] = rid
                        break
                else:
                    rid = g if not reps else n
                    n += 1 if reps else 0
                    reps.append((u, v, rid))
                    cid[k] = rid
        self.pt_of_loop = np.empty(len(order), dtype=np.int64)
        self.pt_of_loop[order] = cid
        cnt = np.maximum(np.bincount(cid, minlength=n), 1)
        self.pts = np.stack([np.bincount(cid, su[:, 0], n) / cnt, np.bincount(cid, su[:, 1], n) / cnt], axis=1)
        self.pt_isl = np.zeros(n, dtype=np.int64)
        self.pt_isl[cid] = gi

    # ---- measurements on the current (possibly edited) points
    def tri_area_signed(self):
        t = self.pts[self.tri_pts]
        e1, e2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
        return 0.5 * (e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])

    def isl_area(self):
        return np.bincount(self.tri_isl, np.abs(self.tri_area_signed()), minlength=self.n_isl)

    def bbox_area_total(self):
        tot = 0.0
        for idx in self.isl_pts:
            if len(idx):
                e = self.pts[idx].max(axis=0) - self.pts[idx].min(axis=0)
                tot += float(e[0] * e[1])
        return tot

    def islands_of_faces(self, faces):
        bad = [f for f in faces if f >= self.n_poly]
        if bad:
            raise OperationError(f"face indices out of range: {bad[:10]}", "bad_index")
        return sorted({int(self.poly_island[f]) for f in faces})

    def write(self):
        uv = self.pts[self.pt_of_loop]
        if not np.isfinite(uv).all():
            raise OperationError("internal error: non-finite UV produced", "uv_not_finite")
        self.me.uv_layers[self.layer_name].data.foreach_set("uv", uv.astype(np.float32).ravel())
        self.me.update()


def _group_indices(labels, n):
    order = np.argsort(labels, kind="stable")
    counts = np.bincount(labels, minlength=n)[:n]
    return np.split(order[:int(counts.sum())], np.cumsum(counts)[:-1]) if n else []


def _qa(obj, layer, texture_size, **kw):
    m, verdicts = uvmod.analyze_object(obj, uv_layer=layer, texture_size=texture_size,
                                       raster_resolution=min(texture_size, 2048), **kw)
    td = m["texel_density"]
    out = {"uv_layer": m["uv_layer"], "islands": m["islands"], "in_bounds": m["in_bounds"],
           "overlap_fraction": m["overlap_fraction"], "fill_ratio": m["uv_area_used"],
           "padding_px_min": m["padding_px_min"], "padding_at_least_px": m["padding_at_least_px"],
           "padding_resolution_px": m["padding_resolution_px"], "border_padding_px": m["border_padding_px"],
           "texel_density_mean_px_per_m": td["mean"], "texel_density_cv": td["cv"],
           "area_stretch_mean_abs_log2": m["area_stretch"]["mean_abs_log2"],
           "angle_distortion_mean_deg": m["angle_distortion"]["mean_deg"]}
    return out, m, verdicts


_OBJS = {"type": "array", "items": OBJ_REF, "minItems": 1, "maxItems": 256,
         "description": "Several managed mesh objects handled as ONE atlas: all their islands share one 0-1 "
                        "tile and one texel density (each object keeps its own mesh and UV layer)."}


def _targets(ctx, p):
    refs = ([p["object"]] if p.get("object") else []) + list(p.get("objects") or [])
    if not refs:
        raise OperationError("give 'object' or 'objects'", "invalid_params")
    objs = []
    for r in refs:
        o = ctx.resolve(r, expect_type="MESH", managed=True)
        if o not in objs:
            objs.append(o)
    if len({o.data.name for o in objs}) != len(objs):
        raise OperationError("objects share mesh data; a shared mesh can only be listed once", "shared_mesh")
    return objs


def _density_stats(objs, datas, texture_size):
    """Per-face texel density (px/m, weighted by 3D area) per object and over all objects together."""
    def stats(d, w):
        if not len(d):
            return {"mean_px_per_m": None, "std_px_per_m": None, "cv": None, "faces_measured": 0}
        mean, std = uvmod._wstats(d, w)
        return {"mean_px_per_m": mean, "std_px_per_m": std, "cv": (std / mean) if mean > 0 else None,
                "faces_measured": int(len(d))}
    all_d, all_w, per = [], [], []
    for o, data in zip(objs, datas):
        p_uv = np.bincount(data.tri_poly, np.abs(data.tri_area_signed()), minlength=data.n_poly)
        ok = data.poly_a3d > 1e-14
        d = np.sqrt(p_uv[ok] / data.poly_a3d[ok]) * texture_size
        per.append({"object": o.name, "islands": data.n_isl, "uv_area": float(p_uv.sum()),
                    **stats(d, data.poly_a3d[ok])})
        all_d.append(d)
        all_w.append(data.poly_a3d[ok])
    return {"overall": stats(np.concatenate(all_d), np.concatenate(all_w)), "per_object": per}


def _joint_qa(datas, texture_size, margin_px, check_cancel=None):
    """Overlap / padding / bounds of several objects' UVs in one shared tile, measured with the uv.analyze
    rasteriser (uv._rasterize / uv._min_gap) on the float32 values that were stored."""
    res = min(texture_size, 2048)
    px = texture_size / res
    T, I, mir, owner_of, off = [], [], [], [], 0
    for di, d in enumerate(datas):
        pts = d.pts.astype(np.float32).astype(np.float64)
        T.append(pts[d.tri_pts])
        I.append(d.tri_isl + off)
        mir.append(np.bincount(d.tri_isl, d.tri_area_signed(), minlength=d.n_isl) < 0)
        owner_of += [(di, i) for i in range(d.n_isl)]
        off += d.n_isl
    T, I, mir = np.concatenate(T), np.concatenate(I), np.concatenate(mir)
    cover, owner, _, pair_px = uvmod._rasterize(T, I, mir, res, False, check_cancel)
    used, over = int((cover > 0).sum()), int((cover > 1).sum())
    pad = pad_at_least = None
    if off > 1:
        steps = max(1, int(math.ceil(max(4.0 * margin_px, 16.0) / px / 2.0)))
        gap = uvmod._min_gap(owner, steps)
        if gap is None:
            pad_at_least = 2 * steps * px
        else:
            pad = gap * px
    flat = T.reshape(-1, 2)
    mn, mx = flat.min(axis=0), flat.max(axis=0)
    e1, e2 = T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]
    area = float(np.abs(0.5 * (e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])).sum())
    qa = {"islands": off, "in_bounds": bool(mn.min() >= -1e-5 and mx.max() <= 1.0 + 1e-5),
          "overlap_fraction": (over / used) if used else 0.0, "fill_ratio": area,
          "padding_px_min": pad, "padding_at_least_px": pad_at_least, "padding_resolution_px": px,
          "border_padding_px": float(min(mn.min(), 1.0 - mx.max()) * texture_size),
          "uv_min": [float(v) for v in mn], "uv_max": [float(v) for v in mx]}
    pairs = [(owner_of[a], owner_of[b], c) for (a, b), c in sorted(pair_px.items())]
    return qa, pairs


# =========================================================================== raster primitives
def _fill_mask(E, wt, W, H):
    """Point-sample (cell centres) coverage of directed edges E (n,4: x0,y0,x1,y1; cell units) with integer
    weights: a cell is covered where the winding number is non-zero."""
    x0, y0, x1, y1 = E[:, 0], E[:, 1], E[:, 2], E[:, 3]
    swap = y0 > y1
    xa, ya = np.where(swap, x1, x0), np.where(swap, y1, y0)
    xb, yb = np.where(swap, x0, x1), np.where(swap, y0, y1)
    sg = np.where(swap, -wt, wt).astype(np.float64)
    r0 = np.clip(np.ceil(ya - 0.5), 0, H).astype(np.int64)
    r1 = np.clip(np.ceil(yb - 0.5), 0, H).astype(np.int64)
    n = np.maximum(r1 - r0, 0)
    tot = int(n.sum())
    if not tot:
        return np.zeros((H, W), dtype=bool)
    e = np.repeat(np.arange(len(n)), n)
    r = r0[e] + (np.arange(tot) - np.repeat(np.cumsum(n) - n, n))
    x = xa[e] + (r + 0.5 - ya[e]) * ((xb[e] - xa[e]) / (yb[e] - ya[e]))
    c = np.clip(np.ceil(x - 0.5), 0, W).astype(np.int64)
    D = np.bincount(r * (W + 1) + c, weights=sg[e], minlength=H * (W + 1)).reshape(H, W + 1)
    return np.abs(np.cumsum(D, axis=1)[:, :W]) > 0.5


def _trace_edges(mask, E):
    """Mark every cell crossed by the segments E (exact grid traversal) - makes the mask conservative."""
    H, W = mask.shape
    x0, y0, x1, y1 = E[:, 0], E[:, 1], E[:, 2], E[:, 3]
    dx, dy = x1 - x0, y1 - y0
    kx0 = np.floor(np.minimum(x0, x1)).astype(np.int64) + 1
    nvx = np.maximum(np.ceil(np.maximum(x0, x1)).astype(np.int64) - kx0, 0)
    ky0 = np.floor(np.minimum(y0, y1)).astype(np.int64) + 1
    nvy = np.maximum(np.ceil(np.maximum(y0, y1)).astype(np.int64) - ky0, 0)
    m = nvx + nvy + 2
    tot = int(m.sum())
    e = np.repeat(np.arange(len(m)), m)
    j = np.arange(tot) - np.repeat(np.cumsum(m) - m, m)
    t = np.zeros(tot)
    t[j == 1] = 1.0
    isx = (j >= 2) & (j < 2 + nvx[e])
    ex = e[isx]
    t[isx] = (kx0[ex] + (j[isx] - 2) - x0[ex]) / dx[ex]
    isy = j >= 2 + nvx[e]
    ey = e[isy]
    t[isy] = (ky0[ey] + (j[isy] - 2 - nvx[ey]) - y0[ey]) / dy[ey]
    np.clip(t, 0.0, 1.0, out=t)
    order = np.lexsort((t, e))
    e, t = e[order], t[order]
    same = e[1:] == e[:-1]
    tm = (0.5 * (t[1:] + t[:-1]))[same]
    em = e[:-1][same]
    cx = np.clip(np.floor(x0[em] + tm * dx[em]), 0, W - 1).astype(np.int64)
    cy = np.clip(np.floor(y0[em] + tm * dy[em]), 0, H - 1).astype(np.int64)
    mask[cy, cx] = True


def _raster(C, ea, eb, wt, W, H):
    E = np.concatenate([C[ea], C[eb]], axis=1)
    m = _fill_mask(E, wt, W, H)
    _trace_edges(m, E)
    return m


def _dilate(mask, k):
    """Square (chessboard) dilation by k cells; result is padded by k on every side."""
    if k <= 0:
        return mask
    H, W = mask.shape
    P = np.zeros((H + 2 * k, W + 2 * k), dtype=np.int32)
    P[k:k + H, k:k + W] = mask
    for axis in (0, 1):
        L = P.shape[axis]
        S = np.concatenate([np.zeros_like(P.take([0], axis=axis)), np.cumsum(P, axis=axis)], axis=axis)
        i = np.arange(L)
        P = (S.take(np.minimum(i + k + 1, L), axis=axis) - S.take(np.maximum(i - k, 0), axis=axis) > 0).astype(np.int32)
    return P.astype(bool)


def _to_int(mask, stride):
    a = np.zeros((mask.shape[0], stride), dtype=np.uint8)
    a[:, :mask.shape[1]] = mask
    return int.from_bytes(np.packbits(a.ravel(), bitorder="little").tobytes(), "little")


def _runs(mask):
    """Horizontal runs of True cells: (row, start_col, length) arrays."""
    H, W = mask.shape
    p = np.zeros((H, W + 2), dtype=np.int8)
    p[:, 1:-1] = mask
    d = np.diff(p, axis=1)
    rs, cs = np.nonzero(d == 1)
    _, ce = np.nonzero(d == -1)
    return rs, cs, ce - cs


def _tri_edges(tri, P):
    """Net directed edges of the (CCW-normalised) triangles: (a, b, weight); interior edges cancel."""
    a, b, c = P[tri[:, 0]], P[tri[:, 1]], P[tri[:, 2]]
    flip = ((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])) < 0
    t = tri.copy()
    t[flip, 1], t[flip, 2] = tri[flip, 2], tri[flip, 1]
    ea, eb = t[:, [0, 1, 2]].ravel(), t[:, [1, 2, 0]].ravel()
    n = len(P)
    key = np.minimum(ea, eb).astype(np.int64) * n + np.maximum(ea, eb)
    uq, inv = np.unique(key, return_inverse=True)
    net = np.rint(np.bincount(inv.ravel(), np.where(ea < eb, 1.0, -1.0), minlength=len(uq))).astype(np.int64)
    keep = (net != 0) & (uq // n != uq % n)
    return uq[keep] // n, uq[keep] % n, net[keep]


# =========================================================================== geometry helpers
def _hull(P):
    pts = np.unique(np.round(P, 9), axis=0)
    if len(pts) < 3:
        return pts
    pl = pts.tolist()

    def half(seq):
        h = []
        for p in seq:
            while len(h) >= 2 and ((h[-1][0] - h[-2][0]) * (p[1] - h[-2][1])
                                   - (h[-1][1] - h[-2][1]) * (p[0] - h[-2][0])) <= 0:
                h.pop()
            h.append(p)
        return h
    lo, up = half(pl), half(pl[::-1])
    return np.array(lo[:-1] + up[:-1])


def _min_bbox(P):
    """Rotating calipers on the convex hull. Returns (theta, min_area, axis_aligned_area); rotating the
    points by -theta (theta in (-45deg, 45deg]) makes the minimal-area bounding box axis aligned."""
    ext = P.max(axis=0) - P.min(axis=0)
    a0 = float(ext[0] * ext[1])
    Hh = _hull(P)
    if len(Hh) < 2:
        return 0.0, a0, a0
    d = np.roll(Hh, -1, axis=0) - Hh
    ang = np.unique(np.round(np.arctan2(d[:, 1], d[:, 0]) % (math.pi / 2), 10))
    best_a, best_t = None, 0.0
    step = max(1, 2_000_000 // max(len(Hh), 1))
    for s in range(0, len(ang), step):
        a = ang[s:s + step]
        c, sn = np.cos(a)[:, None], np.sin(a)[:, None]
        xr = Hh[:, 0][None] * c + Hh[:, 1][None] * sn
        yr = -Hh[:, 0][None] * sn + Hh[:, 1][None] * c
        area = (xr.max(axis=1) - xr.min(axis=1)) * (yr.max(axis=1) - yr.min(axis=1))
        i = int(np.argmin(area))
        if best_a is None or area[i] < best_a:
            best_a, best_t = float(area[i]), float(a[i])
    if best_t > math.pi / 4:
        best_t -= math.pi / 2
    return best_t, best_a, a0


def _rot(P, theta):
    """Rotate points counter-clockwise by theta about the origin."""
    c, s = math.cos(theta), math.sin(theta)
    return np.stack([P[:, 0] * c - P[:, 1] * s, P[:, 0] * s + P[:, 1] * c], axis=1)


# =========================================================================== packer
class _Item:
    """One rigid packing unit (an island, or a locked group of overlapping islands)."""
    __slots__ = ("data", "pt_idx", "ea", "eb", "wt", "bases", "area", "islands", "maxdim", "perim")

    def __init__(self, data, islands, fine_angle):
        self.data, self.islands = data, islands
        pt_idx, ea, eb, wt, off = [], [], [], [], 0
        for i in islands:
            idx = data.isl_pts[i]
            lut = np.zeros(len(data.pts), dtype=np.int64)
            lut[idx] = np.arange(len(idx))
            a, b, w = _tri_edges(lut[data.tri_pts[data.isl_tris[i]]], data.pts[idx])
            pt_idx.append(idx)
            ea.append(a + off)
            eb.append(b + off)
            wt.append(w)
            off += len(idx)
        self.pt_idx = np.concatenate(pt_idx)
        self.ea, self.eb, self.wt = np.concatenate(ea), np.concatenate(eb), np.concatenate(wt)
        P = data.pts[self.pt_idx]
        angles = [0.0]
        if fine_angle:
            th, amin, a0 = _min_bbox(P)
            if abs(th) > math.radians(0.5) and amin < a0 * 0.99:
                angles.append(-th)
        self.bases = []
        for ang in angles:
            Q = _rot(P, ang) if ang else P.copy()
            Q -= Q.min(axis=0)
            self.bases.append((ang, Q, Q.max(axis=0)))
        self.area = 0.0
        ext = self.bases[0][2]
        self.maxdim = float(min(max(b[2]) for b in self.bases))
        self.perim = float(ext[0] + ext[1])

    def variants(self, f, quarter):
        out = []
        for bi, (_, Q, ext) in enumerate(self.bases):
            W = max(1, int(math.ceil(ext[0] * f - 1e-7)))
            H = max(1, int(math.ceil(ext[1] * f - 1e-7)))
            M0 = _raster(Q * f, self.ea, self.eb, self.wt, W, H)
            for k in quarter:
                M = M0 if k == 0 else M0.T[:, ::-1] if k == 1 else M0[::-1, ::-1] if k == 2 else M0.T[::-1, :]
                if any(M.shape == o[2].shape and np.array_equal(M, o[2]) for o in out):
                    continue
                out.append((bi, k, np.ascontiguousarray(M), W, H))
        return out

    def placed_uv(self, bi, k, X, Y, W, H, f, G):
        q = self.bases[bi][1] * f
        if k == 0:
            c = q
        elif k == 1:
            c = np.stack([H - q[:, 1], q[:, 0]], axis=1)
        elif k == 2:
            c = np.stack([W - q[:, 0], H - q[:, 1]], axis=1)
        else:
            c = np.stack([q[:, 1], W - q[:, 0]], axis=1)
        return (c + np.array([X, Y], dtype=np.float64)) / G


class _Bin:
    """G x G cell tile as one big-integer bitset (bit = row * stride + col, 1 = free for island cells)."""

    def __init__(self, G, border):
        self.G, self.N = G, G + 1                 # one guard column: runs cannot wrap into the next row
        inner = np.zeros((G, G), dtype=bool)
        inner[border:G - border, border:G - border] = True
        self.free = _to_int(inner, self.N)
        self.top = border
        self.work = 0
        self._c = ({}, {})

    def prepare(self, hmax):
        """Limit the search to the rows that can matter: everything above the highest occupied row is free,
        so the lowest position of any mask up to hmax cells tall lies below top + hmax."""
        lim = min(self.G, self.top + hmax + 1)
        self.work = self.free & ((1 << (lim * self.N)) - 1)
        self._c = ({}, {})

    def _erode(self, L, vert):
        c = self._c[vert]
        e = c.get(L)
        if e is None:
            step = self.N if vert else 1
            p = 1 << (L.bit_length() - 1)
            e = c.get(-p)
            if e is None:
                q, e = 1, self.work
                c[-1] = e
                while q < p:
                    nxt = c.get(-2 * q)
                    if nxt is None:
                        nxt = e & (e >> (q * step))
                        c[-2 * q] = nxt
                    e, q = nxt, 2 * q
            if p != L:
                e = e & (e >> ((L - p) * step))
            c[L] = e
        return e

    def _block(self, L, k, vert):
        """Positions where a block of k stacked runs of length L is free (runs along `vert`, stacked across)."""
        c = self._c[vert]
        key = (L, k)
        v = c.get(key)
        if v is None:
            v = self._erode(L, vert)
            if k > 1:
                step = 1 if vert else self.N
                q = 1
                while 2 * q <= k:
                    nxt = c.get((L, 2 * q))
                    if nxt is None:
                        nxt = v & (v >> (q * step))
                        c[(L, 2 * q)] = nxt
                    v, q = nxt, 2 * q
                if q < k:
                    v = v & (v >> ((k - q) * step))
            c[key] = v
        return v

    @staticmethod
    def _blocks(mask):
        """Runs of the mask merged into blocks of identical consecutive runs: lists (line, start, len, count)."""
        rs, cs, ln = _runs(mask)
        o = np.lexsort((rs, ln, cs))
        rs, cs, ln = rs[o], cs[o], ln[o]
        brk = np.ones(len(rs), dtype=bool)
        brk[1:] = (cs[1:] != cs[:-1]) | (ln[1:] != ln[:-1]) | (rs[1:] != rs[:-1] + 1)
        st = np.flatnonzero(brk)
        cnt = np.diff(np.r_[st, len(rs)])
        return rs[st].tolist(), cs[st].tolist(), ln[st].tolist(), cnt.tolist()

    def find(self, mask):
        """Lowest, then leftmost (Y, X) where the mask's cells are all free; None if there is none."""
        h, w = mask.shape
        if h > self.G or w > self.G:
            return None
        N = self.N
        bh, bv = self._blocks(mask), self._blocks(mask.T)
        feas = None
        if len(bv[0]) < len(bh[0]):
            it = ((a * N + i, L, k, 1) for i, a, L, k in zip(*bv))      # block = (col, start_row, len, count)
        else:
            it = ((i * N + a, L, k, 0) for i, a, L, k in zip(*bh))
        for sh, L, k, vert in it:
            e = self._block(L, k, vert) >> sh
            feas = e if feas is None else feas & e
            if not feas:
                return None
        if not feas:
            return None
        return divmod((feas & -feas).bit_length() - 1, N)

    def place(self, dil, Y0, X0):
        G = self.G
        y0, x0 = max(Y0, 0), max(X0, 0)
        y1, x1 = min(Y0 + dil.shape[0], G), min(X0 + dil.shape[1], G)
        if y1 <= y0 or x1 <= x0:
            return
        self.free &= ~(_to_int(dil[y0 - Y0:y1 - Y0, x0 - X0:x1 - X0], self.N) << (y0 * self.N + x0))
        self.top = max(self.top, y1)


def _grid_params(G, margin_px, texture_size):
    m_cells = margin_px * G / texture_size
    kd = int(math.ceil(m_cells - 1e-9))               # dilation: forbids chessboard cell distance <= kd
    border = int(math.ceil(m_cells / 2.0 - 1e-9))
    return kd, border


def _trial(items, order, s, G, kd, border, quarter, ctx):
    f = s * G
    bn = _Bin(G, border)
    res = [None] * len(items)
    for idx in order:
        ctx.check_cancel()
        vs = items[idx].variants(f, quarter)
        bn.prepare(max(max(v[2].shape) for v in vs))
        best = None
        for bi, k, M, W, H in vs:
            pos = bn.find(M)
            if pos is None:
                continue
            key = (pos[0] + M.shape[0], pos[1])
            if best is None or key < best[0]:
                best = (key, bi, k, M, W, H, pos[1], pos[0])
        if best is None:
            return None
        _, bi, k, M, W, H, X, Y = best
        bn.place(_dilate(M, kd), Y - kd, X - kd)
        res[idx] = (bi, k, X, Y, W, H)
    return res


def _overlap_groups(data, res=512, min_px=3):
    """Union islands whose point-sampled rasters share pixels in the current layout."""
    parent = list(range(data.n_isl))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    mn, mx = data.pts.min(axis=0), data.pts.max(axis=0)
    span = float(max((mx - mn).max(), 1e-12))
    f = (res - 2) / span
    owner = np.full((res, res), -1, dtype=np.int32)
    for i in range(data.n_isl):
        idx = data.isl_pts[i]
        if not len(idx) or not len(data.isl_tris[i]):
            continue
        C = (data.pts[idx] - mn) * f + 1.0
        lut = np.zeros(len(data.pts), dtype=np.int64)
        lut[idx] = np.arange(len(idx))
        ea, eb, wt = _tri_edges(lut[data.tri_pts[data.isl_tris[i]]], C)
        if not len(ea):
            continue
        o = np.floor(C.min(axis=0)).astype(int)
        W, H = (np.ceil(C.max(axis=0)).astype(int) - o).tolist()
        m = _fill_mask(np.concatenate([C[ea] - o, C[eb] - o], axis=1), wt, max(W, 1), max(H, 1))
        reg = owner[o[1]:o[1] + m.shape[0], o[0]:o[0] + m.shape[1]]
        m = m[:reg.shape[0], :reg.shape[1]]
        prev = reg[m]
        who, cnt = np.unique(prev[prev >= 0], return_counts=True)
        for a, c in zip(who.tolist(), cnt.tolist()):
            if c >= min_px:
                ra, rb = find(a), find(i)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
        reg[m & (reg < 0)] = i
    groups = {}
    for i in range(data.n_isl):
        groups.setdefault(find(i), []).append(i)
    return [groups[k] for k in sorted(groups)]


def _auto_grid(n):
    return 1024 if n <= 96 else 768 if n <= 256 else 512


def _pack(ctx, datas, *, texture_size, margin_px, rotations=4, restarts=3, time_budget_s=20.0, grid=None,
          lock_overlapping=False, progress=(0.0, 1.0), max_scale=None):
    """Pack the islands of all datas jointly into one 0-1 tile (pts edited in place). Returns metrics (no QA).
    max_scale: upper bound for the common island scale factor (fixed target texel density)."""
    t0 = time.perf_counter()
    items = []
    for data in datas:
        groups = _overlap_groups(data) if lock_overlapping else [[i] for i in range(data.n_isl)]
        isl_area = data.isl_area()
        for g in groups:
            g = [i for i in g if len(data.isl_pts[i])]
            if g:
                it = _Item(data, g, fine_angle=(rotations == 8))
                it.area = float(sum(isl_area[i] for i in g))
                items.append(it)
    n = len(items)
    if not n:
        raise OperationError("nothing to pack", "empty_mesh")
    maxdim = max(it.maxdim for it in items)
    if maxdim <= 1e-12:
        raise OperationError("all UV islands are degenerate (zero size) - unwrap first", "degenerate_uv")
    quarter = {1: (0,), 2: (0, 1), 4: (0, 1, 2, 3), 8: (0, 1, 2, 3)}[rotations]
    G_final = int(grid) if grid else _auto_grid(n)
    G_search = G_final if G_final <= 384 else max(256, G_final // 2)
    tot_area = float(sum(it.area for it in items))

    def setup(G):
        kd, border = _grid_params(G, margin_px, texture_size)
        inner = (G - 2 * border) / G
        if inner <= 0.05:
            raise OperationError(f"margin_px {margin_px} leaves no room in a {texture_size}px tile",
                                 "margin_too_large")
        s_ub = inner / maxdim
        if tot_area > 1e-14:
            s_ub = min(s_ub, inner / math.sqrt(tot_area))
        if max_scale is not None and max_scale < s_ub:
            s_ub, capped[0] = max_scale, True
        return kd, border, s_ub

    capped = [False]

    rng = random.Random(ctx.seed)
    keys = [[-it.area for it in items], [-it.maxdim for it in items], [-it.perim for it in items]]
    while len(keys) < restarts + 1:
        keys.append([-it.area * (1.0 + 0.4 * rng.uniform(-1.0, 1.0)) for it in items])
    orders = [sorted(range(n), key=lambda i, k=k: (k[i], i)) for k in keys[:restarts + 1]]
    deadline = t0 + time_budget_s
    stats = {"trials": 0, "budget_exhausted": False}
    est_trials = 9 + 2 * restarts + 3

    def over():
        if time.perf_counter() > deadline:
            stats["budget_exhausted"] = True
            return True
        return False

    def fits(s, order, G, kd, border):
        stats["trials"] += 1
        p0, p1 = progress
        ctx.progress(p0 + (p1 - p0) * min(0.98, stats["trials"] / est_trials),
                     f"pack trial {stats['trials']} (grid {G}, scale {s:.4f})")
        return _trial(items, order, s, G, kd, border, quarter, ctx)

    # ---- phase A: largest feasible scale for the default order (search grid)
    kd, border, s_ub = setup(G_search)
    best = None                                   # (scale, placements, grid, order index)
    hi = s_ub * (1.0 + 1e-9)
    s = s_ub * (1.0 - 1e-9) if (n <= 3 or capped[0]) else 0.86 * s_ub   # a density cap usually fits at once
    for _ in range(200):
        r = fits(s, orders[0], G_search, kd, border)
        if r is not None:
            best = (s, r, G_search, 0)
            break
        hi, s = s, s * 0.88
    if best is None:
        raise OperationError("packing failed even at a tiny scale (internal error)", "pack_failed")
    while hi / best[0] > 1.006 and not over():
        mid = math.sqrt(hi * best[0])
        r = fits(mid, orders[0], G_search, kd, border)
        if r is not None:
            best = (mid, r, G_search, 0)
        else:
            hi = mid
    # ---- phase B: other sort orders / seeded random restarts try to beat the best scale
    for oi in range(1, len(orders)):
        step = 1.006
        for _ in range(4):
            s = best[0] * step
            if s >= s_ub or over():
                break
            r = fits(s, orders[oi], G_search, kd, border)
            if r is None:
                break
            best, step = (s, r, G_search, oi), 1.012
    # ---- phase C: redo on the final (finer) grid - less quantisation slop, usually a larger scale
    if G_final != G_search and not over():
        kd2, border2, s_ub2 = setup(G_final)
        order = orders[best[3]]
        s = min(best[0], s_ub2 * (1.0 - 1e-9))
        r = fits(s, order, G_final, kd2, border2)
        if r is not None:
            fine = (s, r, G_final, best[3])
            for _ in range(4):
                s = fine[0] * 1.015
                if s >= s_ub2 or over():
                    break
                r = fits(s, order, G_final, kd2, border2)
                if r is None:
                    break
                fine = (s, r, G_final, best[3])
            best = fine
        else:
            for _ in range(3):
                s *= 0.988
                if over():
                    break
                r = fits(s, order, G_final, kd2, border2)
                if r is not None:
                    best = (s, r, G_final, best[3])
                    break
    s, placements, G, oi = best
    rot_used = {}
    for it, (bi, k, X, Y, W, H) in zip(items, placements):
        it.data.pts[it.pt_idx] = it.placed_uv(bi, k, X, Y, W, H, s * G, G)
        deg = round(math.degrees(it.bases[bi][0]) + 90.0 * k, 3) % 360.0
        rot_used[deg] = rot_used.get(deg, 0) + 1
    kd, border = _grid_params(G, margin_px, texture_size)
    return {"scale": s, "max_scale": max_scale, "scale_capped": bool(max_scale is not None and
                                                                     s >= max_scale * (1.0 - 1e-6)),
            "grid": G, "search_grid": G_search, "cell_px": texture_size / G,
            "margin_cells": kd, "effective_margin_px_guaranteed": kd * texture_size / G,
            "groups": n, "locked_groups": sum(1 for it in items if len(it.islands) > 1),
            "trials": stats["trials"], "budget_exhausted": stats["budget_exhausted"],
            "order_used": oi, "rotations_deg": {str(k): v for k, v in sorted(rot_used.items())},
            "pack_time_s": round(time.perf_counter() - t0, 3),
            "_items": [(datas.index(it.data), it.islands) for it in items]}


_PACK_PARAMS = {
    "margin_px": {"type": "number", "minimum": 0, "default": 8.0,
                  "description": "Minimum gap between islands in pixels at texture_size, chessboard metric "
                                 "(the gap to the tile border is half of it)."},
    "rotations": {"enum": [1, 2, 4, 8], "default": 4,
                  "description": "Orientations tried per island: 1 = keep, 2 = 0/90, 4 = 0/90/180/270, "
                                 "8 = those plus the four quarter turns of the minimal-bounding-box angle."},
    "restarts": {"type": "integer", "minimum": 0, "maximum": 32, "default": 3,
                 "description": "Extra placement orders tried after the area-sorted one (by longest side, by "
                                "perimeter, then seeded random perturbations); the best fill is kept."},
    "time_budget_s": {"type": "number", "exclusiveMinimum": 0, "maximum": 600, "default": 20.0,
                      "description": "Upper bound for the search. If it is hit the best layout found so far "
                                     "is used (budget_exhausted=true; such a result is not reproducible)."},
    "grid": {"type": "integer", "minimum": 128, "maximum": 2048,
             "description": "Working grid (cells per tile side). Default: 1024 up to 96 islands, 768 up to "
                            "256, else 512; the scale search runs on half of it."},
    "lock_overlapping": {"type": "boolean", "default": False,
                         "description": "Keep islands that overlap in the current layout (declared mirrored / "
                                        "stacked islands) together as one rigid group."},
}


def _pack_and_check(ctx, objs, datas, p, progress=(0.0, 1.0)):
    ts = p["texture_size"]
    stats = _pack(ctx, datas, texture_size=ts, margin_px=p["margin_px"], rotations=p["rotations"],
                  restarts=p["restarts"], time_budget_s=p["time_budget_s"], grid=p.get("grid"),
                  lock_overlapping=p["lock_overlapping"], progress=progress, max_scale=p.get("_max_scale"))
    grp = {}
    for gi, (di, isl) in enumerate(stats.pop("_items")):
        for i in isl:
            grp[(di, i)] = gi
    for d in datas:
        d.write()
    if len(datas) == 1:
        qa, m, _ = _qa(objs[0], datas[0].layer_name, ts, mirrored_overlap_declared=p["lock_overlapping"],
                       max_islands_listed=1_000_000, check_cancel=ctx.check_cancel)
        same = m["islands"] == datas[0].n_isl
        if not same:
            ctx.warn(f"island count changed after packing ({datas[0].n_isl} -> {m['islands']})")
        pairs = []
        for k, pr in enumerate(m["overlap_pairs"]):
            a, b = pr["islands"]
            if a != b and not same:                 # ids cannot be mapped to groups: treat as real overlap
                a, b = -1 - 2 * k, -2 - 2 * k
            pairs.append(((0, a), (0, b), pr["pixels"]))
        bounds = {"uv_min": m["uv_min"], "uv_max": m["uv_max"]}
    else:
        qa, pairs = _joint_qa(datas, ts, p["margin_px"], ctx.check_cancel)
        bounds = {"uv_min": qa.pop("uv_min"), "uv_max": qa.pop("uv_max")}
    inter = [(a, b, c) for a, b, c in pairs if a != b and grp.get(a, -1) != grp.get(b, -2)]
    if inter or not qa["in_bounds"]:
        raise OperationError("packer produced overlapping or out-of-tile islands (internal error)", "pack_failed",
                             {"overlap_pairs": [[list(a), list(b), c] for a, b, c in inter[:10]], **bounds})
    self_px = sum(c for a, b, c in pairs if a == b)
    if self_px:
        ctx.warn(f"{self_px} raster pixels are covered twice inside single islands (folded unwrap) - "
                 "packing cannot fix that")
    dens = _density_stats(objs, datas, ts)
    qa.update(stats)
    qa.update({"objects_packed": len(objs), "inter_island_overlap_pairs": 0,
               "locked_overlap_declared": bool(p["lock_overlapping"]), "margin_px_requested": p["margin_px"],
               "texture_size": ts, "texel_density_overall": dens["overall"],
               "texel_density_per_object": dens["per_object"]})
    return qa


@operation(name="uv.pack_pro", category="uv",
           summary="Shape-aware UV packing (own raster/bitset packer): true island shapes, pixel margins, "
                   "global scale search; several objects can share one atlas",
           params={"object": OBJ_REF, "objects": _OBJS, "texture_size": _TEX, **_PACK_PARAMS, "uv_layer": _LAYER},
           required=[], side_effects="moves / rotates (multiples of 90 deg, or the min-bbox angle) / "
                                     "uniformly scales all islands of the UV layer(s) by ONE common factor",
           units="pixels",
           limitations="Give 'object' or 'objects'. Islands are rasterised on a working grid (512-1024 cells by "
                       "default): every gap is "
                       "guaranteed >= margin_px in the chessboard metric but is up to ~2 cells larger than "
                       "requested, so the fill is slightly below a continuous optimum. Greedy bottom-left "
                       "placement with a few orderings - not a global optimum. All islands get the same scale "
                       "(relative texel density is preserved, not normalised - use uv.texel_normalize first, "
                       "with the same 'objects' list for a shared atlas). With 'objects' every object uses its "
                       "active UV layer unless uv_layer names a layer present on all of them; lock_overlapping "
                       "only groups islands of the same object. "
                       "Square tile only, no UDIM, no pinning; hidden faces are packed too. Runtime grows with "
                       "islands x grid^2 (about 1-10 s for 30-300 islands). Fill and padding in the result are "
                       "measured afterwards by the uv.analyze rasteriser (+/-1 raster pixel).",
           examples=[{"object": "Body", "texture_size": 2048, "margin_px": 8},
                     {"objects": ["Body", "Screen", "Screws"], "texture_size": 2048, "margin_px": 8},
                     {"object": "Body", "texture_size": 1024, "margin_px": 4, "rotations": 8, "restarts": 8}],
           mutates=True)
def pack_pro(ctx, p):
    objs = _targets(ctx, p)
    datas = [_UVData(o, p.get("uv_layer")) for o in objs]
    qa = _pack_and_check(ctx, objs, datas, p)
    for o in objs:
        uvmod.set_tiling(o, False)
        ids.bump(o)
    return {"objects": [ctx.describe(o) for o in objs], "metrics": qa}


# =========================================================================== orient
def _orient(data, *, prefer="auto", align_up=False, up_axis="Z"):
    before = data.bbox_area_total()
    rotated, max_deg, aligned = 0, 0.0, 0
    up = {"X": 0, "Y": 1, "Z": 2}[up_axis]
    for i in range(data.n_isl):
        idx = data.isl_pts[i]
        if len(idx) < 2:
            continue
        P = data.pts[idx]
        c = 0.5 * (P.max(axis=0) + P.min(axis=0))
        th, amin, a0 = _min_bbox(P)
        total = 0.0
        if amin < a0 * (1.0 - 1e-4) or (a0 <= 1e-18 and abs(th) > 1e-9):
            P = _rot(P - c, -th) + c
            total -= th
        k = 0
        if align_up:
            k = _up_quarter_turns(data, i, P, idx, up)
            if k is not None:
                aligned += 1
            k = k or 0
        elif prefer != "auto":
            e = P.max(axis=0) - P.min(axis=0)
            if (prefer == "horizontal" and e[1] > e[0] * (1 + 1e-6)) or \
                    (prefer == "vertical" and e[0] > e[1] * (1 + 1e-6)):
                k = 1
        if k:
            P = _rot(P - c, k * math.pi / 2) + c
            total += k * math.pi / 2
        if total:
            data.pts[idx] = P
            rotated += 1
            max_deg = max(max_deg, abs(math.degrees(total)))
    return {"islands": data.n_isl, "rotated": rotated, "aligned_to_up": aligned,
            "max_rotation_deg": max_deg, "bbox_area_before": before, "bbox_area_after": data.bbox_area_total()}


def _up_quarter_turns(data, i, P, idx, up):
    """Quarter turns that bring the 3D up direction closest to +V, or None if the island has no clear up."""
    lut = np.zeros(len(data.pts), dtype=np.int64)
    lut[idx] = np.arange(len(idx))
    tr = data.isl_tris[i]
    t = P[lut[data.tri_pts[tr]]]
    z = data.co[data.loop_vert[data.tri_loops[tr]]][:, :, up]
    e1, e2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    det = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
    ok = np.abs(det) > 1e-14
    if not ok.any():
        return None
    dz1, dz2 = (z[:, 1] - z[:, 0])[ok], (z[:, 2] - z[:, 0])[ok]
    e1, e2, det = e1[ok], e2[ok], det[ok]
    gx = (dz1 * e2[:, 1] - dz2 * e1[:, 1]) / det
    gy = (-dz1 * e2[:, 0] + dz2 * e1[:, 0]) / det
    w = data.tri_a3d[tr][ok]
    sx, sy = float((w * gx).sum()), float((w * gy).sum())
    norm = float((w * np.hypot(gx, gy)).sum())
    if norm <= 1e-12 or math.hypot(sx, sy) < 0.3 * norm:
        return None
    # rotating by k quarter turns maps g -> R^k g; choose k with largest +V component
    cands = [sy, sx, -sy, -sx]                    # k = 0, 1, 2, 3
    return int(np.argmax(cands))


@operation(name="uv.orient", category="uv",
           summary="Rotate every UV island to its minimal-area bounding box (rotating calipers), optionally "
                   "upright to the 3D up axis",
           params={"object": OBJ_REF,
                   "prefer": {"enum": ["auto", "horizontal", "vertical"], "default": "auto",
                              "description": "auto = smallest rotation; horizontal/vertical = long side along U/V."},
                   "align_up": {"type": "boolean", "default": False,
                                "description": "After the min-bbox rotation add quarter turns so that the 3D up "
                                               "axis points to +V in the island (skipped per island when the "
                                               "island has no dominant up direction, e.g. floors or full tubes)."},
                   "up_axis": {"enum": ["X", "Y", "Z"], "default": "Z", "description": "World axis used by align_up."},
                   "uv_layer": _LAYER},
           required=["object"], side_effects="rotates islands about their bounding-box centres",
           units="degrees",
           limitations="Islands are rotated in place and may overlap neighbours afterwards - pack afterwards "
                       "(uv.pack_pro). Minimal bounding box is not always the most readable orientation for "
                       "organic islands.",
           examples=[{"object": "Body"}, {"object": "Wall", "align_up": True}], mutates=True)
def orient(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    data = _UVData(obj, p.get("uv_layer"))
    m = _orient(data, prefer=p["prefer"], align_up=p["align_up"], up_axis=p["up_axis"])
    data.write()
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "metrics": m}


# =========================================================================== straighten
def _grid_coords(Q):
    """Integer grid coordinates for the UV points of an all-quad island, or None if it is not a regular grid."""
    m = len(Q)
    edge_map = {}
    for qi in range(m):
        q = Q[qi]
        if len(set(q)) < 4:
            return None
        for k in range(4):
            a, b = q[k], q[(k + 1) % 4]
            edge_map.setdefault((a, b) if a < b else (b, a), []).append(qi)
    if any(len(v) > 2 for v in edge_map.values()):
        return None
    q0 = Q[0]
    coord = {q0[0]: (0, 0), q0[1]: (1, 0), q0[2]: (1, 1), q0[3]: (0, 1)}
    seen = [False] * m
    seen[0] = True
    stack = [0]
    while stack:
        qi = stack.pop()
        q = Q[qi]
        cs = [coord[v] for v in q]
        cx, cy = sum(c[0] for c in cs) / 4.0, sum(c[1] for c in cs) / 4.0
        for k in range(4):
            a, b = q[k], q[(k + 1) % 4]
            for nq in edge_map[(a, b) if a < b else (b, a)]:
                if nq == qi or seen[nq]:
                    continue
                nn = Q[nq]
                ka, kb = nn.index(a), nn.index(b)
                if (ka + 1) % 4 == kb:
                    kf = ka
                elif (kb + 1) % 4 == ka:
                    kf = kb
                else:
                    return None
                c0, c1 = coord[nn[kf]], coord[nn[(kf + 1) % 4]]
                px, py = -(c1[1] - c0[1]), c1[0] - c0[0]
                if px * (cx - (c0[0] + c1[0]) / 2.0) + py * (cy - (c0[1] + c1[1]) / 2.0) > 0:
                    px, py = -px, -py
                for v, c in ((nn[(kf + 2) % 4], (c1[0] + px, c1[1] + py)),
                             (nn[(kf + 3) % 4], (c0[0] + px, c0[1] + py))):
                    if coord.setdefault(v, c) != c:
                        return None
                seen[nq] = True
                stack.append(nq)
    if not all(seen) or len(set(coord.values())) != len(coord):
        return None
    return coord


def _axis_dev_deg(data, polys):
    """Largest deviation (degrees) of the island's polygon edges from the nearest UV axis."""
    ls, lt = data.loop_start[polys], data.loop_total[polys]
    worst = 0.0
    for nv in np.unique(lt).tolist():
        sel = ls[lt == nv].astype(np.int64)
        idx = sel[:, None] + np.arange(nv)[None]
        A = data.pts[data.pt_of_loop[idx]]
        d = np.roll(A, -1, axis=1) - A
        ok = np.hypot(d[..., 0], d[..., 1]) > 1e-9
        if ok.any():
            a = np.degrees(np.arctan2(d[..., 1], d[..., 0]))[ok] % 90.0
            worst = max(worst, float(np.minimum(a, 90.0 - a).max()))
    return worst


def _straighten(data, *, max_stretch=0.4, max_shear_deg=20.0, island_filter=None):
    isl_area = data.isl_area()
    tot_uv, tot_3d = float(isl_area.sum()), float(data.isl_a3d.sum())
    rows = []
    counts = {"straightened": 0, "not_quads": 0, "not_grid": 0, "too_much_stretch": 0, "too_sheared": 0,
              "degenerate": 0}
    dev_before = dev_after = 0.0
    for i in range(data.n_isl):
        if island_filter is not None and i not in island_filter:
            continue
        polys = data.isl_polys[i]

        def skip(reason, **kw):
            counts[reason] += 1
            rows.append({"island": i, "faces": int(len(polys)), "status": reason, **kw})
        if not len(polys) or (data.loop_total[polys] != 4).any():
            skip("not_quads")
            continue
        lidx = data.loop_start[polys].astype(np.int64)[:, None] + np.arange(4)[None]
        Qp, Qv = data.pt_of_loop[lidx], data.loop_vert[lidx]
        coord = _grid_coords(Qp.tolist())
        if coord is None:
            skip("not_grid")
            continue
        C = data.co[Qv]                                           # (m,4,3)
        nxt, prv = np.roll(C, -1, axis=1) - C, np.roll(C, 1, axis=1) - C
        ln, lp = np.linalg.norm(nxt, axis=2), np.linalg.norm(prv, axis=2)
        if (ln < 1e-12).any() or isl_area[i] <= 1e-14 and tot_uv <= 1e-14:
            skip("degenerate")
            continue
        cosang = np.clip((nxt * prv).sum(axis=2) / (ln * lp), -1.0, 1.0)
        shear = float(np.abs(np.degrees(np.arccos(cosang)) - 90.0).mean())
        if shear > max_shear_deg:
            skip("too_sheared", mean_corner_deviation_deg=shear)
            continue
        ij = np.array([[coord[v] for v in q] for q in Qp.tolist()], dtype=np.int64)   # (m,4,2)
        ij -= ij.reshape(-1, 2).min(axis=0)
        ni, nj = (ij.reshape(-1, 2).max(axis=0)).tolist()
        ij_n = np.roll(ij, -1, axis=1)
        along_i = ij[..., 1] == ij_n[..., 1]                      # edge runs in i direction
        col = np.minimum(ij[..., 0], ij_n[..., 0])[along_i]
        row = np.minimum(ij[..., 1], ij_n[..., 1])[~along_i]
        wcol = np.bincount(col, ln[along_i], minlength=ni) / np.maximum(np.bincount(col, minlength=ni), 1)
        wrow = np.bincount(row, ln[~along_i], minlength=nj) / np.maximum(np.bincount(row, minlength=nj), 1)
        U, V = np.r_[0.0, np.cumsum(wcol)], np.r_[0.0, np.cumsum(wrow)]
        qi0, qj0 = ij[..., 0].min(axis=1), ij[..., 1].min(axis=1)
        q_uv = wcol[qi0] * wrow[qj0]
        new_area = float(q_uv.sum())
        if new_area <= 1e-18:
            skip("degenerate")
            continue
        q_3d = data.poly_a3d[polys]
        ok = q_3d > 1e-14
        stretch = 0.0
        if ok.any():
            ratio = (q_uv[ok] / q_uv[ok].sum()) / (q_3d[ok] / q_3d[ok].sum())
            stretch = float(np.abs(np.log2(ratio)).max())
        if stretch > max_stretch:
            skip("too_much_stretch", max_abs_log2_area_ratio=stretch)
            continue
        if isl_area[i] > 1e-14:
            f = math.sqrt(isl_area[i] / new_area)
        else:
            f = math.sqrt(tot_uv / tot_3d) if tot_3d > 0 and tot_uv > 0 else 1.0
        # keep the island's original orientation: compare grid axes with the original UV directions
        old = data.pts[Qp]
        d_old = np.roll(old, -1, axis=1) - old
        sgn_i = (ij_n[..., 0] - ij[..., 0])[along_i][:, None]
        sgn_j = (ij_n[..., 1] - ij[..., 1])[~along_i][:, None]
        a = (d_old[along_i] * sgn_i).sum(axis=0)
        b = (d_old[~along_i] * sgn_j).sum(axis=0)
        pid = Qp.ravel()
        gi, gj = U[ij[..., 0].ravel()] * f, V[ij[..., 1].ravel()] * f
        if abs(a[0]) >= abs(a[1]):
            new = np.stack([gi * (1.0 if a[0] >= 0 else -1.0), gj * (1.0 if b[1] >= 0 else -1.0)], axis=1)
        else:
            new = np.stack([gj * (1.0 if b[0] >= 0 else -1.0), gi * (1.0 if a[1] >= 0 else -1.0)], axis=1)
        idx = data.isl_pts[i]
        c_old = 0.5 * (data.pts[idx].max(axis=0) + data.pts[idx].min(axis=0))
        dev_before = max(dev_before, _axis_dev_deg(data, polys))
        new += c_old - 0.5 * (new.max(axis=0) + new.min(axis=0))
        data.pts[pid] = new
        dev_after = max(dev_after, _axis_dev_deg(data, polys))
        counts["straightened"] += 1
        rows.append({"island": i, "faces": int(len(polys)), "status": "straightened", "grid": [ni, nj],
                     "max_abs_log2_area_ratio": stretch, "mean_corner_deviation_deg": shear})
    return {"islands": data.n_isl, **counts, "max_axis_deviation_deg_before": dev_before,
            "max_axis_deviation_deg_after": dev_after, "per_island": rows[:200]}


@operation(name="uv.straighten", category="uv",
           summary="Rectify quad-grid UV islands to an axis-aligned grid with 3D-proportional spacing",
           params={"object": OBJ_REF,
                   "max_stretch": {"type": "number", "minimum": 0, "maximum": 8, "default": 0.4,
                                   "description": "Skip an island if straightening would change a quad's relative "
                                                  "area by more than this (|log2| of UV/3D area ratio; 0.4 = 32%)."},
                   "max_shear_deg": {"type": "number", "minimum": 0, "maximum": 90, "default": 20.0,
                                     "description": "Skip an island whose 3D quad corners deviate from 90 degrees "
                                                    "by more than this on average (rectifying would shear it)."},
                   "faces": {"type": "array", "items": {"type": "integer", "minimum": 0}, "maxItems": 100000,
                             "description": "Only islands containing one of these face indices (default: all)."},
                   "uv_layer": _LAYER},
           required=["object"], side_effects="rewrites the UVs of every island that is a regular quad grid",
           units="UV units, degrees",
           limitations="Only islands made purely of quads whose UV connectivity is a regular grid (no poles inside "
                       "the island, no wrap-around) are straightened; everything else is left untouched and listed "
                       "with a reason. Column/row spacing is the average 3D edge length, so non-developable "
                       "patches (torus, sphere bands) trade area distortion for straight lines - bounded by "
                       "max_stretch. Island area and bounding-box centre are preserved; islands may overlap "
                       "neighbours afterwards (pack afterwards).",
           examples=[{"object": "Pipe"}, {"object": "Belt", "max_stretch": 1.0}], mutates=True)
def straighten(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    data = _UVData(obj, p.get("uv_layer"))
    filt = set(data.islands_of_faces(p["faces"])) if p.get("faces") else None
    m = _straighten(data, max_stretch=p["max_stretch"], max_shear_deg=p["max_shear_deg"], island_filter=filt)
    data.write()
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "metrics": m}


# =========================================================================== texel density
def _texel_normalize(ctx, datas, *, texture_size, target_px_per_m=None, exceptions=()):
    """Scale islands of all datas to one common density. exceptions: [{face, factor?, _obj index}]."""
    per = []
    for di, data in enumerate(datas):
        area, a3 = data.isl_area(), data.isl_a3d
        ok = (area > 1e-14) & (a3 > 1e-14)
        skip, factor = set(), {}
        for ex in exceptions:
            if ex.get("_obj", 0) != di:
                continue
            isl = data.islands_of_faces([ex["face"]])[0]
            if ex.get("factor") is None:
                skip.add(isl)
            else:
                factor[isl] = float(ex["factor"])
        per.append((data, area, a3, ok, skip, factor))
    if not any(ok.any() for _, _, _, ok, _, _ in per):
        raise OperationError("no island with measurable UV and 3D area", "degenerate_uv")
    if target_px_per_m is not None:
        target = target_px_per_m / texture_size
    else:
        su = s3 = 0.0
        for strict in (True, False):
            su = s3 = 0.0
            for data, area, a3, ok, skip, factor in per:
                use = ok.copy()
                if strict:
                    use[list(skip | set(factor))] = False
                su, s3 = su + float(area[use].sum()), s3 + float(a3[use].sum())
            if s3 > 0 and su > 0:
                break
        target = math.sqrt(su / s3)
    scaled = n_skip = n_fac = degen = n_isl = 0
    smin, smax = math.inf, 0.0
    for data, area, a3, ok, skip, factor in per:
        n_isl += data.n_isl
        degen += int((~ok).sum())
        n_skip += len(skip)
        n_fac += len(factor)
        for i in range(data.n_isl):
            if not ok[i] or i in skip:
                continue
            sc = target * factor.get(i, 1.0) / math.sqrt(area[i] / a3[i])
            idx = data.isl_pts[i]
            P = data.pts[idx]
            c = 0.5 * (P.max(axis=0) + P.min(axis=0))
            data.pts[idx] = (P - c) * sc + c
            scaled += 1
            smin, smax = min(smin, sc), max(smax, sc)
    if degen:
        ctx.warn(f"{degen} islands have zero UV or 3D area and were not scaled")
    return {"islands": n_isl, "scaled": scaled, "skipped_exceptions": n_skip, "factor_exceptions": n_fac,
            "degenerate_islands": degen, "target_px_per_m": target * texture_size, "texture_size": texture_size,
            "scale_min": smin if scaled else None, "scale_max": smax if scaled else None}


def _island_density(datas, texture_size):
    """Area-weighted per-island texel density statistics (px/m) over all datas."""
    ds, ws = [], []
    for data in datas:
        area, a3 = data.isl_area(), data.isl_a3d
        ok = (area > 1e-14) & (a3 > 1e-14)
        ds.append(np.sqrt(area[ok] / a3[ok]) * texture_size)
        ws.append(a3[ok])
    d, w = np.concatenate(ds), np.concatenate(ws)
    if not len(d):
        return None
    mean, std = uvmod._wstats(d, w)
    return {"mean_px_per_m": mean, "cv": (std / mean) if mean else None,
            "min_px_per_m": float(d.min()), "max_px_per_m": float(d.max())}


@operation(name="uv.texel_normalize", category="uv",
           summary="Scale every UV island (of one or several objects) to the same texel density",
           params={"object": OBJ_REF, "objects": _OBJS, "texture_size": _TEX,
                   "target_px_per_m": {"type": "number", "exclusiveMinimum": 0,
                                       "description": "Target density in pixels per metre at texture_size. "
                                                      "Default: the area-weighted average over all listed "
                                                      "objects (total UV area kept)."},
                   "exceptions": {"type": "array", "maxItems": 10000, "default": [],
                                  "items": {"type": "object", "additionalProperties": False, "required": ["face"],
                                            "properties": {"face": {"type": "integer", "minimum": 0,
                                                                    "description": "Any face index of the island."},
                                                           "object": OBJ_REF,
                                                           "factor": {"type": "number", "exclusiveMinimum": 0,
                                                                      "description": "Density multiplier for this "
                                                                                     "island; omit to leave the "
                                                                                     "island untouched."}}},
                                  "description": "Documented density exceptions (e.g. a face plate at 2x, hidden "
                                                 "undersides at 0.5x). 'object' = owner of the face (default: "
                                                 "the first object)."},
                   "uv_layer": _LAYER},
           required=[], side_effects="scales islands about their bounding-box centres",
           units="px/m",
           limitations="Give 'object' or 'objects'. Equalises the density PER ISLAND (UV area / world-space 3D "
                       "area, object scale included); "
                       "stretch inside an island is not changed. Islands may overlap or leave 0-1 afterwards - "
                       "pack afterwards (uv.pack_pro with the same objects keeps relative scale, so a target "
                       "density is rescaled by the packer's global factor).",
           examples=[{"object": "Body"}, {"objects": ["Body", "Screen", "Screws"], "texture_size": 2048},
                     {"object": "Head", "exceptions": [{"face": 12, "factor": 2.0}]}], mutates=True)
def texel_normalize(ctx, p):
    objs = _targets(ctx, p)
    datas = [_UVData(o, p.get("uv_layer")) for o in objs]
    exc = []
    for ex in p["exceptions"]:
        e = dict(ex)
        if e.get("object"):
            o = ctx.resolve(e["object"], expect_type="MESH", managed=True)
            if o not in objs:
                raise OperationError(f"exception object '{o.name}' is not among the processed objects",
                                     "invalid_params")
            e["_obj"] = objs.index(o)
        exc.append(e)
    ts = p["texture_size"]
    before = _island_density(datas, ts)
    m = _texel_normalize(ctx, datas, texture_size=ts, target_px_per_m=p.get("target_px_per_m"), exceptions=exc)
    m["island_density_before"], m["island_density_after"] = before, _island_density(datas, ts)
    dens = _density_stats(objs, datas, ts)
    m["texel_density_overall"], m["texel_density_per_object"] = dens["overall"], dens["per_object"]
    for d in datas:
        d.write()
    for o in objs:
        ids.bump(o)
    return {"objects": [ctx.describe(o) for o in objs], "metrics": m}


# =========================================================================== automatic seams
class _Topo:
    """Mesh connectivity for seam search: corner classes (a vertex seen from one side of the seams), charts,
    boundary loops and genus per chart."""

    def __init__(self, obj, vis_weight):
        me = obj.data
        self.me = me
        ne, nl, npoly = len(me.edges), len(me.loops), len(me.polygons)
        self.ne = ne
        ev = np.empty(ne * 2, dtype=np.int32)
        me.edges.foreach_get("vertices", ev)
        self.ev = ev.reshape(-1, 2)
        self.lv = np.empty(nl, dtype=np.int32)
        self.le = np.empty(nl, dtype=np.int32)
        me.loops.foreach_get("vertex_index", self.lv)
        me.loops.foreach_get("edge_index", self.le)
        ls = np.empty(npoly, dtype=np.int32)
        lt = np.empty(npoly, dtype=np.int32)
        me.polygons.foreach_get("loop_start", ls)
        me.polygons.foreach_get("loop_total", lt)
        self.ls, self.lt, self.npoly = ls, lt, npoly
        self.hidden = np.zeros(npoly, dtype=bool)
        me.polygons.foreach_get("hide", self.hidden)
        loop_poly = np.empty(nl, dtype=np.int64)
        for f in range(npoly):
            loop_poly[ls[f]:ls[f] + lt[f]] = f
        self.loop_poly = loop_poly
        co = np.empty(len(me.vertices) * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        M = np.array(obj.matrix_world, dtype=np.float64)
        self.co = co.reshape(-1, 3).astype(np.float64) @ M[:3, :3].T + M[:3, 3]
        self.elen = np.linalg.norm(self.co[self.ev[:, 0]] - self.co[self.ev[:, 1]], axis=1)
        # edge -> loops (sides)
        self.edge_loops = [[] for _ in range(ne)]
        for l, e in enumerate(self.le.tolist()):
            self.edge_loops[e].append(l)
        # visibility-aware cut cost per edge
        N3 = np.linalg.inv(M[:3, :3]).T
        cost = self.elen.copy()
        self.angle = np.zeros(ne)
        bm = bmesh.new()
        try:
            bm.from_mesh(me)
            bm.edges.ensure_lookup_table()
            for e in bm.edges:
                if len(e.link_faces) != 2:
                    continue
                ang = e.calc_face_angle(0.0)
                self.angle[e.index] = ang
                nrm = N3 @ np.array(e.link_faces[0].normal + e.link_faces[1].normal, dtype=np.float64)
                ln = float(np.linalg.norm(nrm))
                ny, nz = (float(nrm[1]) / ln, float(nrm[2]) / ln) if ln > 1e-12 else (0.0, 0.0)
                f = 1.0 - 0.6 * min(ang / (math.pi / 3.0), 1.0)              # creases hide seams
                if not e.is_convex and ang > math.radians(5.0):
                    f *= 1.0 - 0.5 * vis_weight                             # concave = rarely seen
                f *= 1.0 - 0.4 * vis_weight * max(-nz, 0.0)                 # bottom-facing
                f *= 1.0 - 0.25 * vis_weight * ny                           # back (+Y) cheaper, front dearer
                cost[e.index] *= max(f, 0.05)
        finally:
            bm.free()
        self.cost = cost
        self.seam = np.zeros(ne, dtype=bool)

    def loop_at(self, f, v):
        s = int(self.ls[f])
        for l in range(s, s + int(self.lt[f])):
            if self.lv[l] == v:
                return l
        raise OperationError("internal error: vertex not in face", "internal")

    def build(self):
        """(Re)compute charts and corner classes for the current seams."""
        nl = len(self.lv)
        par = list(range(nl))                       # corner (loop) union-find
        fpar = list(range(self.npoly))

        def find(p, a):
            while p[a] != a:
                p[a] = p[p[a]]
                a = p[a]
            return a
        seam = self.seam
        self.interior = np.zeros(self.ne, dtype=bool)
        for e in range(self.ne):
            sides = self.edge_loops[e]
            if len(sides) != 2 or seam[e]:
                continue
            f1, f2 = int(self.loop_poly[sides[0]]), int(self.loop_poly[sides[1]])
            if f1 == f2 or self.hidden[f1] or self.hidden[f2]:
                continue
            self.interior[e] = True
            r1, r2 = find(fpar, f1), find(fpar, f2)
            if r1 != r2:
                fpar[max(r1, r2)] = min(r1, r2)
            for v in self.ev[e].tolist():
                a, b = find(par, self.loop_at(f1, v)), find(par, self.loop_at(f2, v))
                if a != b:
                    par[max(a, b)] = min(a, b)
        self.cls = np.array([find(par, l) for l in range(nl)], dtype=np.int64)
        self.face_chart = np.array([find(fpar, f) for f in range(self.npoly)], dtype=np.int64)
        charts = {}
        for f in range(self.npoly):
            if not self.hidden[f]:
                charts.setdefault(int(self.face_chart[f]), []).append(f)
        self.charts = charts

    def chart_graph(self, faces):
        """Adjacency in corner-class space. Returns (interior adjacency, full adjacency, boundary sides)."""
        adj, full, bsides = {}, {}, []
        seen_e = set()
        cls, lv = self.cls, self.lv
        for f in faces:
            s, n = int(self.ls[f]), int(self.lt[f])
            for k in range(n):
                l, l2 = s + k, s + (k + 1) % n
                e = int(self.le[l])
                ca, cb = int(cls[l]), int(cls[l2])
                ln = float(self.elen[e])
                full.setdefault(ca, []).append((cb, e, ln))
                full.setdefault(cb, []).append((ca, e, ln))
                if self.interior[e]:
                    if e not in seen_e:
                        seen_e.add(e)
                        c = float(self.cost[e])
                        adj.setdefault(ca, []).append((cb, e, c))
                        adj.setdefault(cb, []).append((ca, e, c))
                else:
                    bsides.append((ca, cb, e))
        return adj, full, bsides, len(seen_e)

    def chart_topology(self, faces):
        adj, full, bsides, n_int = self.chart_graph(faces)
        classes = set(full)
        chi = len(classes) - (n_int + len(bsides)) + len(faces)
        par = {}

        def find(a):
            par.setdefault(a, a)
            while par[a] != a:
                par[a] = par[par[a]]
                a = par[a]
            return a
        for ca, cb, _ in bsides:
            ra, rb = find(ca), find(cb)
            if ra != rb:
                par[max(ra, rb)] = min(ra, rb)
        loops = {}
        for ca, cb, _ in bsides:
            loops.setdefault(find(ca), set()).update((ca, cb))
        loops = [loops[k] for k in sorted(loops)]
        genus = (2 - chi - len(loops)) // 2
        return adj, full, loops, genus

    def class_vert(self, c):
        return int(self.lv[c])


def _dijkstra(adj, sources, targets=None, widx=2):
    """Multi-source Dijkstra. Returns (dist, prev) or, with targets, (reached_target, dist, prev)."""
    dist, prev = {}, {}
    heap = [(0.0, s) for s in sorted(sources)]
    for _, s in heap:
        dist[s] = 0.0
    heapq.heapify(heap)
    while heap:
        d, u = heapq.heappop(heap)
        if d > dist.get(u, math.inf):
            continue
        if targets is not None and u in targets:
            return u, dist, prev
        for nb in adj.get(u, ()):
            nd = d + nb[widx]
            if nd < dist.get(nb[0], math.inf):
                dist[nb[0]] = nd
                prev[nb[0]] = (u, nb[1])
                heapq.heappush(heap, (nd, nb[0]))
    return (None, dist, prev) if targets is not None else (dist, prev)


def _path_edges(prev, end):
    out = []
    while end in prev:
        end, e = prev[end]
        out.append(e)
    return out


def _farthest(dist, pool):
    best, bd = None, -1.0
    for c in sorted(pool):
        d = dist.get(c)
        if d is not None and d > bd:
            best, bd = c, d
    return best


def _central(adj, full, boundary):
    """Copy of the interior adjacency whose costs grow towards the chart boundary, so that a cut runs through
    the middle of the island instead of shaving a sliver off its edge."""
    if not boundary:
        return adj
    dist, _ = _dijkstra(full, boundary)
    dmax = max(dist.values()) if dist else 0.0
    if dmax <= 0.0:
        return adj
    return {u: [(v, e, c / (0.25 + 0.5 * (dist.get(u, 0.0) + dist.get(v, 0.0)) / dmax)) for v, e, c in nbs]
            for u, nbs in adj.items()}


def _main_component(adj, pool):
    """Classes of *pool* inside the interior-connected component that holds most of them."""
    seen, best = set(), []
    for c in sorted(pool):
        if c in seen or c not in adj:
            continue
        comp, stack = {c}, [c]
        while stack:
            for nb in adj.get(stack.pop(), ()):
                if nb[0] not in comp:
                    comp.add(nb[0])
                    stack.append(nb[0])
        seen |= comp
        mine = [x for x in pool if x in comp]
        if len(mine) > len(best):
            best = mine
    return best


def _cut_between_farthest(topo, adj, full, pool, central=False):
    """Seam along the cheapest interior path between two (approximately) farthest classes of *pool*."""
    boundary = list(pool)
    pool = _main_component(adj, set(pool))
    if len(pool) < 2:
        return []
    start = min(pool, key=lambda c: (topo.class_vert(c), c))
    d0, _ = _dijkstra(full, [start])
    a = _farthest(d0, pool)
    d1, _ = _dijkstra(full, [a])
    b = _farthest(d1, [c for c in pool if c != a])
    if a is None or b is None:
        return []
    if central:
        adj = _central(adj, full, boundary)
    hit, dist, prev = _dijkstra(adj, [a], {b})
    if hit is None:                                  # not connected through interior edges
        b = _farthest(dist, [c for c in pool if c != a])
        if b is None:
            return []
    return _path_edges(prev, b)


def _cut_across(topo, faces, adj, full, pool):
    """Seam across the waist of a long island: from the boundary point half-way along the island to the
    nearest boundary point on the opposite side."""
    _, _, bsides, _ = topo.chart_graph(faces)
    cand = _main_component(adj, set(pool))
    if len(cand) < 2:
        return []
    start = min(cand, key=lambda c: (topo.class_vert(c), c))
    d0, _ = _dijkstra(full, [start])
    a = _farthest(d0, cand)
    da, _ = _dijkstra(full, [a])
    dmax = max((da.get(c, 0.0) for c in cand), default=0.0)
    if dmax <= 0.0:
        return []
    rel = {c: da.get(c, 0.0) / dmax for c in cand}
    b1 = min(cand, key=lambda c: (abs(rel[c] - 0.5), c))
    bgraph, total = {}, 0.0
    for ca, cb, e in bsides:
        ln = float(topo.elen[e])
        total += ln
        bgraph.setdefault(ca, []).append((cb, e, ln))
        bgraph.setdefault(cb, []).append((ca, e, ln))
    db, _ = _dijkstra(bgraph, [b1])
    targets = {c for c in cand if c != b1 and 0.25 <= rel[c] <= 0.75 and db.get(c, math.inf) >= 0.15 * total}
    if not targets:
        return []
    hit, _, prev = _dijkstra(adj, [b1], targets)
    return _path_edges(prev, hit) if hit is not None else []


def _cut_handle(topo, adj, faces):
    """Short generator loop found by a tree-cotree decomposition (cuts one handle of the chart). The loop
    always passes through the tree root, so the search is repeated from a vertex of the best loop."""
    fset = set(faces)


    def attempt(root):
        dist, prev = _dijkstra(adj, [root])
        tree = {e for (_, e) in prev.values()}
        seen, stack, cotree = {faces[0]}, [faces[0]], set()
        while stack:                              # dual spanning tree over interior edges not in the primal tree
            f = stack.pop()
            s0, n = int(topo.ls[f]), int(topo.lt[f])
            for l in range(s0, s0 + n):
                e = int(topo.le[l])
                if not topo.interior[e] or e in tree:
                    continue
                for l2 in topo.edge_loops[e]:
                    g = int(topo.loop_poly[l2])
                    if g not in seen and g in fset:
                        seen.add(g)
                        cotree.add(e)
                        stack.append(g)
        best = None
        for u in sorted(adj):
            for (v, e, c) in adj[u]:
                if u < v and e not in tree and e not in cotree and u in dist and v in dist:
                    tot = dist[u] + dist[v] + c
                    if best is None or (tot, e) < best[:2]:
                        best = (tot, e, u, v)
        if best is None:
            return None
        _, e, u, v = best
        pu, pv = _path_edges(prev, u), _path_edges(prev, v)
        common = set(pu) & set(pv)
        loop = [e] + [x for x in pu if x not in common] + [x for x in pv if x not in common]
        return float(sum(topo.cost[x] for x in loop)), loop, (u if dist[u] >= dist[v] else v)

    best = None
    root = min(adj, key=lambda c: (topo.class_vert(c), c))
    for _ in range(4):
        r = attempt(root)
        if r is None:
            break
        if best is not None and r[0] >= best[0] - 1e-12:
            break
        best, root = r, r[2]
    return best[1] if best else []


def _topology_cuts(ctx, topo, max_rounds=64):
    """Cut every chart open into a disc: connect boundary loops, cut handles, slit closed surfaces."""
    log = {"loop_connections": 0, "handle_cuts": 0, "closed_slits": 0, "unresolved_charts": 0}
    for _ in range(max_rounds):
        ctx.check_cancel()
        topo.build()
        changed = False
        unresolved = 0
        for cid in sorted(topo.charts):
            faces = topo.charts[cid]
            adj, full, loops, genus = topo.chart_topology(faces)
            cut, kind = [], None
            if len(loops) >= 2:
                src = max(loops, key=lambda s: (len(s), -min(s)))
                tg = set().union(*[s for s in loops if s is not src]) - src
                hit, _, prev = _dijkstra(adj, src, tg)
                cut, kind = (_path_edges(prev, hit) if hit is not None else []), "loop_connections"
            elif genus > 0:
                cut, kind = (_cut_handle(topo, adj, faces) if adj else []), "handle_cuts"
            elif not loops:
                cut, kind = _cut_between_farthest(topo, adj, full, list(adj)), "closed_slits"
            else:
                continue
            cut = [e for e in cut if not topo.seam[e]]
            if cut:
                topo.seam[cut] = True
                log[kind] += 1
                changed = True
            else:
                unresolved += 1
        log["unresolved_charts"] = unresolved
        if not changed:
            break
    topo.build()
    return log


def _chart_stretch(obj, topo, layer_name):
    """Per chart of the trial unwrap: (stretch, span). stretch = area-weighted mean |log2 area ratio| + mean
    angle error / 90deg; span = long side of the minimal bounding box in metres (UV size / island density)
    divided by sqrt(total surface area) - a span above 1 caps the atlas fill at 1/span^2."""
    d = _UVDataLite(obj, layer_name)
    chart = topo.face_chart[d.tri_poly]
    vis = ~topo.hidden[d.tri_poly]
    a_uv, a_3d = np.abs(d.a_uv), d.a_3d
    n = topo.npoly
    A_uv = np.bincount(chart[vis], a_uv[vis], minlength=n)
    A_3d = np.bincount(chart[vis], a_3d[vis], minlength=n)
    ok = vis & (a_3d > 1e-14)
    lg = np.full(len(a_uv), 4.0)
    good = ok & (a_uv > 1e-14) & (A_uv[chart] > 1e-14)
    lg[good] = np.minimum(np.abs(np.log2((a_uv[good] / A_uv[chart[good]]) / (a_3d[good] / A_3d[chart[good]]))), 4.0)
    flipped = ok & (np.sign(d.a_uv) != np.sign(np.bincount(chart, d.a_uv, minlength=n))[chart])
    lg[flipped] = 4.0
    ang = np.zeros(len(a_uv))
    ang[good] = d.angle_err[good] / 90.0
    w = np.where(ok, a_3d, 0.0)
    num = np.bincount(chart, w * (lg + ang), minlength=n)
    den = np.bincount(chart, w, minlength=n)
    stretch = {c: (float(num[c] / den[c]) if den[c] > 0 else 0.0) for c in topo.charts}
    total = float(A_3d.sum())
    groups = _group_indices(topo.face_chart[topo.loop_poly], n)
    span = {}
    for c in topo.charts:
        span[c] = 0.0
        if A_uv[c] > 1e-14 and A_3d[c] > 1e-14 and total > 0:
            P = d.uv[groups[c]]
            th, _, _ = _min_bbox(P)
            Q = _rot(P, -th)
            span[c] = float((Q.max(axis=0) - Q.min(axis=0)).max() / math.sqrt(A_uv[c] / A_3d[c]) / math.sqrt(total))
    return stretch, span


class _UVDataLite:
    """Triangle UV / 3D areas and angle errors of a layer (no island detection)."""

    def __init__(self, obj, layer_name):
        me = obj.data
        layer = me.uv_layers[layer_name]
        uv = np.empty(len(me.loops) * 2, dtype=np.float32)
        layer.data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2).astype(np.float64)
        uv[~np.isfinite(uv)] = 0.0
        self.uv = uv
        lv = np.empty(len(me.loops), dtype=np.int32)
        me.loops.foreach_get("vertex_index", lv)
        co = np.empty(len(me.vertices) * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        M = np.array(obj.matrix_world, dtype=np.float64)
        co = co.reshape(-1, 3).astype(np.float64) @ M[:3, :3].T + M[:3, 3]
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        tl = np.empty(nt * 3, dtype=np.int32)
        me.loop_triangles.foreach_get("loops", tl)
        tl = tl.reshape(-1, 3)
        self.tri_poly = np.empty(nt, dtype=np.int32)
        me.loop_triangles.foreach_get("polygon_index", self.tri_poly)
        t, c = uv[tl], co[lv[tl]]
        e1, e2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
        self.a_uv = 0.5 * (e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])
        self.a_3d = 0.5 * np.linalg.norm(np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0]), axis=1)

        def angles(pts):
            out = []
            for i in range(3):
                a, b = pts[:, (i + 1) % 3] - pts[:, i], pts[:, (i + 2) % 3] - pts[:, i]
                with np.errstate(divide="ignore", invalid="ignore"):
                    cs = (a * b).sum(axis=1) / (np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1))
                out.append(np.degrees(np.arccos(np.clip(cs, -1.0, 1.0))))
            return np.stack(out, axis=1)
        err = np.abs(angles(c) - angles(t)).mean(axis=1)
        self.angle_err = np.where(np.isfinite(err), err, 90.0)


def _unwrap_all(obj, method, layer_name):
    me = obj.data
    me.uv_layers.active = me.uv_layers[layer_name]
    with uvmod.edit_mode(obj):
        uvmod._run(bpy.ops.uv.unwrap, "uv.unwrap", method=method, fill_holes=True, correct_aspect=True,
                   margin=0.001)


def _auto_seams(ctx, obj, *, sharp_angle_deg=60.0, mark_boundary=True, clear_existing=True, max_stretch=0.25,
                max_iterations=6, max_islands=256, min_island_faces=4, visibility_weight=0.6, max_span=1.25,
                unwrap_method="ANGLE_BASED", progress=(0.0, 1.0)):
    uvmod._require_object_mode(obj)
    me = obj.data
    if not len(me.polygons):
        raise OperationError(f"'{obj.name}' has no faces", "empty_mesh")
    if len(me.uv_layers) >= 8 and me.uv_layers.get(TRIAL_LAYER) is None:
        raise OperationError("mesh already has 8 UV layers; one free slot is needed for the trial unwrap",
                             "uv_layer_limit")
    topo = _Topo(obj, visibility_weight)
    old = np.zeros(topo.ne, dtype=bool)
    me.edges.foreach_get("use_seam", old)
    seams_before = int(old.sum())
    seam = np.zeros(topo.ne, dtype=bool) if clear_existing else old.copy()
    n_sides = np.array([len(s) for s in topo.edge_loops])
    sharp = (n_sides == 2) & (topo.angle >= math.radians(sharp_angle_deg) - 1e-6)
    seam |= sharp
    if mark_boundary:
        seam |= n_sides == 1
    topo.seam = seam
    # sharp seams that do not separate anything (dangling creases inside one chart) only fragment the island
    # borders; drop them - the distortion loop re-cuts where a relief cut is really needed
    topo.build()
    pruned = 0
    keep = np.zeros(topo.ne, dtype=bool) if clear_existing else old
    for e in np.flatnonzero(sharp & seam & ~keep).tolist():
        sides = topo.edge_loops[e]
        if topo.face_chart[topo.loop_poly[sides[0]]] == topo.face_chart[topo.loop_poly[sides[1]]]:
            seam[e] = False
            pruned += 1
    base = int(seam.sum())
    tlog = _topology_cuts(ctx, topo)
    after_topo = int(topo.seam.sum())
    prev_active = me.uv_layers.active.name if me.uv_layers.active else None
    prev_render = next((l.name for l in me.uv_layers if l.active_render), None)
    if me.uv_layers.get(TRIAL_LAYER) is None:
        me.uv_layers.new(name=TRIAL_LAYER, do_init=False)
    iters, converged, splits = [], False, 0
    kinds = {"stretch_splits": 0, "span_splits": 0}
    try:
        for it in range(max_iterations + 1):
            ctx.check_cancel()
            ctx.progress(progress[0] + (progress[1] - progress[0]) * it / (max_iterations + 1),
                         f"auto seams: trial unwrap {it + 1}")
            me.edges.foreach_set("use_seam", topo.seam)
            me.update()
            _unwrap_all(obj, unwrap_method, TRIAL_LAYER)
            st, span = _chart_stretch(obj, topo, TRIAL_LAYER)
            long_ = [c for c in sorted(span) if span[c] > max_span and st[c] <= max_stretch
                     and len(topo.charts[c]) >= min_island_faces]
            bad = sorted((c for c in st if st[c] > max_stretch and len(topo.charts[c]) >= min_island_faces
                          and c not in long_), key=lambda c: (-st[c], c))
            iters.append({"iteration": it, "islands": len(topo.charts), "seams": int(topo.seam.sum()),
                          "worst_stretch": max(st.values()) if st else 0.0, "islands_over_threshold": len(bad),
                          "worst_span": max(span.values()) if span else 0.0, "islands_over_span": len(long_)})
            if not bad and not long_:
                converged = True
                break
            if it == max_iterations or len(topo.charts) >= max_islands:
                break
            cut_any = False
            for c in long_ + bad:
                if len(topo.charts) + splits >= max_islands:
                    break
                faces = topo.charts[c]
                adj, full, loops, _ = topo.chart_topology(faces)
                pool = set().union(*loops) if loops else set(adj)
                cut, kind = [], "stretch_splits"
                if c in long_:
                    cut, kind = _cut_across(topo, faces, adj, full, pool), "span_splits"
                if not cut:
                    cut, kind = _cut_between_farthest(topo, adj, full, pool, central=True), "stretch_splits"
                cut = [e for e in cut if not topo.seam[e]]
                if cut:
                    topo.seam[cut] = True
                    cut_any = True
                    splits += 1
                    kinds[kind] += 1
            if not cut_any:
                break
            topo.build()
    finally:
        lay = me.uv_layers.get(TRIAL_LAYER)
        if lay is not None:
            me.uv_layers.remove(lay)
        if prev_active and me.uv_layers.get(prev_active) is not None:
            me.uv_layers.active = me.uv_layers[prev_active]
        if prev_render and me.uv_layers.get(prev_render) is not None:
            me.uv_layers[prev_render].active_render = True
    me.edges.foreach_set("use_seam", topo.seam)
    me.update()
    hidden_cost = float((topo.cost[topo.seam] / np.maximum(topo.elen[topo.seam], 1e-12)).mean()) if topo.seam.any() else 0.0
    return {"seams_before": seams_before, "seams_sharp_or_boundary": base, "dangling_sharp_seams_dropped": pruned, "seams_topology": after_topo - base,
            "seams_distortion": int(topo.seam.sum()) - after_topo, "seams": int(topo.seam.sum()),
            "edges": topo.ne, "islands": len(topo.charts), "topology_cuts": tlog, "distortion_splits": splits, **kinds, "max_span": max_span,
            "final_worst_span": iters[-1]["worst_span"] if iters else None,
            "iterations": iters, "converged": converged, "max_stretch": max_stretch,
            "final_worst_stretch": iters[-1]["worst_stretch"] if iters else None,
            "mean_seam_visibility_cost": hidden_cost}


_SEAM_PARAMS = {
    "sharp_angle_deg": {"type": "number", "exclusiveMinimum": 0, "maximum": 180, "default": 60.0,
                        "description": "Edges whose face angle is >= this become seams (hard-surface breaks)."},
    "max_stretch": {"type": "number", "exclusiveMinimum": 0, "maximum": 8, "default": 0.25,
                    "description": "Island distortion limit of the trial unwrap: area-weighted mean of "
                                   "|log2(UV/3D area ratio)| + angle error/90deg. Islands above it are split."},
    "max_iterations": {"type": "integer", "minimum": 0, "maximum": 20, "default": 6,
                       "description": "Upper bound of unwrap -> measure -> split rounds."},
    "max_islands": {"type": "integer", "minimum": 1, "maximum": 100000, "default": 256,
                    "description": "Distortion splitting stops when this many islands exist."},
    "max_span": {"type": "number", "exclusiveMinimum": 0, "maximum": 100, "default": 1.25,
                 "description": "Islands whose long side exceeds max_span * sqrt(total surface area) are cut "
                                "across their waist (such an island caps the atlas fill at 1/max_span^2)."},
    "visibility_weight": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.6,
                          "description": "How strongly cut paths prefer concave, bottom-facing (-Z) and "
                                         "back-facing (+Y) edges; 0 = shortest crease-following path."},
}


@operation(name="uv.auto_seams", category="uv",
           summary="Automatic seams: sharp edges + boundaries, topology cuts to discs, distortion-driven splits "
                   "along low-visibility paths",
           params={"object": OBJ_REF, **_SEAM_PARAMS,
                   "mark_boundary": {"type": "boolean", "default": True},
                   "clear_existing": {"type": "boolean", "default": True,
                                      "description": "Start from no seams (false keeps the existing ones)."},
                   "min_island_faces": {"type": "integer", "minimum": 1, "default": 4,
                                        "description": "Islands with fewer faces are never split."},
                   "unwrap_method": {"enum": ["ANGLE_BASED", "CONFORMAL", "MINIMUM_STRETCH"],
                                     "default": "ANGLE_BASED", "description": "Method of the trial unwraps."}},
           required=["object"], side_effects="changes seam flags only (trial unwraps use a temporary UV layer "
                                             "that is removed; existing UV layers are untouched)",
           units="degrees",
           limitations="Heuristic and deterministic, not an optimiser: (1) sharp/boundary seams, (2) every chart "
                       "is cut to a disc (loops connected, handles cut via tree-cotree, closed surfaces slit "
                       "between far points), (3) up to max_iterations rounds split the islands whose trial unwrap "
                       "exceeds max_stretch along the cheapest central path between their two farthest boundary points "
                       "and cut islands longer than max_span across their waist. "
                       "Visibility is a static estimate (concave / bottom / back facing, crease following) - no "
                       "camera or occlusion test, no symmetry awareness, so organic characters still deserve a "
                       "manual review of seam placement. Python graph search: ~1-3 s per 10k faces per round. "
                       "Hidden faces are ignored. 'converged' means no island is left that the "
                       "splitter may cut (islands below min_island_faces are never split, so "
                       "final_worst_stretch can stay above max_stretch). Sharp-edge seams that do not separate "
                       "two islands are dropped. Long strips are cut by max_span, which adds seams.",
           examples=[{"object": "Crate", "sharp_angle_deg": 40}, {"object": "Rock", "max_stretch": 0.2}],
           mutates=True)
def auto_seams(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    m = _auto_seams(ctx, obj, sharp_angle_deg=p["sharp_angle_deg"], mark_boundary=p["mark_boundary"],
                    clear_existing=p["clear_existing"], max_stretch=p["max_stretch"],
                    max_iterations=p["max_iterations"], max_islands=p["max_islands"], max_span=p["max_span"],
                    min_island_faces=p["min_island_faces"], visibility_weight=p["visibility_weight"],
                    unwrap_method=p["unwrap_method"])
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "metrics": m}


# =========================================================================== UV layout image
def _layout_image(datas, size):
    """RGB uint8 image (row 0 = top) of the 0-1 tile: islands filled with distinct colours, polygon edges
    dark, island borders white."""
    img = np.empty((size, size, 3), dtype=np.uint8)
    img[:] = (24, 26, 30)
    step = max(1, size // 8)
    img[::step, :] = (40, 43, 50)
    img[:, ::step] = (40, 43, 50)
    borders, colour_i = [], 0
    for data in datas:
        colour_i = _layout_fill(img, data, size, borders, colour_i)
    for data in datas:
        _layout_lines(img, data, size)
    _draw(img, np.concatenate(borders) if borders else np.zeros((0, 4)), (245, 245, 245))
    return img[::-1]


def _layout_fill(img, data, size, borders, colour_i):
    C = data.pts * size
    for i in range(data.n_isl):
        colour_i += 1
        idx = data.isl_pts[i]
        if not len(idx) or not len(data.isl_tris[i]):
            continue
        lut = np.zeros(len(data.pts), dtype=np.int64)
        lut[idx] = np.arange(len(idx))
        P = C[idx]
        ea, eb, wt = _tri_edges(lut[data.tri_pts[data.isl_tris[i]]], P)
        if not len(ea):
            continue
        borders.append(np.concatenate([P[ea], P[eb]], axis=1))
        o = np.floor(P.min(axis=0)).astype(int)
        W, H = np.maximum(np.ceil(P.max(axis=0)).astype(int) - o, 1).tolist()
        m = _fill_mask(np.concatenate([P[ea] - o, P[eb] - o], axis=1), wt, W, H)
        y0, x0 = max(o[1], 0), max(o[0], 0)
        y1, x1 = min(o[1] + H, size), min(o[0] + W, size)
        if y1 <= y0 or x1 <= x0:
            continue
        hue = (colour_i * 0.61803398875) % 1.0
        r, g, b = [int(255 * (0.45 + 0.35 * math.cos(2 * math.pi * (hue + k / 3.0)))) for k in range(3)]
        reg = img[y0:y1, x0:x1]
        reg[m[y0 - o[1]:y1 - o[1], x0 - o[0]:x1 - o[0]]] = (r, g, b)

    return colour_i


def _draw(img, E, colour):
    size = img.shape[0]
    if not len(E):
        return
    ln = np.hypot(E[:, 2] - E[:, 0], E[:, 3] - E[:, 1])
    n = np.minimum(np.ceil(ln * 2.0).astype(np.int64) + 1, 8 * size)
    e = np.repeat(np.arange(len(E)), n)
    t = (np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n)) / np.maximum(n[e] - 1, 1)
    x = np.floor(E[e, 0] + t * (E[e, 2] - E[e, 0])).astype(np.int64)
    y = np.floor(E[e, 1] + t * (E[e, 3] - E[e, 1])).astype(np.int64)
    ok = (x >= 0) & (x < size) & (y >= 0) & (y < size)
    img[y[ok], x[ok]] = colour


def _layout_lines(img, data, size):
    """Polygon edges (not the triangulation diagonals)."""
    C = data.pts * size
    lp = np.flatnonzero(data.loop_poly >= 0)
    pol = data.loop_poly[lp]
    nxt = np.where(lp + 1 < data.loop_start[pol] + data.loop_total[pol], lp + 1, data.loop_start[pol])
    a, b = data.pt_of_loop[lp], data.pt_of_loop[nxt]
    key = np.unique(np.minimum(a, b) * len(data.pts) + np.maximum(a, b))
    _draw(img, np.concatenate([C[key // len(data.pts)], C[key % len(data.pts)]], axis=1), (20, 20, 22))


def _out_dir(p, obj):
    if p.get("asset_dir"):
        d = paths.check_output_path(p["asset_dir"], must_exist_parent=False) / "uv"
    else:
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in obj.name)[:40]
        d = paths.outputs() / "uv" / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.perf_counter_ns() % 1000000:06d}-{safe}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_layout(ctx, datas, path, size):
    from .render import write_png
    nbytes = write_png(str(path), _layout_image(datas, size))
    ctx.artifact(str(path))
    return nbytes


@operation(name="uv.layout_image", category="uv", summary="Save a PNG of the UV layout (islands, edges, borders)",
           params={"object": OBJ_REF, "uv_layer": _LAYER,
                   "size": {"type": "integer", "minimum": 64, "maximum": 4096, "default": 1024},
                   "path": {"type": "string", "maxLength": 400, "description": "Output PNG (inside allowed roots; "
                                                                               "relative = under outputs)."},
                   "asset_dir": {"type": "string", "maxLength": 400}},
           required=["object"], side_effects="writes one PNG; the scene is not modified", units="pixels",
           limitations="Shows the 0-1 tile only (anything outside is clipped). Lines are 1 px, not anti-aliased. "
                       "Island colours only tell islands apart.",
           examples=[{"object": "Body", "size": 1024}], mutates=False)
def layout_image(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH")
    me = obj.data
    prev = me.uv_layers.active.name if me.uv_layers.active else None
    try:
        data = _UVData(obj, p.get("uv_layer"))
    finally:
        if prev and me.uv_layers.get(prev) is not None:
            me.uv_layers.active = me.uv_layers[prev]
    if p.get("path"):
        if not p["path"].lower().endswith(".png"):
            raise OperationError("path must end with .png", "invalid_params")
        path = paths.check_output_path(p["path"])
    else:
        path = _out_dir(p, obj) / "uv_layout.png"
    nbytes = _write_layout(ctx, [data], path, p["size"])
    return {"images": [str(path)], "metrics": {"islands": data.n_isl, "size": p["size"], "png_bytes": nbytes,
                                               "uv_layer": data.layer_name}}


# =========================================================================== one-shot pipeline
@operation(name="uv.auto", category="uv",
           summary="One-shot UVs: auto seams -> unwrap -> straighten quad grids -> orient -> equal texel density "
                   "-> shape-aware pack (one shared atlas for several objects), with before/after metrics, "
                   "checker render and UV layout image",
           params={"object": OBJ_REF, "objects": _OBJS, "texture_size": _TEX, **_SEAM_PARAMS, **_PACK_PARAMS,
                   "keep_seams": {"type": "boolean", "default": False,
                                  "description": "Use the mesh's existing seams instead of uv.auto_seams."},
                   "unwrap_method": {"enum": ["ANGLE_BASED", "CONFORMAL", "MINIMUM_STRETCH"],
                                     "default": "MINIMUM_STRETCH"},
                   "straighten": {"type": "boolean", "default": True},
                   "straighten_max_stretch": {"type": "number", "minimum": 0, "maximum": 8, "default": 0.4,
                                              "description": "See uv.straighten max_stretch."},
                   "orient": {"type": "boolean", "default": True},
                   "align_up": {"type": "boolean", "default": False, "description": "See uv.orient."},
                   "target_px_per_m": {"type": "number", "exclusiveMinimum": 0,
                                       "description": "Fixed texel density (px/m at texture_size): the packer's "
                                                      "common island scale is capped so the atlas lands on this "
                                                      "density instead of filling the tile - give every module "
                                                      "of a kit the same value (and texture_size) so their "
                                                      "separate atlases share one density (quality.validate "
                                                      "combined texel_density). If the islands do not fit the "
                                                      "tile at that density the largest fitting scale is used "
                                                      "and a warning + target_reached=false are returned "
                                                      "(raise texture_size or lower the target)."},
                   "uv_layer": {"type": "string", "minLength": 1, "maxLength": 63,
                                "description": "UV layer to write; created if missing. Default: active or 'UVMap'."},
                   "render": {"type": "boolean", "default": True,
                              "description": "Write a 512 px UV-checker render (render.view) next to the layout."},
                   "layout_size": {"type": "integer", "minimum": 64, "maximum": 4096, "default": 1024},
                   "asset_dir": {"type": "string", "maxLength": 400,
                                 "description": "Asset folder for the images (default: outputs/uv/<stamp>)."}},
           required=[],
           side_effects="rewrites seams (unless keep_seams) and the UV layer of every listed object; writes PNG "
                        "files; selects all faces",
           units="pixels, px/m, degrees",
           limitations="Give 'object' or 'objects' (all islands of all listed objects are packed into ONE 0-1 "
                       "tile at one common texel density). Sum of the limitations of uv.auto_seams, uv.unwrap, "
                       "uv.straighten, uv.orient, uv.texel_normalize and uv.pack_pro. The checker render shows "
                       "the render-active UV layer. Result quality must still be judged on the returned images - "
                       "metrics alone do not show seam placement.",
           examples=[{"object": "Body", "texture_size": 2048, "margin_px": 8},
                     {"objects": ["Body", "Screen", "Screws", "Buttons"], "texture_size": 2048, "margin_px": 8},
                     {"object": "Crate", "sharp_angle_deg": 40, "texture_size": 1024, "margin_px": 4}],
           mutates=True)
def auto(ctx, p):
    t0 = time.perf_counter()
    objs = _targets(ctx, p)
    ts = p["texture_size"]
    for obj in objs:
        uvmod._require_object_mode(obj)
        if not len(obj.data.polygons):
            raise OperationError(f"'{obj.name}' has no faces", "empty_mesh")
    before, per_obj, datas = {}, {}, []
    n = len(objs)
    for oi, obj in enumerate(objs):
        me = obj.data
        steps = per_obj.setdefault(obj.name, {})
        existing = me.uv_layers.get(p["uv_layer"]) if p.get("uv_layer") else me.uv_layers.active
        before[obj.name] = _qa(obj, existing.name, ts, check_cancel=ctx.check_cancel)[0] if existing else None
        lo, hi = 0.45 * oi / n, 0.45 * (oi + 1) / n
        if not p["keep_seams"]:
            steps["auto_seams"] = _auto_seams(
                ctx, obj, sharp_angle_deg=p["sharp_angle_deg"], max_stretch=p["max_stretch"],
                max_iterations=p["max_iterations"], max_islands=p["max_islands"], max_span=p["max_span"],
                visibility_weight=p["visibility_weight"], unwrap_method=p["unwrap_method"],
                progress=(lo, lo + 0.8 * (hi - lo)))
        ctx.check_cancel()
        ctx.progress(lo + 0.85 * (hi - lo), f"unwrap {obj.name}")
        layer = uvmod.ensure_uv_layer(me, p.get("uv_layer")).name
        _unwrap_all(obj, p["unwrap_method"], layer)
        data = _UVData(obj, layer)
        if float(data.isl_area().sum()) < 1e-9:
            raise OperationError(f"unwrap of '{obj.name}' produced (near) zero UV area", "degenerate_uv")
        steps["unwrap"] = {"method": p["unwrap_method"], "islands": data.n_isl, "uv_layer": layer}
        if p["straighten"]:
            steps["straighten"] = _straighten(data, max_stretch=p["straighten_max_stretch"])
            steps["straighten"].pop("per_island", None)
        if p["orient"]:
            steps["orient"] = _orient(data, align_up=p["align_up"])
        datas.append(data)
    ctx.check_cancel()
    shared = {"texel_normalize": _texel_normalize(ctx, datas, texture_size=ts)}
    target = p.get("target_px_per_m")
    if target is not None:      # islands are at one density now; the pack scale multiplies it
        p = dict(p, _max_scale=target / shared["texel_normalize"]["target_px_per_m"])
    after = _pack_and_check(ctx, objs, datas, p, progress=(0.5, 0.92))
    shared["pack_pro"] = {k: after[k] for k in ("scale", "max_scale", "scale_capped", "grid", "trials",
                                                "budget_exhausted", "pack_time_s", "rotations_deg",
                                                "effective_margin_px_guaranteed")}
    if target is not None:
        mean = after["texel_density_overall"]["mean_px_per_m"]
        ratio = (mean / target) if mean else None
        after["target_px_per_m"] = target
        after["target_density_ratio"] = ratio
        after["target_reached"] = bool(ratio is not None and abs(ratio - 1.0) <= 0.02)
        if not after["target_reached"]:
            ctx.warn(f"target_px_per_m {target:g} not reached: the islands only fit a {ts}px tile at "
                     f"{(mean or 0):.1f} px/m (ratio {(ratio or 0):.3f}); raise texture_size or lower the target")
    for obj in objs:
        uvmod.set_tiling(obj, False)
        ids.bump(obj)
    out_dir = _out_dir(p, objs[0])
    images = []
    layout = out_dir / "uv_layout.png"
    _write_layout(ctx, datas, layout, p["layout_size"])
    if p["render"]:
        ctx.progress(0.94, "checker render")
        rp = registry.validate_params("render.view", {"objects": [o.name for o in objs], "shading": "uv_checker",
                                                      "resolution": 512, "path": str(out_dir / "uv_checker.png"),
                                                      "overwrite": True})   # own artifact: re-runs replace it
        images += registry.get("render.view").fn(ctx, rp)["images"]
    images.append(str(layout))
    return {"objects": [ctx.describe(o) for o in objs], "images": images,
            "uv_layers": {o.name: d.layer_name for o, d in zip(objs, datas)},
            "metrics": {"before": before, "after": after, "steps": {"per_object": per_obj, **shared},
                        "time_s": round(time.perf_counter() - t0, 3)}}
