"""uv_pro: auto seams, straighten, orient, texel normalisation, shape-aware packer, one-shot pipeline.
All run headless (blender -b). Numbers printed with the prefix UVPRO are quoted in the module report."""
import math
import os
import random

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

from helpers import run, run_fail
from meshforge.core import executor, ids
from meshforge.ops import uv as uvmod


# ------------------------------------------------------------------ builders
def _obj(name, build):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    build(bm)
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    return ids.new_object(name, me)


def _copy(o, name):
    return ids.new_object(name, o.data.copy())


def _torus(bm, R=0.5, r=0.18, nu=20, nv=10, offset=(0, 0, 0)):
    ring = []
    for i in range(nu):
        a = 2 * math.pi * i / nu
        ring.append([bm.verts.new((offset[0] + (R + r * math.cos(2 * math.pi * j / nv)) * math.cos(a),
                                   offset[1] + (R + r * math.cos(2 * math.pi * j / nv)) * math.sin(a),
                                   offset[2] + r * math.sin(2 * math.pi * j / nv))) for j in range(nv)])
    for i in range(nu):
        for j in range(nv):
            bm.faces.new((ring[i][j], ring[(i + 1) % nu][j], ring[(i + 1) % nu][(j + 1) % nv], ring[i][(j + 1) % nv]))


def _hard_surface(bm):
    """Bevelled box + capped cylinder + torus in one mesh."""
    box = bmesh.ops.create_cube(bm, size=1.0)
    edges = list({e for v in box["verts"] for e in v.link_edges})
    bmesh.ops.bevel(bm, geom=edges, offset=0.12, segments=1, affect="EDGES", profile=0.5)
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=24, radius1=0.35, radius2=0.35, depth=0.9,
                          matrix=Matrix.Translation((1.6, 0, 0)))
    _torus(bm, offset=(-1.7, 0, 0))


