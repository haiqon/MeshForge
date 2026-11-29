# SPDX-License-Identifier: GPL-3.0-or-later
"""Private helpers shared by surfaces / hard_surface / kitbash (not an operation module).

2D profile library, arc-length resampling, rotation-minimizing frames, ring lofting,
revolve, Coons patch, shelling, mesh building and numeric mesh metrics.
"""
from __future__ import annotations

import heapq
import json
import math

import bmesh
import bpy
from mathutils import Matrix, Vector

from ..core.registry import OperationError

LICENSE = "generated, GPL-3.0-or-later MESH FORGE"
DEFAULT_SHARP = math.radians(30.0)

# --------------------------------------------------------------------------- 2D profiles

PROFILE_TYPES = ["rect", "rounded_rect", "chamfered_rect", "circle", "ellipse", "polygon",
                 "superellipse", "i_beam", "t_beam", "l_beam", "c_channel", "custom"]

PROFILE_PROPS = {
    "type": {"type": "string", "enum": PROFILE_TYPES, "default": "circle"},
    "width": {"type": "number", "exclusiveMinimum": 0, "description": "X size (rect-like and beam profiles)."},
    "height": {"type": "number", "exclusiveMinimum": 0, "description": "Y size (rect-like and beam profiles)."},
    "radius": {"type": "number", "minimum": 0,
               "description": "circle/polygon radius, or corner radius of rounded_rect."},
    "segments": {"type": "integer", "minimum": 1, "maximum": 512,
                 "description": "circle/ellipse/superellipse point count, or segments per corner of rounded_rect."},
    "chamfer": {"type": "number", "exclusiveMinimum": 0, "description": "chamfered_rect corner cut length."},
    "rx": {"type": "number", "exclusiveMinimum": 0, "description": "ellipse/superellipse X semi-axis."},
    "ry": {"type": "number", "exclusiveMinimum": 0, "description": "ellipse/superellipse Y semi-axis."},
    "sides": {"type": "integer", "minimum": 3, "maximum": 256, "description": "polygon side count."},
    "exponent": {"type": "number", "minimum": 0.2, "maximum": 50,
                 "description": "superellipse exponent (2 = ellipse, >2 squarer, <2 pinched)."},
    "flange": {"type": "number", "exclusiveMinimum": 0, "description": "beam flange thickness."},
    "web": {"type": "number", "exclusiveMinimum": 0, "description": "beam web thickness."},
    "thickness": {"type": "number", "exclusiveMinimum": 0, "description": "L-profile leg thickness."},
    "points": {"type": "array", "minItems": 3, "maxItems": 4096,
               "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
               "description": "custom closed polyline [[x,y],...] (any winding; made CCW)."},
    "count": {"type": "integer", "minimum": 3, "maximum": 2048,
              "description": "resample the closed profile to exactly this many points."},
    "resample": {"type": "string", "enum": ["corners", "uniform"], "default": "corners",
                 "description": "corners: keep original vertices and subdivide edges; uniform: pure arc length."},
}
PROFILE_SCHEMA = {"type": "object", "properties": PROFILE_PROPS, "additionalProperties": False}


def signed_area(pts) -> float:
    a = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        a += x0 * y1 - x1 * y0
    return 0.5 * a


def perimeter(pts) -> float:
    n = len(pts)
    return sum(math.dist(pts[i], pts[(i + 1) % n]) for i in range(n))


def clean_loop(pts, eps: float = 1e-9) -> list:
    """Closed loop: drop consecutive duplicates (and a repeated closing point), force CCW."""
    out = []
    for p in pts:
        q = (float(p[0]), float(p[1]))
        if not out or math.dist(q, out[-1]) > eps:
            out.append(q)
    while len(out) > 1 and math.dist(out[0], out[-1]) <= eps:
        out.pop()
    if len(out) < 3:
        raise OperationError("profile needs at least 3 distinct points", "bad_profile")
    a = signed_area(out)
    if abs(a) < 1e-14:
        raise OperationError("profile has zero area", "bad_profile")
    if a < 0:
        out.reverse()
    return out


