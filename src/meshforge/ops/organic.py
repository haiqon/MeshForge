# SPDX-License-Identifier: GPL-3.0-or-later
"""Organic modeling: procedural humanoid / creature base meshes built from ring tubes with
purposeful joint and face loops, metaball / voxel volume composition, voxel + QuadriFlow retopo,
deterministic brush-like deformations, proportion checks and shape keys.

Conventions: Z up, the character faces -Y, its left side is +X. Base meshes are built as one
half (x >= 0) and mirrored with weld, so they are symmetric about the local YZ plane."""
from __future__ import annotations

import json
import math
import random
import uuid

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from ..core import ids
from ..core.registry import operation, OperationError
from ..core.schema import VEC3, NAME, OBJ_REF
from . import topology as T

PROP = "mf_organic"
_X = np.array([1.0, 0.0, 0.0])
_HALF16 = np.radians((np.arange(9) - 4) * 22.5)             # half ring, 8 faces (16 around after mirror)
_FACE16 = np.radians(np.array([0, 14, 30, 48, 70, 95, 122, 150, 180.0]) - 90.0)  # denser on the face
_LEG12 = np.radians((np.arange(12) - 4) * 30.0)
_LIMB8 = np.radians((np.arange(8) - 3) * 45.0)


# --------------------------------------------------------------------------- mesh builder
def _ring(c, e1, e2, r1, r2, ang):
    return (np.asarray(c, float) + np.outer(r1 * np.cos(ang), e1) + np.outer(r2 * np.sin(ang), e2))


def _unit(v):
    v = np.asarray(v, float)
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-12 else v


class _Builder:
    """Vertex / quad lists of the half mesh."""

    def __init__(self):
        self.co: list = []
        self.faces: list = []

    def vert(self, p) -> int:
        self.co.append(np.array(p, dtype=float))
        return len(self.co) - 1

    def ring(self, pts, half=False) -> list:
        out = [self.vert(p) for p in pts]
        if half:                       # ends of a half ring lie exactly on the mirror plane
            self.co[out[0]][0] = 0.0
            self.co[out[-1]][0] = 0.0
        return out

    def quad(self, a, b, c, d) -> int:
        self.faces.append((a, b, c, d))
        return len(self.faces) - 1

    def bridge(self, r0, r1, closed, skip=()) -> list:
        n = len(r0)
        out = []
        for i in range(n if closed else n - 1):
            j = (i + 1) % n
            out.append(None if i in skip else self.quad(r0[i], r0[j], r1[j], r1[i]))
        return out

    def half_cap(self, ring, tip, power=0.75):
        """Close a 9-vertex half ring with a 2x4 quad grid whose centre line bulges to *tip*."""
        co = self.co
        p0, p8 = co[ring[0]], co[ring[8]]
        mid = (p0 + p8) / 2.0
        cl = [ring[0]]
        for t in (0.25, 0.5, 0.75):
            p = p0 + (p8 - p0) * t + (np.asarray(tip, float) - mid) * math.sin(math.pi * t) ** power
            p[0] = 0.0
            cl.append(self.vert(p))
        cl.append(ring[8])
        g = [cl, [ring[1], None, None, None, ring[7]], [ring[2 + b] for b in range(5)]]
        for b in (1, 2, 3):
            v = b / 4.0
            p = (0.5 * (co[g[0][b]] + co[g[2][b]]) + (1 - v) * co[ring[1]] + v * co[ring[7]]
                 - 0.5 * ((1 - v) * (co[ring[0]] + co[ring[2]]) + v * (co[ring[8]] + co[ring[6]])))
            g[1][b] = self.vert(p)
        for a in range(2):
            for b in range(4):
                self.quad(g[a][b], g[a + 1][b], g[a + 1][b + 1], g[a][b + 1])

    def cap(self, ring, p, q, start, bulge):
        """Close a ring of 2(p+q) vertices with a p x q quad grid (Coons patch + bulge)."""
        n = len(ring)
        if n != 2 * (p + q):
            raise OperationError("internal: cap grid does not match ring", "internal_error")
        r = [ring[(start + i) % n] for i in range(n)]
        g = {}
        for a in range(p + 1):
            g[(a, 0)] = r[a]
            g[(a, q)] = r[p + q + (p - a)]
        for b in range(q + 1):
            g[(p, b)] = r[p + b]
            g[(0, b)] = r[(2 * p + q + (q - b)) % n]
        co = self.co
        c00, c10, c01, c11 = co[g[(0, 0)]], co[g[(p, 0)]], co[g[(0, q)]], co[g[(p, q)]]
        bulge = np.asarray(bulge, float)
        for a in range(1, p):
            for b in range(1, q):
                u, v = a / p, b / q
                pt = ((1 - v) * co[g[(a, 0)]] + v * co[g[(a, q)]] + (1 - u) * co[g[(0, b)]] + u * co[g[(p, b)]]
                      - ((1 - u) * (1 - v) * c00 + u * (1 - v) * c10 + (1 - u) * v * c01 + u * v * c11)
                      + bulge * math.sin(math.pi * u) * math.sin(math.pi * v))
                g[(a, b)] = self.vert(pt)
        for a in range(p):
            for b in range(q):
                self.quad(g[(a, b)], g[(a + 1, b)], g[(a + 1, b + 1)], g[(a, b + 1)])

    def extrude_face(self, fi, segments):
        """Replace quad *fi* by a tapering 4-sided extrusion; segments = [(offset vec, scale), ...]."""
        loop = list(self.faces[fi])
        self.faces[fi] = None
        cen = sum(self.co[i] for i in loop) / 4.0
        for off, sc in segments:
            ncen = cen + np.asarray(off, float)
            new = [self.vert(ncen + (self.co[i] - cen) * sc) for i in loop]
            for i in range(4):
                j = (i + 1) % 4
                self.quad(loop[i], loop[j], new[j], new[i])
            loop, cen = new, ncen
        self.quad(*loop)


def _fill(rows, max_gap, pos_cols, nosplit=()):
    """Insert linearly interpolated rows where the gap between key rows exceeds *max_gap*.
    Returns (rows, index of each key row)."""
    rows = [np.asarray(r, float) for r in rows]
    out, keymap = [rows[0]], [0]
    for i in range(1, len(rows)):
        a, b = rows[i - 1], rows[i]
        gap = float(np.linalg.norm(b[pos_cols] - a[pos_cols]))
        n = 1 if (i - 1) in nosplit else max(1, int(math.ceil(gap / max_gap - 1e-9)))
        for k in range(1, n + 1):
            out.append(a + (b - a) * (k / n))
        keymap.append(len(out) - 1)
    return out, keymap


def _hole_loop(rings, k0, j0):
    """Boundary loop (8 verts) of a 2x2 face hole spanning rings k0..k0+2, columns j0..j0+2."""
    return [rings[k0][j0], rings[k0][j0 + 1], rings[k0][j0 + 2], rings[k0 + 1][j0 + 2],
            rings[k0 + 2][j0 + 2], rings[k0 + 2][j0 + 1], rings[k0 + 2][j0], rings[k0 + 1][j0]]


def _tangents(pts):
    pts = np.asarray(pts, float)
    t = np.empty_like(pts)
    t[1:-1] = pts[2:] - pts[:-2]
    t[0] = pts[1] - pts[0]
    t[-1] = pts[-1] - pts[-2]
    return t / np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-12)


def _mirror_name(n):
    return n[:-2] + "_R" if n.endswith("_L") else n


def _mirror_all(landmarks, joints):
    for k in [k for k in landmarks if k.endswith("_L")]:
        x, y, z = landmarks[k]
        landmarks[_mirror_name(k)] = [-x, y, z]
    for k in [k for k in joints if k.endswith("_L")]:
        j = joints[k]
        joints[_mirror_name(k)] = {"center": [-j["center"][0], j["center"][1], j["center"][2]],
                                   "axis": [-j["axis"][0], j["axis"][1], j["axis"][2]],
                                   "zone": j["zone"], "radius": j["radius"],
                                   **({"face": True} if j.get("face") else {})}


# --------------------------------------------------------------------------- finishing pipeline
def _bm_from_builder(mb):
    bm = bmesh.new()
    vs = [bm.verts.new(c) for c in mb.co]
    faces = []
    for f in mb.faces:
        faces.append(bm.faces.new([vs[i] for i in f]) if f is not None else None)
    bm.verts.ensure_lookup_table()
    return bm, vs, faces


def _mirror_weld(bm, eps):
    for v in bm.verts:
        if abs(v.co.x) < eps:
            v.co.x = 0.0
    bmesh.ops.mirror(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], axis="X", merge_dist=eps)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    if bm.calc_volume(signed=True) < 0:
        bmesh.ops.reverse_faces(bm, faces=bm.faces[:])


def _require_closed(bm, what):
    bad = sum(1 for e in bm.edges if len(e.link_faces) != 2)
    if bad or not len(bm.faces):
        raise OperationError(f"{what}: generated mesh is not a closed manifold ({bad} bad edges); "
                             "the parameter combination is not buildable", "not_manifold", {"bad_edges": bad})


def _finish(ctx, bm, name, budget, subdivisions, eps):
    """Mirror the half bmesh, pick the subdivision level for the triangle budget, subdivide,
    re-symmetrise. Returns (mesh datablock, level, base triangle count)."""
    loose = [v for v in bm.verts if not v.link_faces]      # centre vertices of the limb holes
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    _mirror_weld(bm, eps)
    _require_closed(bm, name)
    base_tris = sum(len(f.verts) - 2 for f in bm.faces)
    if subdivisions is None:
        level = max((lv for lv in (0, 1, 2) if base_tris * 4 ** lv <= budget), default=None)
        if level is None:
            raise OperationError(f"triangle_budget {budget} is below the base mesh ({base_tris} triangles); "
                                 "raise the budget or lower density", "budget_too_small",
                                 {"base_triangles": base_tris})
    else:
        level = subdivisions
        if base_tris * 4 ** level > budget:
            raise OperationError(f"{base_tris * 4 ** level} triangles at subdivision {level} exceed "
                                 f"triangle_budget {budget}", "budget_exceeded",
                                 {"base_triangles": base_tris})
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    if level > 0:
        ctx.check_cancel()

        def setup(tmp):
            m = tmp.modifiers.new("mf_subsurf", "SUBSURF")
            m.subdivision_type = "CATMULL_CLARK"
            m.levels = level
            m.render_levels = level
        sub = T.mesh_with_modifier(me, setup, name)
        bpy.data.meshes.remove(me)
        me = sub
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if v.co.x < -eps], context="VERTS")
        _mirror_weld(bm, eps)
        _require_closed(bm, name)
        bm.to_mesh(me)
        bm.free()
    me.name = name
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()
    return me, level, base_tris