def _small_islands(bm, n=60, seed=7):
    """Separate flat polygons of mixed shape (triangles, rectangles, hexagons, L and T shapes); UV = XY."""
    rng = random.Random(seed)
    uv = bm.loops.layers.uv.new("UVMap")
    for k in range(n):
        s = rng.uniform(0.25, 1.0)
        kind = k % 5
        if kind == 0:
            pts = [(0, 0), (s, 0), (s * rng.uniform(0.0, 0.5), s * rng.uniform(0.6, 1.2))]
        elif kind == 1:
            pts = [(0, 0), (s * rng.uniform(0.3, 2.0), 0)]
            pts += [(pts[1][0], s * 0.6), (0, s * 0.6)]
        elif kind == 2:
            pts = [(0.5 * s * math.cos(a * math.pi / 3), 0.5 * s * math.sin(a * math.pi / 3)) for a in range(6)]
        elif kind == 3:
            t = s * rng.uniform(0.25, 0.4)
            pts = [(0, 0), (s, 0), (s, t), (t, t), (t, s), (0, s)]
        else:
            t = s * 0.3
            pts = [(0, 0), (s, 0), (s, t), (0.5 * s + 0.5 * t, t), (0.5 * s + 0.5 * t, s), (0.5 * s - 0.5 * t, s),
                   (0.5 * s - 0.5 * t, t), (0, t)]
        ang = rng.uniform(0, 2 * math.pi) if kind in (0, 2) else 0.0
        ca, sa = math.cos(ang), math.sin(ang)
        pts = [(x * ca - y * sa, x * sa + y * ca) for x, y in pts]
        f = bm.faces.new([bm.verts.new((x + 3.0 * (k % 8), y + 3.0 * (k // 8), 0.0)) for x, y in pts])
        for l, (x, y) in zip(f.loops, pts):
            l[uv].uv = (x, y)


def _uv_array(o, layer=None):
    lay = o.data.uv_layers[layer] if layer else o.data.uv_layers.active
    a = np.empty(len(o.data.loops) * 2, dtype=np.float32)
    lay.data.foreach_get("uv", a)
    return a.reshape(-1, 2)


def _padding(m):
    return m["padding_px_min"] if m["padding_px_min"] is not None else m["padding_at_least_px"]


def _island_bbox_area(o):
    """Sum of axis-aligned bounding-box areas of the UV islands (independent of uv_pro)."""
    me = o.data
    uv = _uv_array(o).astype(np.float64)
    n = len(me.polygons)
    ls = np.array([p.loop_start for p in me.polygons])
    lt = np.array([p.loop_total for p in me.polygons])
    lv = np.array([l.vertex_index for l in me.loops])
    isl = uvmod._islands(n, ls, lt, lv, uv)
    tot = 0.0
    for i in range(int(isl.max()) + 1):
        loops = np.concatenate([np.arange(ls[p], ls[p] + lt[p]) for p in np.flatnonzero(isl == i)])
        e = uv[loops].max(axis=0) - uv[loops].min(axis=0)
        tot += float(e[0] * e[1])
    return tot


def _compare_with_builtin(name, ours_obj, ts, margin, **pack_kw):
    theirs = _copy(bpy.data.objects[ours_obj], ours_obj + "_builtin")
    assert np.array_equal(_uv_array(bpy.data.objects[ours_obj]), _uv_array(theirs))
    r = run("uv.pack_pro", object=ours_obj, texture_size=ts, margin_px=margin, **pack_kw)["metrics"]
    b = run("uv.pack", object=theirs.name, texture_size=ts, margin_px=margin)["metrics"]
    a = run("uv.analyze", object=ours_obj, texture_size=ts)["metrics"]
    ab = run("uv.analyze", object=theirs.name, texture_size=ts)["metrics"]
    print(f"UVPRO {name}: islands={r['islands']} fill ours={r['fill_ratio']:.4f} blender_uv.pack={b['uv_area_used']:.4f} "
          f"gain={r['fill_ratio'] - b['uv_area_used']:+.4f} | padding ours={_padding(a)}px blender={_padding(ab)}px "
          f"(requested {margin}px @ {ts}) | border ours={a['border_padding_px']:.2f}px | overlap ours="
          f"{a['overlap_fraction']} | grid={r['grid']} trials={r['trials']} pack_time={r['pack_time_s']}s "
          f"budget_exhausted={r['budget_exhausted']}")
    # independent analysis of what is now stored in the mesh
    assert a["islands"] == r["islands"] == b["islands"]
    assert a["overlap_fraction"] == 0.0 and a["overlap_pixels"] == 0
    assert a["in_bounds"] and min(a["uv_min"]) >= 0.0 and max(a["uv_max"]) <= 1.0
    assert _padding(a) >= margin - 1.0, a
    assert a["border_padding_px"] >= margin / 2.0 - 0.01
    assert abs(a["uv_area_used"] - r["fill_ratio"]) < 1e-6
    assert not r["budget_exhausted"]
    return r, b, a, ab


# ------------------------------------------------------------------ packer vs Blender's packer
def test_pack_pro_hard_surface_beats_builtin_pack():
    _obj("HS", _hard_surface)
    s = run("uv.auto_seams", object="HS", sharp_angle_deg=30)["metrics"]
    assert s["converged"], s
    run("uv.unwrap", object="HS", method="ANGLE_BASED")
    run("uv.texel_normalize", object="HS", texture_size=1024)
    r, b, a, ab = _compare_with_builtin("hard_surface(bevel box+cylinder+torus)", "HS", 1024, 4)
    assert r["islands"] >= 20
    assert r["fill_ratio"] >= b["uv_area_used"] + 0.03, (r["fill_ratio"], b["uv_area_used"])
    # one common scale: texel density stays uniform (islands are flat or developable here)
    assert a["texel_density"]["cv"] < 0.05, a["texel_density"]


def test_pack_pro_many_small_islands_beats_builtin_pack():
    _obj("Many", _small_islands)
    r, b, a, ab = _compare_with_builtin("many_small(60 mixed polygons)", "Many", 1024, 4)
    assert r["islands"] == 60
    assert r["fill_ratio"] >= b["uv_area_used"] + 0.03, (r["fill_ratio"], b["uv_area_used"])
    assert a["texel_density"]["cv"] < 1e-3                 # rigid transforms + one scale: UV = k * XY


def test_pack_pro_fine_rotations_and_margin_zero():
    _obj("Many", lambda bm: _small_islands(bm, n=24, seed=3))
    r = run("uv.pack_pro", object="Many", texture_size=512, margin_px=0, rotations=8, restarts=1)["metrics"]
    a = run("uv.analyze", object="Many", texture_size=512)["metrics"]
    assert a["overlap_pixels"] == 0 and a["in_bounds"] and a["islands"] == 24
    assert any(float(k) % 90.0 != 0.0 for k in r["rotations_deg"]), r["rotations_deg"]
    print(f"UVPRO fine_rotations: fill={r['fill_ratio']:.4f} rotations={r['rotations_deg']} time={r['pack_time_s']}s")


def test_pack_pro_deterministic_for_same_seed():
    _obj("A", lambda bm: _small_islands(bm, n=30, seed=11))
    _copy(bpy.data.objects["A"], "B")
    p = dict(texture_size=1024, margin_px=6, restarts=5, grid=512)
    ra = executor.execute("uv.pack_pro", {"object": "A", **p}, seed=42)
    rb = executor.execute("uv.pack_pro", {"object": "B", **p}, seed=42)
    assert ra["status"] == rb["status"] == "ok"
    assert not ra["result"]["metrics"]["budget_exhausted"] and not rb["result"]["metrics"]["budget_exhausted"]
    ua, ub = _uv_array(bpy.data.objects["A"]), _uv_array(bpy.data.objects["B"])
    assert np.array_equal(ua, ub)
    assert ra["result"]["metrics"]["scale"] == rb["result"]["metrics"]["scale"]


def test_pack_pro_lock_overlapping_keeps_mirrored_stack_together():
    def build(bm):
        uv = bm.loops.layers.uv.new("UVMap")
        rects = [((0.1, 0.1, 0.4, 0.3), False), ((0.1, 0.1, 0.4, 0.3), True), ((0.6, 0.6, 0.9, 0.9), False)]
        for k, ((u0, v0, u1, v1), mir) in enumerate(rects):
            f = bm.faces.new([bm.verts.new((2.0 * k + x, y, 0)) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))])
            cs = ((u1, v0), (u0, v0), (u0, v1), (u1, v1)) if mir else ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
            for l, c in zip(f.loops, cs):
                l[uv].uv = c
    o = _obj("Stack", build)
    r = run("uv.pack_pro", object="Stack", texture_size=512, margin_px=4, lock_overlapping=True)["metrics"]
    assert r["groups"] == 2 and r["locked_groups"] == 1
    uv = _uv_array(o).astype(np.float64)
    b0 = (uv[0:4].min(axis=0), uv[0:4].max(axis=0))
    b1 = (uv[4:8].min(axis=0), uv[4:8].max(axis=0))
    assert np.allclose(b0[0], b1[0], atol=1e-6) and np.allclose(b0[1], b1[1], atol=1e-6)      # still stacked
    a = run("uv.analyze", object="Stack", texture_size=512, mirrored_overlap_declared=True)["metrics"]
    assert a["undeclared_overlap_fraction"] == 0.0 and a["overlap_fraction"] > 0.2 and a["in_bounds"]
    # without the lock the stack is separated
    r = run("uv.pack_pro", object="Stack", texture_size=512, margin_px=4)["metrics"]
    assert r["groups"] == 3 and r["overlap_fraction"] == 0.0


class _CancelAfter:
    """Job stand-in whose cancel flag turns on after n polls (the executor only reads these attributes)."""

    def __init__(self, n):
        self.n, self.polls = n, 0
        self.status, self.started, self.progress, self.message = "queued", None, 0.0, ""

    @property
    def cancel_requested(self):
        self.polls += 1
        return self.polls > self.n


def test_pack_pro_cancel_mid_pack_rolls_back():
    o = _obj("Many", lambda bm: _small_islands(bm, n=40, seed=5))
    before = _uv_array(o).copy()
    job = _CancelAfter(60)                       # 40 islands per trial -> fires inside the second trial
    r = executor.execute("uv.pack_pro", {"object": "Many", "texture_size": 1024, "margin_px": 4, "grid": 512}, job=job)
    assert r["status"] == "cancelled" and r["rolled_back"], r
    assert job.polls > 60 and 0.0 < job.progress < 1.0 and "pack trial" in job.message
    assert np.array_equal(_uv_array(bpy.data.objects["Many"]), before)


def test_invalid_inputs_fail_without_scene_change():
    o = _obj("Many", lambda bm: _small_islands(bm, n=6, seed=1))
    before = _uv_array(o).copy()
    seams = [e.use_seam for e in o.data.edges]
    for op, kw in (("uv.pack_pro", {"object": "Many", "margin_px": -1}),
                   ("uv.pack_pro", {"object": "Many", "texture_size": 0}),
                   ("uv.pack_pro", {"object": "Many", "rotations": 3}),
                   ("uv.pack_pro", {"object": "Many", "uv_layer": "Nope"}),
                   ("uv.pack_pro", {"object": "Many", "texture_size": 64, "margin_px": 80}),
                   ("uv.pack_pro", {}),
                   ("uv.texel_normalize", {"object": "Many", "exceptions": [{"face": 999}]}),
                   ("uv.texel_normalize", {"object": "Many", "target_px_per_m": 0}),
                   ("uv.straighten", {"object": "Many", "faces": [999]}),
                   ("uv.auto", {"object": "Many", "margin_px": -2}),
                   ("uv.auto_seams", {"object": "Many", "max_stretch": 0}),
                   ("uv.orient", {"object": "Missing"})):
        r = run_fail(op, **kw)
        assert r["status"] in ("invalid", "failed"), r
        assert np.array_equal(_uv_array(bpy.data.objects["Many"]), before), (op, kw)
        assert [e.use_seam for e in bpy.data.objects["Many"].data.edges] == seams
    # objects outside the MESHFORGE collection are refused
    me = bpy.data.meshes.new("Foreign")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bm.to_mesh(me)
    bm.free()
    me.uv_layers.new(name="UVMap")
    f = bpy.data.objects.new("Foreign", me)
    bpy.context.scene.collection.objects.link(f)
    fb = _uv_array(f).copy()
    for op in ("uv.pack_pro", "uv.auto", "uv.auto_seams", "uv.orient", "uv.straighten", "uv.texel_normalize"):
        r = run_fail(op, object="Foreign")
        assert r["status"] == "failed", r
        assert np.array_equal(_uv_array(bpy.data.objects["Foreign"]), fb)
        assert not any(e.use_seam for e in bpy.data.objects["Foreign"].data.edges)
    assert [l.name for l in bpy.data.objects["Foreign"].data.uv_layers] == ["UVMap"]


# ------------------------------------------------------------------ texel density / orient / straighten
def test_texel_normalize_equalises_density_with_exceptions():
    def build(bm):
        uv = bm.loops.layers.uv.new("UVMap")
        rng = random.Random(2)
        for k in range(12):
            w, h = rng.uniform(0.2, 2.0), rng.uniform(0.2, 2.0)
            f = bm.faces.new([bm.verts.new((3.0 * k + x * w, y * h, 0)) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))])
            s = rng.uniform(0.02, 0.4)                      # wildly different texel density per island
            for l, (x, y) in zip(f.loops, ((0, 0), (1, 0), (1, 1), (0, 1))):
                l[uv].uv = (0.05 * k + x * w * s, y * h * s)
    _obj("Dens", build)
    a0 = run("uv.analyze", object="Dens", texture_size=1024)["metrics"]["texel_density"]
    assert a0["cv"] > 0.3
    m = run("uv.texel_normalize", object="Dens", texture_size=1024)["metrics"]
    a1 = run("uv.analyze", object="Dens", texture_size=1024)["metrics"]
    print(f"UVPRO texel_normalize: cv before={a0['cv']:.4f} after={a1['texel_density']['cv']:.6f} "
          f"mean={a1['texel_density']['mean']:.2f}px/m")
    assert a1["texel_density"]["cv"] < 0.05 and m["scaled"] == 12
    assert abs(a1["uv_area_used"] - sum(i["uv_area"] for i in
               run("uv.analyze", object="Dens", texture_size=1024)["metrics"]["islands_listed"])) < 1e-6
    # explicit target and exceptions: face 0 at 2x, face 1 untouched
    u1 = _uv_array(bpy.data.objects["Dens"])[4:8].copy()
    m = run("uv.texel_normalize", object="Dens", texture_size=1024, target_px_per_m=256,
            exceptions=[{"face": 0, "factor": 2.0}, {"face": 1}])["metrics"]
    assert m["skipped_exceptions"] == 1 and m["factor_exceptions"] == 1 and m["scaled"] == 11
    o = bpy.data.objects["Dens"]
    assert np.array_equal(_uv_array(o)[4:8], u1)
    uv = _uv_array(o).astype(np.float64)

    def dens(face):
        p = o.data.polygons[face]
        q = uv[p.loop_start:p.loop_start + 4]
        e = q.max(axis=0) - q.min(axis=0)
        return math.sqrt(e[0] * e[1] / p.area) * 1024
    assert abs(dens(0) - 512.0) < 0.5 and all(abs(dens(k) - 256.0) < 0.5 for k in range(2, 12))


def test_orient_reduces_bounding_box_area():
    def build(bm):
        uv = bm.loops.layers.uv.new("UVMap")
        for k, (w, h, deg) in enumerate(((1.0, 0.2, 30), (0.6, 0.3, -20), (0.8, 0.1, 44), (0.5, 0.5, 45),
                                         (0.7, 0.4, 0), (0.9, 0.3, 90))):
            f = bm.faces.new([bm.verts.new((3.0 * k + x * w, y * h, 0)) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))])
            c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
            for l, (x, y) in zip(f.loops, ((0, 0), (1, 0), (1, 1), (0, 1))):
                l[uv].uv = (0.2 * (x * w * c - y * h * s), 0.2 * (x * w * s + y * h * c))
    o = _obj("Rot", build)
    true_area = 0.04 * (1.0 * 0.2 + 0.6 * 0.3 + 0.8 * 0.1 + 0.25 + 0.28 + 0.27)
    before = _island_bbox_area(o)
    untouched = _uv_array(o)[16:24].copy()
    m = run("uv.orient", object="Rot")["metrics"]
    after = _island_bbox_area(bpy.data.objects["Rot"])
    print(f"UVPRO orient: bbox area before={before:.5f} after={after:.5f} (sum of island areas {true_area:.5f}) "
          f"rotated={m['rotated']}")
    assert after < before * 0.75 and abs(after - true_area) < 1e-5       # rectangles: bbox == island
    assert abs(m["bbox_area_before"] - before) < 1e-6 and abs(m["bbox_area_after"] - after) < 1e-6
    assert m["rotated"] == 4
    assert np.array_equal(_uv_array(bpy.data.objects["Rot"])[16:24], untouched)   # aligned islands stay put
    # prefer=vertical turns every island so that its long side runs along V
    run("uv.orient", object="Rot", prefer="vertical")
    uv = _uv_array(bpy.data.objects["Rot"])
    for k in range(6):
        e = uv[4 * k:4 * k + 4].max(axis=0) - uv[4 * k:4 * k + 4].min(axis=0)
        assert e[1] >= e[0] - 1e-6


