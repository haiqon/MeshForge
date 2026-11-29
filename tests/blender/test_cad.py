"""CAD module: sketch extrude, revolve with chordal tolerance, hole, pattern, fillet/chamfer, measure."""
import math

import bmesh
import bpy

from helpers import approx, run, run_fail
from meshforge.core import ids


def stats(name):
    o = bpy.data.objects[name]
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.normal_update()
    cos = [v.co.copy() for v in bm.verts]
    out = {"v": len(bm.verts), "f": len(bm.faces),
           "manifold": len(bm.edges) > 0 and all(e.is_manifold for e in bm.edges),
           "volume": bm.calc_volume(signed=True), "area": sum(f.calc_area() for f in bm.faces),
           "min": [min(c[i] for c in cos) for i in range(3)], "max": [max(c[i] for c in cos) for i in range(3)],
           "degenerate": sum(1 for f in bm.faces if f.calc_area() < 1e-12)}
    bm.free()
    return out


def snapshot_scene():
    col = bpy.data.collections.get(ids.COLLECTION)
    return {o.name: (len(o.data.vertices), len(o.data.polygons), [round(c, 6) for v in o.data.vertices for c in v.co],
                     int(o.get(ids.REV_KEY, 0))) for o in (col.all_objects if col else [])}


def poly_area(n, r):
    return 0.5 * n * r * r * math.sin(2 * math.pi / n)


def rel(a, b, tol):
    assert abs(a - b) <= tol * abs(b), f"{a} vs {b}: rel err {abs(a - b) / abs(b)} > {tol}"


# ------------------------------------------------------------------ sketch_extrude
def test_sketch_extrude_rect_with_circular_hole_volume():
    tol = 1e-5
    r = run("cad.sketch_extrude", profile={"rect": {"center": [0, 0], "size": [0.1, 0.06]}},
            holes=[{"circle": {"center": [0.02, 0.0], "radius": 0.01}}], depth=0.02, tolerance=tol, name="Plate")
    m = r["metrics"]
    s = stats("Plate")
    assert s["manifold"] and m["closed_manifold"] and s["degenerate"] == 0
    n = m["hole_points"][0]
    # chordal tolerance respected by the hole polygon
    assert 0.01 * (1 - math.cos(math.pi / n)) <= tol
    area_outer, area_hole_ideal = 0.1 * 0.06, math.pi * 0.01 ** 2
    rel(s["volume"], (area_outer - poly_area(n, 0.01)) * 0.02, 1e-6)       # exact for the tessellated profile
    rel(s["volume"], (area_outer - area_hole_ideal) * 0.02, 1e-3)          # and within 1e-3 of the ideal solid
    rel(m["volume"], s["volume"], 1e-9)
    approx(s["min"], [-0.05, -0.03, 0.0], 1e-7); approx(s["max"], [0.05, 0.03, 0.02], 1e-7)
    # all hole wall vertices are exactly on the nominal radius
    for v in bpy.data.objects["Plate"].data.vertices:
        d = math.hypot(v.co.x - 0.02, v.co.y)
        if d < 0.02:
            approx(d, 0.01, 1e-7)
    # surface area: 2 caps + outer wall + hole wall
    perim_hole = 2 * n * 0.01 * math.sin(math.pi / n)
    rel(s["area"], 2 * (area_outer - poly_area(n, 0.01)) + 0.32 * 0.02 + perim_hole * 0.02, 1e-6)


def test_sketch_extrude_far_offset_float32_volume_tolerance():
    # BACKLOG #1: 12 mm deep sketch at offset 0.9455 m; float32 vertex coords far from the origin give a
    # relative volume error of a few 1e-6, which must not trip the internal solid check.
    for plane in ("XY", "XZ", "YZ"):
        r = run("cad.sketch_extrude", profile={"rect": {"center": [0.31, -0.27], "size": [0.05, 0.03]}},
                holes=[{"circle": {"center": [0.31, -0.27], "radius": 0.006}}], depth=0.012, offset=0.9455,
                plane=plane, tolerance=1e-5, name="Far" + plane)
        m = r["metrics"]
        s = stats("Far" + plane)
        assert m["closed_manifold"] and s["manifold"] and s["degenerate"] == 0
        rel(m["volume"], m["expected_volume"], 1e-4)
        ax = {"XY": 2, "XZ": 1, "YZ": 0}[plane]
        approx(s["min"][ax], 0.9455, 1e-6); approx(s["max"][ax], 0.9575, 1e-6)
    # a really wrong solid is still rejected: the tolerance is relative, not a blanket pass
    from meshforge.ops import cad
    assert cad._volume_matches(1.00005e-6, 1.0e-6) and not cad._volume_matches(1.001e-6, 1.0e-6)
    assert cad._volume_matches(0.0, 0.0) and not cad._volume_matches(1e-12, 0.0)