def _store(ctx, obj, kind, landmarks, joints, params, empties):
    obj[PROP] = json.dumps({"kind": kind, "landmarks": landmarks, "joints": joints, "params": params})
    made = []
    if empties:
        size = max(obj.dimensions) * 0.015
        for k, v in landmarks.items():
            e = ctx.new_object(f"{obj.name}.{k}", None)
            e.empty_display_type = "SPHERE"
            e.empty_display_size = size
            e.parent = obj
            e.location = v
            made.append(e)
    return made


def _mesh_stats(me):
    q = sum(1 for pl in me.polygons if len(pl.vertices) == 4)
    return {"vertices": len(me.vertices), "faces": len(me.polygons), "triangles": T.mesh_tri_count(me),
            "quads": q, "quad_ratio": q / max(1, len(me.polygons))}


# --------------------------------------------------------------------------- humanoid
def _humanoid_half(p):
    H, heads = p["height"], p["heads"]
    hu, U = H / heads, H / 7.5
    t, st = p["limb_thickness"], p["stylization"]
    sw = p.get("shoulder_width") or 0.235 * H
    hw = p.get("hip_width") or 0.20 * H
    if not (0.12 * H <= sw <= 0.36 * H) or not (0.12 * H <= hw <= 0.32 * H):
        raise OperationError("shoulder_width must be within 0.12..0.36 x height and hip_width within "
                             "0.12..0.32 x height", "invalid_params")
    gap = 0.33 * U / p["density"]
    th = p["arm_angle"]
    mb = _Builder()
    zc = H * (0.40 + 0.0125 * heads)                 # crotch
    z_chin, z_sh, h = H - hu, H - 1.55 * hu, 0.21 * U
    rn = 0.23 * U * math.sqrt(t)
    z_nb = z_chin - 0.22 * hu
    if z_nb - (z_sh + h) < 0.03 * U:
        raise OperationError("head/shoulder proportions leave no room for the neck", "invalid_params")

    # ---- trunk + neck + head : half rings (z, a, b, cy, face warp)
    a_w = 0.80 * min(0.5 * hw, 0.47 * sw) * (1 - 0.12 * st)
    rows = [
        (zc, 0.47 * hw, 0.33 * hw, 0.02 * U, 0),
        (zc + 0.35 * U, 0.50 * hw, 0.36 * hw, 0.04 * U, 0),
        (zc + 1.10 * U, a_w, 0.74 * a_w, 0.0, 0),
        (z_sh - h - 0.5 * U, 0.47 * sw, 0.30 * sw, -0.035 * U, 0),
        (z_sh - h, 0.485 * sw, 0.285 * sw, -0.01 * U, 0),
        (z_sh, 0.49 * sw, 0.26 * sw, 0.0, 0),
        (z_sh + h, 0.43 * sw, 0.22 * sw, 0.0, 0),
        (z_sh + h + (z_nb - z_sh - h) * 0.55, 0.25 * sw, 0.16 * sw, 0.01 * U, 0),
        (z_nb, 1.3 * rn, 1.2 * rn, 0.02 * U, 0),
        (z_chin - 0.08 * hu, rn, rn, 0.03 * U, 0.5),
    ]
    n_trunk = len(rows)
    head_tab = [  # f, front, back, half width (head units)
        (0.00, -0.30, 0.16, 0.23), (0.10, -0.36, 0.24, 0.29), (0.20, -0.385, 0.32, 0.325),
        (0.30, -0.40, 0.39, 0.345), (0.40, -0.40, 0.43, 0.36), (0.50, -0.40, 0.45, 0.37),
        (0.60, -0.41, 0.45, 0.375), (0.72, -0.40, 0.43, 0.365), (0.84, -0.36, 0.37, 0.33),
        (0.93, -0.28, 0.27, 0.255)]
    for f, fr, bk, a in head_tab:
        rows.append((z_chin + f * hu, a * hu, (bk - fr) / 2 * hu, (bk + fr) / 2 * hu + 0.02 * U, 1))
    nosplit = {4, 5} | set(range(n_trunk - 1, len(rows)))
    frows, km = _fill(rows, gap, [0], nosplit)
    rings = []
    for z, a, b, cy, w in frows:
        ang = (1 - w) * _HALF16 + w * _FACE16
        rings.append(mb.ring(_ring((0, cy, z), _X, (0, 1, 0), a, b, ang), half=True))
    k_arm = km[4]
    face_at = {}
    for k in range(len(rings) - 1):
        skip = (3, 4) if k in (k_arm, k_arm + 1) else ()
        for j, fi in enumerate(mb.bridge(rings[k], rings[k + 1], False, skip)):
            face_at[(k, j)] = fi
    hk = km[n_trunk]
    eye_faces = [face_at[(hk + r, c)] for r in (4, 5) for c in (1, 2)]
    mouth_faces = [face_at[(hk + r, c)] for r in (1, 2) for c in (0, 1)]
    top = frows[-1]
    mb.half_cap(rings[-1], (0, top[3], H))

    # ---- arm (8-ring tube out of a 2x2 hole on the trunk side)
    e_t = np.array([math.cos(th), 0.0, -math.sin(th)])
    e_j = np.array([0.0, 1.0, 0.0])
    e_k = np.array([math.sin(th), 0.0, math.cos(th)])
    S = np.array([sw / 2, 0.0, z_sh])
    L_arm = 0.40 * H
    hs = 1 + 0.25 * st
    L_up, L_fo, L_h = 0.405 * L_arm, 0.35 * L_arm, 0.245 * L_arm * hs
    L_w, d, d2 = L_up + L_fo, 0.13 * U, 0.09 * U
    ut = U * t
    arm = [
        (0.20 * U, 0.25 * ut, 0.265 * ut), (0.5 * L_up, 0.225 * ut, 0.225 * ut),
        (L_up - d, 0.19 * ut, 0.19 * ut), (L_up, 0.185 * ut, 0.19 * ut), (L_up + d, 0.195 * ut, 0.19 * ut),
        (L_up + 0.3 * L_fo, 0.20 * ut, 0.19 * ut), (L_up + 0.65 * L_fo, 0.155 * ut, 0.145 * ut),
        (L_w - d2, 0.125 * ut, 0.105 * ut), (L_w, 0.12 * ut, 0.095 * ut), (L_w + d2, 0.135 * ut, 0.09 * ut),
        (L_w + 0.30 * L_h, 0.19 * U * hs, 0.075 * U * hs), (L_w + 0.55 * L_h, 0.20 * U * hs, 0.068 * U * hs),
        (L_w + 0.80 * L_h, 0.165 * U * hs, 0.055 * U * hs), (L_w + 0.95 * L_h, 0.11 * U * hs, 0.04 * U * hs),
    ]
    arows, akm = _fill(arm, gap, [0], {2, 3, 7, 8, 9, 10, 11, 12})
    prev = _hole_loop(rings, k_arm, 3)
    thumb_face = None
    for i, (s, rj, rk) in enumerate(arows):
        cur = mb.ring(_ring(S + e_t * s, e_j, e_k, rj, rk, _LIMB8))
        fl = mb.bridge(prev, cur, True)
        if i == akm[11]:
            thumb_face = fl[7]
        prev = cur
    mb.cap(prev, 2, 2, 0, e_t * 0.05 * L_h)
    td = _unit(-e_j + 0.6 * e_t - 0.25 * e_k)
    mb.extrude_face(thumb_face, [(td * 0.16 * L_h, 0.85), (td * 0.16 * L_h, 0.7)])

    # ---- leg (12-ring sock tube: crotch loop -> thigh -> knee -> ankle -> heel -> toe)
    x_l = hw / 4
    r_th = min(0.36 * ut, 0.9 * x_l)
    z_a = 0.40 * U
    z_k = z_a + (zc - z_a) * 0.5
    Ls, dk, d3 = z_k - z_a, 0.15 * U, 0.09 * U
    fs = 1 + 0.25 * st
    leg = [  # y, z, ru, rv, sole flag
        (0.01 * U, zc - 0.30 * U, r_th, max(r_th * 1.05, 0.42 * ut), 0),
        (0.0, (zc + z_k) / 2 + 0.05 * U, min(0.34 * ut, r_th), 0.37 * ut, 0),
        (-0.02 * U, z_k + dk, 0.26 * ut, 0.27 * ut, 0), (-0.025 * U, z_k, 0.245 * ut, 0.25 * ut, 0),
        (-0.02 * U, z_k - dk, 0.25 * ut, 0.25 * ut, 0),
        (0.04 * U, z_k - 0.32 * Ls, 0.265 * ut, 0.28 * ut, 0), (0.015 * U, z_k - 0.72 * Ls, 0.18 * ut, 0.18 * ut, 0),
        (0.0, z_a + d3, 0.15 * ut, 0.155 * ut, 0), (0.0, z_a, 0.14 * ut, 0.145 * ut, 0),
        (0.0, z_a - d3, 0.15 * ut, 0.165 * ut, 0),
        (-0.10 * U * fs, 0.23 * U, 0.21 * U * fs, 0.0, 1),
        (-0.34 * U * fs, 0.20 * U, 0.215 * U * fs, 0.0, 1),
        (-0.64 * U * fs, 0.15 * U, 0.25 * U * fs, 0.0, 1),
        (-0.90 * U * fs, 0.115 * U, 0.215 * U * fs, 0.0, 1),
        (-1.02 * U * fs, 0.09 * U, 0.14 * U * fs, 0.0, 1),
    ]
    lrows, _ = _fill(leg, gap, [0, 1], set(range(2, 4)) | set(range(7, len(leg))))
    lrows = np.array(lrows)
    tan = _tangents(lrows[:, :2])
    t0 = rings[0]
    cverts = []
    p8, p0 = mb.co[t0[8]], mb.co[t0[0]]
    for tt in (0.25, 0.5, 0.75):
        c = p8 + (p0 - p8) * tt
        cverts.append(mb.vert((0.0, c[1], c[2] - 0.10 * U * math.sin(math.pi * tt))))
    prev = list(t0) + cverts
    for (y, z, ru, rv, sole), tg in zip(lrows, tan):
        t3 = np.array([0.0, tg[0], tg[1]])
        v = -np.cross(t3, _X)
        if sole > 0.5:
            rv = z / max(abs(v[2]), 0.3)      # flat sole: lowest ring point on z = 0
        cur = mb.ring(_ring((x_l, y, z), _X, v, ru, rv, _LEG12))
        mb.bridge(prev, cur, True)
        prev = cur
    mb.cap(prev, 4, 2, 11, np.array([0.0, -0.06 * U, 0.0]))

    lm = {
        "pelvis": [0, 0, zc + 0.3 * U], "spine": [0, 0, zc + 1.1 * U], "chest": [0, 0, z_sh - h - 0.3 * U],
        "neck": [0, 0.02 * U, z_nb], "head_base": [0, 0.03 * U, z_chin + 0.08 * hu],
        "head": [0, 0.045 * hu, z_chin + 0.5 * hu], "head_top": [0, top[3], H], "chin": [0, -0.30 * hu + 0.02 * U, z_chin],
        "shoulder_L": list(S), "elbow_L": list(S + e_t * L_up), "wrist_L": list(S + e_t * L_w),
        "hand_L": list(S + e_t * (L_w + 0.85 * L_h)),
        "hip_L": [x_l, 0, zc + 0.25 * U], "knee_L": [x_l, -0.025 * U, z_k], "ankle_L": [x_l, 0, z_a],
        "toe_L": [x_l, -0.85 * U * fs, 0.08 * U],
    }
    zone = 0.2 * U
    jn = {
        "shoulder_L": {"center": list(S + e_t * 0.25 * U), "axis": list(e_t), "zone": zone, "radius": 0.26 * ut},
        "elbow_L": {"center": lm["elbow_L"], "axis": list(e_t), "zone": zone, "radius": 0.19 * ut},
        "wrist_L": {"center": lm["wrist_L"], "axis": list(e_t), "zone": 0.14 * U, "radius": 0.12 * ut},
        "hip_L": {"center": [x_l, 0, zc - 0.3 * U], "axis": [0, 0, 1], "zone": zone, "radius": r_th},
        "knee_L": {"center": lm["knee_L"], "axis": [0, 0, 1], "zone": zone, "radius": 0.25 * ut},
        "ankle_L": {"center": lm["ankle_L"], "axis": [0, 0, 1], "zone": 0.14 * U, "radius": 0.15 * ut},
        "neck": {"center": [0, 0.025 * U, (z_nb + z_chin) / 2], "axis": [0, 0, 1], "zone": 0.14 * hu,
                 "radius": 1.3 * rn},
    }
    def patch_centre(fis):
        return [float(x) for x in np.mean([mb.co[i] for fi in fis for i in mb.faces[fi]], axis=0)]
    eye_c, mouth_c = patch_centre(eye_faces), patch_centre(mouth_faces)
    mouth_c[0] = 0.0
    lm["eye_L"], lm["mouth"] = eye_c, mouth_c
    jn["eye_L"] = {"center": eye_c, "axis": [0.5, -0.866, 0], "zone": 0.13 * hu, "radius": 0.13 * hu, "face": True}
    jn["mouth"] = {"center": mouth_c, "axis": [0, -1, 0], "zone": 0.2 * hu, "radius": 0.2 * hu, "face": True}
    face = {"eye": eye_faces, "mouth": mouth_faces, "hu": hu,
            "nose": np.array([0.0, -0.40 * hu + 0.02 * U, z_chin + 0.35 * hu])}
    return mb, lm, jn, face


