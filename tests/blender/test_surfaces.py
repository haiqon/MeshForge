"""surface.*: profiles, loft, sweep (RMF frames), revolve, thickness, patch, curves. Real geometry checks."""
import math

import bmesh
import bpy
from mathutils import Vector

from helpers import approx, run, run_fail
from meshforge.core import ids


def stats(name):
    """Independent measurement straight from the Blender mesh (not the op's own metrics)."""
    obj = bpy.data.objects[name]
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    before = [f.normal.copy() for f in bm.faces]
    s = {
        "manifold": len(bm.edges) > 0 and all(e.is_manifold for e in bm.edges),
        "contiguous": all(e.is_contiguous for e in bm.edges if len(e.link_faces) == 2),
        "boundary": sum(1 for e in bm.edges if e.is_boundary),
        "volume": bm.calc_volume(signed=True),
        "verts": len(bm.verts), "faces": len(bm.faces),
        "min": [min(v.co[i] for v in bm.verts) for i in range(3)],
        "max": [max(v.co[i] for v in bm.verts) for i in range(3)],
        "zero_area": sum(1 for f in bm.faces if f.calc_area() < 1e-12),
        "quads_only": all(len(f.verts) == 4 for f in bm.faces),
    }
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    s["flipped"] = sum(1 for f, n in zip(bm.faces, before) if f.normal.dot(n) < 0)
    bm.free()
    return s


def shoelace(pts):
    return 0.5 * sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
                     for i in range(len(pts)))


def managed():
    col = bpy.data.collections.get(ids.COLLECTION)
    return sorted(o.name for o in col.all_objects) if col else []


def assert_solid(name, min_volume=0.0):
    s = stats(name)
    assert s["manifold"], f"{name} not manifold: {s}"
    assert s["contiguous"] and s["flipped"] == 0, f"{name} has flipped normals: {s}"
    assert s["volume"] > min_volume, f"{name} volume {s['volume']}"
    assert s["zero_area"] == 0, s
    return s


# ----------------------------------------------------------------------------- profiles
def test_profile_counts_and_ccw():
    expected = {
        "rect": ({"width": 2, "height": 1}, 4, 2.0),
        "rounded_rect": ({"width": 2, "height": 1, "radius": 0.25, "segments": 4}, 20, None),
        "chamfered_rect": ({"width": 2, "height": 1, "chamfer": 0.1}, 8, 2.0 - 2 * 0.1 * 0.1),
        "circle": ({"radius": 1, "segments": 24}, 24, None),
        "ellipse": ({"rx": 2, "ry": 1, "segments": 40}, 40, None),
        "polygon": ({"radius": 1, "sides": 7}, 7, 3.5 * math.sin(2 * math.pi / 7)),
        "superellipse": ({"rx": 1, "ry": 1, "exponent": 4, "segments": 64}, 64, None),
        "i_beam": ({"width": 1, "height": 2, "flange": 0.2, "web": 0.1}, 12, 2 * 1 * 0.2 + 1.6 * 0.1),
        "t_beam": ({"width": 1, "height": 2, "flange": 0.2, "web": 0.1}, 8, 1 * 0.2 + 1.8 * 0.1),
        "l_beam": ({"width": 1, "height": 2, "thickness": 0.1}, 6, 1 * 0.1 + 1.9 * 0.1),
        "c_channel": ({"width": 1, "height": 2, "flange": 0.2, "web": 0.1}, 8, 2 * 1 * 0.2 + 1.6 * 0.1),
    }
    for t, (params, count, area) in expected.items():
        r = run("surface.profile", type=t, **params)
        pts = r["points"]
        assert len(pts) == count == r["metrics"]["count"], (t, len(pts))
        a = shoelace(pts)
        assert a > 0, f"{t} is not CCW (area {a})"
        if area is not None:
            approx(a, area, 1e-6)
        assert all(math.dist(pts[i], pts[(i + 1) % count]) > 1e-9 for i in range(count)), f"{t} has duplicates"
        # resample every profile to the same count so they can be lofted together
        r2 = run("surface.profile", type=t, count=96, **params)
        assert len(r2["points"]) == 96 and shoelace(r2["points"]) > 0, t
    # circle area converges to pi; superellipse(4) area between circle and square
    approx(shoelace(run("surface.profile", type="circle", radius=1, segments=256)["points"]), math.pi, 1e-3)
    se = shoelace(run("surface.profile", type="superellipse", rx=1, ry=1, exponent=4, segments=256)["points"])
    assert math.pi < se < 4.0