def test_sketch_extrude_arcs_planes_and_winding():
    # stadium: 0.1 x 0.04 with two semicircular ends (bulge 1 = CCW half circle)
    prof = [[-0.03, -0.02], [0.03, -0.02, 1], [0.03, 0.02], [-0.03, 0.02, 1]]
    r = run("cad.sketch_extrude", profile=prof, depth=0.01, tolerance=2e-6, name="Stadium")
    s = stats("Stadium")
    ideal = (0.06 * 0.04 + math.pi * 0.02 ** 2) * 0.01
    assert s["manifold"] and 0 < ideal - s["volume"] < 1e-3 * ideal
    approx(s["max"][0], 0.05, 1e-6); approx(s["min"][0], -0.05, 1e-6)
    # every arc vertex is on the 0.02 radius and the sagitta bound holds
    n_arc = (r["metrics"]["profile_points"] - 4) // 2 + 1
    assert 0.02 * (1 - math.cos(math.pi / n_arc / 2)) <= 2e-6
    for v in bpy.data.objects["Stadium"].data.vertices:
        if abs(v.co.x) > 0.03 + 1e-9:
            approx(math.hypot(abs(v.co.x) - 0.03, v.co.y), 0.02, 1e-7)
    # clockwise input and other planes still give outward normals (positive volume) and exact depth
    cw = [[0, 0], [0, 0.2], [0.1, 0.2], [0.1, 0]]
    for plane, axis in (("XY", 2), ("XZ", 1), ("YZ", 0)):
        run("cad.sketch_extrude", profile=cw, depth=0.3, plane=plane, name=f"P{plane}", offset=0.5)
        s = stats(f"P{plane}")
        assert s["manifold"]
        rel(s["volume"], 0.1 * 0.2 * 0.3, 1e-6)
        approx([s["min"][axis], s["max"][axis]], [0.5, 0.8], 1e-6)
    approx(stats("PXZ")["max"], [0.1, 0.8, 0.2], 1e-6)
    approx(stats("PYZ")["max"], [0.8, 0.1, 0.2], 1e-6)
    run("cad.sketch_extrude", profile=cw, depth=0.3, symmetric=True, name="Sym")
    approx([stats("Sym")["min"][2], stats("Sym")["max"][2]], [-0.15, 0.15], 1e-7)
    # concave L profile with two holes
    L = [[0, 0], [0.3, 0], [0.3, 0.1], [0.1, 0.1], [0.1, 0.3], [0, 0.3]]
    r = run("cad.sketch_extrude", profile=L, depth=0.05, name="L", tolerance=1e-5,
            holes=[{"circle": {"center": [0.2, 0.05], "radius": 0.02}}, {"rect": {"center": [0.05, 0.2], "size": [0.04, 0.04]}}])
    s = stats("L")
    n = r["metrics"]["hole_points"][0]
    assert s["manifold"] and s["degenerate"] == 0
    rel(s["volume"], (0.05 - poly_area(n, 0.02) - 0.0016) * 0.05, 1e-6)


def test_sketch_extrude_invalid_inputs():
    before = (snapshot_scene(), len(bpy.data.meshes))
    sq = [[0, 0], [1, 0], [1, 1], [0, 1]]
    cases = [
        (dict(profile=[[0, 0], [1, 1], [1, 0], [0, 1]], depth=1), "self_intersection"),          # bow-tie
        (dict(profile=[[0, 0], [1, 0], [2, 0]], depth=1), "invalid_profile"),                    # zero area
        (dict(profile=[[0, 0], [1, 0]], depth=1), "invalid_profile"),
        (dict(profile=sq, depth=1, holes=[{"circle": {"center": [5, 5], "radius": 0.1}}]), "hole_outside"),
        (dict(profile=sq, depth=1, holes=[{"circle": {"center": [0.95, 0.5], "radius": 0.2}}]), "self_intersection"),
        (dict(profile=sq, depth=1, holes=[{"circle": {"center": [0.5, 0.5], "radius": 0.3}},
                                          {"circle": {"center": [0.5, 0.5], "radius": 0.1}}]), "hole_nested"),
        (dict(profile={"circle": {"center": [0, 0], "radius": -1}}, depth=1), "invalid_profile"),
        (dict(profile={"hexagon": {}}, depth=1), "invalid_profile"),
        (dict(profile={"circle": {"center": [0, 0], "radius": 100}}, depth=1, tolerance=1e-9), "tolerance_too_fine"),
    ]
    for kw, code in cases:
        e = run_fail("cad.sketch_extrude", **kw)
        assert e["status"] == "failed" and e["error"]["code"] == code, (kw, e.get("error"))
    assert run_fail("cad.sketch_extrude", profile=sq, depth=0)["status"] == "invalid"
    assert run_fail("cad.sketch_extrude", profile=sq, depth=-1)["status"] == "invalid"
    assert run_fail("cad.sketch_extrude", profile=sq, depth=1, tolerance=0)["status"] == "invalid"
    assert run_fail("cad.sketch_extrude", profile=[[0], [1, 0], [1, 1]], depth=1)["status"] == "invalid"
    assert (snapshot_scene(), len(bpy.data.meshes)) == before