def resample_closed(pts, n: int, mode: str = "corners") -> list:
    """Resample a closed 2D/3D loop (tuples) to exactly n points."""
    m = len(pts)
    if n == m:
        return list(pts)
    if n < 3:
        raise OperationError("resample count must be >= 3", "bad_profile")
    dim = len(pts[0])
    seg = [math.dist(pts[i], pts[(i + 1) % m]) for i in range(m)]

    def lerp(a, b, t):
        return tuple(a[k] + (b[k] - a[k]) * t for k in range(dim))

    if mode == "corners" and n > m:
        k = [1] * m
        heap = [(-seg[i], i) for i in range(m)]
        heapq.heapify(heap)
        for _ in range(n - m):
            _, i = heapq.heappop(heap)
            k[i] += 1
            heapq.heappush(heap, (-seg[i] / k[i], i))
        out = []
        for i in range(m):
            a, b = pts[i], pts[(i + 1) % m]
            for j in range(k[i]):
                out.append(lerp(a, b, j / k[i]))
        return out
    total = sum(seg)
    step = total / n
    out = []
    i, acc = 0, 0.0
    for j in range(n):
        target = j * step
        while i < m - 1 and acc + seg[i] < target:
            acc += seg[i]
            i += 1
        t = 0.0 if seg[i] <= 0 else min(1.0, max(0.0, (target - acc) / seg[i]))
        out.append(lerp(pts[i], pts[(i + 1) % m], t))
    return out


def circle_pts(r: float, n: int, phase: float = 0.0, ry: float | None = None) -> list:
    ry = r if ry is None else ry
    return [(r * math.cos(phase + 2 * math.pi * i / n), ry * math.sin(phase + 2 * math.pi * i / n))
            for i in range(n)]