def test_profile_custom_dedupe_and_resample_modes():
    # clockwise input with duplicated and closing points -> CCW, deduplicated
    cw = [[0, 0], [0, 1], [0, 1], [1, 1], [1, 0], [0, 0]]
    r = run("surface.profile", type="custom", points=cw)
    assert r["metrics"]["count"] == 4 and shoelace(r["points"]) > 0
    approx(r["metrics"]["area"], 1.0, 1e-9)
    # corner-preserving resample keeps the 4 corners and exact area
    r = run("surface.profile", type="rect", width=2, height=1, count=16)
    pts = [tuple(q) for q in r["points"]]
    for c in [(-1, -0.5), (1, -0.5), (1, 0.5), (-1, 0.5)]:
        assert any(math.dist(c, q) < 1e-9 for q in pts), f"corner {c} lost"
    approx(shoelace(pts), 2.0, 1e-9)
    # uniform arc-length resample: equal spacing along the perimeter (6 / 12 = 0.5)
    r = run("surface.profile", type="rect", width=2, height=1, count=12, resample="uniform")
    pts = r["points"]
    for i in range(12):
        approx(math.dist(pts[i], pts[(i + 1) % 12]), 0.5, 1e-9)
    run_fail("surface.profile", type="custom", points=[[0, 0], [1, 1], [2, 2]])   # zero area
    run_fail("surface.profile", type="rounded_rect", width=1, height=1, radius=0.8)
    run_fail("surface.profile", type="i_beam", width=1, height=1, flange=0.6)


# ----------------------------------------------------------------------------- loft
def test_loft_three_sections_manifold_outward_bounds():
    r = run("surface.loft", name="L3", count=32, caps="ngon", sections=[
        {"profile": {"type": "rect", "width": 1.0, "height": 1.0}},
        {"profile": {"type": "circle", "radius": 0.5}, "position": [0, 0, 1]},
        {"profile": {"type": "rect", "width": 1.0, "height": 1.0}, "position": [0, 0, 2]}])
    s = assert_solid("L3")
    assert r["metrics"]["manifold"] and r["metrics"]["points_per_ring"] == 32
    approx(s["min"], [-0.5, -0.5, 0.0], 1e-6)
    approx(s["max"], [0.5, 0.5, 2.0], 1e-6)
    assert 2 * math.pi * 0.25 * 0.9 < s["volume"] < 2.0, s["volume"]
    assert s["verts"] == 3 * 32 and s["faces"] == 2 * 32 + 2
    approx(r["metrics"]["volume"], s["volume"], 1e-6)


def test_loft_exact_box_alignment_and_reverse_direction():
    # second section rotated by 90 deg about its normal: start-point alignment must remove the twist
    run("surface.loft", name="Box", sections=[
        {"profile": {"type": "rect", "width": 1, "height": 1}},
        {"profile": {"type": "rect", "width": 1, "height": 1}, "position": [0, 0, 3], "rotation": [0, 0, math.pi / 2]}])
    s = assert_solid("Box")
    approx(s["volume"], 3.0, 1e-6)

    def axis_aligned(name):
        return all(max(abs(c) for c in poly.normal) > 0.9999 for poly in bpy.data.objects[name].data.polygons)
    assert axis_aligned("Box"), "aligned loft of two squares must have planar axis-aligned sides"
    # without alignment the same input is twisted -> skewed side faces
    run("surface.loft", name="Twisted", align=False, sections=[
        {"profile": {"type": "rect", "width": 1, "height": 1}},
        {"profile": {"type": "rect", "width": 1, "height": 1}, "position": [0, 0, 3], "rotation": [0, 0, math.pi / 2]}])
    assert not axis_aligned("Twisted")
    # sections listed top-down must still give outward normals
    run("surface.loft", name="Down", sections=[
        {"profile": {"type": "rect", "width": 2, "height": 1}, "position": [0, 0, 5]},
        {"profile": {"type": "rect", "width": 2, "height": 1}, "position": [0, 0, 4]}])
    approx(assert_solid("Down")["volume"], 2.0, 1e-6)
    # a section flipped upside down is reversed instead of producing an hourglass
    run("surface.loft", name="Flip", sections=[
        {"profile": {"type": "rect", "width": 1, "height": 1}},
        {"profile": {"type": "rect", "width": 1, "height": 1}, "position": [0, 0, 1], "rotation": [math.pi, 0, 0]}])
    approx(assert_solid("Flip")["volume"], 1.0, 1e-6)