# ------------------------------------------------------------------ revolve
def _measured_deviation(name, axis=2):
    """Max distance from the ideal surface of revolution to the mesh along circumferential edges
    (edge midpoints are the worst points of an inscribed polygon)."""
    o = bpy.data.objects[name]
    me = o.data
    a, b = [i for i in range(3) if i != axis]
    worst = 0.0
    n = 0
    for e in me.edges:
        p, q = me.vertices[e.vertices[0]].co, me.vertices[e.vertices[1]].co
        rp, rq = math.hypot(p[a], p[b]), math.hypot(q[a], q[b])
        if abs(rp - rq) < 1e-6 and abs(p[axis] - q[axis]) < 1e-6 and rp > 1e-6:
            mid = (p + q) / 2
            worst = max(worst, rp - math.hypot(mid[a], mid[b]))
            n += 1
    return worst, n


def test_revolve_tolerance_respected_and_volume():
    prof = [[0.2, 0.0], [0.5, 0.0], [0.5, 0.3], [0.2, 0.3]]        # ring: r 0.2..0.5, h 0.3
    for tol in (1e-2, 1e-3, 1e-4):
        name = f"R{tol}"
        r = run("cad.revolve_profile", profile=prof, tolerance=tol, name=name)
        m = r["metrics"]
        dev, n_edges = _measured_deviation(name)
        assert n_edges == 4 * m["segments"]
        assert dev <= tol * (1 + 1e-6), (tol, dev)
        assert dev > tol * 0.5 or m["segments"] <= 4, "segment count should not be wastefully high"
        approx(dev, m["max_deviation"], 1e-7)
        assert m["tolerance_respected"] and m["closed_manifold"]
        s = stats(name)
        assert s["manifold"] and s["degenerate"] == 0 and s["volume"] > 0
        ideal = math.pi * (0.5 ** 2 - 0.2 ** 2) * 0.3
        rel(m["ideal_volume"], ideal, 1e-9)
        rel(s["volume"], m["expected_mesh_volume"], 1e-5)
        step = 2 * math.pi / m["segments"]
        rel(s["volume"], ideal * math.sin(step) / step, 1e-5)
        approx(s["max"], [0.5, s["max"][1], 0.3], 1e-6)
    assert bpy.data.objects["R0.0001"].data.vertices.__len__() > bpy.data.objects["R0.01"].data.vertices.__len__()


def test_revolve_axis_poles_partial_and_arcs():
    # solid cylinder from a profile touching the axis -> poles, triangle fans, still manifold
    r = run("cad.revolve_profile", profile=[[0, 0], [0.5, 0], [0.5, 1], [0, 1]], segments=16, name="Cyl")
    s = stats("Cyl")
    assert s["manifold"] and s["v"] == 2 * 16 + 2 and s["f"] == 3 * 16
    rel(s["volume"], poly_area(16, 0.5) * 1.0, 1e-5)
    # explicit coarse segments: deviation is reported and flagged, with a warning
    assert r["metrics"]["tolerance_respected"] is False
    approx(r["metrics"]["max_deviation"], 0.5 * (1 - math.cos(math.pi / 16)), 1e-9)
    # sphere from a semicircle arc profile (bulge 1) about X
    r = run("cad.revolve_profile", profile=[[0, -1, 1], [0, 1]], tolerance=1e-3, axis="X", name="Sph")
    s = stats("Sph")
    assert s["manifold"] and r["metrics"]["closed_manifold"]
    ideal = 4 / 3 * math.pi
    assert 0 < ideal - s["volume"] < 0.01 * ideal
    for v in bpy.data.objects["Sph"].data.vertices:
        approx(v.co.length, 1.0, 1e-6)
    dev, _ = _measured_deviation("Sph", axis=0)
    assert dev <= 1e-3 * (1 + 1e-6)
    # partial revolve with caps: quarter ring
    prof = [[0.2, 0.0], [0.5, 0.0], [0.5, 0.3], [0.2, 0.3]]
    r = run("cad.revolve_profile", profile=prof, angle=math.pi / 2, tolerance=1e-4, name="Q", axis="Y")
    s = stats("Q")
    m = r["metrics"]
    assert s["manifold"] and s["volume"] > 0
    rel(s["volume"], m["expected_mesh_volume"], 1e-5)
    rel(s["volume"], math.pi / 2 * (0.5 ** 2 - 0.2 ** 2) / 2 * 0.3, 1e-3)
    approx(s["min"], [0, 0, 0], 1e-6); approx(s["max"], [0.5, 0.3, 0.5], 1e-6)
    # open profile -> surface (not closed), no volume claimed
    r = run("cad.revolve_profile", profile=[[0.5, 0], [0.5, 1]], closed=False, segments=12, name="Tube")
    assert r["metrics"]["closed_manifold"] is False and r["metrics"]["volume"] is None
    assert stats("Tube")["f"] == 12 and r["metrics"]["boundary_edges"] == 24


def _corner_normals(name):
    """{(poly index, vertex index): unit corner normal} from the evaluated shading data of the mesh."""
    me = bpy.data.objects[name].data
    cn = me.corner_normals
    return me, {(pl.index, me.loops[li].vertex_index): cn[li].vector.copy()
                for pl in me.polygons for li in pl.loop_indices}