def test_orient_align_up_points_world_z_to_plus_v():
    def build(bm):
        uv = bm.loops.layers.uv.new("UVMap")
        # a wall in the XZ plane whose UVs are upside-down and tilted
        vs = [bm.verts.new(c) for c in ((0, 0, 0), (2, 0, 0), (2, 0, 1), (0, 0, 1))]
        f = bm.faces.new(vs)
        c, s = math.cos(math.radians(200)), math.sin(math.radians(200))
        for l, (x, y) in zip(f.loops, ((0, 0), (2, 0), (2, 1), (0, 1))):
            l[uv].uv = (0.5 + 0.1 * (x * c - y * s), 0.5 + 0.1 * (x * s + y * c))
    o = _obj("Wall", build)
    m = run("uv.orient", object="Wall", align_up=True)["metrics"]
    assert m["aligned_to_up"] == 1
    uv = _uv_array(o)
    assert uv[3][1] > uv[0][1] + 0.05 and uv[2][1] > uv[1][1] + 0.05         # top vertices have larger V
    assert abs(uv[0][1] - uv[1][1]) < 1e-5 and abs(uv[0][0] - uv[3][0]) < 1e-5


def _edge_axis_deviation(o):
    uv = _uv_array(o).astype(np.float64)
    worst = 0.0
    for p in o.data.polygons:
        q = uv[p.loop_start:p.loop_start + p.loop_total]
        d = np.roll(q, -1, axis=0) - q
        a = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 90.0
        worst = max(worst, float(np.minimum(a, 90.0 - a).max()))
    return worst