def _face_detail(bm, faces, face):
    """Concentric loop rings around the eye socket and the mouth (inset twice), nose bump."""
    hu = face["hu"]
    bm.normal_update()
    for key, th1, th2, depth in (("eye", 0.022, 0.02, 0.03), ("mouth", 0.022, 0.02, 0.012)):
        patch = [faces[i] for i in face[key]]
        for th in (th1, th2):
            r = bmesh.ops.inset_region(bm, faces=patch, thickness=th * hu, depth=0.0, use_even_offset=True,
                                       use_boundary=False)
            for v in {v for f in patch + r["faces"] for v in f.verts}:
                if abs(v.co.x) < 0.5 * th * hu:      # keep centre-line vertices on the mirror plane
                    v.co.x = 0.0
        n = Vector()
        for f in patch:
            f.normal_update()
            n += f.normal
        n.normalize()
        if n.y > 0:            # half-mesh winding is not oriented yet: the face always looks toward -Y
            n = -n
        for v in {v for f in patch for v in f.verts}:
            on_plane = v.co.x == 0.0
            v.co -= n * depth * hu
            if on_plane:
                v.co.x = 0.0
    c, rad = Vector(face["nose"]), 0.16 * hu
    for v in bm.verts:
        dd = (v.co - c).length
        if dd < rad:
            w = 1 - dd / rad
            v.co.y -= 0.07 * hu * w * w * (3 - 2 * w)


def _humanoid_bones(lm):
    def b(name, a, c, parent=None, connected=False):
        d = {"name": name, "head": [float(x) for x in lm[a]], "tail": [float(x) for x in lm[c]]}
        if parent:
            d["parent"] = parent
            d["connected"] = connected
        return d
    lm = dict(lm)
    lm["head_end"] = [lm["head_top"][0], lm["head_top"][1],
                      lm["head_top"][2] - 0.25 * (lm["head_top"][2] - lm["head"][2])]
    bones = [b("pelvis", "pelvis", "spine"), b("spine", "spine", "chest", "pelvis", True),
             b("chest", "chest", "neck", "spine", True), b("neck", "neck", "head_base", "chest", True),
             b("head", "head_base", "head_end", "neck", True)]
    for s in ("L", "R"):
        bones += [b(f"upper_arm_{s}", f"shoulder_{s}", f"elbow_{s}", "chest"),
                  b(f"forearm_{s}", f"elbow_{s}", f"wrist_{s}", f"upper_arm_{s}", True),
                  b(f"hand_{s}", f"wrist_{s}", f"hand_{s}", f"forearm_{s}", True),
                  b(f"thigh_{s}", f"hip_{s}", f"knee_{s}", "pelvis"),
                  b(f"shin_{s}", f"knee_{s}", f"ankle_{s}", f"thigh_{s}", True),
                  b(f"foot_{s}", f"ankle_{s}", f"toe_{s}", f"shin_{s}", True)]
    return bones


def _normalise(me, landmarks, joints, height=None):
    """Put the lowest point on z = 0; optionally scale uniformly to an exact height."""
    n = len(me.vertices)
    co = np.empty(n * 3)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    z0 = co[:, 2].min()
    s = 1.0 if height is None else height / (co[:, 2].max() - z0)
    co[:, 2] -= z0
    co *= s
    me.vertices.foreach_set("co", co.ravel())
    me.update()
    for k in landmarks:
        x, y, z = landmarks[k]
        landmarks[k] = [float(x * s), float(y * s), float((z - z0) * s)]
    for j in joints.values():
        x, y, z = j["center"]
        j["center"] = [float(x * s), float(y * s), float((z - z0) * s)]
        j["axis"] = [float(a) for a in j["axis"]]
        j["zone"], j["radius"] = float(j["zone"] * s), float(j["radius"] * s)
    return s


_BASE_COMMON = {
    "triangle_budget": {"type": "integer", "minimum": 1500, "maximum": 200000, "default": 20000,
                        "description": "Upper limit of triangles after subdivision."},
    "subdivisions": {"type": "integer", "minimum": 0, "maximum": 2,
                     "description": "Catmull-Clark levels applied to the base cage. Default: the highest "
                                    "level (0-2) that fits triangle_budget."},
    "density": {"type": "number", "minimum": 0.6, "maximum": 2.0, "default": 1.0,
                "description": "Ring density multiplier along trunk and limbs (joint loops are always kept)."},
    "landmark_empties": {"type": "boolean", "default": True,
                         "description": "Create one empty per landmark, parented to the mesh."},
}


@operation(
    name="organic.humanoid_base", category="organic",
    summary="Procedural stylized humanoid base mesh (ring-tube construction, all quads, joint + face loops, "
            "X-symmetric) with joint landmarks and a ready bone list for rig.armature_create.",
    params={
        "name": {**NAME, "default": "Humanoid"},
        "height": {"type": "number", "minimum": 0.3, "maximum": 4.0, "default": 1.75,
                   "description": "Total height in metres (exact after build)."},
        "heads": {"type": "number", "minimum": 6.5, "maximum": 8.5, "default": 7.5,
                  "description": "Body height in head heights (head count)."},
        "shoulder_width": {"type": "number", "exclusiveMinimum": 0,
                           "description": "Distance between shoulder joint centres (m). Default 0.235 x height."},
        "hip_width": {"type": "number", "exclusiveMinimum": 0,
                      "description": "Pelvis width at its widest (m). Default 0.20 x height."},
        "limb_thickness": {"type": "number", "minimum": 0.6, "maximum": 1.5, "default": 1.0,
                           "description": "Multiplier on arm / leg / neck radii."},
        "stylization": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.3,
                        "description": "0 = neutral; 1 = larger hands and feet, narrower waist."},
        "arm_angle": {"type": "number", "minimum": 0, "maximum": 0.9, "default": 0.0,
                      "description": "Arms lowered from the T-pose by this angle (radians); 0 = T-pose."},
        **_BASE_COMMON,
    },
    side_effects="creates a mesh object and landmark empties in the MESHFORGE collection",
    limitations="A neutral mannequin base, not a finished character: mitten hands with a block thumb, sock-like "
                "feet, no ears, no fingers/toes, nose is a soft bump; eye and mouth are concentric loop rings on "
                "a smooth head (no eyeballs, no mouth cavity). No UVs or materials. The Mirror modifier is "
                "applied (mesh is welded). Head count is realised through landmark layout; subdivision shrinks "
                "the cage slightly, so measured ratios deviate by up to a few percent. Shoulders have no "
                "clavicle/deltoid modelling beyond the loop layout.",
    examples=[{"name": "Hero", "height": 1.8, "heads": 7.5, "triangle_budget": 20000}])
def humanoid_base(ctx, p):
    mb, lm, jn, face = _humanoid_half(p)
    ctx.progress(0.2, "cage")
    bm, _, faces = _bm_from_builder(mb)
    _face_detail(bm, faces, face)
    eps = 1e-5 * p["height"]
    me, level, base_tris = _finish(ctx, bm, p["name"], p["triangle_budget"], p.get("subdivisions"), eps)
    ctx.progress(0.8, "landmarks")
    _mirror_all(lm, jn)
    scale = _normalise(me, lm, jn, p["height"])
    obj = ctx.new_object(p["name"], me)
    empties = _store(ctx, obj, "humanoid", lm, jn, {k: p[k] for k in ("height", "heads")}, p["landmark_empties"])
    return {"objects": [ctx.describe(obj)], "landmark_objects": [e.name for e in empties],
            "landmarks": lm, "joints": sorted(jn), "rig_bones": _humanoid_bones(lm),
            "metrics": {**_mesh_stats(me), "base_triangles": base_tris, "subdivisions": level,
                        "triangle_budget": p["triangle_budget"], "normalisation_scale": scale}}