def _shading_report(name, axis=2, eps=1e-4):
    """Classify edges of a solid of revolution/extrusion about `axis` and compare corner normals across them."""
    me, cn = _corner_normals(name)
    faces_of = {}
    for pl in me.polygons:
        for k in pl.edge_keys:
            faces_of.setdefault(k, []).append(pl.index)
    out = {"wall_smooth": 0, "wall_split": 0, "cap_smooth": 0, "cap_split": 0, "max_wall_normal_axis": 0.0}
    for (a, b), fs in faces_of.items():
        assert len(fs) == 2
        n0, n1 = (me.polygons[f].normal for f in fs)
        is_cap = [abs(abs(n[axis]) - 1.0) < 1e-5 for n in (n0, n1)]
        if all(is_cap):
            continue                                              # inside a triangulated cap
        same = all((cn[(fs[0], v)] - cn[(fs[1], v)]).length < eps for v in (a, b))
        if any(is_cap):
            out["cap_smooth" if same else "cap_split"] += 1
            for f, c in zip(fs, is_cap):                          # corners on the rim keep their own face normal
                for v in (a, b):
                    assert (cn[(f, v)] - me.polygons[f].normal).length < eps if c else abs(cn[(f, v)][axis]) < eps
        else:
            out["wall_smooth" if same else "wall_split"] += 1
            for f in fs:
                for v in (a, b):
                    out["max_wall_normal_axis"] = max(out["max_wall_normal_axis"], abs(cn[(f, v)][axis]))
    return me, out


def test_revolve_and_extrude_smooth_shading_by_angle():
    # BACKLOG #13: curved walls are smooth shaded, cap/side edges stay sharp
    r = run("cad.revolve_profile", profile=[[0, 0], [0.05, 0], [0.05, 0.1], [0, 0.1]], tolerance=1e-4, name="Cyl")
    n = r["metrics"]["segments"]
    assert 360.0 / n < 30.0 and r["metrics"]["shading"] == "smooth_by_angle" and r["metrics"]["smooth_angle_deg"] == 30.0
    me, rep = _shading_report("Cyl")
    assert all(pl.use_smooth for pl in me.polygons)
    assert rep["wall_smooth"] == n and rep["wall_split"] == 0, rep      # adjacent side corner normals are equal
    assert rep["cap_split"] == 2 * n and rep["cap_smooth"] == 0, rep    # both rims stay crisp
    assert rep["max_wall_normal_axis"] < 1e-4
    assert sum(1 for e in me.edges if e.use_edge_sharp) == 2 * n == r["metrics"]["sharp_edges"]
    # the smooth side normal at a rim vertex is exactly radial
    _, cn = _corner_normals("Cyl")
    for (f, v), nrm in cn.items():
        if abs(me.polygons[f].normal.z) < 1e-5:
            co = me.vertices[v].co
            approx([nrm.x, nrm.y, nrm.z], [co.x / 0.05, co.y / 0.05, 0.0], 1e-4)
    # geometry is untouched by the shading parameter
    flat = run("cad.revolve_profile", profile=[[0, 0], [0.05, 0], [0.05, 0.1], [0, 0.1]], tolerance=1e-4,
               smooth_angle_deg=0, name="CylFlat")
    assert flat["metrics"]["volume"] == r["metrics"]["volume"] and flat["metrics"]["shading"] == "flat"
    mf, cnf = _corner_normals("CylFlat")
    assert not any(pl.use_smooth for pl in mf.polygons)
    assert all((nrm - mf.polygons[f].normal).length < 1e-5 for (f, v), nrm in cnf.items())
    # coarse override: 60 degree steps exceed the 30 degree threshold -> walls stay faceted (honest hard edges) ...
    run("cad.revolve_profile", profile=[[0, 0], [0.05, 0], [0.05, 0.1], [0, 0.1]], segments=6, name="Hex")
    _, rep = _shading_report("Hex")
    assert rep["wall_split"] == 6 and rep["wall_smooth"] == 0, rep
    # ... unless the caller raises the angle
    run("cad.revolve_profile", profile=[[0, 0], [0.05, 0], [0.05, 0.1], [0, 0.1]], segments=6,
        smooth_angle_deg=70, name="Hex70")
    _, rep = _shading_report("Hex70")
    assert rep["wall_smooth"] == 6 and rep["cap_split"] == 12, rep
    # sketch_extrude: the curved hole wall is smooth, the 4 box corners and all cap edges stay sharp
    r = run("cad.sketch_extrude", profile={"rect": {"center": [0, 0], "size": [0.1, 0.06]}},
            holes=[{"circle": {"center": [0.02, 0.0], "radius": 0.01}}], depth=0.02, tolerance=1e-5, name="PlateS")
    k = r["metrics"]["hole_points"][0]
    me, rep = _shading_report("PlateS")
    assert rep["wall_smooth"] == k and rep["wall_split"] == 4, rep
    assert rep["cap_split"] == 2 * (k + 4) and rep["cap_smooth"] == 0, rep
    f = run_fail("cad.revolve_profile", profile=[[0, 0], [0.05, 0], [0.05, 0.1], [0, 0.1]], smooth_angle_deg=-5)
    assert f["status"] == "invalid" and "Cyl-5" not in bpy.data.objects