def test_straighten_makes_quad_grid_axis_aligned():
    def build(bm):
        # curved, tapering quad strip patch (8 x 5 quads): unwraps to a bent, non-rectangular island
        rows = []
        for j in range(6):
            rows.append([bm.verts.new((math.cos(0.25 * i) * (2.0 + 0.3 * j), math.sin(0.25 * i) * (2.0 + 0.3 * j),
                                       0.15 * j * j)) for i in range(9)])
        for j in range(5):
            for i in range(8):
                bm.faces.new((rows[j][i], rows[j][i + 1], rows[j + 1][i + 1], rows[j + 1][i]))
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((6, 0, 0)))     # non-grid islands
    o = _obj("Grid", build)
    for e in o.data.edges:
        e.use_seam = all(v >= 54 for v in e.vertices)                                  # cube: every edge a seam
    run("uv.unwrap", object="Grid", method="ANGLE_BASED")
    dev0 = _edge_axis_deviation(o)
    a0 = run("uv.analyze", object="Grid")["metrics"]
    patch_area0 = max(i["uv_area"] for i in a0["islands_listed"])
    cube_uv = _uv_array(o)[40 * 4:].copy()
    m = run("uv.straighten", object="Grid", max_stretch=1.0)["metrics"]
    o = bpy.data.objects["Grid"]
    patch = [p for p in o.data.polygons if p.index < 40]
    uv = _uv_array(o).astype(np.float64)
    worst = 0.0
    for p in patch:
        q = uv[p.loop_start:p.loop_start + 4]
        d = np.roll(q, -1, axis=0) - q
        a = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 90.0
        worst = max(worst, float(np.minimum(a, 90.0 - a).max()))
    print(f"UVPRO straighten: max edge deviation from axis before={dev0:.2f}deg after={worst:.5f}deg "
          f"straightened={m['straightened']} of {m['islands']}")
    assert dev0 > 5.0 and worst < 1.0
    assert m["straightened"] == 7 and m["islands"] == 7                    # patch + 6 single-quad cube faces
    a1 = run("uv.analyze", object="Grid")["metrics"]
    assert a1["islands"] == a0["islands"] == 7
    assert abs(max(i["uv_area"] for i in a1["islands_listed"]) - patch_area0) < 1e-5     # island area kept
    # grid lines: all vertices of one mesh row share V (or U), i.e. only 9 + 6 distinct coordinates
    us = {round(float(c[0]), 4) for p in patch for c in uv[p.loop_start:p.loop_start + 4]}
    vs = {round(float(c[1]), 4) for p in patch for c in uv[p.loop_start:p.loop_start + 4]}
    assert sorted((len(us), len(vs))) == [6, 9]
    # an island that would stretch too much is refused and left untouched
    run("uv.unwrap", object="Grid", method="ANGLE_BASED")
    before = _uv_array(bpy.data.objects["Grid"]).copy()
    m = run("uv.straighten", object="Grid", max_stretch=0.01, faces=[0])["metrics"]
    assert m["straightened"] == 0 and m["too_much_stretch"] == 1
    assert np.array_equal(_uv_array(bpy.data.objects["Grid"]), before)


