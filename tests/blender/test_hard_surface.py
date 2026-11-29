"""hard.*: panel lines, recess, vent, support loops, armor plate, fasteners, gear, hinge, ball joint,
piston, cable, housing, mount socket. Measurements are taken from the real Blender meshes."""
import math

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from helpers import approx, run, run_fail
from meshforge.core import executor
from test_surfaces import assert_solid, managed, stats


def box(name="Box", w=2.0, d=2.0, h=2.0, z0=-1.0):
    run("surface.loft", name=name, sections=[
        {"profile": {"type": "rect", "width": w, "height": d}, "position": [0, 0, z0]},
        {"profile": {"type": "rect", "width": w, "height": d}, "position": [0, 0, z0 + h]}])
    return bpy.data.objects[name]


def verts(name):
    return [v.co.copy() for v in bpy.data.objects[name].data.vertices]


def shells(name):
    bm = bmesh.new(); bm.from_mesh(bpy.data.objects[name].data)
    seen, n = set(), 0
    for v in bm.verts:
        if v in seen:
            continue
        n += 1
        stack = [v]
        while stack:
            q = stack.pop()
            if q in seen:
                continue
            seen.add(q)
            stack.extend(e.other_vert(q) for e in q.link_edges)
    bm.free()
    return n


def subsurf_volume(name, levels=2):
    obj = bpy.data.objects[name]
    mod = obj.modifiers.new("t", "SUBSURF"); mod.levels = levels
    dg = bpy.context.evaluated_depsgraph_get(); dg.update()
    eo = obj.evaluated_get(dg); me = eo.to_mesh()
    bm = bmesh.new(); bm.from_mesh(me); vol = bm.calc_volume(signed=True); bm.free()
    eo.to_mesh_clear(); obj.modifiers.remove(mod)
    return vol


def frustum(a1, a2, h):
    return h / 3.0 * (a1 + a2 + math.sqrt(a1 * a2))


TOP = {"normal": [0, 0, 1], "angle": 0.01}


# ----------------------------------------------------------------------------- surface edits
def test_recess_volume_vertical_and_chamfered():
    box("A")
    r = run("hard.recess", object="A", region=TOP, margin=0.3, depth=0.2)
    s = assert_solid("A")
    approx(s["volume"], 8.0 - 1.4 * 1.4 * 0.2, 1e-5)
    approx(r["metrics"]["volume_delta"], -1.4 * 1.4 * 0.2, 1e-5)
    approx(s["min"], [-1, -1, -1], 1e-6); approx(s["max"], [1, 1, 1], 1e-6)
    floor = [p for p in bpy.data.objects["A"].data.polygons if abs(p.center.z - 0.8) < 1e-6 and p.normal.z > 0.99]
    assert len(floor) == 1 and abs(floor[0].area - 1.96) < 1e-5
    box("B")
    run("hard.recess", object="B", region=TOP, margin=0.3, depth=0.2, wall_chamfer=0.1)
    approx(assert_solid("B")["volume"], 8.0 - frustum(1.4 ** 2, 1.2 ** 2, 0.2), 1e-5)
    # too large margin collapses the region -> failure, mesh untouched
    box("C")
    rev = bpy.data.objects["C"]["mf_rev"]
    f = run_fail("hard.recess", object="C", region=TOP, margin=1.2, depth=0.2)
    assert f["status"] == "failed" and len(bpy.data.objects["C"].data.vertices) == 8
    assert bpy.data.objects["C"]["mf_rev"] == rev
    run_fail("hard.recess", object="C", region={"faces": [99]}, depth=0.1)
    run_fail("hard.recess", object="C", region={}, depth=0.1)


def test_panel_lines_loop_groove_volume_and_plane_cut():
    box("P")
    r = run("hard.panel_lines", object="P", region=TOP, inset=0.2, width=0.1, depth=0.05, bottom_ratio=0.4)
    s = assert_solid("P")
    removed = frustum(1.6 ** 2, 1.54 ** 2, 0.05) - frustum(1.4 ** 2, 1.46 ** 2, 0.05)
    approx(8.0 - s["volume"], removed, 1e-5)
    assert r["metrics"]["seam_loops"] == 1
    approx(r["metrics"]["seam_length"], 8.0, 1e-6)
    zs = sorted(set(round(v.z, 5) for v in verts("P")))
    assert zs == [-1.0, 0.95, 1.0], zs
    approx(s["max"], [1, 1, 1], 1e-6)
    # plane mode: V-groove all around the box at x = 0
    box("Q")
    r = run("hard.panel_lines", object="Q", mode="plane", plane_point=[0, 0, 0], plane_normal=[1, 0, 0],
            width=0.1, depth=0.05)
    s = assert_solid("Q")
    approx(r["metrics"]["seam_length"], 8.0, 1e-5)
    center = [v for v in verts("Q") if abs(v.x) < 1e-6]
    assert len(center) == r["metrics"]["groove_center_vertices"] >= 4
    assert all(max(abs(v.y), abs(v.z)) < 1.0 - 0.03 for v in center), "groove center must be pushed inward"
    expected = 8.0 * 0.5 * 0.1 * 0.05
    assert 0.6 * expected < 8.0 - s["volume"] < 1.2 * expected, 8.0 - s["volume"]
    run_fail("hard.panel_lines", object="Q", mode="plane", plane_point=[5, 0, 0], plane_normal=[1, 0, 0])
    run_fail("hard.panel_lines", object="Q", mode="loop")