def rounded_rect_pts(w: float, h: float, r: float, segs: int) -> list:
    if r <= 0:
        return [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    if r > min(w, h) / 2 + 1e-12:
        raise OperationError("corner radius exceeds half of the smaller side", "bad_profile")
    cx, cy = w / 2 - r, h / 2 - r
    out = []
    for k, (sx, sy) in enumerate(((1, -1), (1, 1), (-1, 1), (-1, -1))):
        a0 = -math.pi / 2 + k * math.pi / 2
        for j in range(segs + 1):
            a = a0 + (math.pi / 2) * j / segs
            out.append((sx * cx + r * math.cos(a), sy * cy + r * math.sin(a)))
    return out


def hexagon_pts(across_flats: float) -> list:
    """Regular hexagon, flats perpendicular to X (X extent == across flats)."""
    r = across_flats / math.sqrt(3.0)
    return [(r * math.cos(math.radians(30 + 60 * i)), r * math.sin(math.radians(30 + 60 * i)))
            for i in range(6)]


def profile_points(spec: dict) -> list:
    """Evaluate a profile spec into a closed, deduplicated, CCW list of (x, y)."""
    t = spec.get("type", "circle")
    w = float(spec.get("width", 1.0))
    h = float(spec.get("height", 1.0))
    count = spec.get("count")
    if t == "rect":
        pts = rounded_rect_pts(w, h, 0.0, 1)
    elif t == "rounded_rect":
        r = float(spec.get("radius", 0.1 * min(w, h)))
        pts = rounded_rect_pts(w, h, r, int(spec.get("segments", 4)))
    elif t == "chamfered_rect":
        c = float(spec.get("chamfer", 0.1 * min(w, h)))
        if c >= min(w, h) / 2:
            raise OperationError("chamfer must be smaller than half of the smaller side", "bad_profile")
        x, y = w / 2, h / 2
        pts = [(-x + c, -y), (x - c, -y), (x, -y + c), (x, y - c), (x - c, y), (-x + c, y), (-x, y - c), (-x, -y + c)]
    elif t == "circle":
        r = float(spec.get("radius", 0.5))
        if r <= 0:
            raise OperationError("circle radius must be > 0", "bad_profile")
        pts = circle_pts(r, int(count or spec.get("segments", 32)))
    elif t == "ellipse":
        pts = circle_pts(float(spec.get("rx", 0.5)), int(count or spec.get("segments", 32)),
                         ry=float(spec.get("ry", 0.25)))
    elif t == "polygon":
        r = float(spec.get("radius", 0.5))
        if r <= 0:
            raise OperationError("polygon radius must be > 0", "bad_profile")
        pts = circle_pts(r, int(spec.get("sides", 6)))
    elif t == "superellipse":
        a, b = float(spec.get("rx", 0.5)), float(spec.get("ry", 0.5))
        e = 2.0 / float(spec.get("exponent", 4.0))
        n = int(count or spec.get("segments", 48))
        pts = []
        for i in range(n):
            c, s = math.cos(2 * math.pi * i / n), math.sin(2 * math.pi * i / n)
            pts.append((a * math.copysign(abs(c) ** e, c), b * math.copysign(abs(s) ** e, s)))
    elif t in ("i_beam", "t_beam", "c_channel"):
        tf = float(spec.get("flange", 0.15 * h))
        tw = float(spec.get("web", 0.15 * w))
        x, y = w / 2, h / 2
        if t == "i_beam":
            if 2 * tf >= h or tw >= w:
                raise OperationError("I-beam flange/web too thick for width/height", "bad_profile")
            pts = [(-x, -y), (x, -y), (x, -y + tf), (tw / 2, -y + tf), (tw / 2, y - tf), (x, y - tf), (x, y),
                   (-x, y), (-x, y - tf), (-tw / 2, y - tf), (-tw / 2, -y + tf), (-x, -y + tf)]
        elif t == "t_beam":
            if tf >= h or tw >= w:
                raise OperationError("T-beam flange/web too thick for width/height", "bad_profile")
            pts = [(-tw / 2, -y), (tw / 2, -y), (tw / 2, y - tf), (x, y - tf), (x, y), (-x, y), (-x, y - tf),
                   (-tw / 2, y - tf)]
        else:
            if 2 * tf >= h or tw >= w:
                raise OperationError("C-channel flange/web too thick for width/height", "bad_profile")
            pts = [(-x, -y), (x, -y), (x, -y + tf), (-x + tw, -y + tf), (-x + tw, y - tf), (x, y - tf), (x, y),
                   (-x, y)]
    elif t == "l_beam":
        th = float(spec.get("thickness", 0.15 * min(w, h)))
        if th >= min(w, h):
            raise OperationError("L-profile thickness too large", "bad_profile")
        x, y = w / 2, h / 2
        pts = [(-x, -y), (x, -y), (x, -y + th), (-x + th, -y + th), (-x + th, y), (-x, y)]
    elif t == "custom":
        if "points" not in spec:
            raise OperationError("custom profile requires 'points'", "bad_profile")
        pts = spec["points"]
    else:
        raise OperationError(f"unknown profile type '{t}'", "bad_profile")
    pts = clean_loop(pts)
    if count and len(pts) != count:
        pts = resample_closed(pts, int(count), spec.get("resample", "corners"))
        pts = clean_loop(pts)
        if len(pts) != count:
            raise OperationError("resampling produced coincident points; use a different count", "bad_profile")
    return pts


# --------------------------------------------------------------------------- paths and frames

def catmull_rom(P: list, subdiv: int, closed: bool = False) -> list:
    """Uniform Catmull-Rom through all points; subdiv extra points per span."""
    if subdiv <= 0 or len(P) < 3:
        return list(P)
    n = len(P)
    out = []
    spans = n if closed else n - 1
    for i in range(spans):
        p1, p2 = P[i], P[(i + 1) % n]
        p0 = P[(i - 1) % n] if (closed or i > 0) else p1 + (p1 - p2)
        p3 = P[(i + 2) % n] if (closed or i + 2 < n) else p2 + (p2 - p1)
        for j in range(subdiv + 1):
            t = j / (subdiv + 1)
            t2, t3 = t * t, t * t * t
            out.append(0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2
                              + (-p0 + 3 * p1 - 3 * p2 + p3) * t3))
    if not closed:
        out.append(P[-1])
    return out


def clean_path(points, closed: bool = False, eps: float = 1e-9) -> list:
    out = []
    for p in points:
        v = Vector(p)
        if not out or (v - out[-1]).length > eps:
            out.append(v)
    if closed:
        while len(out) > 1 and (out[0] - out[-1]).length <= eps:
            out.pop()
    if len(out) < (3 if closed else 2):
        raise OperationError("path needs at least %d distinct points" % (3 if closed else 2), "bad_path")
    return out


def path_tangents(P: list, closed: bool) -> list:
    n = len(P)
    T = []
    for i in range(n):
        a = (P[i] - P[i - 1]).normalized() if (closed or i > 0) else None
        b = (P[(i + 1) % n] - P[i]).normalized() if (closed or i < n - 1) else None
        if a is None:
            t = b
        elif b is None:
            t = a
        else:
            t = a + b
            if t.length < 1e-9:   # 180 degree reversal: keep outgoing direction
                t = b
        T.append(t.normalized())
    return T