def test_loft_smooth_grid_caps_and_closed_loop():
    r = run("surface.loft", name="Smooth", count=24, subdivisions=3, caps="grid", sections=[
        {"profile": {"type": "circle", "radius": 0.3}},
        {"profile": {"type": "circle", "radius": 0.6}, "position": [0, 0, 1]},
        {"profile": {"type": "circle", "radius": 0.3}, "position": [0, 0, 2]}])
    assert r["metrics"]["rings"] == 2 * 4 + 1
    s = assert_solid("Smooth")
    assert s["quads_only"], "grid caps must be all quads"
    assert s["max"][0] >= 0.6 - 1e-6           # passes through the middle section
    # closed loop of 8 square sections around a ring -> torus-like, no boundary
    secs = []
    for k in range(8):
        a = k * math.pi / 4
        secs.append({"profile": {"type": "rect", "width": 0.4, "height": 0.4},
                     "position": [2 * math.cos(a), 2 * math.sin(a), 0], "rotation": [math.pi / 2, 0, a]})
    run("surface.loft", name="Ring", closed=True, sections=secs)
    s = assert_solid("Ring")
    assert s["boundary"] == 0 and s["verts"] == 32 and s["faces"] == 32
    # octagonal annulus (circumradii 2.2 and 1.8) of height 0.4
    approx(s["volume"], 0.5 * 8 * math.sin(math.pi / 4) * (2.2 ** 2 - 1.8 ** 2) * 0.4, 1e-4)
    approx(s["max"][:2], [2.2, 2.2], 1e-5)


# ----------------------------------------------------------------------------- sweep
def _frames_ok(frames, max_step, closed=False):
    n = len(frames)
    for f in frames:
        T, N, B = Vector(f["tangent"]), Vector(f["normal"]), Vector(f["binormal"])
        approx(T.length, 1.0, 1e-4); approx(N.length, 1.0, 1e-4)
        assert abs(T.dot(N)) < 1e-4 and abs(T.dot(B)) < 1e-4 and abs(N.dot(B)) < 1e-4
        assert (N.cross(B) - T).length < 1e-3, "frame is not right-handed"
    worst = 0.0
    for i in range(n if closed else n - 1):
        a = Vector(frames[i]["normal"]).angle(Vector(frames[(i + 1) % n]["normal"]))
        worst = max(worst, a)
    assert worst < max_step, f"frame flip/discontinuity: {math.degrees(worst):.1f} deg"
    return worst


def test_sweep_helix_frames_continuous_and_capped_manifold():
    turns, steps, R, pitch, r = 3, 96, 1.0, 0.5, 0.1
    path = [[R * math.cos(2 * math.pi * turns * i / steps), R * math.sin(2 * math.pi * turns * i / steps),
             pitch * turns * i / steps] for i in range(steps + 1)]
    res = run("surface.sweep", name="Helix", profile={"type": "circle", "radius": r, "segments": 16}, path=path,
              return_frames=True)
    step_angle = 2 * math.pi * turns / steps
    worst = _frames_ok(res["frames"], 1.5 * step_angle)       # no jump larger than the path's own turning
    approx(res["metrics"]["max_frame_step_angle"], worst, 1e-4)
    s = assert_solid("Helix")
    length = turns * math.hypot(2 * math.pi * R, pitch)
    assert abs(s["volume"] - math.pi * r * r * length) / (math.pi * r * r * length) < 0.04, s["volume"]
    assert s["verts"] == (steps + 1) * 16