# --------------------------------------------------------------------------- creature
def _catmull(pts, n_sub):
    pts = np.asarray(pts, float)
    ext = np.vstack([2 * pts[0] - pts[1], pts, 2 * pts[-1] - pts[-2]])
    out = []
    for i in range(len(pts) - 1):
        p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
        for k in range(n_sub):
            t = k / n_sub
            out.append(0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t
                              + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3))
    out.append(pts[-1])
    return np.array(out)


def _creature_half(p, rng):
    var = p["variation"]

    def jit(v, amp=0.3):
        return v * (1 + var * rng.uniform(-amp, amp))
    L = jit(p["body_length"])
    bc = jit(p["chest_radius"])
    leg_len = jit(p["leg_length"])
    lt = jit(p["leg_thickness"], 0.2)
    nl, na = jit(p["neck_length"]), min(1.2, jit(p["neck_angle"]))
    hl, hr = jit(p["head_length"]), jit(p["head_radius"], 0.2)
    tl, ta = jit(p["tail_length"]), jit(p["tail_angle"])
    arch = p["spine_arch"] + var * rng.uniform(-0.03, 0.03)
    tuck = 0.84 + var * rng.uniform(-0.06, 0.06)
    snout = 0.6 + var * rng.uniform(-0.12, 0.12)
    pairs = p["leg_pairs"]
    ac = 0.8 * bc
    z0 = leg_len + 0.6 * bc
    if p.get("spine"):
        sp = np.array(p["spine"], float)
        if np.any(np.diff(sp[:, 0]) >= -1e-6):
            raise OperationError("spine points must run rear to front with strictly decreasing y",
                                 "invalid_params")
        if sp[:, 1].min() - bc <= 0.05 * bc:
            raise OperationError("spine is too low for chest_radius (body would touch the ground)",
                                 "invalid_params")
        L = float(sp[0, 0] - sp[-1, 0])
    else:
        sp = np.array([[L / 2, z0], [0.0, z0 + arch * L + (1 - tuck) * bc], [-L / 2, z0]])
    if 2 * lt * 1.5 * 0.95 * pairs > 0.8 * L or lt * 1.5 > 0.55 * ac:
        raise OperationError("legs are too thick for this body (lower leg_thickness / leg_pairs or enlarge "
                             "body_length / chest_radius)", "invalid_params")
    ns = len(sp)
    ctl = []                                     # y, z, a, b
    hip, sho = sp[0], sp[-1]
    tr = 0.33 * bc
    tb = hip + np.array([0.20 * L, 0.25 * bc])
    if tl > 1e-6:
        dt = np.array([math.cos(ta), -math.sin(ta)])
        ctl += [(*(tb + dt * tl), 0.3 * tr, 0.3 * tr), (*(tb + dt * tl * 0.5), 0.65 * tr, 0.65 * tr),
                (*tb, tr, tr)]
    else:
        ctl += [(*(hip + np.array([0.22 * L, 0.05 * bc])), 0.3 * ac, 0.3 * bc)]
    ctl.append((*(hip + np.array([0.11 * L, 0.04 * bc])), 0.78 * ac, 0.76 * bc))
    i_hip = len(ctl)
    for i, q in enumerate(sp):
        f = i / (ns - 1)
        mid = math.sin(math.pi * f)
        ctl.append((q[0], q[1], ac * (0.92 + 0.08 * f), bc * (0.88 + 0.12 * f) * (1 - (1 - tuck) * mid)))
    i_sho = len(ctl) - 1
    ctl.append((*(sho + np.array([-0.12 * L, 0.12 * bc])), 0.78 * ac, 0.84 * bc))
    nb = sho + np.array([-0.15 * L, 0.35 * bc])
    dn = np.array([-math.cos(na), math.sin(na)])
    ctl.append((*(nb + dn * nl * 0.5), 0.48 * bc, 0.58 * bc))
    hb = nb + dn * nl
    i_hb = len(ctl)
    ctl.append((*hb, 0.8 * hr, 0.85 * hr))
    dh = np.array([-math.cos(0.25), -math.sin(0.25)])
    ctl += [(*(hb + dh * 0.35 * hl), hr, 0.95 * hr), (*(hb + dh * 0.7 * hl), snout * hr, 0.9 * snout * hr),
            (*(hb + dh * hl), 0.6 * snout * hr, 0.55 * snout * hr)]
    nsub = 16
    dense = _catmull(ctl, nsub)
    dense[:, 2:] = np.maximum(dense[:, 2:], 0.02 * bc)
    arc = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(dense[:, :2], axis=0), axis=1))])
    key_arc = [arc[i * nsub] for i in range(len(ctl))]
    r_top = lt * 1.5
    hh = 0.95 * r_top
    leg_arcs = list(np.linspace(key_arc[i_hip], key_arc[i_sho], pairs))
    req = [(0.0, False)]
    for s in leg_arcs:
        req += [(s - hh, False), (s, True), (s + hh, True)]
    req.append((arc[-1], False))
    gap = 0.5 * bc / p["density"]
    stations, leg_k = [], []
    for i, (s, nosplit) in enumerate(req):
        if i:
            s_prev = req[i - 1][0]
            if s - s_prev <= 1e-6:
                raise OperationError("leg stations overlap along the spine", "invalid_params")
            n = 1 if nosplit else max(1, int(math.ceil((s - s_prev) / gap - 1e-9)))
            for k in range(1, n + 1):
                stations.append(s_prev + (s - s_prev) * k / n)
        else:
            stations.append(s)
        if i % 3 == 2 and i < len(req) - 1:
            leg_k.append(len(stations) - 1)
    stations = np.array(stations)
    row = np.stack([np.interp(stations, arc, dense[:, c]) for c in range(4)], axis=1)
    dydz = np.stack([np.interp(stations, arc, np.gradient(dense[:, c], arc)) for c in (0, 1)], axis=1)
    dydz /= np.maximum(np.linalg.norm(dydz, axis=1, keepdims=True), 1e-12)

    mb = _Builder()
    rings, frames = [], []
    for (y, z, a, b), tg in zip(row, dydz):
        t3 = np.array([0.0, tg[0], tg[1]])
        v = np.cross(t3, _X)
        frames.append((np.array([0.0, y, z]), t3, v))
        rings.append(mb.ring(_ring((0, y, z), _X, v, a, b, _HALF16), half=True))
    face_at = {}
    for k in range(len(rings) - 1):
        skip = (1, 2) if any(k in (lk - 1, lk) for lk in leg_k) else ()
        for j, fi in enumerate(mb.bridge(rings[k], rings[k + 1], False, skip)):
            face_at[(k, j)] = fi
    c0, t0, _ = frames[0]
    mb.half_cap(rings[0], c0 - t0 * (0.6 * row[0, 3]))
    c1, t1, _ = frames[-1]
    mb.half_cap(rings[-1], c1 + t1 * (0.5 * row[-1, 3]))

    lm, jn = {}, {}

    def at_key(i):
        return [0.0, float(ctl[i][0]), float(ctl[i][1])]
    lm["hips"], lm["shoulders"] = at_key(i_hip), at_key(i_sho)
    kmid = int(np.argmin(abs(stations - 0.5 * (key_arc[i_hip] + key_arc[i_sho]))))
    lm["spine_mid"] = [0.0, float(row[kmid, 0]), float(row[kmid, 1])]
    lm["neck"] = at_key(i_sho + 2)
    lm["head"] = at_key(i_hb)
    lm["nose"] = [0.0, float(row[-1, 0]), float(row[-1, 1])]
    lm["tail_base"] = at_key(i_hip - 1)
    if tl > 1e-6:
        lm["tail_mid"], lm["tail_tip"] = at_key(1), [0.0, float(row[0, 0]), float(row[0, 1])]

    # ---- legs
    names = ["hind"] + [f"mid{i}" for i in range(1, pairs - 1)] + ["front"] if pairs > 1 else ["hind"]
    for li, lk in enumerate(leg_k):
        hole = _hole_loop(rings, lk - 1, 1)
        ph = mb.co[rings[lk][2]].copy()
        cen = frames[lk][0]
        x_l = max(ph[0] * 0.95, r_top + 0.15 * lt)
        z_top = min(mb.co[i][2] for i in hole) - 0.5 * r_top
        if z_top < 6 * lt:
            raise OperationError("legs are too short for their thickness", "invalid_params")
        ys = ph[1]
        hind = li == 0 and pairs > 1
        z_an = max(0.06 * z_top, 1.2 * lt)
        if hind:
            ctrl = [(0.0, z_top, 1.25 * r_top), (-0.10 * z_top, 0.60 * z_top, 1.15 * lt),
                    (0.10 * z_top, 0.33 * z_top, 0.75 * lt), (0.02 * z_top, z_an, 0.7 * lt)]
        else:
            ctrl = [(0.0, z_top, r_top), (0.05 * z_top, 0.57 * z_top, 0.95 * lt),
                    (-0.01 * z_top, 0.31 * z_top, 0.72 * lt), (0.0, z_an, 0.7 * lt)]
        ctrl = [np.array(c) for c in ctrl]
        path, nos = [ctrl[0]], set()
        for ji in (1, 2):
            dj = 0.8 * ctrl[ji][2]
            a_, c_ = ctrl[ji - 1], ctrl[ji + 1]
            la = np.linalg.norm((a_ - ctrl[ji])[:2])
            lc = np.linalg.norm((c_ - ctrl[ji])[:2])
            if dj > 0.5 * min(la, lc):
                raise OperationError("leg segments are too short for joint loops (thinner or longer legs)",
                                     "invalid_params")
            path.append(ctrl[ji] + (a_ - ctrl[ji]) * (dj / la))
            nos.add(len(path) - 1)
            path.append(ctrl[ji])
            nos.add(len(path) - 1)
            path.append(ctrl[ji] + (c_ - ctrl[ji]) * (dj / lc))
            jn[f"{names[li]}_j{ji}_L"] = {"center": [x_l, ys + ctrl[ji][0], ctrl[ji][1]], "axis": None,
                                         "zone": 1.3 * dj, "radius": 1.1 * ctrl[ji][2], "_d": (a_, c_)}
        path.append(ctrl[3])
        prow, _ = _fill(path, 3.0 * lt / p["density"], [0, 1], nos)
        prow = np.array(prow)
        tan = _tangents(prow[:, :2])
        tan[0] = (0.0, -1.0)
        for ji in (1, 2):
            j = jn[f"{names[li]}_j{ji}_L"]
            a_, c_ = j.pop("_d")
            ax = _unit((c_ - a_)[:2])
            j["axis"] = [0.0, float(ax[0]), float(ax[1])]
        prev = hole
        for (yo, z, r), tg in zip(prow, tan):
            t3 = np.array([0.0, tg[0], tg[1]])
            cur = mb.ring(_ring((x_l, ys + yo, z), _X, np.cross(t3, _X), r, r, _LIMB8))
            mb.bridge(prev, cur, True)
            prev = cur
        rp = 0.7 * lt
        y_an = ys + ctrl[3][0]
        fwd = np.array([0.0, -1.0, 0.0])
        for zz, sc in ((0.75 * rp, 1.25), (0.15 * rp, 1.1)):
            cur = mb.ring(_ring((x_l, y_an - 0.35 * rp, zz), _X, fwd, rp * sc, rp * sc * 1.15, _LIMB8))
            mb.bridge(prev, cur, True)
            prev = cur
        mb.cap(prev, 2, 2, 0, np.array([0.0, 0.0, -0.08 * rp]))
        lm[f"{names[li]}_root_L"] = list(ph + 0.4 * (cen - ph))
        lm[f"{names[li]}_j1_L"] = [x_l, ys + ctrl[1][0], ctrl[1][1]]
        lm[f"{names[li]}_j2_L"] = [x_l, ys + ctrl[2][0], ctrl[2][1]]
        lm[f"{names[li]}_paw_L"] = [x_l, y_an - 0.3 * rp, 0.45 * rp]

    # ---- ears: tapered extrusion of one top-side head face
    if p["ears"]:
        k_ear = int(np.searchsorted(stations, key_arc[i_hb + 1])) - 2
        fi = face_at.get((k_ear, 6))
        if fi is not None:
            up = frames[k_ear][2]
            d = _unit(0.45 * _X + up + 0.25 * (-frames[k_ear][1]))
            mb.extrude_face(fi, [(d * 0.45 * hr, 0.75), (d * 0.45 * hr, 0.35)])
    lm = {k: [float(x) for x in v] for k, v in lm.items()}
    return mb, lm, jn, names, {"body_length": L, "chest_radius": bc, "leg_length": leg_len}