def rmf_frames(P: list, closed: bool = False, up=None, twist: float = 0.0) -> list:
    """Rotation-minimizing frames (double reflection, Wang et al. 2008).

    Returns [(T, N, B)] per path point, N = profile X, B = profile Y, T = N x B direction.
    Closed paths get the holonomy angle distributed along arc length so the seam matches.
    """
    n = len(P)
    T = path_tangents(P, closed)
    ref = Vector(up).normalized() if up is not None and Vector(up).length > 1e-9 else Vector((0, 0, 1))
    r = ref.cross(T[0])
    if r.length < 1e-4:
        r = Vector((0, 1, 0)).cross(T[0])
    if r.length < 1e-4:
        r = Vector((1, 0, 0)).cross(T[0])
    r.normalize()
    R = [r]
    r_close = None
    steps = n if closed else n - 1
    arc = [0.0]
    for i in range(steps):
        j = (i + 1) % n
        v1 = P[j] - P[i]
        c1 = v1.dot(v1)
        rl = R[i] - (2.0 / c1) * v1.dot(R[i]) * v1
        tl = T[i] - (2.0 / c1) * v1.dot(T[i]) * v1
        v2 = T[j] - tl
        c2 = v2.dot(v2)
        rn = rl - (2.0 / c2) * v2.dot(rl) * v2 if c2 > 1e-18 else rl
        rn = rn - T[j] * rn.dot(T[j])
        rn.normalize()
        arc.append(arc[-1] + v1.length)
        if j == 0:
            r_close = rn
        else:
            R.append(rn)
    total = arc[-1]
    alpha = 0.0
    if closed and r_close is not None:
        alpha = math.atan2(r_close.cross(R[0]).dot(T[0]), r_close.dot(R[0]))
    frames = []
    for i in range(n):
        a = (alpha + twist) * (arc[i] / total if total > 0 else 0.0)
        rr = R[i] * math.cos(a) + T[i].cross(R[i]) * math.sin(a)
        rr.normalize()
        frames.append((T[i], rr, T[i].cross(rr).normalized()))
    return frames


def frame_step_angles(frames: list, closed: bool = False) -> list:
    out = []
    n = len(frames)
    for i in range(n if closed else n - 1):
        a, b = frames[i][1], frames[(i + 1) % n][1]
        out.append(a.angle(b, 0.0))
    return out


def sweep_rings(profile, P: list, closed: bool = False, twist: float = 0.0, scale=(1.0,),
                up=None, miter: bool = True):
    """Place a 2D profile on every path point. Returns (rings, frames)."""
    frames = rmf_frames(P, closed, up, twist)
    n = len(P)
    seg = [(P[(i + 1) % n] - P[i]).length for i in range(n if closed else n - 1)]
    total = sum(seg) or 1.0
    s_at, acc = [], 0.0
    for i in range(n):
        s_at.append(acc / total)
        if i < len(seg):
            acc += seg[i]
    scale = list(scale) or [1.0]

    def sc(u):
        if len(scale) == 1:
            return scale[0]
        x = u * (len(scale) - 1)
        k = min(int(x), len(scale) - 2)
        return scale[k] + (scale[k + 1] - scale[k]) * (x - k)

    rings = []
    for i, (T, N, B) in enumerate(frames):
        s = sc(s_at[i])
        stretch, d = 0.0, None
        if miter and (closed or 0 < i < n - 1):
            a = (P[i] - P[i - 1]).normalized()
            b = (P[(i + 1) % n] - P[i]).normalized()
            ax = a.cross(b)
            if ax.length > 1e-6:
                half = 0.5 * a.angle(b, 0.0)
                d = ax.normalized().cross(T).normalized()
                stretch = min(1.0 / max(math.cos(half), 1e-3), 3.0) - 1.0
        ring = []
        for (x, y) in profile:
            o = N * (x * s) + B * (y * s)
            if d is not None and stretch > 1e-9:
                o = o + d * (o.dot(d) * stretch)
            ring.append(P[i] + o)
        rings.append(ring)
    return rings, frames


# --------------------------------------------------------------------------- mesh data builders