def test_sweep_s_curve_no_flip_at_inflection():
    path = [[t, math.sin(t), 0.0] for t in [2 * math.pi * i / 80 for i in range(81)]]
    res = run("surface.sweep", name="S", profile={"type": "rect", "width": 0.2, "height": 0.1}, path=path,
              return_frames=True, caps="ngon")
    _frames_ok(res["frames"], 0.2)
    # planar path: the binormal must stay +Z through both inflection points (a Frenet frame would flip)
    for f in res["frames"]:
        assert f["binormal"][2] > 0.9999, f
    s = assert_solid("S")
    approx(s["min"][2], -0.05, 1e-5); approx(s["max"][2], 0.05, 1e-5)


def test_sweep_closed_path_twist_scale_and_curve_path():
    n, R, r = 64, 1.0, 0.2
    ring = [[R * math.cos(2 * math.pi * i / n), R * math.sin(2 * math.pi * i / n), 0.3 * math.sin(4 * math.pi * i / n)]
            for i in range(n)]
    res = run("surface.sweep", name="Torus", profile={"type": "circle", "radius": r, "segments": 16}, path=ring,
              closed=True, return_frames=True)
    _frames_ok(res["frames"], 0.35, closed=True)               # seam included: holonomy is distributed
    s = assert_solid("Torus")
    assert s["boundary"] == 0
    flat = [[R * math.cos(2 * math.pi * i / n), R * math.sin(2 * math.pi * i / n), 0] for i in range(n)]
    run("surface.sweep", name="FlatTorus", profile={"type": "circle", "radius": r, "segments": 32}, path=flat, closed=True)
    v = assert_solid("FlatTorus")["volume"]
    assert abs(v - 2 * math.pi ** 2 * R * r * r) / (2 * math.pi ** 2 * R * r * r) < 0.02, v
    # twist on a straight path: last frame normal rotated by exactly the twist; scale tapers the end
    line = [[0, 0, i * 0.25] for i in range(9)]
    res = run("surface.sweep", name="Tw", profile={"type": "rect", "width": 0.4, "height": 0.2}, path=line,
              twist=math.pi / 2, scale=[1.0, 0.5], return_frames=True)
    a = Vector(res["frames"][0]["normal"]).angle(Vector(res["frames"][-1]["normal"]))
    approx(a, math.pi / 2, 1e-4)
    s = assert_solid("Tw")
    obj = bpy.data.objects["Tw"]
    top = [v.co for v in obj.data.vertices if abs(v.co.z - 2.0) < 1e-6]
    approx(max(math.hypot(c.x, c.y) for c in top), 0.5 * math.hypot(0.2, 0.1), 1e-6)
    # path from a managed curve object (bezier) + curve_to_mesh (bezier and NURBS)
    run("surface.curve", name="Path", type="BEZIER", points=[[0, 0, 0], [1, 0, 0], [2, 1, 0], [3, 1, 1]])
    res = run("surface.sweep", name="FromCurve", profile={"type": "polygon", "radius": 0.05, "sides": 8}, curve="Path",
              return_frames=True)
    _frames_ok(res["frames"], 0.3)
    s = assert_solid("FromCurve")
    approx(s["min"][0], 0.0, 0.06); approx(s["max"][0], 3.0, 0.06)
    res = run("surface.curve_to_mesh", curve="Path", bevel_depth=0.05, bevel_resolution=12, name="Tube")
    s = assert_solid("Tube")
    L = res["metrics"]["path_length"]
    assert L > 3.5 and abs(s["volume"] - math.pi * 0.05 ** 2 * L) / (math.pi * 0.05 ** 2 * L) < 0.05
    run("surface.curve", name="Nurbs", type="NURBS", points=[[0, 0, 0], [1, 0, 1], [2, 0, 0], [3, 0, 1], [4, 0, 0]])
    run("surface.curve_to_mesh", curve="Nurbs", profile={"type": "rect", "width": 0.1, "height": 0.05}, name="NTube")
    s = assert_solid("NTube")
    approx(s["min"][0], 0.0, 0.06); approx(s["max"][0], 4.0, 0.06)
    assert bpy.data.objects["Path"].type == "CURVE" and "mf_tmp_curve" not in bpy.data.objects