def test_vent_slot_count_volume_frame_and_through():
    box("V", 0.2, 0.1, 0.02, 0.0)
    r = run("hard.vent", object="V", region=TOP, count=5, depth=0.004, direction=[1, 0, 0])
    m = r["metrics"]
    assert m["slots"] == 5 and m["floors"] == 5
    s = assert_solid("V")
    floors = [p for p in bpy.data.objects["V"].data.polygons if abs(p.center.z - 0.016) < 1e-7 and p.normal.z > 0.99]
    assert len(floors) == 5, len(floors)
    for p in floors:
        approx(p.area, m["slot_length"] * m["slot_height"], 1e-8)
    approx(0.2 * 0.1 * 0.02 - s["volume"], 5 * m["slot_length"] * m["slot_height"] * 0.004, 1e-9)
    approx(m["vent_width"], 0.14, 1e-7); approx(m["vent_height"], 0.07, 1e-7)
    # slots are evenly spaced across the vent
    ys = sorted(p.center.y for p in floors)
    for a, b in zip(ys, ys[1:]):
        approx(b - a, m["slot_height"] + m["bar"], 1e-7)
    approx(s["max"][2], 0.02, 1e-7)
    # raised frame
    box("VF", 0.2, 0.1, 0.02, 0.0)
    run("hard.vent", object="VF", region=TOP, count=3, depth=0.004, frame_height=0.002, taper=0.001)
    s = assert_solid("VF")
    approx(s["max"][2], 0.022, 1e-7)
    raised = [p for p in bpy.data.objects["VF"].data.polygons if abs(p.center.z - 0.022) < 1e-7 and p.normal.z > 0.99]
    approx(sum(p.area for p in raised), 0.14 * 0.07 - 0.126 * 0.056, 1e-7)   # frame ring raised straight up
    # through slots leave declared open boundaries: 4 edges per slot
    box("VT", 0.2, 0.1, 0.02, 0.0)
    r = run("hard.vent", object="VT", region=TOP, count=4, through=True)
    assert stats("VT")["boundary"] == 16 and r["metrics"]["floors"] == 0
    # vent larger than the face is rejected and nothing changes
    box("VB", 0.2, 0.1, 0.02, 0.0)
    f = run_fail("hard.vent", object="VB", region=TOP, width=0.3)
    assert f["status"] == "failed" and len(bpy.data.objects["VB"].data.polygons) == 6
    run_fail("hard.vent", object="VB", region={"normal": [0, 0, 1], "angle": 2.0})      # not planar
    run_fail("hard.vent", object="VB", region=TOP, count=50, bar=0.01)                   # no room for slots


def test_support_loops_keep_subdivided_volume():
    box("S")
    before = subsurf_volume("S")
    assert before < 0.8 * 8.0, before                      # plain cube collapses towards a sphere
    r = run("hard.support_loops", object="S", width=0.05, levels=2)
    m = r["metrics"]
    s = assert_solid("S")
    approx(s["volume"], 8.0, 1e-5)                         # base shape unchanged by the loops
    approx(s["min"], [-1, -1, -1], 1e-6); approx(s["max"], [1, 1, 1], 1e-6)
    after = subsurf_volume("S")
    assert after > 0.9 * 8.0, after
    approx(m["subdiv_volume_after"], after, 1e-6)
    approx(m["subdiv_volume_before"], before, 1e-6)
    assert m["sharp_edges"] == 12 and m["subdiv_volume_ratio_after"] > 0.9 > m["subdiv_volume_ratio_before"]
    assert len(bpy.data.objects["S"].modifiers) == 0
    r = run("hard.support_loops", object="S", width=0.01, add_modifier=True)
    assert [md.type for md in bpy.data.objects["S"].modifiers] == ["SUBSURF"]
    # a sphere has no sharp edges -> explicit failure
    arc = [[math.sin(math.pi * i / 16), -math.cos(math.pi * i / 16)] for i in range(17)]
    run("surface.revolve", name="Sph", profile=arc, segments=32)
    f = run_fail("hard.support_loops", object="Sph", angle=1.0)
    assert f["error"]["code"] == "nothing_to_do"