def coons_patch(P: list, span: int | None = None, offset: int | None = None):
    """Grid fill of a closed loop with an even point count (bilinearly blended Coons patch).

    Returns (new_points, faces); face indices < len(P) refer to loop points, the rest to
    len(P) + index into new_points. Face winding follows the loop direction.
    """
    n = len(P)
    if n < 4 or n % 2:
        raise OperationError("grid fill needs an even boundary point count >= 4 (got %d)" % n, "bad_boundary")
    a = int(span) if span else max(1, round(n / 4))
    a = max(1, min(a, n // 2 - 1))
    b = n // 2 - a
    if offset is None:
        def sharp(i):
            u = (P[i] - P[i - 1]).normalized()
            v = (P[(i + 1) % n] - P[i]).normalized()
            return 1.0 - u.dot(v)
        best, offset = -1.0, 0
        for o in range(n):
            s = sum(sharp((o + k) % n) for k in (0, a, a + b, 2 * a + b))
            if s > best + 1e-9:
                best, offset = s, o
    o = int(offset) % n

    def L(k):
        return (o + k) % n

    p00, p10, p11, p01 = P[L(0)], P[L(a)], P[L(a + b)], P[L(2 * a + b)]
    new_pts = []
    index = {}
    for j in range(b + 1):
        for i in range(a + 1):
            if j == 0:
                index[(i, j)] = L(i)
            elif i == a:
                index[(i, j)] = L(a + j)
            elif j == b:
                index[(i, j)] = L(2 * a + b - i)
            elif i == 0:
                index[(i, j)] = L(2 * a + 2 * b - j)
            else:
                u, v = i / a, j / b
                c0, c1 = P[L(i)], P[L(2 * a + b - i)]
                d0, d1 = P[L(2 * a + 2 * b - j)], P[L(a + j)]
                s = ((1 - v) * c0 + v * c1 + (1 - u) * d0 + u * d1
                     - ((1 - u) * (1 - v) * p00 + u * (1 - v) * p10 + u * v * p11 + (1 - u) * v * p01))
                index[(i, j)] = n + len(new_pts)
                new_pts.append(s)
    faces = []
    for j in range(b):
        for i in range(a):
            faces.append((index[(i, j)], index[(i + 1, j)], index[(i + 1, j + 1)], index[(i, j + 1)]))
    return new_pts, faces


def cap_faces(verts: list, loop: list, mode: str):
    """Append a cap over `loop` (vertex indices, winding = desired face winding)."""
    if mode == "ngon":
        return [tuple(loop)]
    if mode == "fan":
        c = Vector((0, 0, 0))
        for i in loop:
            c += Vector(verts[i])
        c /= len(loop)
        ci = len(verts)
        verts.append(c)
        return [(loop[i], loop[(i + 1) % len(loop)], ci) for i in range(len(loop))]
    if mode == "grid":
        pts = [Vector(verts[i]) for i in loop]
        new_pts, faces = coons_patch(pts)
        base = len(verts)
        verts.extend(new_pts)
        n = len(loop)
        return [tuple(loop[k] if k < n else base + (k - n) for k in f) for f in faces]
    raise OperationError(f"unknown cap mode '{mode}'", "invalid_params")


def rings_to_mesh(rings: list, closed_loop: bool = False, cap_start=None, cap_end=None):
    """Loft equal-count rings into (verts, faces). Ring winding CCW seen from the travel
    direction gives outward side normals; start cap is reversed, end cap follows the ring."""
    m, n = len(rings), len(rings[0])
    if any(len(r) != n for r in rings):
        raise OperationError("internal: ring point counts differ", "internal_error")
    verts = [Vector(p) for r in rings for p in r]
    faces = []
    for j in range(m if closed_loop else m - 1):
        jn = (j + 1) % m
        for i in range(n):
            i2 = (i + 1) % n
            faces.append((j * n + i, j * n + i2, jn * n + i2, jn * n + i))
    if not closed_loop:
        if cap_start and cap_start != "none":
            faces += cap_faces(verts, list(range(n - 1, -1, -1)), cap_start)
        if cap_end and cap_end != "none":
            faces += cap_faces(verts, [(m - 1) * n + i for i in range(n)], cap_end)
    return verts, faces


def revolve_data(profile, segments: int, angle: float = 2 * math.pi, closed_profile: bool = False,
                 caps: bool = True, axis: str = "Z"):
    """Revolve (r, h) profile points around an axis. Points with r ~ 0 collapse to poles.
    Full turns weld the seam. Returns (verts, faces, full_turn)."""
    pts = [(float(p[0]), float(p[1])) for p in profile]
    scale = max(max(abs(r), abs(h)) for r, h in pts) or 1.0
    tol = 1e-7 * scale
    clean = []
    for p in pts:
        if p[0] < -tol:
            raise OperationError("revolve profile radius (first coordinate) must be >= 0", "bad_profile")
        p = (0.0 if p[0] <= tol else p[0], p[1])
        if not clean or math.dist(p, clean[-1]) > tol:
            clean.append(p)
    if closed_profile and len(clean) > 1 and math.dist(clean[0], clean[-1]) <= tol:
        clean.pop()
    if len(clean) < (3 if closed_profile else 2):
        raise OperationError("revolve profile needs more distinct points", "bad_profile")
    full = abs(abs(angle) - 2 * math.pi) < 1e-6
    cols = segments if full else segments + 1
    verts, vid = [], {}
    for i, (r, h) in enumerate(clean):
        if r == 0.0:
            vid[(i, None)] = len(verts)
            verts.append((0.0, 0.0, h))
        else:
            for k in range(cols):
                a = angle * k / segments
                vid[(i, k)] = len(verts)
                verts.append((r * math.cos(a), r * math.sin(a), h))

    def V(i, k):
        return vid[(i, None)] if clean[i][0] == 0.0 else vid[(i, k % cols)]

    faces = []
    m = len(clean)
    for i in range(m if closed_profile else m - 1):
        j = (i + 1) % m
        if clean[i][0] == 0.0 and clean[j][0] == 0.0:
            continue
        for k in range(segments):
            quad = [V(i, k), V(i, k + 1), V(j, k + 1), V(j, k)]
            f = []
            for q in quad:
                if q not in f:
                    f.append(q)
            if len(f) >= 3:
                faces.append(tuple(f))
    on_axis_ends = clean[0][0] == 0.0 and clean[-1][0] == 0.0
    if not full and caps and (closed_profile or on_axis_ends) and m >= 3:
        faces.append(tuple(V(i, 0) for i in range(m)))
        faces.append(tuple(V(i, segments) for i in reversed(range(m))))
    if axis == "X":
        verts = [(z, x, y) for (x, y, z) in verts]
    elif axis == "Y":
        verts = [(y, z, x) for (x, y, z) in verts]
    return [Vector(v) for v in verts], faces, full


def signed_volume(verts, faces) -> float:
    vol = 0.0
    for f in faces:
        v0 = verts[f[0]]
        for k in range(1, len(f) - 1):
            vol += v0.dot(verts[f[k]].cross(verts[f[k + 1]]))
    return vol / 6.0


def flip_faces(faces):
    return [tuple(reversed(f)) for f in faces]


def orient_outward(verts, faces):
    """Flip all faces if the (closed) surface has negative signed volume."""
    return flip_faces(faces) if signed_volume(verts, faces) < 0 else faces


class Geo:
    """Accumulates several shells into one vertex/face list."""

    def __init__(self):
        self.verts: list = []
        self.faces: list = []

    def add(self, verts, faces, matrix: Matrix | None = None):
        base = len(self.verts)
        if matrix is not None:
            verts = [matrix @ Vector(v) for v in verts]
            if matrix.to_3x3().determinant() < 0:
                faces = flip_faces(faces)
        self.verts.extend(Vector(v) for v in verts)
        self.faces.extend(tuple(base + i for i in f) for f in faces)
        return self

    def add_solid(self, verts, faces, matrix: Matrix | None = None):
        return self.add(verts, orient_outward(verts, faces), matrix)


def build_mesh(name: str, verts, faces, sharp_angle: float | None = DEFAULT_SHARP):
    for v in verts:
        if not all(math.isfinite(c) for c in v):
            raise OperationError("generated geometry contains NaN/Inf coordinates", "invalid_geometry")
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], [tuple(f) for f in faces])
    if me.validate(verbose=False):
        bpy.data.meshes.remove(me)
        raise OperationError("generated mesh failed validation (degenerate or duplicate faces); "
                             "check parameters", "invalid_geometry")
    shade(me, sharp_angle)
    me.update()
    return me