# ------------------------------------------------------------------ seams
def test_auto_seams_topology_and_distortion():
    # closed torus (genus 1, no sharp edges): handle cut + loop connection -> exactly one disc island
    o = _obj("Torus", _torus)
    m = run("uv.auto_seams", object="Torus", max_stretch=2.0, max_span=10)["metrics"]
    assert m["topology_cuts"]["handle_cuts"] == 1 and m["topology_cuts"]["loop_connections"] == 1
    assert m["islands"] == 1 and m["seams"] == 20 + 10, m
    assert m["topology_cuts"]["unresolved_charts"] == 0
    assert [l.name for l in o.data.uv_layers] == []                       # trial layer removed
    r = run("uv.unwrap", object="Torus")["metrics"]
    assert r["islands"] == 1 and r["overlap_fraction"] == 0.0 and r["uv_area_used"] > 0.05
    # default max_span: the 3.1 m x 1.1 m torus strip would cap the atlas fill, so it is cut across its waist
    m = run("uv.auto_seams", object="Torus", max_stretch=2.0)["metrics"]
    assert m["span_splits"] >= 1 and m["islands"] >= 2 and m["final_worst_span"] <= 1.25 and m["converged"], m
    # cylinder: sharp rims + one straight vertical seam (24 rim edges * 2 + 1)
    o = _obj("Cyl", lambda bm: bmesh.ops.create_cone(bm, cap_ends=True, segments=24, radius1=0.5, radius2=0.5, depth=2))
    m = run("uv.auto_seams", object="Cyl", sharp_angle_deg=45)["metrics"]
    assert m["islands"] == 3 and m["seams"] == 49 and m["converged"], m
    seam = [e for e in o.data.edges if e.use_seam]
    vert = [e for e in seam if abs(o.data.vertices[e.vertices[0]].co.z - o.data.vertices[e.vertices[1]].co.z) > 1.0]
    assert len(vert) == 1
    # visibility: the vertical seam is placed on the back (+Y) side, not the front
    assert sum(o.data.vertices[v].co.y for v in vert[0].vertices) / 2 > 0.4
    # sphere: closed, smooth -> slit then distortion-driven gores until the trial unwrap is below the limit
    o = _obj("Ball", lambda bm: bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=12, radius=1.0))
    m = run("uv.auto_seams", object="Ball", max_stretch=0.25, max_iterations=8)["metrics"]
    print(f"UVPRO auto_seams sphere: islands={m['islands']} seams={m['seams']} iterations={len(m['iterations'])} "
          f"worst_stretch first={m['iterations'][0]['worst_stretch']:.3f} final={m['final_worst_stretch']:.3f} "
          f"converged={m['converged']}")
    assert m["topology_cuts"]["closed_slits"] == 1 and m["converged"] and 2 <= m["islands"] <= 16
    assert m["final_worst_stretch"] <= 0.25 < m["iterations"][0]["worst_stretch"]
    run("uv.unwrap", object="Ball")
    a = run("uv.analyze", object="Ball")["metrics"]
    assert a["islands"] == m["islands"] and a["area_stretch"]["collapsed_faces"] == 0
    # existing UV layers and the active layer survive auto_seams
    o.data.uv_layers.new(name="Second")
    o.data.uv_layers.active = o.data.uv_layers["UVMap"]
    keep = _uv_array(o, "UVMap").copy()
    run("uv.auto_seams", object="Ball", max_stretch=0.5)
    o = bpy.data.objects["Ball"]
    assert [l.name for l in o.data.uv_layers] == ["UVMap", "Second"] and o.data.uv_layers.active.name == "UVMap"
    assert np.array_equal(_uv_array(o, "UVMap"), keep)