def _creature_bones(lm, names):
    def b(name, a, c, parent=None, connected=False):
        d = {"name": name, "head": lm[a], "tail": lm[c]}
        if parent:
            d["parent"], d["connected"] = parent, connected
        return d
    bones = [b("spine1", "hips", "spine_mid"), b("spine2", "spine_mid", "shoulders", "spine1", True),
             b("neck", "shoulders", "head", "spine2", True), b("head", "head", "nose", "neck", True)]
    if "tail_tip" in lm:
        bones += [b("tail1", "tail_base", "tail_mid", "spine1"), b("tail2", "tail_mid", "tail_tip", "tail1", True)]
    for i, n in enumerate(names):
        par = "spine2" if (i == len(names) - 1 and len(names) > 1) else "spine1"
        for s in ("L", "R"):
            bones += [b(f"{n}_upper_{s}", f"{n}_root_{s}", f"{n}_j1_{s}", par),
                      b(f"{n}_lower_{s}", f"{n}_j1_{s}", f"{n}_j2_{s}", f"{n}_upper_{s}", True),
                      b(f"{n}_foot_{s}", f"{n}_j2_{s}", f"{n}_paw_{s}", f"{n}_lower_{s}", True)]
    return bones


@operation(
    name="organic.creature_base", category="organic",
    summary="Procedural quadruped / multi-legged creature base mesh from a spine curve, leg pairs, neck, head "
            "and tail parameters (all quads, joint loops, X-symmetric, seeded variation).",
    params={
        "name": {**NAME, "default": "Creature"},
        "body_length": {"type": "number", "minimum": 0.2, "maximum": 10, "default": 0.9,
                        "description": "Hip to shoulder distance (m). Ignored when 'spine' is given."},
        "chest_radius": {"type": "number", "minimum": 0.03, "maximum": 3, "default": 0.17,
                         "description": "Half height of the trunk at the chest (m); half width is 0.8 x this."},
        "spine": {"type": "array", "minItems": 3, "maxItems": 12,
                  "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                  "description": "Optional trunk centre line as [y, z] points from hips (rear, larger y) to "
                                 "shoulders (front); replaces body_length / spine_arch."},
        "spine_arch": {"type": "number", "minimum": -0.2, "maximum": 0.2, "default": 0.03,
                       "description": "Rise (+) or sag (-) of the back as a fraction of body length."},
        "leg_pairs": {"type": "integer", "minimum": 1, "maximum": 4, "default": 2},
        "leg_length": {"type": "number", "minimum": 0.1, "maximum": 6, "default": 0.5,
                       "description": "Ground to trunk underside, approximately (m)."},
        "leg_thickness": {"type": "number", "minimum": 0.01, "maximum": 1, "default": 0.045,
                          "description": "Leg radius at the first joint (m)."},
        "neck_length": {"type": "number", "minimum": 0.05, "maximum": 5, "default": 0.32},
        "neck_angle": {"type": "number", "minimum": 0, "maximum": 1.2, "default": 0.75,
                       "description": "Neck elevation above horizontal (radians)."},
        "head_length": {"type": "number", "minimum": 0.05, "maximum": 3, "default": 0.3},
        "head_radius": {"type": "number", "minimum": 0.02, "maximum": 2, "default": 0.095},
        "tail_length": {"type": "number", "minimum": 0, "maximum": 6, "default": 0.5, "description": "0 = no tail."},
        "tail_angle": {"type": "number", "minimum": -0.6, "maximum": 1.3, "default": 0.5,
                       "description": "Tail droop below horizontal (radians)."},
        "ears": {"type": "boolean", "default": True},
        "variation": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.35,
                      "description": "Amplitude of seeded proportion jitter (0 = exact parameters)."},
        "seed": {"type": "integer", "minimum": 0, "description": "Variation seed. Default: the call's seed."},
        **_BASE_COMMON,
    },
    side_effects="creates a mesh object and landmark empties in the MESHFORGE collection",
    limitations="Generic four-legged blockout body: digitigrade-style legs with two joint loop triples and a "
                "simple paw, ears are tapered extrusions, no eyes/mouth/toes/claws, no UVs. Legs leave the trunk "
                "through a 2x2 face hole on the lower side, so very thick legs or many pairs on a short trunk "
                "are rejected. Strong neck/tail bends relative to their radius can self-intersect; this is not "
                "checked. With variation > 0 the realised sizes differ from the parameters (reported).",
    examples=[{"name": "Beast", "leg_pairs": 2, "tail_length": 0.6, "seed": 7}])
def creature_base(ctx, p):
    seed = p["seed"] if p.get("seed") is not None else ctx.seed
    mb, lm, jn, names, realised = _creature_half(p, random.Random(seed))
    ctx.progress(0.3, "cage")
    bm, _, _ = _bm_from_builder(mb)
    eps = 1e-5 * max(realised["body_length"], realised["leg_length"])
    me, level, base_tris = _finish(ctx, bm, p["name"], p["triangle_budget"], p.get("subdivisions"), eps)
    _mirror_all(lm, jn)
    _normalise(me, lm, jn)
    obj = ctx.new_object(p["name"], me)
    empties = _store(ctx, obj, "creature", lm, jn, {"seed": seed}, p["landmark_empties"])
    return {"objects": [ctx.describe(obj)], "landmark_objects": [e.name for e in empties], "landmarks": lm,
            "joints": sorted(jn), "rig_bones": _creature_bones(lm, names), "seed": seed, "realised": realised,
            "metrics": {**_mesh_stats(me), "base_triangles": base_tris, "subdivisions": level,
                        "triangle_budget": p["triangle_budget"]}}


# --------------------------------------------------------------------------- volume + retopo
_ELEMENT = {
    "type": "object", "additionalProperties": False, "required": ["location", "radius"],
    "properties": {
        "type": {"type": "string", "enum": ["ball", "ellipsoid", "capsule", "cube"], "default": "ball"},
        "location": VEC3,
        "radius": {"type": "number", "exclusiveMinimum": 0, "description": "Influence radius (m)."},
        "size": {**VEC3, "default": [1, 1, 1],
                 "description": "ellipsoid/cube: axis scale factors of the radius; capsule: size[0] x radius "
                                "is the half length along local X."},
        "rotation": {**VEC3, "default": [0, 0, 0], "description": "XYZ euler (radians)."},
        "stiffness": {"type": "number", "minimum": 0.1, "maximum": 10, "default": 2.0,
                      "description": "Metaball stiffness (metaball method only)."},
        "negative": {"type": "boolean", "default": False, "description": "Subtractive element (metaball only)."},
    }}


def _closed_stats(me):
    bm = bmesh.new()
    bm.from_mesh(me)
    try:
        bad = sum(1 for e in bm.edges if len(e.link_faces) != 2)
        vol = bm.calc_volume(signed=True) if not bad and len(bm.faces) else None
    finally:
        bm.free()
    return bad, vol


@operation(
    name="organic.volume_sculpt", category="organic",
    summary="Compose a blobby volume from balls / ellipsoids / capsules / cubes (metaball field or voxel union) "
            "and convert it to a closed mesh.",
    params={
        "name": {**NAME, "default": "Volume"},
        "elements": {"type": "array", "minItems": 1, "maxItems": 200, "items": _ELEMENT},
        "method": {"type": "string", "enum": ["metaball", "voxel"], "default": "metaball",
                   "description": "metaball = smooth implicit blend; voxel = hard union of primitives, voxel remeshed."},
        "resolution": {"type": "number", "exclusiveMinimum": 0,
                       "description": "Polygonisation cell / voxel size (m). Default: smallest radius / 5."},
        "threshold": {"type": "number", "minimum": 0.05, "maximum": 5, "default": 0.6,
                      "description": "Metaball iso threshold."},
        "symmetry_x": {"type": "boolean", "default": False,
                       "description": "Also add every element with x > 0 mirrored to -x."},
    },
    required=["elements"], side_effects="creates a mesh object in the MESHFORGE collection",
    limitations="Output is a dense triangle/quad soup meant as retopo input (use organic.retopo). Metaball "
                "surfaces lie inside the element radius (how far depends on threshold and stiffness), so "
                "check the reported bounds. Voxel method: no negative elements, creases at unions. "
                "Resolution is clamped so the grid stays below about 400 cells per axis.",
    examples=[{"name": "Blob", "elements": [{"location": [0, 0, 0.5], "radius": 0.5},
                                            {"location": [0.4, 0, 0.9], "radius": 0.35}]}])