def shade(me, sharp_angle: float | None = DEFAULT_SHARP):
    if sharp_angle is None or not len(me.polygons):
        return
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.set_sharp_from_angle(angle=float(sharp_angle))
    if len(me.polygons) <= WEIGHTED_NORMAL_MAX_FACES:
        weighted_normals(me)


WEIGHTED_NORMAL_MAX_FACES = 100_000
_OLD_EDGE_LAYER = "mf_tmp_old_edge"


def track_edges(bm):
    """Call before a bmesh edit: remembers which edges already exist."""
    lay = bm.edges.layers.int.new(_OLD_EDGE_LAYER)
    for e in bm.edges:
        e[lay] = 1


def finish_edit_shading(bm, sharp_angle: float = DEFAULT_SHARP):
    """Call after the edit: edges created by it become sharp when their faces meet above sharp_angle
    (pre-existing edges keep whatever the user/generator set)."""
    lay = bm.edges.layers.int.get(_OLD_EDGE_LAYER)
    if lay is None:
        return
    bm.normal_update()
    for e in bm.edges:
        if e[lay] == 0 and len(e.link_faces) == 2:
            e.smooth = e.calc_face_angle(0.0) <= sharp_angle
    bm.edges.layers.int.remove(lay)


def refresh_normals(me):
    """Recompute weighted custom normals on meshes that carry them (after topology edits)."""
    if me.has_custom_normals and len(me.polygons) <= WEIGHTED_NORMAL_MAX_FACES:
        weighted_normals(me)