# ----------------------------------------------------------------------------- revolve
def test_revolve_pappus_and_poles_and_partial():
    r = run("surface.revolve", name="RingR", profile=[[1, 0], [2, 0], [2, 1], [1, 1]], closed_profile=True, segments=64)
    s = assert_solid("RingR")
    pappus = 2 * math.pi * 1.5 * 1.0
    assert abs(s["volume"] - pappus) / pappus < 0.02, (s["volume"], pappus)
    assert s["verts"] == 4 * 64 and s["boundary"] == 0, "seam must be welded"
    assert r["metrics"]["full_turn"]
    # sphere from an axis-to-axis arc: poles are single vertices
    arc = [[math.sin(math.pi * i / 16), -math.cos(math.pi * i / 16)] for i in range(17)]
    run("surface.revolve", name="Sph", profile=arc, segments=48)
    s = assert_solid("Sph")
    assert s["verts"] == 15 * 48 + 2
    assert abs(s["volume"] - 4 / 3 * math.pi) / (4 / 3 * math.pi) < 0.02
    # quarter turn with caps, around X
    run("surface.revolve", name="Quarter", profile=[[1, 0], [2, 0], [2, 1], [1, 1]], closed_profile=True,
        angle=math.pi / 2, segments=24, axis="X")
    s = assert_solid("Quarter")
    assert abs(s["volume"] - pappus / 4) / (pappus / 4) < 0.02
    approx(s["min"], [0, 0, 0], 1e-5); approx(s["max"], [1, 2, 2], 1e-5)
    # open profile -> open sheet with outward (away from axis) normals
    run("surface.revolve", name="Open", profile=[[1, 0], [1, 2]], segments=16)
    obj = bpy.data.objects["Open"]
    for poly in obj.data.polygons:
        c = poly.center
        assert poly.normal.dot(Vector((c.x, c.y, 0)).normalized()) > 0.9
    assert stats("Open")["boundary"] == 32


# ----------------------------------------------------------------------------- thickness / patch
def test_thickness_shells_open_sheet_into_solid():
    run("surface.patch", name="Sheet", points=[[0, 0, 0], [1, 0, 0], [2, 0, 0], [2, 1, 0], [1, 1, 0], [0, 1, 0]],
        mode="grid")
    assert stats("Sheet")["boundary"] == 6
    r = run("surface.thickness", object="Sheet", thickness=0.1, direction="outward")
    s = assert_solid("Sheet")
    approx(s["volume"], 0.2, 1e-6)
    approx(s["min"][2], 0.0, 1e-6); approx(s["max"][2], 0.1, 1e-6)
    assert r["metrics"]["rim_faces"] == 6 and r["metrics"]["was_open_sheet"]
    # inward and centered on an open cylinder: wall measured radially
    for name, direction, rmin, rmax in (("CylIn", "inward", 0.9, 1.0), ("CylMid", "centered", 0.95, 1.05)):
        run("surface.revolve", name=name, profile=[[1, 0], [1, 2]], segments=64)
        run("surface.thickness", object=name, thickness=0.1, direction=direction)
        s = assert_solid(name)
        radii = [math.hypot(v.co.x, v.co.y) for v in bpy.data.objects[name].data.vertices]
        # even offset: faces (not vertices) are offset by exactly the thickness, so the two
        # apothems (vertex radius * cos(pi/N)) differ by 0.1; vertex radii match within 3e-4
        c = math.cos(math.pi / 64)
        apothems = sorted(set(round(q * c, 4) for q in radii))
        assert len(apothems) == 2 and abs((apothems[1] - apothems[0]) - 0.1) < 2e-4, apothems
        approx(min(radii), rmin, 3e-4); approx(max(radii), rmax, 3e-4)
        wall = math.pi * (rmax ** 2 - rmin ** 2) * 2
        assert abs(s["volume"] - wall) / wall < 0.01