def volume_sculpt(ctx, p):
    els = [dict(e) for e in p["elements"]]
    if p["symmetry_x"]:
        for e in list(els):
            if e["location"][0] > 1e-9:
                m = dict(e)
                m["location"] = [-e["location"][0], e["location"][1], e["location"][2]]
                m["rotation"] = [e["rotation"][0], -e["rotation"][1], -e["rotation"][2]]
                els.append(m)
    if not any(not e["negative"] for e in els):
        raise OperationError("at least one positive element is required", "invalid_params")
    res = p.get("resolution") or min(e["radius"] for e in els) / 5.0
    lo = np.min([np.array(e["location"]) - e["radius"] * max(1.0, max(e["size"])) for e in els], axis=0)
    hi = np.max([np.array(e["location"]) + e["radius"] * max(1.0, max(e["size"])) for e in els], axis=0)
    floor = float((hi - lo).max()) / 400.0
    if res < floor:
        ctx.warn(f"resolution {res:.4g} raised to {floor:.4g} (grid limit)")
        res = floor
    from mathutils import Euler
    if p["method"] == "metaball":
        mball = bpy.data.metaballs.new("mfvol" + uuid.uuid4().hex[:10])
        mball.resolution = res
        mball.render_resolution = res
        mball.threshold = p["threshold"]
        for e in els:
            el = mball.elements.new(type={"ball": "BALL", "ellipsoid": "ELLIPSOID", "capsule": "CAPSULE",
                                          "cube": "CUBE"}[e["type"]])
            el.co = e["location"]
            el.radius = e["radius"]
            el.stiffness = e["stiffness"]
            el.use_negative = e["negative"]
            el.rotation = Euler(e["rotation"], "XYZ").to_quaternion()
            if e["type"] == "ellipsoid":
                el.size_x, el.size_y, el.size_z = e["size"]
            elif e["type"] != "ball":        # capsule / cube sizes are absolute in Blender
                el.size_x, el.size_y, el.size_z = [x * e["radius"] for x in e["size"]]
        tmp = bpy.data.objects.new(mball.name, mball)
        ids.managed_collection().objects.link(tmp)
        try:
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            me = bpy.data.meshes.new_from_object(tmp.evaluated_get(dg), depsgraph=dg)
        finally:
            bpy.data.objects.remove(tmp)
            bpy.data.metaballs.remove(mball)
    else:
        if any(e["negative"] for e in els):
            raise OperationError("negative elements need method 'metaball'", "invalid_params")
        bm = bmesh.new()
        for e in els:
            r, sz = e["radius"], e["size"]
            rot = Euler(e["rotation"], "XYZ").to_matrix().to_4x4()
            loc = Vector(e["location"])
            def add(fn, scale, off=(0, 0, 0), z_to_x=False, **kw):
                # transform at once: creating an icosphere invalidates earlier BMVert wrappers
                n0 = len(bm.verts)
                fn(bm, **kw)
                bm.verts.ensure_lookup_table()
                sv, ov = Vector(scale), Vector(off)
                for v in bm.verts[n0:]:
                    c = Vector((v.co.z, v.co.y, -v.co.x)) if z_to_x else v.co
                    v.co = loc + rot @ (Vector((c.x * sv.x, c.y * sv.y, c.z * sv.z)) + ov)
            if e["type"] == "cube":
                add(bmesh.ops.create_cube, (r * sz[0], r * sz[1], r * sz[2]), size=2.0)
            elif e["type"] == "capsule":
                hl = r * sz[0]
                for sx in (-1, 1):
                    add(bmesh.ops.create_icosphere, (r, r, r), (sx * hl, 0, 0), subdivisions=3, radius=1.0)
                add(bmesh.ops.create_cone, (hl, r, r), z_to_x=True, cap_ends=True, segments=24,
                    radius1=1.0, radius2=1.0, depth=2.0)
            else:
                add(bmesh.ops.create_icosphere,
                    (r, r, r) if e["type"] == "ball" else (r * sz[0], r * sz[1], r * sz[2]),
                    subdivisions=3, radius=1.0)
        src = bpy.data.meshes.new("mf_vol_src")
        bm.to_mesh(src)
        bm.free()

        def setup(tmp):
            m = tmp.modifiers.new("mf_remesh", "REMESH")
            m.mode = "VOXEL"
            m.voxel_size = res
            m.adaptivity = 0.0
            m.use_smooth_shade = False
        try:
            me = T.mesh_with_modifier(src, setup, p["name"])
        finally:
            bpy.data.meshes.remove(src)
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=res * 1e-4)
    if len(bm.faces):
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(me)
    bm.free()
    if not len(me.polygons):
        bpy.data.meshes.remove(me)
        raise OperationError("volume produced no surface (resolution too coarse or radii below threshold)",
                             "empty_volume")
    me.name = p["name"]
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()
    bad, vol = _closed_stats(me)
    if bad:
        ctx.warn(f"volume mesh has {bad} non-manifold/boundary edges")
    obj = ctx.new_object(p["name"], me)
    co = np.array([v.co[:] for v in me.vertices])
    return {"objects": [ctx.describe(obj)], "method": p["method"], "elements": len(els),
            "metrics": {**_mesh_stats(me), "resolution": res, "closed": bad == 0, "volume": vol,
                        "bounds_min": co.min(axis=0).tolist(), "bounds_max": co.max(axis=0).tolist()}}


@operation(
    name="organic.retopo", category="organic",
    summary="Automatic retopology of a dense volume: voxel remesh, QuadriFlow to a target face count, optional "
            "projection back to the source; reports surface deviation.",
    params={
        "object": OBJ_REF,
        "target_faces": {"type": "integer", "minimum": 50, "maximum": 200000, "default": 3000},
        "voxel_size": {"type": "number", "exclusiveMinimum": 0,
                       "description": "Pre-remesh voxel size (m, world). Default: bbox diagonal / 150."},
        "pre_voxel": {"type": "boolean", "default": True,
                      "description": "Voxel remesh before QuadriFlow (makes any closed input usable)."},
        "project": {"type": "boolean", "default": True,
                    "description": "Snap retopo vertices to the nearest point of the source surface."},
        "keep_original": {"type": "boolean", "default": True},
        "output_name": NAME,
    },
    required=["object"],
    side_effects="creates '<name>_retopo' (keep_original) or replaces the object's mesh data",
    limitations="QuadriFlow's face count is approximate and it ignores intended edge flow (no joint/face loop "
                "placement) — this is automatic retopo, not artist topology. Thin features below the voxel "
                "size are lost. Deviation is sampled (vertices + random surface points), two-sided. UVs, "
                "vertex groups and shape keys are not transferred.",
    examples=[{"object": "Blob", "target_faces": 2500}])
def retopo(ctx, p):
    src = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    T.require_object_mode(src)
    if not len(src.data.polygons):
        raise OperationError(f"'{src.name}' has no faces", "empty_mesh")
    ref = T.world_triangles(src)
    diag = float(np.linalg.norm(ref[0].max(axis=0) - ref[0].min(axis=0)))
    if diag <= 0:
        raise OperationError("object has no extent", "empty_mesh")
    obj = ctx.new_object(p.get("output_name") or f"{src.name}_retopo", src.data.copy())
    obj.matrix_world = src.matrix_world.copy()
    sc = T._mean_scale(obj)
    if sc <= 0:
        raise OperationError("object has zero scale", "bad_transform")
    vs = p.get("voxel_size") or diag / 150.0
    if p["pre_voxel"]:
        def setup(tmp):
            m = tmp.modifiers.new("mf_remesh", "REMESH")
            m.mode = "VOXEL"
            m.voxel_size = vs / sc
            m.adaptivity = 0.0
        new = T.mesh_with_modifier(obj.data, setup, obj.data.name + "_voxel")
        if not len(new.polygons):
            bpy.data.meshes.remove(new)
            raise OperationError("voxel remesh produced no geometry (voxel_size too large)", "remesh_empty")
        T._swap_mesh(obj, new)
    ctx.progress(0.3, "quadriflow")
    ctx.check_cancel()
    T._quadriflow(ctx, obj, {"preserve_sharp": False, "preserve_boundary": False,
                             "target_faces": p["target_faces"]})
    me = obj.data
    if p["project"]:
        tree = BVHTree.FromPolygons([Vector(c) for c in ref[0]], [tuple(int(i) for i in t) for t in ref[1]])
        mw, inv = obj.matrix_world, obj.matrix_world.inverted()
        for v in me.vertices:
            hit = tree.find_nearest(mw @ v.co)
            if hit[0] is not None:
                v.co = inv @ hit[0]
        me.update()
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    dev = T.deviation_between(ref, T.world_triangles(obj), seed=ctx.seed)
    means = [d["mean"] for d in (dev["a_to_b"], dev["b_to_a"]) if d["mean"] is not None]
    mean = max(means) if means else None
    bad, vol = _closed_stats(me)
    st = _mesh_stats(me)
    tris = sum(1 for pl in me.polygons if len(pl.vertices) == 3)
    if not p["keep_original"]:
        old = src.data
        src.data = me
        bpy.data.objects.remove(obj)
        if old.users == 0:
            bpy.data.meshes.remove(old)
        obj = src
        if p.get("output_name"):
            obj.name = p["output_name"]
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "source": src.name,
            "metrics": {**st, "tri_faces": tris, "ngons": st["faces"] - st["quads"] - tris,
                        "target_faces": p["target_faces"], "voxel_size": vs, "closed": bad == 0, "volume": vol,
                        "bbox_diagonal": diag, "deviation_mean": mean, "deviation_hausdorff": dev["hausdorff"],
                        "deviation_mean_relative": (mean / diag) if mean is not None else None,
                        "deviation_hausdorff_relative": (dev["hausdorff"] / diag)
                        if dev["hausdorff"] is not None else None},
            "deviation": dev}


# --------------------------------------------------------------------------- deform
_DEFORM = {
    "mode": {"type": "string", "enum": ["grab", "inflate", "smooth", "pinch", "flatten", "twist", "bend"]},
    "center": {**VEC3, "description": "Brush centre, world space."},
    "radius": {"type": "number", "exclusiveMinimum": 0, "description": "Brush radius (m, world)."},
    "falloff": {"type": "string", "enum": ["smooth", "linear", "sharp", "sphere"], "default": "smooth"},
    "strength": {"type": "number", "minimum": -10, "maximum": 10, "default": 1.0,
                 "description": "grab: multiplier of vector; inflate: metres along the normal; smooth / pinch / "
                                "flatten: 0..1 fraction."},
    "vector": {**VEC3, "description": "grab: world displacement at the brush centre."},
    "axis": {**VEC3, "description": "twist / bend: rotation axis through the centre; flatten: plane normal "
                                    "(default: mean normal of the region)."},
    "angle": {"type": "number", "minimum": -6.3, "maximum": 6.3, "description": "twist / bend angle (radians)."},
    "direction": {**VEC3, "description": "bend: direction along the limb; the far side rotates."},
    "iterations": {"type": "integer", "minimum": 1, "maximum": 200, "default": 5, "description": "smooth passes."},
    "symmetry_x": {"type": "boolean", "default": False,
                   "description": "Mirror the brush across the object's local YZ plane."},
}
_DEFORM_SPEC = {"type": "object", "additionalProperties": False, "required": ["mode", "center", "radius"],
                "properties": _DEFORM}