def test_armor_plate_offset_thickness_chamfer():
    src = box("Hull")
    r = run("hard.armor_plate", object="Hull", region=TOP, margin=0.2, thickness=0.1, gap=0.02, chamfer=0.02,
            name="Plate")
    s = assert_solid("Plate")
    approx(s["min"], [-0.8, -0.8, 1.02], 1e-5); approx(s["max"], [0.8, 0.8, 1.12], 1e-5)
    full = 1.6 * 1.6 * 0.1
    assert full - 6.4 * 0.5 * 0.02 ** 2 - 1e-6 < s["volume"] < full, s["volume"]
    top = [p for p in bpy.data.objects["Plate"].data.polygons if p.normal.z > 0.99 and abs(p.center.z - 1.12) < 1e-6]
    approx(sum(p.area for p in top), 1.56 ** 2, 1e-5)      # chamfer shrinks the top face by 0.02 per side
    assert len(src.data.vertices) == 8 and bpy.data.objects["Plate"].parent == src
    assert r["metrics"]["manifold"]
    # curved region: plate follows a cylinder wall at constant stand-off
    run("surface.revolve", name="Cyl", profile=[[1, 0], [1, 1]], segments=48)
    run("hard.armor_plate", object="Cyl", region={"box_min": [0.5, -1, 0], "box_max": [1.1, 1, 1]}, margin=0.0,
        thickness=0.05, gap=0.01, chamfer=0.0, name="Curved")
    assert_solid("Curved")
    c = math.cos(math.pi / 48)
    inner = [v for v in verts("Curved") if math.hypot(v.x, v.y) < 1.03]
    outer = [v for v in verts("Curved") if math.hypot(v.x, v.y) >= 1.03]
    assert inner and outer
    # interior (non-border) vertices sit at exactly gap / gap+thickness from the faces (even offset)
    r_in = sorted(math.hypot(v.x, v.y) * c for v in inner)
    r_out = sorted(math.hypot(v.x, v.y) * c for v in outer)
    approx(r_in[len(r_in) // 2], c + 0.01, 2e-4)
    approx(r_out[len(r_out) // 2], c + 0.06, 2e-4)
    run_fail("hard.armor_plate", object="Hull", region=TOP, thickness=0.01, chamfer=0.02)
    run_fail("hard.armor_plate", object="Hull", region=TOP, margin=1.5)


# ----------------------------------------------------------------------------- fasteners
def test_fastener_m8_iso_dimensions_and_types():
    r = run("hard.fastener", type="hex_bolt", size="M8", points=[[0, 0, 0]], name="Bolt")
    s = assert_solid("Bolt")
    approx(s["max"][0] - s["min"][0], 0.013, 1e-6)                      # across flats 13 mm
    approx(s["max"][1] - s["min"][1], 2 * 0.013 / math.sqrt(3), 1e-6)    # across corners 15.01 mm
    approx(s["max"][2], 0.0053, 1e-6); approx(s["min"][2], 0.0, 1e-9)    # head height 5.3 mm
    approx(r["metrics"]["across_flats"], 0.013, 1e-9)
    # flats measured directly: every head side face normal is one of 6 directions 60 degrees apart
    side = [p.normal for p in bpy.data.objects["Bolt"].data.polygons if abs(p.normal.z) < 1e-4 and p.center.z < 0.004]
    angs = sorted(set(round(math.degrees(math.atan2(n.y, n.x))) % 360 for n in side))
    assert angs == [0, 60, 120, 180, 240, 300], angs
    r = run("hard.fastener", type="hex_bolt", size="M8", points=[[0, 0, 0]], shank=0.02, name="BoltS")
    s = assert_solid("BoltS")
    approx(s["min"][2], -0.02, 1e-7)
    shank_r = max(math.hypot(v.x, v.y) for v in verts("BoltS") if v.z < -1e-6)
    approx(shank_r, 0.004, 1e-7)
    run("hard.fastener", type="hex_nut", size="M8", points=[[0, 0, 0]], name="Nut")
    s = assert_solid("Nut")
    approx(s["max"][2], 0.0068, 1e-7); approx(s["max"][0] - s["min"][0], 0.013, 1e-6)
    approx(min(math.hypot(v.x, v.y) for v in verts("Nut")), 0.004, 1e-7)   # bore = nominal diameter
    run("hard.fastener", type="socket_cap", size="M8", points=[[0, 0, 0]], name="Cap")
    s = assert_solid("Cap")
    approx(s["max"][0] - s["min"][0], 0.013, 1e-4); approx(s["max"][2], 0.008, 1e-7)
    pocket = [v for v in verts("Cap") if abs(v.z - 0.004) < 1e-7]
    approx(max(v.x for v in pocket) - min(v.x for v in pocket), 0.006, 1e-6)   # hex key 6 mm
    run("hard.fastener", type="rivet", size="M4", points=[[0, 0, 0]], name="Rivet")
    s = assert_solid("Rivet")
    approx(s["max"][2], 0.0024, 1e-7); approx(s["max"][0] - s["min"][0], 0.007, 2e-4)
    for size, af in (("M3", 5.5), ("M12", 18.0), ("M24", 36.0)):
        run("hard.fastener", size=size, points=[[0, 0, 0]], name="B" + size)
        s = stats("B" + size)
        approx(s["max"][0] - s["min"][0], af / 1000, 1e-6)
    run("hard.fastener", size="M8", scale=10.0, points=[[0, 0, 0]], name="Big")
    approx(stats("Big")["max"][0] - stats("Big")["min"][0], 0.13, 1e-5)


def test_fastener_alignment_and_surface_snap():
    run("hard.fastener", size="M8", points=[[1, 2, 3]], normal=[1, 0, 0], name="Side")
    o = bpy.data.objects["Side"]
    bpy.context.view_layer.update()
    ws = [o.matrix_world @ v.co for v in o.data.vertices]
    approx(min(v.x for v in ws), 1.0, 1e-6); approx(max(v.x for v in ws), 1.0053, 1e-6)
    approx(sum((v.y for v in ws)) / len(ws), 2.0, 1e-4)
    target = box("T", 2, 2, 1, 0.0)
    r = run("hard.fastener", size="M10", type="rivet", points=[[0.3, 0.2, 5.0], [5.0, 0.1, 0.5], [0, -9, 0.4]],
            target="T", name="Riv")
    assert r["metrics"]["count"] == 3 and shells("Riv") == 3
    seats = r["metrics"]["seats"]
    approx(seats[0]["point"], [0.3, 0.2, 1.0], 1e-6); approx(seats[0]["normal"], [0, 0, 1], 1e-6)
    approx(seats[1]["point"], [1.0, 0.1, 0.5], 1e-6); approx(seats[1]["normal"], [1, 0, 0], 1e-6)
    approx(seats[2]["normal"], [0, -1, 0], 1e-6)
    o = bpy.data.objects["Riv"]
    assert o.parent == target
    bpy.context.view_layer.update()
    ws = [o.matrix_world @ v.co for v in o.data.vertices]
    approx(max(v.z for v in ws), 1.0 + 0.006, 1e-6)     # dome height 0.6 d above the top face
    approx(max(v.x for v in ws), 1.0 + 0.006, 1e-6)
    approx(min(v.y for v in ws), -1.0 - 0.006, 1e-6)
    assert_solid("Riv")
    run_fail("hard.fastener", size="M7", points=[[0, 0, 0]])
    run_fail("hard.fastener", size="M8", points=[[0, 0, 0]], normal=[0, 0, 0])
    run_fail("hard.fastener", size="M8", points=[])


# ----------------------------------------------------------------------------- gear
def _tooth_clusters(name, ra, z_plane=0.0):
    tips = sorted(math.atan2(v.y, v.x) % (2 * math.pi) for v in verts(name)
                  if abs(v.z - z_plane) < 1e-7 and math.hypot(v.x, v.y) > ra - 1e-6)
    assert tips, "no tip vertices found"
    gaps = [(tips[(i + 1) % len(tips)] - tips[i]) % (2 * math.pi) for i in range(len(tips))]
    return tips, gaps


def test_gear_tooth_count_outer_diameter_and_involute():
    m, z = 0.002, 20
    r = run("hard.gear", module=m, teeth=z, width=0.01, bore=0.006, name="G")
    s = assert_solid("G")
    vs = verts("G")
    od = 2 * max(math.hypot(v.x, v.y) for v in vs)
    approx(od, m * (z + 2), 1e-7)
    approx(r["metrics"]["outer_diameter"], m * (z + 2), 1e-9)
    approx(2 * min(math.hypot(v.x, v.y) for v in vs), 0.006, 1e-7)          # bore
    tips, gaps = _tooth_clusters("G", m * (z + 2) / 2)
    clusters = sum(1 for g in gaps if g > math.pi / z)                       # tooth = cluster of tip vertices
    assert clusters == z, clusters
    # root diameter and pitch geometry
    root = min(math.hypot(v.x, v.y) for v in vs if math.hypot(v.x, v.y) > 0.0031)
    approx(2 * root, m * (z - 2.5), 1e-7)
    # tooth thickness at the pitch circle ~ pi*m/2: measure the outline crossing r = m z / 2
    rp = m * z / 2
    ring = [v for v in vs if abs(v.z) < 1e-7 and math.hypot(v.x, v.y) > 0.0031]
    ang = sorted((math.atan2(v.y, v.x), math.hypot(v.x, v.y)) for v in ring)
    cross = []
    for (a0, r0), (a1, r1) in zip(ang, ang[1:]):
        if (r0 - rp) * (r1 - rp) < 0:
            cross.append(a0 + (a1 - a0) * (rp - r0) / (r1 - r0))
    widths = [(cross[i + 1] - cross[i]) * rp for i in range(len(cross) - 1)]
    tooth = min(widths, key=lambda w: abs(w - math.pi * m / 2))
    assert abs(tooth - math.pi * m / 2) / (math.pi * m / 2) < 0.03, (tooth, math.pi * m / 2)
    # volume between root cylinder and tip cylinder (minus bore)
    lo = math.pi * (root ** 2 - 0.003 ** 2) * 0.01
    hi = math.pi * ((od / 2) ** 2 - 0.003 ** 2) * 0.01
    assert lo < s["volume"] < hi
    approx(s["max"][2], 0.01, 1e-8)
    # solid gear, other tooth count, pressure angle
    run("hard.gear", module=0.005, teeth=12, width=0.02, pressure_angle=0.43633, name="G12", location=[1, 0, 0])
    assert_solid("G12")
    _, gaps = _tooth_clusters("G12", 0.005 * 14 / 2)
    assert sum(1 for g in gaps if g > math.pi / 12) == 12
    approx(list(bpy.data.objects["G12"].location), [1, 0, 0], 1e-9)
    run_fail("hard.gear", module=0.002, teeth=20, bore=0.04)
    run_fail("hard.gear", module=0.002, teeth=4)
    run_fail("hard.gear", module=0.002, teeth=20, backlash=0.01)


# ----------------------------------------------------------------------------- mechanisms
def test_hinge_knuckles_pin_clearance():
    L, dp, c = 0.08, 0.004, 0.0003
    r = run("hard.hinge", length=L, pin_diameter=dp, clearance=c, knuckles=5, angle=math.pi / 2, name="H")
    names = [o["name"] for o in r["objects"]]
    assert names == ["H_A", "H_B", "H_Pin"]
    for n in names:
        assert_solid(n)
    ro = 2.2 * dp / 2

    def knuckle_levels(name):
        return sorted(set(round(v.z, 7) for v in verts(name) if abs(math.hypot(v.x, v.y) - ro) < 1e-7))
    za, zb = knuckle_levels("H_A"), knuckle_levels("H_B")
    assert len(za) == 6 and len(zb) == 4, (za, zb)        # 3 + 2 knuckles, two end faces each
    allz = sorted(za + zb)
    for i in range(1, len(allz) - 1, 2):                  # gap between consecutive knuckles == clearance
        approx(allz[i + 1] - allz[i], c, 1e-7)
    assert shells("H_A") == 4 and shells("H_B") == 3      # plate + knuckle tubes
    bore = min(math.hypot(v.x, v.y) for v in verts("H_A"))
    pin = min(math.hypot(v.x, v.y) for v in verts("H_Pin") if math.hypot(v.x, v.y) > 1e-9)   # shank radius
    approx(pin, dp / 2, 1e-7); approx(bore - pin, c, 1e-7)   # radial clearance
    b, a = bpy.data.objects["H_B"], bpy.data.objects["H_A"]
    assert b.parent == a and bpy.data.objects["H_Pin"].parent == a
    bpy.context.view_layer.update()
    wb = [b.matrix_world @ v.co for v in b.data.vertices]
    approx(max(v.y for v in wb), 0.03, 1e-6)              # leaf B swung 90 degrees: reaches +Y by leaf_width
    approx(max(v.x for v in verts("H_A")), 0.03, 1e-7)
    run_fail("hard.hinge", leaf_thickness=0.01)
    run_fail("hard.hinge", knuckle_diameter=0.0046)
    run_fail("hard.hinge", length=0.001, knuckles=9)


def test_ball_joint_clearance_and_tilt_limit():
    r = run("hard.joint", ball_diameter=0.02, clearance=0.0002, tilt=[0.2, 0.0], name="J")
    assert_solid("J_Socket"); assert_solid("J_Ball")
    ball_r = max(v.length for v in verts("J_Ball") if v.z < 0)
    sock_r = min(v.length for v in verts("J_Socket"))
    approx(ball_r, 0.01, 1e-7); approx(sock_r - ball_r, 0.0002, 1e-7)
    m = r["metrics"]
    assert m["retains_ball"] and 0.2 < m["max_tilt"] < 0.9
    # opening is narrower than the ball: rim radius < ball radius
    rim = [v for v in verts("J_Socket") if abs(v.length - sock_r) < 1e-7]
    ztop = max(v.z for v in rim)
    assert ztop > 0 and min(math.hypot(v.x, v.y) for v in rim if abs(v.z - ztop) < 1e-9) < 0.01
    ball = bpy.data.objects["J_Ball"]
    approx(list(ball.rotation_euler), [0.2, 0.0, 0.0], 1e-7)
    assert ball.parent == bpy.data.objects["J_Socket"]
    approx(stats("J_Socket")["min"][2], m["seat_z"], 1e-7)
    f = run_fail("hard.joint", tilt=[1.2, 0])
    assert "max_tilt" in str(f)
    run_fail("hard.joint", ball_diameter=0.02, stud_diameter=0.019)


def test_piston_stroke_and_head_stays_inside():
    S = 0.1
    r0 = run("hard.piston", bore=0.04, stroke=S, extension=0.0, name="P0")
    r1 = run("hard.piston", bore=0.04, stroke=S, extension=1.0, name="P1", location=[1, 0, 0])
    for n in ("P0_Barrel", "P0_Rod", "P1_Barrel", "P1_Rod"):
        assert_solid(n)
    approx(bpy.data.objects["P0_Rod"].location.z, 0.0, 1e-9)
    approx(bpy.data.objects["P1_Rod"].location.z, S, 1e-7)
    m0, m1 = r0["metrics"], r1["metrics"]
    approx(m0["length_extended"] - m0["length_retracted"], S, 1e-9)
    approx(m1["length_current"], m0["length_retracted"] + S, 1e-9)
    bpy.context.view_layer.update()
    rod = bpy.data.objects["P1_Rod"]
    top0 = max((bpy.data.objects["P0_Rod"].matrix_world @ v.co).z for v in bpy.data.objects["P0_Rod"].data.vertices)
    top1 = max((rod.matrix_world @ v.co).z for v in rod.data.vertices)
    approx(top1 - top0, S, 1e-6)
    # piston head (radius bore/2 - clearance) must stay below the gland at full extension and above the end wall
    head = [v.z for v in verts("P1_Rod") if abs(math.hypot(v.x, v.y) - (0.02 - 0.0003)) < 1e-7]
    cavity = [v.z for v in verts("P1_Barrel") if abs(math.hypot(v.x, v.y) - 0.02) < 1e-7]
    assert max(head) + S < max(cavity) and min(head) > min(cavity), (head, cavity)
    approx(max(cavity) - (max(head) + S), m1["head_travel_free"], 1e-7)
    # rod passes the gland with clearance
    rod_r = max(math.hypot(v.x, v.y) for v in verts("P1_Rod") if abs(v.z - max(head)) < 1e-9
                and math.hypot(v.x, v.y) < 0.015)
    gland_r = min(math.hypot(v.x, v.y) for v in verts("P1_Barrel")
                  if abs(v.z - max(cavity)) < 1e-9 and math.hypot(v.x, v.y) > 1e-6)
    approx(gland_r - rod_r, 0.0003, 1e-6)
    assert shells("P0_Barrel") == 2 and shells("P0_Rod") == 2       # body + clevis eye each
    run_fail("hard.piston", bore=0.02, rod_diameter=0.02)
    run_fail("hard.piston", extension=1.5)


def test_cable_sag_length_and_anchors():
    r = run("hard.cable", points=[[0, 0, 1], [2, 0, 1]], sag=0.3, radius=0.01, sides=12, span_segments=32, name="C")
    s = assert_solid("C")
    o = bpy.data.objects["C"]
    approx(list(o.location), [0, 0, 1], 1e-9)
    approx(s["min"][2] + 1.0, 1.0 - 0.3 - 0.01, 2e-4)             # lowest point: sag + radius below the anchors
    approx(r["metrics"]["length"], 2 + 8 * 0.3 ** 2 / (3 * 2), 0.01)   # parabola arc length (approx)
    assert r["metrics"]["max_frame_step_angle"] < 0.1
    approx(r["metrics"]["end_point"], [2, 0, 1], 1e-6)
    vol = math.pi * 0.01 ** 2 * r["metrics"]["length"]
    assert abs(s["volume"] - vol) / vol < 0.05
    r = run("hard.cable", points=[[0, 0, 0], [1, 0, 0], [1, 1, 0.5]], sag=0.1, gravity=[0, 0, -2], name="C2")
    assert_solid("C2")
    assert r["metrics"]["path_points"] == 33
    run_fail("hard.cable", points=[[0, 0, 0], [0, 0, 0]])
    run_fail("hard.cable", points=[[0, 0, 0], [1, 0, 0]], gravity=[0, 0, 0])


def test_housing_wall_thickness_split_and_lid_fit():
    W, D, Hh, wall = 0.12, 0.08, 0.05, 0.003
    r = run("hard.housing", width=W, depth=D, height=Hh, wall=wall, corner_radius=0.01, edge_radius=0.004, name="E")
    sb, sl = assert_solid("E_Body"), assert_solid("E_Lid")
    m = r["metrics"]
    approx(sb["min"], [-W / 2, -D / 2, 0.0], 1e-7); approx(sl["max"], [W / 2, D / 2, Hh], 1e-7)
    # wall thickness measured by ray casting from the cavity centre outwards and from outside inwards
    body = bpy.data.objects["E_Body"]
    tree = BVHTree.FromPolygons([v.co for v in body.data.vertices], [tuple(p.vertices) for p in body.data.polygons])
    zc = 0.02
    for axis, half in ((Vector((1, 0, 0)), W / 2), (Vector((0, 1, 0)), D / 2), (Vector((-1, 0, 0)), W / 2)):
        inner, _, _, _ = tree.ray_cast(Vector((0, 0, zc)), axis)
        outer, _, _, _ = tree.ray_cast(Vector((0, 0, zc)) + axis, -axis)
        approx((outer - inner).length, wall, 1e-6)
        approx(outer.dot(axis), half, 1e-6)
    floor_in, _, _, _ = tree.ray_cast(Vector((0, 0, zc)), Vector((0, 0, -1)))
    approx(floor_in.z, wall, 1e-7)                                   # floor thickness == wall
    lid = bpy.data.objects["E_Lid"]
    ltree = BVHTree.FromPolygons([v.co for v in lid.data.vertices], [tuple(p.vertices) for p in lid.data.polygons])
    ceil_in, _, _, _ = ltree.ray_cast(Vector((0, 0, 0.045)), Vector((0, 0, 1)))
    approx(Hh - ceil_in.z, wall, 1e-7)
    # split line: seam gap and tongue/groove clearance
    zs = m["split"]
    approx(zs, 0.7 * Hh, 1e-9)
    approx(sl["min"][2] - zs, m["split_gap"], 1e-7)
    approx(sb["max"][2], zs + wall, 1e-7)                            # lip height defaults to wall
    lip_out, _, _, _ = tree.ray_cast(Vector((1, 0, zs + wall / 2)), Vector((-1, 0, 0)))
    groove, _, _, _ = ltree.ray_cast(Vector((0, 0, zs + wall / 2)), Vector((1, 0, 0)))
    approx(lip_out.x, W / 2 - wall / 2, 1e-6)
    approx(groove.x - lip_out.x, m["clearance"], 1e-6)               # lid skirt clears the tongue radially
    assert lid.parent == body
    approx(m["inner_size"], [W - 2 * wall, D - 2 * wall, Hh - 2 * wall], 1e-9)
    # no lid, no lip, sharp box
    r = run("hard.housing", width=0.1, depth=0.1, height=0.04, wall=0.004, corner_radius=0.0, lip=0.0, lid=False,
            name="Tray")
    assert [o["name"] for o in r["objects"]] == ["Tray_Body"]
    s = assert_solid("Tray_Body")
    outer_v, inner_v = 0.1 * 0.1 * 0.028, 0.092 * 0.092 * 0.024
    approx(s["volume"], outer_v - inner_v, 1e-8)
    run_fail("hard.housing", width=0.01, wall=0.006)
    run_fail("hard.housing", split=0.049)
    run_fail("hard.housing", edge_radius=0.02, corner_radius=0.01)


def test_mount_socket_flange_and_named_empty():
    r = run("hard.socket", socket="arm", kind="flange60", diameter=0.06, thickness=0.006, bolts=6, bolt_size="M4",
            location=[0.5, 0, 0.2], rotation=[math.pi / 2, 0, 0], name="Mount")
    assert_solid("Mount")
    assert shells("Mount") == 7                                   # flange + 6 bolt heads
    e = bpy.data.objects["SOCKET_arm"]
    mount = bpy.data.objects["Mount"]
    assert e.type == "EMPTY" and e.parent == mount and e["mf_socket"] == "arm" and e["mf_socket_kind"] == "flange60"
    bpy.context.view_layer.update()
    mw = e.matrix_world
    approx(list(mw.translation), [0.5, -0.006, 0.2], 1e-6)        # flange face centre, rotated +Z -> -Y
    approx(list(mw.col[2].xyz), [0, -1, 0], 1e-6)                 # +Z of the empty is the attach normal
    s = stats("Mount")
    approx(s["max"][0] - s["min"][0], 0.06, 1e-4)
    approx(s["max"][2], 0.006 + 0.003, 1e-7)                      # boss ring 0.5 t above the flange face
    bolt_top = 0.006 + 0.0028
    assert any(abs(v.z - bolt_top) < 1e-7 for v in verts("Mount"))
    approx(r["metrics"]["bolt_across_flats"], 0.007, 1e-9)
    r = run("hard.socket", socket="sq", shape="square", bolts=4, bolt_size="M3", name="Sq", parent="Mount")
    assert_solid("Sq")
    assert shells("Sq") == 6 and bpy.data.objects["Sq"].parent == mount
    bpy.context.view_layer.update()
    approx(list(bpy.data.objects["Sq"].matrix_world.translation), [0, 0, 0], 1e-6)   # world transform kept
    run_fail("hard.socket", diameter=0.02, bolt_size="M12")
    run_fail("hard.socket", shape="square", bolts=3, name="Bad")
    run_fail("hard.socket", socket="bad name!")


def test_invalid_inputs_leave_scene_unchanged():
    box("Keep")
    names, nmesh, nobj = managed(), len(bpy.data.meshes), len(bpy.data.objects)
    cases = [("hard.gear", {"teeth": 20, "bore": 1.0}), ("hard.hinge", {"leaf_thickness": 0.05}),
             ("hard.piston", {"rod_diameter": 1.0}), ("hard.housing", {"wall": 0.5}),
             ("hard.socket", {"diameter": 0.01, "bolt_size": "M24"}), ("hard.joint", {"tilt": [3, 0]}),
             ("hard.cable", {"points": [[0, 0, 0]]}), ("hard.fastener", {"points": [[0, 0, 0]], "target": "Nope"}),
             ("hard.vent", {"object": "Keep", "region": TOP, "count": 3, "frame": 5.0}),
             ("hard.recess", {"object": "Nope", "region": TOP}),
             ("hard.armor_plate", {"object": "Keep", "region": {"attribute": "missing"}}),
             ("hard.support_loops", {"object": "Keep", "angle": 3.0})]
    for op, params in cases:
        r = run_fail(op, **params)
        assert r["status"] in ("invalid", "failed"), (op, r)
        assert managed() == names and len(bpy.data.meshes) == nmesh and len(bpy.data.objects) == nobj, op
        assert len(bpy.data.objects["Keep"].data.vertices) == 8


def test_fastener_origin_is_group_center_and_bounds_are_world():
    pts = [[0.10, 0.20, 0.05], [0.30, 0.20, 0.05], [0.30, 0.40, 0.05], [0.10, 0.40, 0.05]]
    r = run("hard.fastener", type="socket_cap", size="M3", points=pts, name="Screws")
    o = bpy.data.objects["Screws"]
    bpy.context.view_layer.update()
    approx(list(o.matrix_world.translation), [0.20, 0.30, 0.05], 1e-6)          # centroid of the seats, not seat 0
    m = r["metrics"]
    approx(m["origin"], [0.20, 0.30, 0.05], 1e-6)
    assert m["origin_mode"] == "center" and m["bounds_space"] == "world"
    ws = [o.matrix_world @ v.co for v in o.data.vertices]
    wmin = [min(v[i] for v in ws) for i in range(3)]
    wmax = [max(v[i] for v in ws) for i in range(3)]
    approx(m["bounds_min"], wmin, 1e-6); approx(m["bounds_max"], wmax, 1e-6)
    head_r = m["head_diameter"] / 2 if "head_diameter" in m else (wmax[0] - 0.30)
    approx(wmin, [0.10 - head_r, 0.20 - head_r, 0.05], 1e-5)
    approx(wmax[:2], [0.30 + head_r, 0.40 + head_r], 1e-5)
    approx(m["local_bounds_min"], [wmin[i] - m["origin"][i] for i in range(3)], 2e-6)
    approx(m["local_bounds_min"][:2], [-m["local_bounds_max"][0], -m["local_bounds_max"][1]], 2e-6)   # symmetric about origin
    approx(r["objects"][0]["location"], [0.20, 0.30, 0.05], 1e-6)
    for got, want in zip(m["seats"], pts):
        approx(got["point"], want, 1e-6)
    assert shells("Screws") == 4
    assert_solid("Screws")
    # origin="first": old behaviour, same world geometry
    r2 = run("hard.fastener", type="socket_cap", size="M3", points=pts, name="ScrewsF", origin="first")
    o2 = bpy.data.objects["ScrewsF"]
    bpy.context.view_layer.update()
    approx(list(o2.matrix_world.translation), pts[0], 1e-6)
    approx(r2["metrics"]["bounds_min"], m["bounds_min"], 2e-6); approx(r2["metrics"]["bounds_max"], m["bounds_max"], 2e-6)
    # with a parented target the reported origin / bounds are still world space
    box("T", 2, 2, 1, 0.0)
    r3 = run("hard.fastener", type="rivet", size="M10", points=[[0.5, 0.5, 9.0], [-0.5, -0.5, 9.0]], target="T", name="Riv2")
    approx(r3["metrics"]["origin"], [0.0, 0.0, 1.0], 1e-6)
    approx(r3["metrics"]["bounds_max"][2], 1.006, 1e-6); approx(r3["metrics"]["bounds_min"][2], 1.0, 1e-6)
    assert run_fail("hard.fastener", points=pts, origin="middle")["status"] == "invalid"


def test_armor_plate_skips_region_islands_smaller_than_margin():
    """Backlog #14: a normal-filtered region also catches recess walls facing the same way; they must not
    make the margin 'too large' for the big plain side face."""
    box("Hull")
    run("hard.recess", object="Hull", region=TOP, margin=0.3, depth=0.005)     # walls 5 mm tall, some face +X
    r = executor.execute("hard.armor_plate", {"object": "Hull", "region": {"normal": [1, 0, 0]}, "margin": 0.01,
                                              "thickness": 0.02, "gap": 0.0, "chamfer": 0.0, "name": "Side"})
    assert r["status"] == "ok", r
    m = r["result"]["metrics"]
    assert m["region_islands"] == 2 and m["islands_skipped"] == 1, m
    assert any("skipped" in w for w in r.get("warnings", [])), r.get("warnings")
    s = assert_solid("Side")
    approx(s["min"], [1.0, -0.99, -0.99], 1e-5); approx(s["max"], [1.02, 0.99, 0.99], 1e-5)
    approx(s["volume"], 1.98 * 1.98 * 0.02, 1e-6)
    # every island too small -> still a clear failure, nothing created
    f = run_fail("hard.armor_plate", object="Hull", region={"normal": [1, 0, 0]}, margin=1.5, name="None")
    assert f["error"]["code"] == "invalid_geometry" and "None" not in bpy.data.objects



def test_recess_after_vent_on_another_face_is_order_independent():
    """Backlog #29: a vent cut into a side face adds slot walls that face +Z; the TOP normal region caught them
    and the recess failed with 'margin too large'."""
    side = {"normal": [0, 1, 0], "angle": 0.01}
    box("VR")
    run("hard.vent", object="VR", region=side, count=4, depth=0.05, direction=[1, 0, 0])
    r = executor.execute("hard.recess", {"object": "VR", "region": TOP, "margin": 0.3, "depth": 0.1})
    assert r["status"] == "ok", r
    m = r["result"]["metrics"]
    assert m["region_islands"] == 5 and m["islands_skipped"] == 4 and m["floor_faces"] == 1, m
    approx(m["floor_area"], 1.4 * 1.4, 1e-5)
    approx(m["volume_delta"], -1.4 * 1.4 * 0.1, 1e-5)
    assert any("4 of 5 region island(s)" in w for w in r["warnings"]), r["warnings"]
    a = assert_solid("VR")
    # same two edits in the other order give the same solid
    box("RV")
    r2 = executor.execute("hard.recess", {"object": "RV", "region": TOP, "margin": 0.3, "depth": 0.1})
    assert r2["status"] == "ok" and r2["result"]["metrics"]["islands_skipped"] == 0 and not r2["warnings"], r2
    # ... and here the recess wall facing +Y is caught by the side region: the vent goes into the largest island
    r3 = executor.execute("hard.vent", {"object": "RV", "region": side, "count": 4, "depth": 0.05,
                                        "direction": [1, 0, 0]})
    assert r3["status"] == "ok", r3
    assert r3["result"]["metrics"]["region_islands"] == 2 and r3["result"]["metrics"]["islands_skipped"] == 1
    assert any("2 separate islands" in w and "largest" in w for w in r3["warnings"]), r3["warnings"]
    b = assert_solid("RV")
    approx(a["volume"], b["volume"], 1e-5)
    # a region that really is too small still fails (single island and all-islands cases)
    f = run_fail("hard.recess", object="VR", region=side, margin=1.2, depth=0.01)
    assert f["status"] == "failed" and f["error"]["code"] == "invalid_geometry", f


def test_vent_reports_slot_direction_in_result_and_errors():
    """Backlog #30: the default slot direction (longest boundary edge) was never stated; size errors gave no
    hint that 'direction' was the fix."""
    box("VD", 0.2, 0.1, 0.02, 0.0)
    f = run_fail("hard.vent", object="VD", region=TOP, count=50, bar=0.01)
    msg, det = f["error"]["message"], f["error"]["details"]
    assert "Slot direction used: [" in msg and "default = longest boundary edge" in msg, msg
    assert "Pass 'direction'" in msg and "0.2 m along it" in msg and "0.1 m across it" in msg, msg
    assert abs(abs(det["slot_direction"][0]) - 1.0) < 1e-6 and det["direction_source"].startswith("default")
    approx(det["region_extent_along"], 0.2, 1e-6)
    approx(det["region_extent_across"], 0.1, 1e-6)
    # 12 slots with 8 mm bars do not fit across the 0.1 m side (default direction) but do fit across the 0.2 m one
    f = run_fail("hard.vent", object="VD", region=TOP, count=12, bar=0.008, height=0.07)
    assert "default = longest boundary edge" in f["error"]["message"]
    r = run("hard.vent", object="VD", region=TOP, count=12, bar=0.008, height=0.14, width=0.07, direction=[0, 1, 0])
    m = r["metrics"]
    assert m["slots"] == 12 and abs(abs(m["slot_direction"][1]) - 1.0) < 1e-6, m
    assert m["direction_source"].startswith("given")
    assert_solid("VD")
    # the vent rectangle error names the direction too, and says when it was the caller's
    box("VE", 0.2, 0.1, 0.02, 0.0)
    f = run_fail("hard.vent", object="VE", region=TOP, width=0.15, direction=[0, 1, 0])
    assert "given 'direction'" in f["error"]["message"] and "Pass 'direction'" not in f["error"]["message"]
    assert f["error"]["code"] == "bad_region" and len(bpy.data.objects["VE"].data.polygons) == 6
    r = run("hard.vent", object="VE", region=TOP, count=3)
    assert abs(abs(r["metrics"]["slot_direction"][0]) - 1.0) < 1e-6 and r["metrics"]["direction_source"].startswith("default")


# ------------------------------------------------------------------ backlog #46: units in the region schema
def test_region_schema_states_angle_units():
    from meshforge.core import registry
    for op in ("hard.recess", "hard.panel_lines"):
        reg = registry.get(op).describe()["params_schema"]["properties"]["region"]
        ang = reg["properties"]["angle"]
        assert "RADIANS" in ang["description"] and ang["maximum"] == math.pi and ang["default"] == 0.1
        assert "object space" in reg["properties"]["normal"]["description"]
    # the documented unit is the one applied: 0.1 rad keeps a 5 deg tilted face, 0.05 rad drops it
    box("Tilt")
    me = bpy.data.objects["Tilt"].data
    top = [v for v in me.vertices if v.co.z > 0 and v.co.x > 0]
    for v in top:
        v.co.z += 2.0 * math.tan(math.radians(5.0))
    me.update()
    assert run("hard.recess", object="Tilt", region={"normal": [0, 0, 1], "angle": 0.1}, margin=0.2,
               depth=0.05)["metrics"]["region_islands"] == 1
    box("Tilt2")
    me = bpy.data.objects["Tilt2"].data
    for v in [v for v in me.vertices if v.co.z > 0 and v.co.x > 0]:
        v.co.z += 2.0 * math.tan(math.radians(5.0))
    me.update()
    assert run_fail("hard.recess", object="Tilt2", region={"normal": [0, 0, 1], "angle": 0.05}, margin=0.2,
                    depth=0.05)["error"]["code"] == "bad_region"