def test_patch_fills_holes_grid_and_fan():
    run("surface.revolve", name="Tube", profile=[[1, 0], [1, 2]], segments=16)
    assert stats("Tube")["boundary"] == 32
    r = run("surface.patch", object="Tube", loop_index=0, mode="grid")
    assert r["metrics"]["mode"] == "grid" and r["metrics"]["boundary_edges"] == 16
    r = run("surface.patch", object="Tube", loop_index=0)
    s = assert_solid("Tube")
    assert s["quads_only"]
    poly_area = 0.5 * 16 * math.sin(2 * math.pi / 16)
    approx(s["volume"], poly_area * 2, 1e-5)
    # odd loop -> auto falls back to a fan; explicit grid is rejected
    run("surface.revolve", name="Odd", profile=[[1, 0], [1, 1]], segments=7)
    r = run("surface.patch", object="Odd")
    assert r["metrics"]["mode"] == "fan"
    rev = bpy.data.objects["Odd"]["mf_rev"]
    f = run_fail("surface.patch", object="Odd", mode="grid")
    assert f["status"] == "failed" and bpy.data.objects["Odd"]["mf_rev"] == rev
    run("surface.patch", object="Odd", mode="ngon")
    assert_solid("Odd")
    run_fail("surface.patch", object="Odd")          # no boundary left


# ----------------------------------------------------------------------------- failures
def test_invalid_inputs_leave_scene_unchanged():
    run("surface.revolve", name="Keep", profile=[[1, 0], [1, 1]], segments=8)
    names, nmesh, ncurves = managed(), len(bpy.data.meshes), len(bpy.data.curves)
    nv = len(bpy.data.objects["Keep"].data.vertices)
    sec = {"profile": {"type": "rect"}}
    cases = [
        ("surface.loft", {"sections": [sec]}),                                              # too few
        ("surface.loft", {"sections": [sec, {"profile": {"type": "rect"}, "points": [[0, 0], [1, 0], [0, 1]]}]}),
        ("surface.loft", {"sections": [sec, dict(sec, position=[0, 0, 1])], "closed": True}),
        ("surface.loft", {"sections": [{"profile": {"type": "polygon", "sides": 5}},
                                       {"profile": {"type": "polygon", "sides": 5}, "position": [0, 0, 1]}],
                          "caps": "grid"}),                                                 # odd count grid cap
        ("surface.loft", {"sections": [sec, dict(sec, position=[0, 0, 1], scale=-1)]}),
        ("surface.sweep", {"profile": {"type": "circle"}}),                                 # no path
        ("surface.sweep", {"profile": {"type": "circle"}, "path": [[0, 0, 0], [0, 0, 0]]}),  # degenerate path
        ("surface.sweep", {"profile": {"type": "circle"}, "curve": "Keep"}),                # not a curve
        ("surface.revolve", {"profile": [[-1, 0], [1, 1]]}),                                # negative radius
        ("surface.revolve", {"profile": [[0, 0], [0, 1]]}),                                 # on axis only
        ("surface.thickness", {"object": "Nope", "thickness": 0.1}),
        ("surface.thickness", {"object": "Keep", "thickness": 0}),
        ("surface.patch", {"points": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "object": "Keep"}),
        ("surface.curve_to_mesh", {"curve": "Keep", "bevel_depth": 0.1}),
        ("surface.profile", {"type": "blob"}),
    ]
    for op, params in cases:
        r = run_fail(op, **params)
        assert r["status"] in ("invalid", "failed"), (op, r)
        assert managed() == names, (op, managed())
        assert len(bpy.data.meshes) == nmesh and len(bpy.data.curves) == ncurves, op
        assert len(bpy.data.objects["Keep"].data.vertices) == nv
    # objects outside the managed collection are never modified
    me = bpy.data.meshes.new("user"); me.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    user = bpy.data.objects.new("UserObj", me); bpy.context.scene.collection.objects.link(user)
    r = run_fail("surface.thickness", object="UserObj", thickness=0.1)
    assert r["error"]["code"] == "not_managed" and len(user.data.vertices) == 3


def test_provenance_recorded():
    import json
    run("surface.revolve", name="Prov", profile=[[1, 0], [1, 1]], segments=8)
    o = bpy.data.objects["Prov"]
    prov = json.loads(o["mf_provenance"])
    assert prov["operation"] == "surface.revolve" and prov["params"]["segments"] == 8
    assert "GPL-3.0-or-later" in o["mf_license"]


def _world_verts(name):
    o = bpy.data.objects[name]
    return [o.matrix_world @ v.co for v in o.data.vertices]