def _falloff(kind, t):
    """t = normalised distance in [0, 1]; returns weight (0 outside)."""
    k = np.clip(1.0 - t, 0.0, 1.0)
    if kind == "linear":
        w = k
    elif kind == "sharp":
        w = k * k
    elif kind == "sphere":
        w = np.sqrt(np.clip(1.0 - t * t, 0.0, 1.0))
    else:
        w = k * k * (3 - 2 * k)
    return np.where(t < 1.0, w, 0.0)


def _rotate(pts, origin, axis, ang):
    """Rodrigues rotation of pts about (origin, axis) by per-point angles."""
    r = pts - origin
    c, s = np.cos(ang)[:, None], np.sin(ang)[:, None]
    return origin + r * c + np.cross(axis, r) * s + axis * (r @ axis)[:, None] * (1 - c)


def _vertex_normals(co, topo):
    """Area-weighted vertex normals from polygon (Newell) normals - independent of triangulation,
    so a mirror-symmetric mesh gets mirror-symmetric normals."""
    lv, ln, lp = topo["loop_vert"], topo["loop_next"], topo["loop_poly"]
    pn = np.zeros((topo["n_poly"], 3))
    np.add.at(pn, lp, np.cross(co[lv], co[ln]))
    n = np.zeros_like(co)
    np.add.at(n, lv, pn[lp])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20)


def _check_spec(s):
    m = s["mode"]
    need = {"grab": ["vector"], "twist": ["axis", "angle"], "bend": ["axis", "angle", "direction"]}.get(m, [])
    miss = [k for k in need if s.get(k) is None]
    if miss:
        raise OperationError(f"deform mode '{m}' requires {miss}", "invalid_params")
    for k in ("axis", "direction"):
        if s.get(k) is not None and np.linalg.norm(s[k]) < 1e-9:
            raise OperationError(f"deform '{k}' must be a non-zero vector", "invalid_params")
    if m in ("smooth", "pinch", "flatten") and not (0.0 <= s.get("strength", 1.0) <= 1.0):
        raise OperationError(f"strength for '{m}' must be within 0..1", "invalid_params")


def _field(s, co, topo):
    """Displacement field and weights of one brush dab (world space)."""
    m = s["mode"]
    c = np.asarray(s["center"], float)
    r, st = s["radius"], s.get("strength", 1.0)
    rel = co - c
    if m == "bend":
        d = _unit(s["direction"])
        axis = _unit(s["axis"])
        t = np.clip((rel @ d + r) / (2 * r), 0.0, 1.0)
        f = t if s["falloff"] == "linear" else t * t * (3 - 2 * t)
        return _rotate(co, c, axis, s["angle"] * f) - co, f
    w = _falloff(s["falloff"], np.linalg.norm(rel, axis=1) / r)
    wc = w[:, None]
    if m == "grab":
        return wc * st * np.asarray(s["vector"], float), w
    if m == "inflate":
        return wc * st * _vertex_normals(co, topo), w
    if m == "pinch":
        return -wc * st * rel, w
    if m == "smooth":
        e = topo["edges"]
        acc = np.zeros_like(co)
        np.add.at(acc, e[:, 0], co[e[:, 1]])
        np.add.at(acc, e[:, 1], co[e[:, 0]])
        avg = acc / np.maximum(topo["deg"], 1)[:, None]
        return wc * st * (avg - co) * (topo["deg"] > 0)[:, None], w
    if m == "flatten":
        if s.get("axis") is not None:
            n = _unit(s["axis"])
        else:
            n = _unit((_vertex_normals(co, topo) * wc).sum(axis=0))
            if np.linalg.norm(n) < 0.5:
                return np.zeros_like(co), w
        return -wc * st * (rel @ n)[:, None] * n, w
    if m == "twist":
        return _rotate(co, c, _unit(s["axis"]), s["angle"] * w) - co, w
    raise OperationError(f"unknown deform mode {m}", "invalid_params")


def _mesh_topo(me):
    ne = len(me.edges)
    e = np.empty(ne * 2, dtype=np.int32)
    me.edges.foreach_get("vertices", e)
    e = e.reshape(-1, 2)
    nl, npoly = len(me.loops), len(me.polygons)
    lv = np.empty(nl, dtype=np.int32)
    me.loops.foreach_get("vertex_index", lv)
    start = np.empty(npoly, dtype=np.int32)
    total = np.empty(npoly, dtype=np.int32)
    me.polygons.foreach_get("loop_start", start)
    me.polygons.foreach_get("loop_total", total)
    lp = np.repeat(np.arange(npoly), total)
    nxt = np.arange(nl) + 1
    last = start + total - 1
    nxt[last] = start
    deg = np.bincount(e.ravel(), minlength=len(me.vertices)).astype(float)
    return {"edges": e, "deg": deg, "loop_vert": lv, "loop_next": lv[nxt], "loop_poly": lp, "n_poly": npoly}


def _deform_coords(obj, local, specs):
    """Apply deform specs to local coords (N,3 float64); returns new local coords."""
    me = obj.data
    topo = _mesh_topo(me)
    W = np.array(obj.matrix_world, dtype=float)
    W3, tr = W[:3, :3], W[:3, 3]
    if abs(np.linalg.det(W3)) < 1e-12:
        raise OperationError("object has a degenerate transform", "bad_transform")
    W3i = np.linalg.inv(W3)
    M3 = W3 @ np.diag([-1.0, 1.0, 1.0]) @ W3i
    co = local @ W3.T + tr
    start = co.copy()
    for s in specs:
        _check_spec(s)
        dabs = [s]
        if s.get("symmetry_x"):
            ms = dict(s)
            ms["center"] = (M3 @ (np.asarray(s["center"], float) - tr) + tr).tolist()
            if s.get("vector") is not None:
                ms["vector"] = (M3 @ np.asarray(s["vector"], float)).tolist()
            if s.get("direction") is not None:
                ms["direction"] = (M3 @ np.asarray(s["direction"], float)).tolist()
            if s.get("axis") is not None:
                sign = 1.0 if s["mode"] == "flatten" else -1.0
                ms["axis"] = (sign * (M3 @ np.asarray(s["axis"], float))).tolist()
            dabs.append(ms)
        for _ in range(s.get("iterations", 5) if s["mode"] == "smooth" else 1):
            fields = [_field(d, co, topo) for d in dabs]
            if len(fields) == 1:
                co = co + fields[0][0]
            else:
                (d1, w1), (d2, w2) = fields
                tot = w1 + w2
                mix = (d1 * w1[:, None] + d2 * w2[:, None]) / np.maximum(tot, 1e-20)[:, None]
                co = co + np.where((tot > 0)[:, None], mix, 0.0)
    disp = co - start
    return local + disp @ W3i.T, np.linalg.norm(disp, axis=1)


def _get_local(me, key=None):
    n = len(me.vertices)
    a = np.empty(n * 3, dtype=np.float64)
    (key.data if key is not None else me.vertices).foreach_get("co", a)
    return a.reshape(-1, 3)


def _disp_stats(d):
    moved = d > 1e-9
    return {"moved_vertices": int(moved.sum()), "max_displacement": float(d.max()) if d.size else 0.0,
            "mean_displacement_moved": float(d[moved].mean()) if moved.any() else 0.0}


@operation(
    name="organic.deform", category="organic",
    summary="Deterministic brush-like deformation with falloff: grab, inflate, smooth, pinch, flatten, twist, bend.",
    params={"object": OBJ_REF, **_DEFORM,
            "shape_key": {**NAME, "description": "Write the result into this shape key (created if missing) "
                                                 "instead of the base shape."}},
    required=["object", "mode", "center", "radius"], side_effects="moves mesh vertices (or shape key points)",
    limitations="One dab per call (no stroke). Only vertices inside the radius move, except 'bend', where the "
                "radius is the half length of the bend zone and everything beyond it along 'direction' rotates "
                "rigidly. Where mirrored dabs overlap, their displacements are weight-averaged (no doubling). "
                "Uniform (umbrella) Laplacian for smooth. Topology never changes; no collision or volume "
                "preservation. On meshes with shape keys the Basis is edited unless shape_key is given.",
    examples=[{"object": "Humanoid", "mode": "grab", "center": [0.1, -0.1, 1.6], "radius": 0.08,
               "vector": [0, -0.02, 0], "symmetry_x": True}])
def deform(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    T.require_object_mode(obj)
    me = obj.data
    if not len(me.vertices):
        raise OperationError(f"'{obj.name}' has no vertices", "empty_mesh")
    spec = {k: p[k] for k in _DEFORM if k in p}
    keys = me.shape_keys
    target = None
    if p.get("shape_key"):
        if keys is None:
            obj.shape_key_add(name="Basis", from_mix=False)
            keys = me.shape_keys
        target = keys.key_blocks.get(p["shape_key"]) or obj.shape_key_add(name=p["shape_key"], from_mix=False)
        base = _get_local(me, target)
    elif keys is not None:
        target = keys.reference_key
        base = _get_local(me, target)
    else:
        base = _get_local(me)
    new, d = _deform_coords(obj, base, [spec])
    if target is not None:
        target.data.foreach_set("co", new.ravel())
        if target == keys.reference_key:
            me.vertices.foreach_set("co", new.ravel())
    else:
        me.vertices.foreach_set("co", new.ravel())
    me.update()
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "mode": p["mode"], "shape_key": target.name if target else None,
            "metrics": _disp_stats(d)}


@operation(
    name="organic.shape_key", category="organic",
    summary="Create a shape key from one or more deform dabs, set key values, list or remove shape keys.",
    params={
        "object": OBJ_REF,
        "action": {"type": "string", "enum": ["create", "set", "list", "remove"]},
        "name": NAME,
        "deforms": {"type": "array", "minItems": 1, "maxItems": 32, "items": _DEFORM_SPEC,
                    "description": "create: deform dabs (same fields as organic.deform) applied to the Basis; "
                                   "the result becomes the key."},
        "value": {"type": "number", "minimum": -10, "maximum": 10,
                  "description": "create / set: key value (slider range is widened when needed)."},
    },
    required=["object", "action"], side_effects="adds / edits / removes shape keys (list: none)",
    limitations="Relative keys against the Basis only. Keys are plain vertex offsets: creating them does not "
                "validate anatomy. 'list' is read-only but the operation as a whole is registered as mutating.",
    examples=[{"object": "Humanoid", "action": "create", "name": "smile", "value": 0.0, "deforms": [
        {"mode": "grab", "center": [0.03, -0.09, 1.57], "radius": 0.04, "vector": [0.006, 0, 0.008],
         "symmetry_x": True}]}])