# ------------------------------------------------------------------ one-shot pipeline
def test_auto_single_object_metrics_and_images():
    _obj("HS", _hard_surface)
    r = run("uv.auto", object="HS", texture_size=1024, margin_px=4, sharp_angle_deg=30)
    after = r["metrics"]["after"]
    assert r["metrics"]["before"] == {"HS": None}
    a = run("uv.analyze", object="HS", texture_size=1024)
    m = a["metrics"]
    v = {x["gate"]: x["status"] for x in a["verdicts"]}
    print(f"UVPRO auto(single): islands={m['islands']} fill={m['uv_area_used']:.4f} padding={_padding(m)}px "
          f"density_cv={m['texel_density']['cv']:.4f} stretch_mean_log2={m['area_stretch']['mean_abs_log2']:.4f} "
          f"angle_mean={m['angle_distortion']['mean_deg']:.2f}deg time={r['metrics']['time_s']}s gates={v}")
    assert m["overlap_pixels"] == 0 and m["in_bounds"] and _padding(m) >= 3.0
    assert v["uv_overlap"] == "PASS" and v["uv_bounds_0_1"] == "PASS" and v["texel_density"] == "PASS"
    assert abs(after["fill_ratio"] - m["uv_area_used"]) < 1e-6 and after["fill_ratio"] > 0.5
    st = r["metrics"]["steps"]["per_object"]["HS"]
    assert st["straighten"]["straightened"] >= 20 and st["auto_seams"]["converged"]
    assert len(r["images"]) == 2
    for path in r["images"]:
        assert os.path.isfile(path) and os.path.getsize(path) > 2000, path
        with open(path, "rb") as fh:
            assert fh.read(8) == b"\x89PNG\r\n\x1a\n"
    print("UVPRO auto(single) images:", r["images"])
    # second run reports the previous state as 'before'
    r2 = run("uv.auto", object="HS", texture_size=1024, margin_px=4, sharp_angle_deg=30, render=False)
    assert abs(r2["metrics"]["before"]["HS"]["fill_ratio"] - after["fill_ratio"]) < 1e-6
    assert len(r2["images"]) == 1


def _joint_measure(objs, ts):
    """Independent joint analysis of several objects' stored UVs: per-face density + cross-object raster."""
    dens, wts, tris, owners, mirrored = [], [], [], [], []
    for oi, o in enumerate(objs):
        me = o.data
        uv = _uv_array(o).astype(np.float64)
        me.calc_loop_triangles()
        M = o.matrix_world
        for p in me.polygons:
            loops = list(range(p.loop_start, p.loop_start + p.loop_total))
            q = uv[loops]
            a_uv = 0.5 * abs(sum(q[i][0] * q[(i + 1) % len(q)][1] - q[(i + 1) % len(q)][0] * q[i][1]
                                 for i in range(len(q))))
            w = [M @ me.vertices[me.loops[l].vertex_index].co for l in loops]
            a3 = sum(((w[i] - w[0]).cross(w[i + 1] - w[0])).length for i in range(1, len(w) - 1)) / 2.0
            dens.append(math.sqrt(a_uv / a3) * ts)
            wts.append(a3)
        for t in me.loop_triangles:
            tris.append(uv[list(t.loops)])
            owners.append(oi)
        mirrored.append(False)
    d, w = np.array(dens), np.array(wts) / sum(wts)
    mean = float((d * w).sum())
    cv = math.sqrt(float((w * (d - mean) ** 2).sum())) / mean
    cover, owner, _, pair_px = uvmod._rasterize(np.array(tris), np.array(owners), np.array(mirrored), ts, False)
    gap = uvmod._min_gap(owner, 16)
    flat = np.array(tris).reshape(-1, 2)
    return {"cv": cv, "mean": mean, "min": float(d.min()), "max": float(d.max()),
            "cross_object_overlap_px": sum(c for (a, b), c in pair_px.items() if a != b),
            "cross_object_gap_px": gap if gap is not None else 32, "uv_min": float(flat.min()),
            "uv_max": float(flat.max())}