def weighted_normals(me):
    """Face-area weighted custom normals inside each smooth fan (sharp edges respected), so large
    flat faces next to small bevel/fillet faces stay visually flat."""
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bm.normal_update()
        i = 0
        for f in bm.faces:
            for lp in f.loops:
                lp.index = i
                i += 1
        weighted = {f: f.normal * f.calc_area() for f in bm.faces}
        normals = [None] * i
        for v in bm.verts:
            for l0 in v.link_loops:
                if normals[l0.index] is not None:
                    continue
                fan, stack, seen = [l0], [l0], {l0.face}
                while stack:
                    lp = stack.pop()
                    for e in (lp.edge, lp.link_loop_prev.edge):
                        if not e.smooth or len(e.link_faces) != 2:
                            continue
                        for f2 in e.link_faces:
                            if f2 not in seen:
                                seen.add(f2)
                                l2 = next(x for x in f2.loops if x.vert == v)
                                fan.append(l2)
                                stack.append(l2)
                n = Vector((0.0, 0.0, 0.0))
                for lp in fan:
                    n += weighted[lp.face]
                if n.length < 1e-20:
                    n = l0.face.normal.copy()
                n.normalize()
                for lp in fan:
                    normals[lp.index] = n
    finally:
        bm.free()
    me.normals_split_custom_set([tuple(n) for n in normals])


def mesh_metrics(me) -> dict:
    """Numeric facts measured on the real mesh (no estimates)."""
    bm = bmesh.new()
    bm.from_mesh(me)
    try:
        return bm_metrics(bm)
    finally:
        bm.free()


def bm_metrics(bm) -> dict:
    boundary = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    nonman = sum(1 for e in bm.edges if len(e.link_faces) > 2 or len(e.link_faces) == 0)
    flipped = sum(1 for e in bm.edges if len(e.link_faces) == 2 and not e.is_contiguous)
    zero = sum(1 for f in bm.faces if f.calc_area() < 1e-12)
    closed = boundary == 0 and nonman == 0 and len(bm.faces) > 0
    out = {"vertices": len(bm.verts), "edges": len(bm.edges), "faces": len(bm.faces),
           "triangles": sum(len(f.verts) - 2 for f in bm.faces),
           "boundary_edges": boundary, "non_manifold_edges": nonman,
           "inconsistent_normal_edges": flipped, "zero_area_faces": zero, "manifold": closed}
    if closed and flipped == 0:
        out["volume"] = round(bm.calc_volume(signed=True), 9)
    if bm.verts:
        out["bounds_min"] = [round(min(v.co[i] for v in bm.verts), 6) for i in range(3)]
        out["bounds_max"] = [round(max(v.co[i] for v in bm.verts), 6) for i in range(3)]
    return out


def stamp(obj, operation: str, params: dict, seed: int = 0):
    """Record provenance on an object as custom properties."""
    try:
        txt = json.dumps({"operation": operation, "params": params, "seed": seed}, sort_keys=True, default=str)
    except (TypeError, ValueError):
        txt = json.dumps({"operation": operation, "seed": seed})
    if len(txt) > 16000:
        txt = json.dumps({"operation": operation, "seed": seed, "params_truncated": True})
    obj["mf_provenance"] = txt
    obj["mf_license"] = LICENSE