def shape_key(ctx, p):
    act = p["action"]
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=act != "list")
    me = obj.data
    keys = me.shape_keys

    def listing():
        if me.shape_keys is None:
            return []
        ref = _get_local(me, me.shape_keys.reference_key)
        out = []
        for kb in me.shape_keys.key_blocks:
            d = np.linalg.norm(_get_local(me, kb) - ref, axis=1)
            out.append({"name": kb.name, "value": kb.value, "slider_min": kb.slider_min,
                        "slider_max": kb.slider_max, "is_basis": kb == me.shape_keys.reference_key,
                        "max_offset": float(d.max()) if d.size else 0.0, "moved_vertices": int((d > 1e-9).sum())})
        return out
    if act == "list":
        return {"object": obj.name, "shape_keys": listing()}
    T.require_object_mode(obj)
    if not p.get("name"):
        raise OperationError(f"action '{act}' requires 'name'", "invalid_params")

    def set_value(kb, v):
        kb.slider_min, kb.slider_max = min(kb.slider_min, v), max(kb.slider_max, v)
        kb.value = v
    metrics = {}
    if act == "create":
        if not p.get("deforms"):
            raise OperationError("create requires 'deforms'", "invalid_params")
        if keys is not None and p["name"] in keys.key_blocks:
            raise OperationError(f"shape key '{p['name']}' already exists", "exists")
        for s in p["deforms"]:
            _check_spec(s)
        if keys is None:
            obj.shape_key_add(name="Basis", from_mix=False)
            keys = me.shape_keys
        if p["name"] == keys.reference_key.name:
            raise OperationError("cannot create a key named like the Basis", "invalid_params")
        new, d = _deform_coords(obj, _get_local(me, keys.reference_key), p["deforms"])
        kb = obj.shape_key_add(name=p["name"], from_mix=False)
        kb.data.foreach_set("co", new.ravel())
        set_value(kb, p.get("value", 0.0))
        metrics = _disp_stats(d)
    else:
        kb = keys.key_blocks.get(p["name"]) if keys is not None else None
        if kb is None:
            raise OperationError(f"shape key '{p['name']}' not found", "not_found")
        if act == "set":
            if p.get("value") is None:
                raise OperationError("set requires 'value'", "invalid_params")
            set_value(kb, p["value"])
        else:
            if kb == keys.reference_key and len(keys.key_blocks) > 1:
                raise OperationError("remove the other keys before the Basis", "invalid_params")
            obj.shape_key_remove(kb)
    me.update()
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "action": act, "shape_keys": listing(), "metrics": metrics}


# --------------------------------------------------------------------------- proportion check
def _count_loops(co, edges, center, axis, zone, radius):
    """Closed edge loops running around *axis* within +-zone of *center* (rings of a limb)."""
    axis = _unit(axis)
    rel = co - np.asarray(center, float)
    s = rel @ axis
    perp = rel - np.outer(s, axis)
    sel = (np.abs(s) <= zone) & (np.linalg.norm(perp, axis=1) <= 2.0 * radius)
    e = edges[sel[edges[:, 0]] & sel[edges[:, 1]]]
    if not len(e):
        return 0
    dv = co[e[:, 1]] - co[e[:, 0]]
    ln = np.linalg.norm(dv, axis=1)
    e = e[np.abs(dv @ axis) < 0.5 * np.maximum(ln, 1e-20)]
    parent = {}

    def find(a):
        while parent.setdefault(a, a) != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    deg = {}
    for a, b in e.tolist():
        deg[a] = deg.get(a, 0) + 1
        deg[b] = deg.get(b, 0) + 1
        parent[find(a)] = find(b)
    comps = {}
    for v in deg:
        comps.setdefault(find(v), []).append(v)
    n = 0
    for vs in comps.values():
        if len(vs) >= 6 and all(deg[v] == 2 for v in vs):
            if np.linalg.norm(perp[vs].mean(axis=0)) < 0.6 * radius:
                n += 1
    return n


def _face_rings(me, center, radius):
    """True quad edge loops (walk straight through valence-4 vertices) that close around *center*
    within ~2.5 x radius: the concentric rings of an eye socket / mouth."""
    bm = bmesh.new()
    bm.from_mesh(me)
    c = Vector(center)
    try:
        bm.edges.index_update()
        seen, n = set(), 0
        for e in bm.edges:
            if e.index in seen or any((v.co - c).length > 1.6 * radius for v in e.verts):
                continue
            loop, v, cur, closed = [e], e.verts[1], e, False
            while len(loop) < 400:
                if len(v.link_edges) != 4 or (v.co - c).length > 2.5 * radius:
                    break
                fs = set(cur.link_faces)
                nxt = [x for x in v.link_edges if x is not cur and not (fs & set(x.link_faces))]
                if len(nxt) != 1:
                    break
                cur = nxt[0]
                if cur is e:
                    closed = True
                    break
                loop.append(cur)
                v = cur.other_vert(v)
            seen.update(x.index for x in loop)
            if closed and len(loop) >= 6:
                cen = sum((x.verts[0].co + x.verts[1].co for x in loop), Vector()) / (2 * len(loop))
                if (cen - c).length < 0.6 * radius:
                    n += 1
        return n
    finally:
        bm.free()


def _inside(tree, pt):
    votes = 0
    for d in (Vector((0.31, 0.17, 0.93)), Vector((-0.42, 0.88, 0.21)), Vector((0.71, -0.55, -0.44))):
        d.normalize()
        o, n, last = Vector(pt), 0, None
        for _ in range(256):
            hit = tree.ray_cast(o, d)
            if hit[0] is None:
                break
            if last is None or (hit[0] - last).length > 1e-5:     # a hit on a shared edge is reported twice
                n += 1
            last = hit[0]
            o = hit[0] + d * 1e-6
        votes += n % 2
    return votes >= 2


def _dist(lm, a, b):
    return float(np.linalg.norm(np.asarray(lm[a]) - np.asarray(lm[b]))) if a in lm and b in lm else None


@operation(
    name="organic.proportion_check", category="organic", mutates=False,
    summary="Measure landmark distances (head count, limb ratios), X-symmetry deviation, joint loop counts and "
            "whether landmarks lie inside the mesh.",
    params={"object": OBJ_REF,
            "landmarks": {"type": "object", "additionalProperties": VEC3,
                          "description": "World-space landmark overrides / additions (name -> xyz). Default: "
                                         "landmarks stored by organic.humanoid_base / creature_base."}},
    required=["object"], side_effects="none (read-only)",
    limitations="Uses stored landmarks (they are not re-fitted after deformations). Head height = mesh top minus "
                "chin landmark. Symmetry = distance from each mirrored vertex to the nearest vertex (object "
                "local X). Joint loops are closed edge rings around the stored joint axis within its zone; "
                "eye/mouth entries count true closed quad edge loops around the feature centre. "
                "Inside test is ray parity on the base mesh (modifiers ignored) and needs a closed mesh.",
    examples=[{"object": "Humanoid"}])
def proportion_check(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH")
    me = obj.data
    if not len(me.vertices):
        raise OperationError(f"'{obj.name}' has no vertices", "empty_mesh")
    info = json.loads(obj[PROP]) if PROP in obj else {"kind": None, "landmarks": {}, "joints": {}}
    mw = obj.matrix_world
    lm = {k: list(mw @ Vector(v)) for k, v in info["landmarks"].items()}
    lm.update({k: list(v) for k, v in (p.get("landmarks") or {}).items()})
    local = _get_local(me)
    W = np.array(mw, dtype=float)
    co = local @ W[:3, :3].T + W[:3, 3]
    lo, hi = co.min(axis=0), co.max(axis=0)
    height = float(hi[2] - lo[2])
    out = {"object": obj.name, "kind": info["kind"], "height": height,
           "bounds_min": lo.tolist(), "bounds_max": hi.tolist()}
    # symmetry (local space)
    kd = KDTree(len(local))
    for i, c in enumerate(local):
        kd.insert(c, i)
    kd.balance()
    dm = np.array([kd.find((-c[0], c[1], c[2]))[2] for c in local])
    out["symmetry"] = {"max": float(dm.max()), "mean": float(dm.mean()),
                       "relative_max": float(dm.max() / max(height, 1e-12))}
    ratios = {}
    if "chin" in lm:
        hh = float(hi[2] - lm["chin"][2])
        if hh > 1e-9:
            ratios["head_height"] = hh
            ratios["head_count"] = height / hh

    def ratio(key, num, den):
        if num is not None and den:
            ratios[key] = num / den
    ua, fa = _dist(lm, "shoulder_L", "elbow_L"), _dist(lm, "elbow_L", "wrist_L")
    th, sh = _dist(lm, "hip_L", "knee_L"), _dist(lm, "knee_L", "ankle_L")
    ratio("upper_arm_to_forearm", ua, fa)
    ratio("thigh_to_shin", th, sh)
    if ua and fa:
        ratio("arm_to_height", ua + fa + (_dist(lm, "wrist_L", "hand_L") or 0.0), height)
    if th and sh:
        ratio("leg_to_height", th + sh + (lm["ankle_L"][2] - lo[2]), height)
    ratio("shoulder_width_to_height", _dist(lm, "shoulder_L", "shoulder_R"), height)
    ratio("hip_joint_width_to_height", _dist(lm, "hip_L", "hip_R"), height)
    for a, b in (("shoulder_L", "shoulder_R"), ("hip_L", "hip_R")):
        d = _dist(lm, a, b)
        if d is not None:
            ratios[f"{a[:-2]}_joint_width"] = d
    out["ratios"] = ratios
    out["landmarks"] = lm
    # joint loops
    topo_e = np.empty(len(me.edges) * 2, dtype=np.int32)
    me.edges.foreach_get("vertices", topo_e)
    topo_e = topo_e.reshape(-1, 2)
    loops = {}
    for k, j in info["joints"].items():
        if j.get("face"):
            loops[k] = _face_rings(me, j["center"], j["radius"])
        else:
            loops[k] = _count_loops(local, topo_e, j["center"], j["axis"], j["zone"], j["radius"])
    out["joint_loops"] = loops
    # landmarks inside volume
    bad, _ = _closed_stats(me)
    out["closed"] = bad == 0
    if bad == 0 and lm:
        me.calc_loop_triangles()
        tris = np.empty(len(me.loop_triangles) * 3, dtype=np.int32)
        me.loop_triangles.foreach_get("vertices", tris)
        tree = BVHTree.FromPolygons([Vector(c) for c in co], [tuple(t) for t in tris.reshape(-1, 3).tolist()])
        out["landmarks_inside"] = {k: _inside(tree, v) for k, v in lm.items()}
    else:
        out["landmarks_inside"] = None
        ctx.warn("mesh is not closed or has no landmarks: inside test not run")
    return out