def test_auto_multiple_objects_share_one_atlas_and_density():
    def bevel_box(bm):
        box = bmesh.ops.create_cube(bm, size=2.0)
        bmesh.ops.bevel(bm, geom=list({e for v in box["verts"] for e in v.link_edges}), offset=0.15, segments=1,
                        affect="EDGES")
    _obj("Body", bevel_box)
    screen = _obj("Screen", lambda bm: bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=0.2,
                                                             radius2=0.2, depth=0.3))
    screw = _obj("Screw", lambda bm: bmesh.ops.create_cube(bm, size=1.0))
    screen.location = (3, 0, 0)
    screw.location = (4, 0, 0)
    screw.scale = (0.04, 0.04, 0.06)                     # tiny, and sized by object scale
    bpy.context.view_layer.update()
    names = ["Body", "Screen", "Screw"]
    ts, margin = 1024, 4
    # reference: each object packed into its own 0-1 tile -> very different densities
    for n in names:
        run("uv.unwrap", object=n, seams_sharp_angle_deg=30)
    sep = _joint_measure([bpy.data.objects[n] for n in names], ts)
    assert sep["max"] / sep["min"] > 5.0
    r = run("uv.auto", objects=names, texture_size=ts, margin_px=margin, sharp_angle_deg=30)
    after = r["metrics"]["after"]
    j = _joint_measure([bpy.data.objects[n] for n in names], ts)
    per = {d["object"]: d for d in after["texel_density_per_object"]}
    print(f"UVPRO auto(3 objects): density ratio max/min before(separate tiles)={sep['max'] / sep['min']:.2f} "
          f"after={j['max'] / j['min']:.4f} | cv all faces={j['cv']:.5f} mean={j['mean']:.2f}px/m | per object "
          + ", ".join(f"{n}: mean={per[n]['mean_px_per_m']:.2f} std={per[n]['std_px_per_m']:.3f}" for n in names)
          + f" | overall mean={after['texel_density_overall']['mean_px_per_m']:.2f} "
          f"std={after['texel_density_overall']['std_px_per_m']:.3f} | cross-object overlap px="
          f"{j['cross_object_overlap_px']} gap={j['cross_object_gap_px']}px | fill={after['fill_ratio']:.4f} "
          f"padding={_padding(after)}px islands={after['islands']} time={r['metrics']['time_s']}s")
    assert j["cv"] < 0.05 and after["texel_density_overall"]["cv"] < 0.05
    assert abs(after["texel_density_overall"]["mean_px_per_m"] - j["mean"]) < 0.01 * j["mean"]
    assert set(per) == set(names) and all(per[n]["cv"] < 0.05 for n in names)
    assert max(per[n]["mean_px_per_m"] for n in names) / min(per[n]["mean_px_per_m"] for n in names) < 1.05
    assert j["cross_object_overlap_px"] == 0 and after["overlap_fraction"] == 0.0
    assert j["cross_object_gap_px"] >= margin - 1 and _padding(after) >= margin - 1
    assert j["uv_min"] >= 0.0 and j["uv_max"] <= 1.0 and after["in_bounds"] and after["objects_packed"] == 3
    for n in names:                                       # every object alone is clean too
        a = run("uv.analyze", object=n, texture_size=ts)["metrics"]
        assert a["overlap_pixels"] == 0 and a["in_bounds"] and _padding(a) >= margin - 1
    assert after["islands"] == sum(per[n]["islands"] for n in names)
    assert len(r["images"]) == 2 and all(os.path.isfile(x) for x in r["images"])
    # the same through the separate operations: normalise + pack a list of objects
    for n in names:
        run("uv.unwrap", object=n, seams_sharp_angle_deg=30)
    run("uv.texel_normalize", objects=names, texture_size=ts)
    p = run("uv.pack_pro", objects=names, texture_size=ts, margin_px=margin)["metrics"]
    j2 = _joint_measure([bpy.data.objects[n] for n in names], ts)
    assert j2["cv"] < 0.05 and j2["cross_object_overlap_px"] == 0 and j2["cross_object_gap_px"] >= margin - 1
    assert p["objects_packed"] == 3 and p["texel_density_overall"]["cv"] < 0.05