def test_revolve_invalid_inputs():
    before = (snapshot_scene(), len(bpy.data.meshes))
    for kw, code in ((dict(profile=[[-0.5, 0], [1, 0], [1, 1]]), "invalid_profile"),
                     (dict(profile=[[0, 0], [0, 1], [0, 2]], closed=False), "invalid_profile"),
                     (dict(profile=[[0.1, 0], [1, 1], [1, 0], [0.1, 1]]), "self_intersection"),
                     (dict(profile=[[1, 0], [2, 0], [2, 1], [1, 1]], tolerance=1e-12), "tolerance_too_fine")):
        e = run_fail("cad.revolve_profile", **kw)
        assert e["status"] == "failed" and e["error"]["code"] == code, (kw, e.get("error"))
    assert run_fail("cad.revolve_profile", profile=[[1, 0], [2, 0], [2, 1]], angle=0)["status"] == "invalid"
    assert run_fail("cad.revolve_profile", profile=[[1, 0], [2, 0], [2, 1]], axis="W")["status"] == "invalid"
    assert (snapshot_scene(), len(bpy.data.meshes)) == before


# ------------------------------------------------------------------ hole
def test_hole_through_and_blind():
    run("geometry.primitive", type="box", size=[0.1, 0.1, 0.02], name="Plate")
    r = run("cad.hole", object="Plate", position=[0.02, 0.0, 0.01], direction=[0, 0, -1], diameter=0.02, tolerance=1e-5)
    m = r["metrics"]
    n = m["segments"]
    s = stats("Plate")
    assert s["manifold"] and m["closed_manifold"] and m["through"]
    assert 0.01 * (1 - math.cos(math.pi / n)) <= 1e-5
    rel(m["removed_volume"], poly_area(n, 0.01) * 0.02, 1e-4)
    rel(s["volume"], 0.1 * 0.1 * 0.02 - poly_area(n, 0.01) * 0.02, 1e-5)
    rel(m["removed_volume"], math.pi * 0.01 ** 2 * 0.02, 2e-3)
    approx(s["min"], [-0.05, -0.05, -0.01], 1e-6); approx(s["max"], [0.05, 0.05, 0.01], 1e-6)
    # blind hole from the top, 5 mm deep, explicit segments, circumscribed fit
    v_before = s["volume"]
    r = run("cad.hole", object="Plate", position=[-0.02, 0.0, 0.01], diameter=0.01, depth=0.005, segments=24,
            fit="circumscribed")
    s = stats("Plate")
    rc = 0.005 / math.cos(math.pi / 24)
    assert s["manifold"] and not r["metrics"]["through"]
    rel(v_before - s["volume"], poly_area(24, rc) * 0.005, 1e-4)
    assert poly_area(24, rc) > math.pi * 0.005 ** 2                    # circumscribed: at least the nominal circle
    # hole bottom exists at z = 0.01 - 0.005
    zs = {round(v.co.z, 6) for v in bpy.data.objects["Plate"].data.vertices}
    assert 0.005 in zs
    # world-space hole on a moved + rotated object: sideways through X
    run("geometry.primitive", type="box", size=[0.1, 0.1, 0.1], name="Cube", location=[1, 2, 3], rotation=[0, 0, math.pi / 2])
    r = run("cad.hole", object="Cube", position=[1, 2, 3], direction=[1, 0, 0], space="world", diameter=0.04, segments=32)
    rel(r["metrics"]["removed_volume"], poly_area(32, 0.02) * 0.1, 1e-4)
    assert stats("Cube")["manifold"]
    assert len([o for o in bpy.data.objects if "cutter" in o.name]) == 0 and "mf_hole_cutter" not in bpy.data.meshes


def test_hole_invalid_inputs_no_scene_change():
    run("geometry.primitive", type="box", size=[0.1, 0.1, 0.02], name="Plate")
    me = bpy.data.meshes.new("UserMesh")
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new("UserObj", me))
    before = (snapshot_scene(), len(bpy.data.meshes), len(bpy.data.objects))
    e = run_fail("cad.hole", object="Plate", position=[5, 5, 0], diameter=0.01)
    assert e["error"]["code"] == "no_intersection" and e["rolled_back"]
    assert run_fail("cad.hole", object="UserObj", position=[0, 0, 0], diameter=0.1)["error"]["code"] == "not_managed"
    assert run_fail("cad.hole", object="Plate", position=[0, 0, 0], diameter=0.01, direction=[0, 0, 0])["status"] == "failed"
    assert run_fail("cad.hole", object="Plate", position=[0, 0, 0], diameter=0)["status"] == "invalid"
    assert run_fail("cad.hole", object="Plate", position=[0, 0, 0], diameter=0.01, depth=-1)["status"] == "invalid"
    assert run_fail("cad.hole", object="Missing", position=[0, 0, 0], diameter=0.01)["error"]["code"] == "not_found"
    assert (snapshot_scene(), len(bpy.data.meshes), len(bpy.data.objects)) == before
    assert len(bpy.data.objects["UserObj"].data.vertices) == 8