def _enclosure_sections():
    rect = lambda w, h, z: {"profile": {"type": "rect", "width": w, "height": h}, "position": [0, 0, z]}  # noqa: E731
    return [rect(0.170, 0.090, 0.0), rect(0.180, 0.100, 0.005), rect(0.180, 0.100, 0.042), rect(0.164, 0.084, 0.050)]


def test_loft_smoothing_never_overshoots_sections():
    r = run("surface.loft", name="Mono", count=16, subdivisions=3, sections=_enclosure_sections())
    assert r["metrics"]["rings"] == 3 * 4 + 1
    s = assert_solid("Mono")
    for i, (lo, hi) in enumerate(((-0.09, 0.09), (-0.05, 0.05), (0.0, 0.05))):
        assert s["min"][i] >= lo - 1e-6 and s["max"][i] <= hi + 1e-6, (i, s["min"], s["max"])
    approx([s["max"][i] - s["min"][i] for i in range(3)], [0.18, 0.10, 0.05], 1e-6)
    approx(r["objects"][0]["dimensions"], [0.18, 0.10, 0.05], 1e-6)
    # the wall between the two equal 0.18 x 0.10 sections is exactly straight (no bow): every ring there is 0.18 x 0.10
    vs = _world_verts("Mono")
    mid = [v for v in vs if 0.005 + 1e-7 < v.z < 0.042 - 1e-7]
    assert len(mid) == 3 * 16
    for z in sorted({round(v.z, 7) for v in mid}):
        ring = [v for v in mid if abs(v.z - z) < 1e-6]
        assert abs(max(v.x for v in ring) - 0.09) < 1e-6 and abs(min(v.y for v in ring) + 0.05) < 1e-6, z
        assert all(abs(max(abs(v.x) / 0.09, abs(v.y) / 0.05) - 1.0) < 1e-5 for v in ring), z
    # inserted rings stay inside the boxes of their neighbouring sections (first span: 0.17 -> 0.18 wide)
    low = [v for v in vs if 1e-7 < v.z < 0.005 - 1e-7]
    assert low and all(0.085 - 1e-6 <= max(abs(v.x) for v in low if abs(v.z - z) < 1e-7) <= 0.09 + 1e-6
                       for z in {v.z for v in low})
    # the old interpolation is still available and really does overshoot (this is what the default now avoids)
    run("surface.loft", name="CR", count=16, subdivisions=3, interpolation="catmull_rom", sections=_enclosure_sections())
    c = stats("CR")
    assert c["max"][0] > 0.09 + 2e-4, c["max"]
    assert run_fail("surface.loft", sections=_enclosure_sections(), subdivisions=2, interpolation="bezier")["status"] == "invalid"
    assert "CR" in bpy.data.objects and len(bpy.data.objects) == 2


def test_loft_collinear_sections_give_flat_sides():
    # square sections on a straight taper (half-size = 0.5 - 0.25 z), unevenly spaced along z
    zs = [0.0, 0.2, 0.7, 1.0]
    secs = [{"profile": {"type": "rect", "width": 1, "height": 1}, "position": [0, 0, z], "scale": 1 - 0.5 * z} for z in zs]
    r = run("surface.loft", name="Taper", count=12, subdivisions=4, sections=secs)
    assert r["metrics"]["rings"] == 3 * 5 + 1
    s = assert_solid("Taper")
    worst = max(abs(max(abs(v.x), abs(v.y)) - (0.5 - 0.25 * v.z)) for v in _world_verts("Taper"))
    assert worst < 1e-6, f"side walls of a linear taper must stay planar, deviation {worst}"
    approx(s["volume"], (1.0 + 0.25 + 0.5) / 3.0, 1e-6)        # exact frustum volume h/3 (A1 + A2 + sqrt(A1 A2))
    # a tilted straight path: sections translated along a 3D line stay collinear too
    d = Vector((0.3, -0.2, 1.0))
    secs = [{"profile": {"type": "circle", "radius": 0.2}, "position": list(d * t)} for t in (0.0, 0.1, 0.55, 1.0)]
    run("surface.loft", name="Shear", count=16, subdivisions=3, sections=secs)
    for v in _world_verts("Shear"):
        base = Vector((v.x - 0.3 * v.z, v.y + 0.2 * v.z))
        assert abs(base.length - 0.2) < 1e-6, (v, base.length)