def test_layout_image_is_written_and_shows_islands():
    _obj("Many", lambda bm: _small_islands(bm, n=12, seed=9))
    run("uv.pack_pro", object="Many", texture_size=512, margin_px=4)
    r = run("uv.layout_image", object="Many", size=256, path="uv_pro_test/layout.png")
    path = r["images"][0]
    img = bpy.data.images.load(path)
    try:
        assert tuple(img.size) == (256, 256)
        px = np.array(img.pixels[:]).reshape(256, 256, 4)
    finally:
        bpy.data.images.remove(img)
    a = run("uv.analyze", object="Many", texture_size=512)["metrics"]
    coloured = float((px[:, :, :3].max(axis=2) > 0.3).mean())           # islands + borders vs dark background
    assert abs(coloured - a["uv_area_used"]) < 0.08, (coloured, a["uv_area_used"])
    assert float((px[:, :, :3].min(axis=2) > 0.9).mean()) > 0.01        # white island borders exist


def test_auto_rerun_into_same_asset_dir_replaces_its_own_checker_render():
    """Backlog #16: uv.auto must not fail with file_exists on the uv_checker.png of an earlier run."""
    _obj("HS", _hard_surface)
    r1 = run("uv.auto", object="HS", texture_size=512, margin_px=4, sharp_angle_deg=30, asset_dir="uv_rerun")
    checker = [p for p in r1["images"] if os.path.basename(p) == "uv_checker.png"]
    assert len(checker) == 1 and os.path.isfile(checker[0])
    os.utime(checker[0], (1_000_000_000, 1_000_000_000))                 # make the first file recognisably old
    r2 = run("uv.auto", object="HS", texture_size=512, margin_px=4, sharp_angle_deg=30, asset_dir="uv_rerun")
    assert r2["images"] == r1["images"]
    assert os.path.getmtime(checker[0]) > 1_500_000_000, "checker render was not rewritten by the second run"
    with open(checker[0], "rb") as fh:
        assert fh.read(8) == b"\x89PNG\r\n\x1a\n"
    # a user's own explicit render path is still protected
    assert run_fail("render.view", objects=["HS"], shading="uv_checker", resolution=96,
                    path=checker[0])["error"]["code"] == "file_exists"


# ------------------------------------------------------------------ backlog #42: uv.auto target density
def _cube_obj(name, size):
    def build(bm):
        bmesh.ops.create_cube(bm, size=size)
    return _obj(name, build)


def test_auto_target_px_per_m_gives_per_module_atlases_one_density():
    _cube_obj("ModA", 1.0)
    _cube_obj("ModB", 0.5)
    ts, target = 512, 96.0
    for name in ("ModA", "ModB"):
        env = executor.execute("uv.auto", {"object": name, "texture_size": ts, "margin_px": 4, "render": False,
                                           "target_px_per_m": target})
        assert env["status"] == "ok", env
        after = env["result"]["metrics"]["after"]
        assert after["target_px_per_m"] == target and after["target_reached"] is True, after
        assert abs(after["target_density_ratio"] - 1.0) < 0.01, after["target_density_ratio"]
        assert env["result"]["metrics"]["steps"]["pack_pro"]["scale_capped"] is True
        assert not any("target_px_per_m" in w for w in env["warnings"])
        m = run("uv.analyze", object=name, texture_size=ts)["metrics"]       # independent measurement
        assert abs(m["texel_density"]["mean"] - target) < 0.01 * target, m["texel_density"]
        assert m["overlap_pixels"] == 0 and m["in_bounds"] and _padding(m) >= 3.0
    r = run("quality.validate", objects=["ModA", "ModB"], texture_size=ts, asset="kit_density")
    c = {x["name"]: x for x in r["report"]["checks"]}["texel_density"]
    assert c["status"] == "PASS", c
    assert abs(r["report"]["texel_density_combined"]["object_mean_ratio"] - 1.0) < 0.02
    # without the option every module fills its own tile: 2x density mismatch, gate fails
    for name in ("ModA", "ModB"):
        after = run("uv.auto", object=name, texture_size=ts, margin_px=4, render=False)["metrics"]["after"]
        assert "target_reached" not in after
    r = run("quality.validate", objects=["ModA", "ModB"], texture_size=ts, asset="kit_density")
    c = {x["name"]: x for x in r["report"]["checks"]}["texel_density"]
    assert c["status"] == "FAIL" and r["report"]["texel_density_combined"]["object_mean_ratio"] > 1.8


def test_auto_target_px_per_m_unreachable_is_reported_not_faked():
    _cube_obj("Big", 1.0)
    env = executor.execute("uv.auto", {"object": "Big", "texture_size": 256, "margin_px": 4, "render": False,
                                       "target_px_per_m": 2048.0})
    assert env["status"] == "ok", env
    after = env["result"]["metrics"]["after"]
    assert after["target_reached"] is False and 0 < after["target_density_ratio"] < 0.2, after
    assert env["result"]["metrics"]["steps"]["pack_pro"]["scale_capped"] is False
    assert any("target_px_per_m 2048 not reached" in w for w in env["warnings"]), env["warnings"]
    m = run("uv.analyze", object="Big", texture_size=256)["metrics"]
    assert m["in_bounds"] and m["overlap_pixels"] == 0
    assert run_fail("uv.auto", object="Big", target_px_per_m=0)["status"] == "invalid"