# ------------------------------------------------------------------ pattern
def test_pattern_linear_and_circular():
    run("geometry.primitive", type="box", size=[0.1, 0.1, 0.1], name="U", location=[1, 0, 0])
    r = run("cad.pattern", object="U", mode="circular", count=4, axis=[0, 0, 1], center=[0, 0, 0])
    assert len(r["objects"]) == 4 and r["metrics"]["instances"] == 4
    locs = sorted(tuple(round(c, 5) for c in bpy.data.objects[o["name"]].matrix_world.translation) for o in r["objects"])
    assert locs == sorted([(1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0)]), locs
    names = [o["name"] for o in r["objects"]]
    assert len({bpy.data.objects[n].data.name for n in names}) == 1               # linked duplicates share data
    assert len({o["uuid"] for o in r["objects"]}) == 4 and all(o["managed"] for o in r["objects"])
    approx(bpy.data.objects[names[1]].matrix_world.to_euler().z, math.pi / 2, 1e-5)
    # partial arc without rotating the instances
    run("geometry.primitive", type="box", size=[0.1, 0.1, 0.1], name="V", location=[2, 0, 0])
    r = run("cad.pattern", object="V", mode="circular", count=3, angle=math.pi, rotate_instances=False)
    locs = sorted(tuple(round(c, 5) for c in bpy.data.objects[o["name"]].matrix_world.translation) for o in r["objects"])
    assert locs == sorted([(2, 0, 0), (0, 2, 0), (-2, 0, 0)]), locs
    approx(bpy.data.objects[r["objects"][2]["name"]].matrix_world.to_euler().z, 0.0, 1e-6)
    # linear 2D joined
    run("geometry.primitive", type="box", size=[0.1, 0.1, 0.1], name="J")
    r = run("cad.pattern", object="J", mode="linear", count=3, offset=[0.2, 0, 0], count2=2, offset2=[0, 0.5, 0],
            output="joined")
    s = stats("J")
    assert len(r["objects"]) == 1 and s["v"] == 6 * 8 and s["manifold"]
    rel(s["volume"], 6 * 0.001, 1e-5)
    approx(s["min"], [-0.05, -0.05, -0.05], 1e-6); approx(s["max"], [0.45, 0.55, 0.05], 1e-6)
    # joined + weld of touching copies
    run("geometry.primitive", type="box", size=[0.1, 0.1, 0.1], name="W")
    r = run("cad.pattern", object="W", mode="linear", count=2, offset=[0.1, 0, 0], output="joined", weld_distance=1e-5)
    assert r["metrics"]["merged_vertices"] == 4 and stats("W")["v"] == 12
    before = snapshot_scene()
    assert run_fail("cad.pattern", object="W", mode="linear", count=3)["status"] == "failed"
    assert run_fail("cad.pattern", object="W", mode="linear", count=3, offset=[0, 0, 0])["status"] == "failed"
    assert run_fail("cad.pattern", object="W", mode="circular", count=3, axis=[0, 0, 0])["status"] == "failed"
    assert run_fail("cad.pattern", object="W", mode="linear", count=1, offset=[1, 0, 0])["status"] == "invalid"
    assert run_fail("cad.pattern", object="W", mode="spiral", count=3)["status"] == "invalid"
    assert snapshot_scene() == before


# ------------------------------------------------------------------ fillet / chamfer
VERTICAL = {"and": [{"sharp_edges": {"min_angle_deg": 80}},
                    {"not": {"region": {"min": [-9, -9, 0.5], "max": [9, 9, 9]}}},
                    {"not": {"region": {"min": [-9, -9, -9], "max": [9, 9, -0.5]}}}]}


def test_fillet_exact_radius():
    run("geometry.primitive", type="box", size=[2, 2, 2], name="B")
    rad, tol = 0.25, 1e-4
    r = run("cad.fillet", object="B", select=VERTICAL, radius=rad, tolerance=tol)
    m = r["metrics"]
    assert m["filleted_edges"] == 4 and m["max_deviation"] <= tol
    approx(m["setback"], rad, 1e-6); approx(m["arc_angle"], math.pi / 2, 1e-6)
    s = stats("B")
    assert s["manifold"] and s["degenerate"] == 0
    n = m["segments"]
    # every vertex in a corner zone lies on the arc of radius `rad` around the corner axis (1-rad, 1-rad)
    c = 1 - rad
    arc_verts = 0
    for v in bpy.data.objects["B"].data.vertices:
        ax, ay = abs(v.co.x), abs(v.co.y)
        assert ax <= 1 + 1e-6 and ay <= 1 + 1e-6
        if ax > c - 1e-7 and ay > c - 1e-7:
            approx(math.hypot(ax - c, ay - c), rad, 1e-5)
            arc_verts += 1
    assert arc_verts == 4 * 2 * (n + 1) and s["v"] == arc_verts
    # volume: square minus 4 corner squares plus 4 inscribed quarter-circle fans
    fan = n * 0.5 * rad * rad * math.sin(math.pi / 2 / n)
    rel(s["volume"], (4 - 4 * rad * rad + 4 * fan) * 2, 1e-5)
    rel(s["volume"], (4 - (4 - math.pi) * rad * rad) * 2, 1e-3)
    # measured chordal deviation of the arc
    step = math.pi / 2 / n
    assert rad * (1 - math.cos(step / 2)) <= tol