def z_to(normal) -> Matrix:
    """4x4 rotation taking +Z to `normal` (deterministic for -Z: 180 deg about X)."""
    n = Vector(normal)
    if n.length < 1e-12:
        raise OperationError("normal/direction vector must be non-zero", "invalid_params")
    n.normalize()
    if n.z < -1.0 + 1e-9:
        return Matrix.Rotation(math.pi, 4, "X")
    return Vector((0, 0, 1)).rotation_difference(n).to_matrix().to_4x4()


# --------------------------------------------------------------------------- bmesh helpers

def boundary_loops_of_faces(faces) -> list:
    """Ordered vertex loops bounding a face set, wound like the faces (CCW about their normal)."""
    fs = set(faces)
    nxt = {}
    for f in fs:
        for lp in f.loops:
            if sum(1 for lf in lp.edge.link_faces if lf in fs) == 1:
                a, b = lp.vert, lp.link_loop_next.vert
                if a in nxt:
                    raise OperationError("face region boundary is not a simple loop (pinched at a vertex)",
                                         "bad_region")
                nxt[a] = b
    return _chains(nxt)


def open_boundary_loops(bm) -> list:
    """Boundary (hole) loops of a mesh, wound so a filling face gets normals consistent with neighbours."""
    nxt = {}
    for e in bm.edges:
        if len(e.link_faces) == 1:
            lp = e.link_loops[0]
            a, b = lp.vert, lp.link_loop_next.vert
            if b in nxt:
                raise OperationError("mesh boundary is not a simple loop (pinched at a vertex)", "bad_boundary")
            nxt[b] = a
    return _chains(nxt)


def _chains(nxt: dict) -> list:
    loops = []
    remaining = dict(nxt)
    while remaining:
        start = min(remaining, key=lambda v: v.index)
        loop, v = [], start
        while v in remaining:
            loop.append(v)
            v = remaining.pop(v)
        if v is not start:
            raise OperationError("boundary is not a closed loop", "bad_boundary")
        loops.append(loop)
    return loops


def shell_bm(bm, thickness: float, direction: str = "outward", even: bool = True) -> dict:
    """Give thickness to every face of bm. Returns {'top','bottom','rim'} face lists
    (top = outward facing skin, bottom = inward facing skin)."""
    bm.normal_update()
    orig_faces = list(bm.faces)
    orig_edges = [e for e in bm.edges if len(e.link_faces) == 1]
    if direction == "centered":
        for v in bm.verts:
            if v.link_faces:
                k = min(v.calc_shell_factor(), 4.0) if even else 1.0
                v.co -= v.normal * (0.5 * thickness * k)
        direction = "outward"
    sign = 1.0 if direction == "outward" else -1.0
    vmap = {}
    for v in list(bm.verts):
        if v.link_faces:
            k = min(v.calc_shell_factor(), 4.0) if even else 1.0
            vmap[v] = bm.verts.new(v.co + v.normal * (sign * thickness * k))
    rim_spec = []
    for e in orig_edges:
        lp = e.link_loops[0]
        rim_spec.append((lp.vert, lp.link_loop_next.vert))
    copies = []
    for f in orig_faces:
        nf = bm.faces.new([vmap[v] for v in f.verts], f)
        copies.append(nf)
    rim = []
    if sign > 0:
        for f in orig_faces:
            f.normal_flip()
        for a, b in rim_spec:
            rim.append(bm.faces.new([a, b, vmap[b], vmap[a]]))
        top, bottom = copies, orig_faces
    else:
        for f in copies:
            f.normal_flip()
        for a, b in rim_spec:
            rim.append(bm.faces.new([b, a, vmap[a], vmap[b]]))
        top, bottom = orig_faces, copies
    bm.normal_update()
    return {"top": top, "bottom": bottom, "rim": rim}


def ensure_consistent_normals(bm) -> bool:
    """Make winding consistent if needed. Returns True when faces had to be re-oriented."""
    for e in bm.edges:
        if len(e.link_faces) > 2:
            raise OperationError("mesh has non-manifold edges (more than two faces per edge)", "non_manifold")
    if any(len(e.link_faces) == 2 and not e.is_contiguous for e in bm.edges):
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        return True
    return False