def test_chamfer_exact_distance():
    run("geometry.primitive", type="box", size=[2, 2, 2], name="B")
    r = run("cad.chamfer", object="B", select=VERTICAL, distance=0.3)
    assert r["metrics"]["chamfered_edges"] == 4
    s = stats("B")
    assert (s["v"], s["f"]) == (16, 10) and s["manifold"]
    rel(s["volume"], 8 - 4 * (0.3 ** 2 / 2) * 2, 1e-6)
    xs = sorted({round(abs(v.co.x), 6) for v in bpy.data.objects["B"].data.vertices})
    approx(xs, [0.7, 1.0], 1e-6)


def test_fillet_chamfer_invalid_inputs():
    run("geometry.primitive", type="box", size=[2, 2, 2], name="B")
    run("geometry.primitive", type="plane", size=[1, 1, 1], name="P")
    before = snapshot_scene()
    assert run_fail("cad.fillet", object="B", select=VERTICAL, radius=0)["status"] == "invalid"
    assert run_fail("cad.chamfer", object="B", select=VERTICAL, distance=0)["status"] == "invalid"
    assert run_fail("cad.fillet", object="B", select={"index": [99]}, radius=0.1)["error"]["code"] == "index_out_of_range"
    assert run_fail("cad.fillet", object="B", select=VERTICAL, radius=1.5)["error"]["code"] == "too_large"
    assert run_fail("cad.chamfer", object="B", select=VERTICAL, distance=2.5)["error"]["code"] == "too_large"
    assert run_fail("cad.fillet", object="P", select={"all": True}, radius=0.1)["error"]["code"] == "non_manifold_edge"
    assert run_fail("cad.fillet", object="B", select=VERTICAL, radius=0.1, tolerance=1e-12)["error"]["code"] == "tolerance_too_fine"
    assert run_fail("cad.fillet", object="Nope", select=VERTICAL, radius=0.1)["error"]["code"] == "not_found"
    assert snapshot_scene() == before
    # mixed dihedral angles are refused: wedge (prism with a 45 degree edge and 90 degree edges)
    run("cad.sketch_extrude", profile=[[0, 0], [1, 0], [0, 1]], depth=1, name="Wedge")
    e = run_fail("cad.fillet", object="Wedge", select=VERTICAL_ALL, radius=0.05)
    assert e["error"]["code"] == "mixed_angles"


VERTICAL_ALL = {"sharp_edges": {"min_angle_deg": 30}}


# ------------------------------------------------------------------ measure
def test_measure_bounds_volume_area_distance():
    run("geometry.primitive", type="box", size=[2, 1, 0.5], name="B", location=[10, 0, 0])
    m = run("cad.measure", object="B")["measurement"]
    approx(m["bounds"]["min"], [9, -0.5, -0.25], 1e-6); approx(m["bounds"]["max"], [11, 0.5, 0.25], 1e-6)
    approx(m["size"], [2, 1, 0.5], 1e-6); approx(m["center"], [10, 0, 0], 1e-6)
    approx(m["volume"], 1.0, 1e-6); approx(m["surface_area"], 2 * (2 + 1 + 0.5), 1e-6)
    assert m["closed_manifold"] and m["normals_outward"] and m["triangles"] == 12
    # world vs object space with object scale
    run("scene.transform", object="B", scale=[2, 2, 2])
    mw = run("cad.measure", object="B")["measurement"]
    mo = run("cad.measure", object="B", space="object")["measurement"]
    approx(mw["volume"], 8.0, 1e-5); approx(mo["volume"], 1.0, 1e-6); approx(mw["size"], [4, 2, 1], 1e-5)
    # evaluated (modifiers) vs base
    run("geometry.modifier", object="B", action="add", type="ARRAY", settings={"count": 2, "relative_offset_displace": [0, 0, 2]})
    approx(run("cad.measure", object="B")["measurement"]["volume"], 16.0, 1e-4)
    approx(run("cad.measure", object="B", evaluated=False)["measurement"]["volume"], 8.0, 1e-5)
    # distances
    run("geometry.primitive", type="box", size=[1, 1, 1], name="C", location=[10, 3, 4])
    d = run("cad.measure", distance={"from": "B", "to": "C"})["distance"]
    approx(d["distance"], 5.0, 1e-6); approx(d["delta"], [0, 3, 4], 1e-6)
    d = run("cad.measure", distance={"from": [0, 0, 0], "to": [1, 2, 2]})["distance"]
    approx(d["distance"], 3.0, 1e-9)
    top = {"faces_by_normal": {"direction": [0, 0, 1]}}
    d = run("cad.measure", distance={"from": {"object": "C", "select": top, "domain": "faces"}, "to": [10, 3, 0]})["distance"]
    approx(d["distance"], 4.5, 1e-6)
    # open mesh: volume flagged as not meaningful
    run("geometry.primitive", type="plane", size=[2, 2, 1], name="P")
    import meshforge.core.executor as ex
    env = ex.execute("cad.measure", {"object": "P"})
    assert env["status"] == "ok" and env["result"]["measurement"]["closed_manifold"] is False
    assert any("not a closed manifold" in w for w in env["warnings"])
    approx(env["result"]["measurement"]["surface_area"], 4.0, 1e-6)
    # measuring is read-only and works on user objects
    rev = int(bpy.data.objects["B"][ids.REV_KEY])
    run("cad.measure", object="B")
    assert int(bpy.data.objects["B"][ids.REV_KEY]) == rev
    assert run_fail("cad.measure")["status"] == "failed"
    assert run_fail("cad.measure", object="Missing")["error"]["code"] == "not_found"
    assert run_fail("cad.measure", distance={"from": [0, 0, 0]})["status"] == "failed"
    assert run_fail("cad.measure", distance={"from": [0, 0], "to": [1, 1, 1]})["status"] == "failed"



def _coincident_between(a, b, tol=1e-7):
    from mathutils.kdtree import KDTree
    oa, ob = bpy.data.objects[a], bpy.data.objects[b]
    kd = KDTree(len(oa.data.vertices))
    for v in oa.data.vertices:
        kd.insert(oa.matrix_world @ v.co, v.index)
    kd.balance()
    return sum(1 for v in ob.data.vertices if kd.find_range(ob.matrix_world @ v.co, tol))


def test_revolve_shared_ring_segment_mismatch_is_reported_and_fixable():
    """Backlog #36: two revolves sharing the r = 0.2 circle got different tolerance-derived segment counts;
    only a few vertices coincided and nothing said so."""
    from meshforge.core import executor
    outer = [[0.2, 0.0], [0.5, 0.0], [0.5, 0.3], [0.2, 0.3]]
    inner = [[0.1, 0.0], [0.2, 0.0], [0.2, 0.3], [0.1, 0.3]]
    ra = executor.execute("cad.revolve_profile", {"profile": outer, "tolerance": 1e-3, "name": "Outer"})
    assert ra["status"] == "ok" and ra["result"]["metrics"]["ring_segment_mismatch"] == [] and not ra["warnings"], ra
    na = ra["result"]["metrics"]["segments"]
    rb = executor.execute("cad.revolve_profile", {"profile": inner, "tolerance": 1e-3, "name": "Inner"})
    assert rb["status"] == "ok", rb
    nb = rb["result"]["metrics"]["segments"]
    assert nb != na, "fixture must produce different segment counts"
    bad = rb["result"]["metrics"]["ring_segment_mismatch"]
    assert len(bad) == 1 and bad[0]["object"] == "Outer" and bad[0]["other_segments"] == na and bad[0]["segments"] == nb
    approx(bad[0]["radius"], 0.2, 1e-9)
    assert any("coincides with a ring of 'Outer'" in w and f"match_segments='Outer'" in w for w in rb["warnings"]), rb["warnings"]
    shared = _coincident_between("Outer", "Inner")
    assert 0 < shared < 2 * nb, "only some ring vertices coincide (the silent defect)"
    # fix: take the neighbour's segment count -> both rings of the shared wall have identical vertices
    rc = executor.execute("cad.revolve_profile", {"profile": inner, "tolerance": 1e-3, "name": "Inner2",
                                                  "match_segments": "Outer"})
    assert rc["status"] == "ok", rc
    mc = rc["result"]["metrics"]
    assert mc["segments"] == na and mc["closed_manifold"]
    assert [b["object"] for b in mc["ring_segment_mismatch"]] == ["Inner"]          # vs the old mismatched part only
    assert not any("'Outer'" in w for w in rc["warnings"]), rc["warnings"]
    assert _coincident_between("Outer", "Inner2") == 2 * na
    # explicit equal segments behave the same; a ring that is elsewhere in space is not a shared ring
    rd = executor.execute("cad.revolve_profile", {"profile": inner, "segments": na, "name": "Far", "location": [3, 0, 0]})
    assert rd["status"] == "ok" and rd["result"]["metrics"]["ring_segment_mismatch"] == [], rd
    re_ = executor.execute("cad.revolve_profile", {"profile": inner, "tolerance": 1e-3, "name": "Far2",
                                                   "location": [0, 0, 5]})
    assert re_["status"] == "ok" and re_["result"]["metrics"]["ring_segment_mismatch"] == [], re_
    # a moved neighbour is compared where it is now
    bpy.data.objects["Outer"].location = (0, 0, 5)
    bpy.context.view_layer.update()
    rf = executor.execute("cad.revolve_profile", {"profile": inner, "tolerance": 1e-3, "name": "Far3",
                                                  "location": [0, 0, 5]})
    assert [b["object"] for b in rf["result"]["metrics"]["ring_segment_mismatch"]] == ["Outer"], rf
    # invalid uses
    n_obj = len(bpy.data.objects)
    e = run_fail("cad.revolve_profile", profile=inner, segments=12, match_segments="Outer")
    assert e["error"]["code"] == "invalid_params", e
    e = run_fail("cad.revolve_profile", profile=inner, match_segments="Outer", angle=3.0)
    assert e["error"]["code"] == "invalid_params" and "angles must be equal" in e["error"]["message"], e
    run("cad.sketch_extrude", profile={"rect": {"center": [0, 0], "size": [0.1, 0.06]}}, depth=0.02, name="Plate")
    e = run_fail("cad.revolve_profile", profile=inner, match_segments="Plate")
    assert e["error"]["code"] == "not_a_revolve", e
    assert len(bpy.data.objects) == n_obj + 1
