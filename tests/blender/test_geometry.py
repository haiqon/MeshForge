"""Geometry module: primitives, selectors, bmesh edits, booleans, modifier lifecycle. Numeric assertions only."""
import math

import bmesh
import bpy

from helpers import approx, run, run_fail
from meshforge.core import ids

TOP = {"faces_by_normal": {"direction": [0, 0, 1], "max_angle_deg": 1}}


def stats(name, evaluated=False):
    o = bpy.data.objects[name]
    bm = bmesh.new()
    if evaluated:
        bpy.context.view_layer.update()
        bm.from_object(o, bpy.context.evaluated_depsgraph_get())
    else:
        bm.from_mesh(o.data)
    bm.normal_update()
    cos = [v.co.copy() for v in bm.verts]
    out = {"v": len(bm.verts), "e": len(bm.edges), "f": len(bm.faces),
           "manifold": all(e.is_manifold for e in bm.edges) and len(bm.edges) > 0,
           "volume": bm.calc_volume(signed=True),
           "area": sum(f.calc_area() for f in bm.faces),
           "min": [min(c[i] for c in cos) for i in range(3)], "max": [max(c[i] for c in cos) for i in range(3)],
           "degenerate": sum(1 for f in bm.faces if f.calc_area() < 1e-10)}
    bm.free()
    return out


def snapshot_scene():
    col = bpy.data.collections.get(ids.COLLECTION)
    out = {}
    for o in (col.all_objects if col else []):
        out[o.name] = (len(o.data.vertices), len(o.data.polygons), [m.name for m in o.modifiers],
                       [round(c, 6) for v in o.data.vertices for c in v.co], int(o.get(ids.REV_KEY, 0)))
    return out


def box(name="B", size=(2, 2, 2)):
    return run("geometry.primitive", type="box", size=list(size), name=name)


# ------------------------------------------------------------------ primitives
def test_primitives_counts_and_bounds():
    r = box("B", (2, 1, 0.5))
    assert r["metrics"]["vertices"] == 8 and r["metrics"]["faces"] == 6 and r["metrics"]["non_manifold_edges"] == 0
    s = stats("B")
    approx(s["min"], [-1, -0.5, -0.25]); approx(s["max"], [1, 0.5, 0.25]); approx(s["volume"], 1.0, 1e-6)
    run("geometry.primitive", type="cylinder", radius=0.5, depth=2, segments=24, name="Cy")
    s = stats("Cy")
    assert (s["v"], s["f"]) == (48, 26) and s["manifold"]
    approx(s["min"][2], -1); approx(s["max"][2], 1); approx(s["max"][0], 0.5, 1e-5)
    approx(s["volume"], 0.5 * 24 * 0.25 * math.sin(2 * math.pi / 24) * 2, 1e-5)
    run("geometry.primitive", type="cone", radius=1, radius_top=0, depth=1, segments=16, name="Co")
    s = stats("Co")
    assert s["manifold"] and s["f"] == 17 and s["degenerate"] == 0, s
    run("geometry.primitive", type="uv_sphere", radius=1.5, segments=16, rings=8, name="S")
    s = stats("S")
    assert s["v"] == 16 * 7 + 2 and s["f"] == 16 * 8 and s["manifold"]
    approx(s["max"][2], 1.5, 1e-5); approx(s["min"][2], -1.5, 1e-5)
    run("geometry.primitive", type="ico_sphere", radius=1, subdivisions=2, name="I")
    s = stats("I")
    assert (s["v"], s["f"]) == (42, 80) and s["manifold"] and s["volume"] > 0
    run("geometry.primitive", type="torus", radius=1, minor_radius=0.25, segments=24, rings=12, name="T")
    s = stats("T")
    assert (s["v"], s["f"]) == (288, 288) and s["manifold"] and s["volume"] > 0
    approx(s["max"][0], 1.25, 1e-5); approx(s["max"][2], 0.25, 1e-5)
    run("geometry.primitive", type="plane", size=[2, 4, 1], name="P")
    s = stats("P")
    assert (s["v"], s["f"]) == (4, 1); approx(s["area"], 8.0); approx(s["max"], [1, 2, 0])
    run("geometry.primitive", type="grid", size=[2, 2, 1], cells=[4, 3], name="G", location=[1, 2, 3])
    s = stats("G")
    assert (s["v"], s["f"]) == (20, 12); approx(s["area"], 4.0)
    approx(list(bpy.data.objects["G"].location), [1, 2, 3])
    for n in ("B", "Cy", "S", "T"):
        assert ids.is_managed(bpy.data.objects[n])
    r = run("geometry.primitive", kind="cube", size=0.5, name="K")      # 'kind' alias, scalar size
    approx(stats("K")["max"], [0.25, 0.25, 0.25])


def test_primitive_invalid_inputs():
    before = snapshot_scene()
    assert run_fail("geometry.primitive", type="hexagon")["status"] == "invalid"
    assert run_fail("geometry.primitive")["status"] == "failed"
    assert run_fail("geometry.primitive", type="box", kind="box")["status"] == "failed"
    assert run_fail("geometry.primitive", type="box", size=[1, 0, 1])["status"] == "failed"
    assert run_fail("geometry.primitive", type="cylinder", radius=-1)["status"] == "invalid"
    assert run_fail("geometry.primitive", type="torus", radius=0.1, minor_radius=0.5)["status"] == "failed"
    assert snapshot_scene() == before and len(bpy.data.meshes) == 0


def test_mesh_from_data_and_validation():
    v = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]]
    f = [[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]]
    r = run("geometry.mesh_from_data", vertices=v, faces=f, name="M")
    assert r["metrics"]["non_manifold_edges"] == 0
    approx(stats("M")["volume"], 1.0, 1e-6)
    n_mesh = len(bpy.data.meshes)
    before = snapshot_scene()
    e = run_fail("geometry.mesh_from_data", vertices=v, faces=[[0, 1, 99]])
    assert e["error"]["code"] == "index_out_of_range"
    assert run_fail("geometry.mesh_from_data", vertices=v, faces=[[0, 1, 1]] + f)["error"]["code"] == "degenerate_face"
    col = [[0, 0, 0], [1, 0, 0], [2, 0, 0]]
    assert run_fail("geometry.mesh_from_data", vertices=col, faces=[[0, 1, 2]])["error"]["code"] == "degenerate_face"
    assert run_fail("geometry.mesh_from_data", vertices=v, faces=f + [[1, 2, 3, 0]])["error"]["code"] == "duplicate_face"
    assert run_fail("geometry.mesh_from_data", vertices=v, faces=f[:1])["error"]["code"] == "loose_vertices"
    assert run_fail("geometry.mesh_from_data", vertices=v, faces=[[0, -1, 2]])["status"] == "invalid"
    assert run_fail("geometry.mesh_from_data", vertices=[[0, 0, float("nan")]] * 3, faces=[[0, 1, 2]])["status"] == "invalid"
    assert snapshot_scene() == before and len(bpy.data.meshes) == n_mesh


# ------------------------------------------------------------------ selectors
def test_selectors_normal_region_combinators():
    box()
    q = run("geometry.query", object="B", select=TOP, include_indices=True)["selection"]
    assert q["count"] == 1 and q["total"] == 6 and q["indices_stable"] is False
    approx(q["area"], 4.0); approx(q["centroid"], [0, 0, 1]); approx(q["bounds"]["min"], [-1, -1, 1])
    approx(q["average_normal"], [0, 0, 1])
    q = run("geometry.query", object="B", domain="verts",
            select={"region": {"min": [-2, -2, 0.5], "max": [2, 2, 2]}})["selection"]
    assert q["count"] == 4
    q = run("geometry.query", object="B", domain="faces",
            select={"region": {"min": [-2, -2, 0.5], "max": [2, 2, 2]}})["selection"]
    assert q["count"] == 1
    q = run("geometry.query", object="B", domain="faces",
            select={"region": {"min": [0.5, -2, -2], "max": [2, 2, 2], "mode": "center"}})["selection"]
    assert q["count"] == 1
    q = run("geometry.query", object="B", select={"not": TOP})["selection"]
    assert q["count"] == 5
    side = {"faces_by_normal": {"direction": [1, 0, 0]}}
    assert run("geometry.query", object="B", select={"or": [TOP, side]})["selection"]["count"] == 2
    assert run("geometry.query", object="B", select={"and": [TOP, side]})["selection"]["count"] == 0
    assert run("geometry.query", object="B", select={"faces_by_normal": {"direction": [0, 0, 1], "max_angle_deg": 91}}
               )["selection"]["count"] == 5
    q = run("geometry.query", object="B", domain="edges", select={"sharp_edges": {"min_angle_deg": 80}})["selection"]
    assert q["count"] == 12; approx(q["length"], 24.0)
    assert run("geometry.query", object="B", domain="edges", select={"boundary": True})["selection"]["count"] == 0
    # edges of the top face via face->edge conversion; verts via and
    assert run("geometry.query", object="B", domain="edges", select=TOP)["selection"]["count"] == 4
    assert run("geometry.query", object="B", domain="verts", select={"and": [TOP, side]})["selection"]["count"] == 2
    q = run("geometry.query", object="B", domain="verts", select={"index": [0, 1]})["selection"]
    assert q["count"] == 2
    # world space region: move object, object-space answer unchanged, world-space follows
    run("scene.transform", object="B", location=[10, 0, 0])
    reg = {"min": [8, -2, 0.5], "max": [12, 2, 2]}
    assert run("geometry.query", object="B", domain="verts", select={"region": dict(reg, space="world")})["selection"]["count"] == 4
    assert run("geometry.query", object="B", domain="verts", select={"region": reg})["selection"]["count"] == 0
    q = run("geometry.query", object="B", select=TOP, space="world")["selection"]
    approx(q["centroid"], [10, 0, 1])


def test_selector_errors_and_revision():
    r = box()
    rev = r["objects"][0]["revision"]
    before = snapshot_scene()
    assert run_fail("geometry.query", object="B", select={"index": [6]})["error"]["code"] == "index_out_of_range"
    assert run_fail("geometry.query", object="B", select={"bogus": 1})["error"]["code"] == "invalid_selector"
    assert run_fail("geometry.query", object="B", select={"all": True, "boundary": True})["error"]["code"] == "invalid_selector"
    assert run_fail("geometry.query", object="B", select={"faces_by_normal": {"direction": [0, 0, 0]}})["error"]["code"] == "invalid_selector"
    assert run_fail("geometry.query", object="B", select={"attribute": "nope"})["error"]["code"] == "attribute_not_found"
    assert run_fail("geometry.extrude", object="B", select={"index": [17]}, distance=1)["error"]["code"] == "index_out_of_range"
    assert run_fail("geometry.extrude", object="B", select={"and": [TOP, {"faces_by_normal": {"direction": [1, 0, 0]}}]},
                    distance=1)["error"]["code"] == "empty_selection"
    assert run_fail("geometry.extrude", object="B", select=TOP, distance=1, expected_revision=rev + 5)["error"]["code"] == "revision_conflict"
    assert run_fail("geometry.extrude", object="Nope", select=TOP, distance=1)["error"]["code"] == "not_found"
    assert snapshot_scene() == before
    run("geometry.extrude", object="B", select=TOP, distance=1, expected_revision=rev)
    assert int(bpy.data.objects["B"][ids.REV_KEY]) == rev + 1


def test_store_selection_attribute_survives_edit():
    box()
    r = run("geometry.store_selection", object="B", select=TOP, name="top")
    assert r["metrics"]["stored"] == 1
    assert run("geometry.query", object="B", select={"attribute": "top"})["selection"]["count"] == 1
    run("geometry.subdivide", object="B", cuts=1)   # renumbers faces; attribute follows the subdivided top
    q = run("geometry.query", object="B", select={"attribute": "top"})["selection"]
    assert q["count"] == 4, q
    approx(q["area"], 4.0); approx(q["centroid"], [0, 0, 1])
    assert run_fail("geometry.store_selection", object="B", select=TOP, name="position")["status"] == "failed"


# ------------------------------------------------------------------ edits
def test_extrude_changes_bounds_by_distance():
    box()
    r = run("geometry.extrude", object="B", select=TOP, distance=0.5)
    s = stats("B")
    approx(s["max"][2], 1.5); approx(s["min"][2], -1.0)
    assert (s["v"], s["f"]) == (12, 10) and s["manifold"], s
    approx(s["volume"], 8 + 4 * 0.5, 1e-5)
    assert r["metrics"]["extruded_faces"] == 1
    run("geometry.extrude", object="B", select={"faces_by_normal": {"direction": [1, 0, 0]}}, distance=0.25,
        direction=[2, 0, 0])
    s = stats("B")
    approx(s["max"][0], 1.25)
    assert s["manifold"] and s["volume"] > 10
    before = snapshot_scene()
    assert run_fail("geometry.extrude", object="B", select=TOP, distance=0)["status"] == "failed"
    assert snapshot_scene() == before


def test_extrude_individual():
    run("geometry.primitive", type="grid", size=[2, 2, 1], cells=[2, 2], name="G")
    run("geometry.extrude", object="G", select={"all": True}, distance=0.3, individual=True)
    s = stats("G")
    assert s["f"] == 4 + 16 and s["v"] == 9 + 16, s
    approx(s["max"][2], 0.3)


def test_inset_counts():
    box()
    run("geometry.inset", object="B", select=TOP, thickness=0.25)
    s = stats("B")
    assert (s["v"], s["f"]) == (12, 10) and s["manifold"]
    q = run("geometry.query", object="B", select={"and": [TOP, {"region": {"min": [-0.76, -0.76, 0.9], "max": [0.76, 0.76, 1.1]}}]})
    assert q["selection"]["count"] == 1
    approx(q["selection"]["area"], 1.5 * 1.5, 1e-5)
    approx(s["volume"], 8.0, 1e-5)
    run("geometry.inset", object="B", select={"all": True}, thickness=0.05, individual=True)
    assert stats("B")["f"] == 10 + 10 * 4
    before = snapshot_scene()
    assert run_fail("geometry.inset", object="B", select=TOP, thickness=0)["status"] == "invalid"
    assert snapshot_scene() == before


def test_bevel_counts_volume_and_modifier():
    box()
    r = run("geometry.bevel", object="B", width=0.2, segments=1)   # all 12 sharp edges chamfered
    assert r["metrics"]["beveled_edges"] == 12
    s = stats("B")
    assert (s["v"], s["f"]) == (24, 26) and s["manifold"], s
    assert 8 - 12 * (0.2 ** 2 / 2) * 2 < s["volume"] < 8
    box("C")
    vertical = {"and": [{"sharp_edges": {"min_angle_deg": 80}},
                        {"not": {"region": {"min": [-2, -2, 0.5], "max": [2, 2, 2]}}},
                        {"not": {"region": {"min": [-2, -2, -2], "max": [2, 2, -0.5]}}}]}
    assert run("geometry.query", object="C", domain="edges", select=vertical)["selection"]["count"] == 4
    run("geometry.bevel", object="C", select=vertical, width=0.3, segments=1)
    s = stats("C")
    assert (s["v"], s["f"]) == (16, 10) and s["manifold"]
    approx(s["volume"], 8 - 4 * (0.3 ** 2 / 2) * 2, 1e-5)        # 4 exact chamfer prisms removed
    box("C4")
    run("geometry.bevel", object="C4", select=vertical, width=0.3, segments=4)
    s = stats("C4")
    assert s["v"] == 8 * 5 and s["manifold"]
    assert 8 - 4 * (0.3 ** 2 / 2) * 2 < s["volume"] < 8 - (4 - math.pi) * 0.3 ** 2 * 2 + 1e-9
    # non-destructive modifier
    box("D")
    run("geometry.bevel", object="D", width=0.1, segments=2, mode="modifier", sharp_angle_deg=40, harden_normals=True)
    m = bpy.data.objects["D"].modifiers["MF_Bevel"]
    assert m.type == "BEVEL" and m.limit_method == "ANGLE" and m.harden_normals and m.segments == 2
    approx(m.angle_limit, math.radians(40), 1e-6); approx(m.width, 0.1, 1e-7)
    assert stats("D")["v"] == 8 and stats("D", evaluated=True)["v"] > 8
    # weight-limited modifier from a selector: only the 4 top edges get beveled
    box("E")
    r = run("geometry.bevel", object="E", select=TOP, width=0.1, mode="modifier")
    assert r["metrics"]["weighted_edges"] == 4 and r["metrics"]["limit_method"] == "WEIGHT"
    se = stats("E", evaluated=True)
    assert se["v"] == 12 and se["manifold"], se
    before = snapshot_scene()
    assert run_fail("geometry.bevel", object="B", width=0)["status"] == "invalid"
    assert run_fail("geometry.bevel", object="B", width=0.1, segments=0)["status"] == "invalid"
    assert snapshot_scene() == before


def test_bridge_two_loops():
    v = []
    for z in (0.0, 1.0):
        v += [[-1, -1, z], [1, -1, z], [1, 1, z], [-1, 1, z]]
    run("geometry.mesh_from_data", vertices=v, faces=[[0, 3, 2, 1], [4, 5, 6, 7]], name="Br")
    r = run("geometry.bridge", object="Br", select={"boundary": True})
    assert r["metrics"]["bridge_faces"] == 4
    s = stats("Br")
    assert s["manifold"] and s["f"] == 6
    approx(abs(s["volume"]), 4.0, 1e-5)
    assert run_fail("geometry.bridge", object="Br", select={"all": True})["status"] == "failed"
    assert stats("Br")["f"] == 6


def test_bisect_clear_and_fill():
    box()
    r = run("geometry.bisect", object="B", plane_point=[0, 0, 0.5], plane_normal=[0, 0, 1], clear_outer=True, fill=True)
    s = stats("B")
    approx(s["max"][2], 0.5); approx(s["min"][2], -1)
    assert s["manifold"], s
    approx(s["volume"], 6.0, 1e-5)
    assert r["metrics"]["cut_edges"] == 4 and r["metrics"]["cap_faces"] >= 1
    run("geometry.bisect", object="B", plane_point=[0.25, 0, 0], plane_normal=[1, 0, 0])   # cut only
    s2 = stats("B")
    assert s2["v"] == 12 and s2["manifold"]
    approx(s2["volume"], 6.0, 1e-5)
    run("geometry.bisect", object="B", plane_point=[0.25, 0, 0], plane_normal=[1, 0, 0], clear_inner=True, fill=True)
    s3 = stats("B")
    approx(s3["min"][0], 0.25); approx(s3["volume"], 0.75 * 2 * 1.5, 1e-5)
    assert s3["manifold"]
    before = snapshot_scene()
    assert run_fail("geometry.bisect", object="B", plane_point=[0, 0, 9], plane_normal=[0, 0, 1])["error"]["code"] == "no_intersection"
    assert run_fail("geometry.bisect", object="B", plane_point=[0, 0, 0], plane_normal=[0, 0, 0])["status"] == "failed"
    assert run_fail("geometry.bisect", object="B", plane_point=[0, 0, 0], plane_normal=[0, 0, 1], fill=True)["status"] == "failed"
    assert snapshot_scene() == before


def test_mirror_modifier_and_apply():
    run("geometry.primitive", type="box", size=[1, 1, 1], name="H")
    run("geometry.transform_elements", object="H", select={"all": True}, translate=[0.5, 0, 0])  # x in [0,1]
    r = run("geometry.mirror", object="H", axis=["x"], merge_threshold=0.001)
    assert r["metrics"]["modifier"] == "MF_Mirror" and stats("H")["v"] == 8
    se = stats("H", evaluated=True)
    assert se["v"] == 12, se
    approx(se["min"][0], -1.0); approx(se["max"][0], 1.0)
    run("geometry.mirror", object="H", axis=["x"], merge_threshold=0.001, apply=True)
    assert len(bpy.data.objects["H"].modifiers) == 0
    s = stats("H")
    assert s["v"] == 12
    approx(s["min"][0], -1.0); approx(s["max"][0], 1.0)
    # two axes, no merge: 4x vertices
    run("geometry.primitive", type="box", size=[1, 1, 1], name="Q")
    run("geometry.transform_elements", object="Q", select={"all": True}, translate=[2, 2, 0])
    run("geometry.mirror", object="Q", axis=["x", "y"], merge_threshold=0, apply=True)
    s = stats("Q")
    assert s["v"] == 32
    approx(s["min"], [-2.5, -2.5, -0.5]); approx(s["volume"], 4.0, 1e-5)


def test_subdivide_and_loop_cut():
    box()
    run("geometry.subdivide", object="B", cuts=1)
    s = stats("B")
    assert (s["v"], s["f"]) == (26, 24) and s["manifold"]
    box("L")
    q = run("geometry.query", object="L", domain="edges", include_indices=True,
            select={"region": {"min": [0.9, 0.9, -1.1], "max": [1.1, 1.1, 1.1]}})["selection"]
    assert q["count"] == 1      # one vertical edge
    r = run("geometry.loop_cut", object="L", select={"index": q["indices"]}, cuts=2)
    assert r["metrics"]["ring_edges"] == 4
    s = stats("L")
    assert (s["v"], s["f"]) == (16, 14) and s["manifold"], s
    zs = sorted({round(v.co.z, 5) for v in bpy.data.objects["L"].data.vertices})
    approx(zs, [-1, -1 / 3, 1 / 3, 1], 1e-4)
    approx(s["volume"], 8.0, 1e-5)


def test_dissolve_modes():
    box()
    run("geometry.subdivide", object="B", cuts=2)
    assert stats("B")["f"] == 54
    r = run("geometry.dissolve", object="B", mode="limited", angle_deg=1.0)
    s = stats("B")
    assert (s["v"], s["f"]) == (8, 6) and s["manifold"], s
    assert r["metrics"]["removed_faces"] == 48
    approx(s["volume"], 8.0, 1e-5)
    # dissolve an inserted loop by edges
    box("L")
    run("geometry.loop_cut", object="L", select={"region": {"min": [0.9, 0.9, -1.1], "max": [1.1, 1.1, 1.1]}}, cuts=1)
    assert stats("L")["v"] == 12
    mid = {"region": {"min": [-2, -2, -0.01], "max": [2, 2, 0.01]}}
    run("geometry.dissolve", object="L", mode="edges", select=mid)
    s = stats("L")
    assert (s["v"], s["f"]) == (8, 6), s
    # dissolve faces: merge two adjacent faces of a grid
    run("geometry.primitive", type="grid", size=[2, 1, 1], cells=[2, 1], name="G")
    run("geometry.dissolve", object="G", mode="faces", select={"all": True})
    assert stats("G")["f"] == 1 and stats("G")["v"] == 4
    before = snapshot_scene()
    assert run_fail("geometry.dissolve", object="L", mode="verts")["status"] == "failed"
    assert run_fail("geometry.dissolve", object="L", mode="melt", select={"all": True})["status"] == "invalid"
    assert snapshot_scene() == before


def test_weld_removes_duplicates():
    # two unit quads sharing an edge but with duplicated vertices
    v = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [1, 0, 0], [2, 0, 0], [2, 1, 0], [1, 1, 0.00001]]
    run("geometry.mesh_from_data", vertices=v, faces=[[0, 1, 2, 3], [4, 5, 6, 7]], name="W")
    assert stats("W")["v"] == 8 and stats("W")["e"] == 8
    r = run("geometry.weld", object="W", distance=0.001)
    assert r["metrics"]["merged_vertices"] == 2
    s = stats("W")
    assert (s["v"], s["e"], s["f"]) == (6, 7, 2)
    r = run("geometry.weld", object="W", distance=0.001)
    assert r["metrics"]["merged_vertices"] == 0
    before = snapshot_scene()
    assert run_fail("geometry.weld", object="W", distance=0)["status"] == "invalid"
    assert snapshot_scene() == before


def test_split_and_separate_and_join():
    box()
    r = run("geometry.split", object="B", select=TOP)
    assert r["metrics"]["new_vertices"] == 4 and r["metrics"]["boundary_edges"] == 8
    r = run("geometry.separate", object="B")
    assert r["metrics"]["parts"] == 2 and len(r["objects"]) == 2
    names = [o["name"] for o in r["objects"]]
    assert stats(names[0])["f"] == 5 and stats(names[1])["f"] == 1
    assert run_fail("geometry.separate", object=names[1])["error"]["code"] == "nothing_to_separate"
    run("scene.transform", object=names[1], location=[0, 0, 1])     # lift lid by 1
    r = run("geometry.join", objects=names, weld_distance=0.0)
    assert names[1] not in bpy.data.objects and len(r["objects"]) == 1
    s = stats(names[0])
    assert s["f"] == 6 and s["v"] == 12
    approx(s["max"][2], 2.0)
    # edge split: every edge of a cube -> 24 verts
    box("C")
    run("geometry.split", object="C", select={"all": True}, mode="edges")
    assert stats("C")["v"] == 24
    run("geometry.weld", object="C", distance=1e-5)
    assert stats("C")["v"] == 8 and stats("C")["manifold"]
    before = snapshot_scene()
    assert run_fail("geometry.join", objects=["C", "C"])["status"] == "failed"
    assert run_fail("geometry.join", objects=["C"])["status"] == "invalid"
    assert snapshot_scene() == before


def test_join_respects_world_transforms():
    box("A", (1, 1, 1))
    run("geometry.primitive", type="box", size=[1, 1, 1], name="Bx", location=[3, 0, 0], rotation=[0, 0, math.pi / 2])
    run("scene.transform", object="Bx", scale=[2, 1, 1])
    run("geometry.join", objects=["A", "Bx"])
    s = stats("A")
    assert s["v"] == 16
    approx(s["max"], [3.5, 1.0, 0.5], 1e-5); approx(s["volume"], 3.0, 1e-5)


def test_grid_fill_closed_loop():
    run("geometry.primitive", type="cylinder", radius=1, depth=1, segments=16, cap_ends=False, name="Tube")
    top_loop = {"and": [{"boundary": True}, {"region": {"min": [-2, -2, 0.4], "max": [2, 2, 0.6]}}]}
    assert run("geometry.query", object="Tube", domain="edges", select=top_loop)["selection"]["count"] == 16
    r = run("geometry.grid_fill", object="Tube", select=top_loop, span=4)
    assert r["metrics"]["fill_faces"] == 16, r["metrics"]
    s = stats("Tube")
    assert s["v"] == 32 + 9 and r["metrics"]["boundary_edges"] == 16
    q = run("geometry.query", object="Tube", select={"region": {"min": [-2, -2, 0.4], "max": [2, 2, 0.6]}})["selection"]
    approx(q["area"], 0.5 * 16 * math.sin(2 * math.pi / 16), 1e-4)
    assert run_fail("geometry.grid_fill", object="Tube", select={"index": [0]})["status"] == "failed"


def test_solidify():
    run("geometry.primitive", type="plane", size=[2, 2, 1], name="P")
    run("geometry.solidify", object="P", thickness=0.1)
    s = stats("P")
    assert (s["v"], s["f"]) == (8, 6) and s["manifold"]
    approx(abs(s["volume"]), 0.4, 1e-5)
    approx(s["max"][2] - s["min"][2], 0.1, 1e-6)
    run("geometry.primitive", type="plane", size=[2, 2, 1], name="P2")
    r = run("geometry.solidify", object="P2", thickness=0.2, apply=False, offset=0)
    assert stats("P2")["v"] == 4 and r["metrics"]["modifier"] == "MF_Solidify"
    se = stats("P2", evaluated=True)
    approx([se["min"][2], se["max"][2]], [-0.1, 0.1], 1e-6)
    assert run_fail("geometry.solidify", object="P2", thickness=0)["status"] == "invalid"


def test_boolean_difference_box_minus_cylinder():
    box()
    seg = 32
    run("geometry.primitive", type="cylinder", radius=0.5, depth=4, segments=seg, name="Cut")
    r = run("geometry.boolean", object="B", cutter="Cut", operation="difference", cutter_action="delete")
    assert "Cut" not in bpy.data.objects and len(bpy.data.objects["B"].modifiers) == 0
    s = stats("B")
    assert s["manifold"] and r["metrics"]["non_manifold_edges"] == 0, s
    poly_area = 0.5 * seg * 0.25 * math.sin(2 * math.pi / seg)
    approx(s["volume"], 8 - poly_area * 2, 1e-4)
    assert abs(s["volume"] - (8 - math.pi * 0.25 * 2)) < 0.02     # within tessellation error of the ideal cylinder
    approx(s["min"], [-1, -1, -1]); approx(s["max"], [1, 1, 1])


def test_boolean_union_intersect_modifier_and_errors():
    box("A")
    run("geometry.primitive", type="box", size=[2, 2, 2], name="C", location=[1, 0, 0])
    r = run("geometry.boolean", object="A", cutter="C", operation="union", apply=False, cutter_action="hide")
    assert stats("A")["v"] == 8 and r["metrics"]["modifier"] == "MF_Boolean"
    se = stats("A", evaluated=True)
    approx(se["volume"], 12.0, 1e-4)
    assert se["manifold"]
    run("geometry.modifier", object="A", action="configure", name="MF_Boolean", settings={"operation": "INTERSECT"})
    run("geometry.modifier", object="A", action="apply", name="MF_Boolean")
    s = stats("A")
    approx(s["volume"], 4.0, 1e-4); approx(s["min"][0], 0.0, 1e-5)
    assert s["manifold"] and "C" in bpy.data.objects
    before = snapshot_scene()
    assert run_fail("geometry.boolean", object="A", cutter="A")["status"] == "failed"
    assert run_fail("geometry.boolean", object="A", cutter="C", operation="xor")["status"] == "invalid"
    assert run_fail("geometry.boolean", object="A", cutter="C", apply=False, cutter_action="delete")["status"] == "failed"
    assert snapshot_scene() == before
    # disjoint intersect -> empty result -> rolled back
    run("scene.transform", object="C", location=[50, 0, 0])
    before = snapshot_scene()
    e = run_fail("geometry.boolean", object="A", cutter="C", operation="intersect")
    assert e["error"]["code"] == "no_result" and e["rolled_back"]
    assert snapshot_scene() == before


def test_non_managed_object_is_rejected_everywhere():
    me = bpy.data.meshes.new("UserMesh")
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0); bm.to_mesh(me); bm.free()
    user = bpy.data.objects.new("UserObj", me)
    bpy.context.scene.collection.objects.link(user)
    box()
    for op, kw in (("geometry.extrude", {"select": TOP, "distance": 1}), ("geometry.bevel", {"width": 0.1}),
                   ("geometry.weld", {}), ("geometry.subdivide", {}), ("geometry.set_shading", {"mode": "smooth"}),
                   ("geometry.modifier", {"action": "add", "type": "SUBSURF"}),
                   ("geometry.mirror", {}), ("geometry.apply_transform", {}),
                   ("geometry.solidify", {"thickness": 0.1})):
        e = run_fail(op, object="UserObj", **kw)
        assert e["error"]["code"] == "not_managed", (op, e)
    assert run_fail("geometry.boolean", object="B", cutter="UserObj")["error"]["code"] == "not_managed"
    assert run_fail("geometry.join", objects=["B", "UserObj"])["error"]["code"] == "not_managed"
    user = bpy.data.objects["UserObj"]
    me = user.data
    assert len(me.vertices) == 8 and len(user.modifiers) == 0 and not any(p.use_smooth for p in me.polygons)
    # read-only query is allowed on user objects
    assert run("geometry.query", object="UserObj")["selection"]["count"] == 6


# ------------------------------------------------------------------ modifiers
def test_modifier_lifecycle_apply():
    box()
    r = run("geometry.modifier", object="B", action="add", type="SUBSURF", name="Sub", settings={"levels": 2})
    assert r["metrics"]["modifier"]["settings"]["levels"] == 2 and r["metrics"]["vertices"] == 8
    run("geometry.modifier", object="B", action="add", type="ARRAY",
        settings={"count": 3, "relative_offset_displace": [1.5, 0, 0]})
    lst = run("geometry.modifier", object="B", action="list")
    assert [m["type"] for m in lst["modifiers"]] == ["SUBSURF", "ARRAY"]
    assert lst["modifiers"][1]["settings"]["count"] == 3
    run("geometry.modifier", object="B", action="configure", name="Sub", settings={"levels": 1})
    run("geometry.modifier", object="B", action="move", name="MF_Array", index=0)
    assert [m.name for m in bpy.data.objects["B"].modifiers] == ["MF_Array", "Sub"]
    run("geometry.modifier", object="B", action="apply", name="MF_Array")
    s = stats("B")
    assert s["v"] == 24 and [m.name for m in bpy.data.objects["B"].modifiers] == ["Sub"]
    approx(s["max"][0], 1 + 2 * 3.0); approx(s["volume"], 24.0, 1e-4)
    run("geometry.modifier", object="B", action="apply", all=True)
    s = stats("B")
    assert s["v"] == 3 * 26 and s["f"] == 3 * 24 and len(bpy.data.objects["B"].modifiers) == 0
    run("geometry.modifier", object="B", action="add", type="TRIANGULATE")
    run("geometry.modifier", object="B", action="add", type="DECIMATE", settings={"ratio": 0.5})
    r = run("geometry.modifier", object="B", action="remove", name="MF_Decimate")
    assert r["metrics"]["stack"] == ["MF_Triangulate"]
    run("geometry.modifier", object="B", action="apply", all=True)
    me = bpy.data.objects["B"].data
    assert all(len(p.vertices) == 3 for p in me.polygons) and len(me.polygons) == 3 * 48


def test_modifier_all_types_add_and_evaluate():
    samples = {"BEVEL": {"width": 0.05, "segments": 2, "limit_method": "ANGLE", "angle_limit": 0.5, "harden_normals": True},
               "SUBSURF": {"levels": 1, "subdivision_type": "SIMPLE"},
               "MIRROR": {"use_axis": [False, True, False], "merge_threshold": 0.001},
               "SOLIDIFY": {"thickness": 0.05, "offset": 1.0},
               "ARRAY": {"count": 2, "use_relative_offset": False, "use_constant_offset": True,
                         "constant_offset_displace": [0, 0, 3]},
               "WEIGHTED_NORMAL": {"mode": "FACE_AREA", "weight": 50, "keep_sharp": True},
               "TRIANGULATE": {"quad_method": "FIXED", "min_vertices": 4},
               "DECIMATE": {"decimate_type": "DISSOLVE", "angle_limit": 0.1},
               "REMESH": {"mode": "VOXEL", "voxel_size": 0.25},
               "DISPLACE": {"strength": 0.1, "direction": "NORMAL"},
               "SMOOTH": {"factor": 0.5, "iterations": 2}}
    for t, st in samples.items():
        name = f"O_{t}"
        box(name)
        r = run("geometry.modifier", object=name, action="add", type=t, settings=st)
        got = r["metrics"]["modifier"]["settings"]
        for k, v in st.items():
            if isinstance(v, float):
                approx(got[k], v, 1e-5)
            else:
                assert got[k] == v, (t, k, got[k])
        r = run("geometry.modifier", object=name, action="apply", name=r["metrics"]["modifier"]["name"])
        assert r["metrics"]["vertices"] >= 8 and len(bpy.data.objects[name].modifiers) == 0, t
    assert stats("O_ARRAY")["v"] == 16 and stats("O_TRIANGULATE")["f"] == 12
    approx(stats("O_DISPLACE")["max"][0], 1 + 0.1 * 0.5 / math.sqrt(3), 1e-4)   # strength * (1 - mid_level 0.5)
    assert stats("O_BEVEL")["v"] > 8 and stats("O_REMESH")["v"] > 100
    assert stats("O_SMOOTH")["max"][0] < 1.0
    # BOOLEAN through the generic interface
    box("Base"); run("geometry.primitive", type="box", size=[1, 1, 4], name="Pin")
    run("geometry.modifier", object="Base", action="add", type="BOOLEAN", name="Cut",
        settings={"operation": "DIFFERENCE", "solver": "EXACT", "object": "Pin"})
    run("geometry.modifier", object="Base", action="apply", name="Cut")
    approx(stats("Base")["volume"], 8 - 2, 1e-4)


def test_modifier_invalid_inputs_no_scene_change():
    box()
    run("geometry.modifier", object="B", action="add", type="BEVEL", name="Bev")
    before = snapshot_scene()
    cases = [dict(action="add", type="CLOTH"), dict(action="add"), dict(action="add", type="BEVEL", settings={"width": 0}),
             dict(action="add", type="BEVEL", settings={"width": -1}),
             dict(action="add", type="BEVEL", settings={"bogus": 1}),
             dict(action="add", type="SUBSURF", settings={"levels": 9}),
             dict(action="add", type="SUBSURF", settings={"levels": 1.5}),
             dict(action="add", type="DECIMATE", settings={"decimate_type": "MELT"}),
             dict(action="add", type="BOOLEAN", settings={"object": "Missing"}),
             dict(action="add", type="BOOLEAN", settings={"object": "B"}),
             dict(action="add", type="ARRAY", settings={"relative_offset_displace": [1, 2]}),
             dict(action="add", type="BEVEL", name="Bev"),
             dict(action="configure", name="Nope", settings={}), dict(action="apply", name="Nope"),
             dict(action="remove"), dict(action="move", name="Bev", index=5),
             dict(action="configure", name="Bev", settings={"segments": 0})]
    for kw in cases:
        e = run_fail("geometry.modifier", object="B", **kw)
        assert e["status"] == "failed", (kw, e)
        assert snapshot_scene() == before, kw
    assert run_fail("geometry.modifier", object="B", action="add", type="CLOTH")["error"]["code"] == "unknown_modifier_type"
    assert run_fail("geometry.modifier", object="B", action="explode")["status"] == "invalid"
    assert [m.name for m in bpy.data.objects["B"].modifiers] == ["Bev"]


# ------------------------------------------------------------------ misc
def test_transform_elements():
    box()
    r = run("geometry.transform_elements", object="B", select=TOP, domain="faces", translate=[0, 0, 0.5],
            scale=[0.5, 0.5, 1])
    assert r["metrics"]["moved_vertices"] == 4
    q = run("geometry.query", object="B", select=TOP)["selection"]
    approx(q["area"], 1.0, 1e-6); approx(q["centroid"], [0, 0, 1.5])
    approx(stats("B")["volume"], 2.5 / 3 * (4 + 1 + 2), 1e-5)   # frustum
    run("geometry.transform_elements", object="B", select={"all": True}, rotate=[0, 0, math.pi / 2], pivot="origin")
    approx(stats("B")["max"], [1, 1, 1.5], 1e-5)
    run("geometry.transform_elements", object="B", select={"all": True}, scale=[2, 2, 2], pivot=[0, 0, -1])
    s = stats("B")
    approx(s["min"], [-2, -2, -1], 1e-5); approx(s["max"][2], 4.0, 1e-5)
    assert run_fail("geometry.transform_elements", object="B", select={"all": True})["status"] == "failed"


def test_set_shading_modes():
    run("geometry.primitive", type="cylinder", radius=1, depth=2, segments=16, name="C")
    r = run("geometry.set_shading", object="C", mode="smooth")
    assert r["metrics"]["smooth_faces"] == 18 and r["metrics"]["sharp_edges"] == 0
    r = run("geometry.set_shading", object="C", mode="auto", angle_deg=30)
    assert r["metrics"]["sharp_edges"] == 32 and r["metrics"]["smooth_faces"] == 18   # the two cap rims (90 deg)
    # evaluated corner normals: side faces smooth around, caps flat
    me = bpy.data.objects["C"].data
    cap = [p for p in me.polygons if len(p.vertices) == 16][0]
    for li in cap.loop_indices:
        approx(list(me.corner_normals[li].vector), list(cap.normal), 1e-4)
    side = [p for p in me.polygons if len(p.vertices) == 4][0]
    ns = [me.corner_normals[li].vector.copy() for li in side.loop_indices]
    assert max((a - b).length for a in ns for b in ns) > 0.1      # smooth across the side
    assert all(abs(n.z) < 1e-4 for n in ns)                       # but not bent toward the caps
    r = run("geometry.set_shading", object="C", mode="flat")
    assert r["metrics"]["smooth_faces"] == 0
    assert run_fail("geometry.set_shading", object="C", mode="phong")["status"] == "invalid"


def test_apply_transform():
    box("A", (1, 1, 1))
    run("scene.transform", object="A", location=[1, 2, 3], rotation=[0, 0, math.pi / 2], scale=[2, 1, 1])
    o = bpy.data.objects["A"]
    world0 = sorted(tuple(round(c, 4) for c in (o.matrix_world @ v.co)) for v in o.data.vertices)
    run("geometry.apply_transform", object="A")
    o = bpy.data.objects["A"]
    approx(list(o.scale), [1, 1, 1]); approx(list(o.rotation_euler), [0, 0, 0]); approx(list(o.location), [1, 2, 3])
    s = stats("A")
    approx(s["max"], [0.5, 1.0, 0.5], 1e-5); approx(s["volume"], 2.0, 1e-5)
    world1 = sorted(tuple(round(c, 4) for c in (o.matrix_world @ v.co)) for v in o.data.vertices)
    assert world0 == world1
    run("geometry.apply_transform", object="A", location=True, rotation=False, scale=False)
    o = bpy.data.objects["A"]
    approx(list(o.location), [0, 0, 0]); approx(stats("A")["max"], [1.5, 3.0, 3.5], 1e-5)
    # negative scale keeps outward normals (positive volume)
    box("N", (1, 1, 1))
    run("scene.transform", object="N", scale=[-1, 1, 1])
    run("geometry.apply_transform", object="N")
    approx(stats("N")["volume"], 1.0, 1e-5)
    assert run_fail("geometry.apply_transform", object="N", location=False, rotation=False, scale=False)["status"] == "failed"


def test_join_and_separate_report_fresh_dimensions():
    box("A", (1, 1, 1))
    run("geometry.primitive", type="box", size=[1, 1, 1], name="Bx", location=[3, 0, 0.5])
    r = run("geometry.join", objects=["A", "Bx"])
    s = stats("A")
    union = [s["max"][i] - s["min"][i] for i in range(3)]
    approx(union, [4.0, 1.0, 1.5], 1e-6)
    approx(r["objects"][0]["dimensions"], union, 1e-6)             # describe() right after the join: union bounds
    approx(list(bpy.data.objects["A"].dimensions), union, 1e-6)    # ... and what any later read-only op sees
    r = run("geometry.separate", object="A")
    assert len(r["objects"]) == 2
    for d in r["objects"]:
        approx(d["dimensions"], [1.0, 1.0, 1.0], 1e-6)
        approx(list(bpy.data.objects[d["name"]].dimensions), [1.0, 1.0, 1.0], 1e-6)
    # a plain bmesh edit also reports fresh dimensions
    r = run("geometry.transform_elements", object="A", select={"all": True}, scale=[2, 1, 1])
    approx(r["objects"][0]["dimensions"], [2.0, 1.0, 1.0], 1e-6)


def _flat_face_normal_deviation_deg(name, direction=(0, 0, 1)):
    """Max angle between the evaluated corner (custom/split) normals and the face normal on the largest
    face pointing along *direction* (evaluated mesh, modifiers applied)."""
    from mathutils import Vector
    o = bpy.data.objects[name]
    bpy.context.view_layer.update()
    ev = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
    me = ev.to_mesh()
    try:
        d = Vector(direction)
        faces = [f for f in me.polygons if f.normal.dot(d) > 0.999]
        big = max(faces, key=lambda f: f.area)
        cn = me.corner_normals
        dev = max(math.degrees(Vector(cn[li].vector).angle(big.normal)) for li in big.loop_indices)
        return dev, big.area, len(big.loop_indices)
    finally:
        ev.to_mesh_clear()


def test_bevel_weighted_normals_flatten_boolean_cut_faces():
    box("Body", (2, 2, 1))
    run("geometry.primitive", type="cylinder", radius=0.3, depth=3, segments=24, name="Cut", location=[0.4, 0.3, 0])
    run("geometry.boolean", object="Body", cutter="Cut", operation="difference", cutter_action="delete")
    run("geometry.set_shading", object="Body", mode="smooth")
    r = run("geometry.bevel", object="Body", width=0.02, segments=1, mode="modifier", sharp_angle_deg=40,
            harden_normals=False)
    assert "weighted_normal_modifier" not in r["metrics"] and "MF_WeightedNormal" not in bpy.data.objects["Body"].modifiers
    dev0, area0, _ = _flat_face_normal_deviation_deg("Body")
    assert dev0 > 5.0, f"baseline must show the shading problem (smooth normals bent on the cut top face): {dev0}"
    r = run("geometry.bevel", object="Body", width=0.02, segments=1, mode="modifier", sharp_angle_deg=40,
            harden_normals=True, weighted_normals=True)
    mods = bpy.data.objects["Body"].modifiers
    assert r["metrics"]["weighted_normal_modifier"] == "MF_WeightedNormal"
    assert [m.type for m in mods] == ["BEVEL", "WEIGHTED_NORMAL"], [m.type for m in mods]   # bevel reused, WN last
    wn = mods["MF_WeightedNormal"]
    assert wn.keep_sharp and wn.use_face_influence and wn.mode == "FACE_AREA"
    assert mods["MF_Bevel"].face_strength_mode == "FSTR_AFFECTED" and not mods["MF_Bevel"].harden_normals
    assert [m["type"] for m in r["objects"][0]["modifiers"]] == ["BEVEL", "WEIGHTED_NORMAL"]
    for direction in ((0, 0, 1), (0, 0, -1), (1, 0, 0)):
        dev, area, corners = _flat_face_normal_deviation_deg("Body", direction)
        assert dev < 1.0 and area > 1.5, (direction, dev, area)
    assert _flat_face_normal_deviation_deg("Body")[2] > 20       # the top face really is the boolean-cut ngon
    run("geometry.bevel", object="Body", width=0.02, mode="modifier", weighted_normals=True)   # idempotent
    assert [m.type for m in bpy.data.objects["Body"].modifiers] == ["BEVEL", "WEIGHTED_NORMAL"]
    # mesh mode: destructive bevel + the same modifier
    box("M", (2, 2, 1))
    run("geometry.set_shading", object="M", mode="smooth")
    r = run("geometry.bevel", object="M", width=0.05, segments=2, weighted_normals=True)
    assert [m.type for m in bpy.data.objects["M"].modifiers] == ["WEIGHTED_NORMAL"]
    assert _flat_face_normal_deviation_deg("M")[0] < 1.0
    # name clash with a different modifier type fails and rolls back
    box("N")
    run("geometry.modifier", object="N", action="add", type="TRIANGULATE", name="MF_WeightedNormal")
    e = run_fail("geometry.bevel", object="N", width=0.05, mode="modifier", weighted_normals=True)
    assert e["error"]["code"] == "modifier_conflict" and [m.type for m in bpy.data.objects["N"].modifiers] == ["TRIANGULATE"]


def test_mesh_from_data_allow_defects_builds_countable_defects():
    # BACKLOG #4: fixtures need zero-area faces, duplicate faces, loose edges and loose vertices
    v = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],        # quad
         [2, 0, 0], [3, 0, 0], [4, 0, 0],                   # collinear -> zero-area triangle
         [5, 0, 0], [5, 1, 0],                              # loose edge
         [9, 9, 9]]                                         # loose vertex
    f = [[0, 1, 2, 3], [3, 2, 1, 0], [0, 1, 2, 3], [4, 5, 6]]   # face 1: reversed twin, face 2: same-winding twin
    e = [[7, 8], [0, 1], [8, 7]]                            # one wire edge (given twice) + an edge the quad owns
    # every defect is still rejected by default
    assert run_fail("geometry.mesh_from_data", vertices=v[:4], faces=f[:2])["error"]["code"] == "duplicate_face"
    assert run_fail("geometry.mesh_from_data", vertices=v[4:7], faces=[[0, 1, 2]])["error"]["code"] == "degenerate_face"
    r = run_fail("geometry.mesh_from_data", vertices=v[:4] + v[7:9], faces=f[:1], edges=[[4, 5]])
    assert r["error"]["code"] == "loose_edges", r
    assert run_fail("geometry.mesh_from_data", vertices=v[:4] + v[9:], faces=f[:1])["error"]["code"] == "loose_vertices"
    assert "D" not in bpy.data.objects and not [o for o in bpy.data.objects if o.type == "MESH"]
    # an edge that a face already owns is not a defect
    ok = run("geometry.mesh_from_data", vertices=v[:4], faces=f[:1], edges=[[0, 1], [2, 3]], name="Plain")
    assert ok["metrics"]["edges"] == 4 and "defects" not in ok["metrics"]
    from meshforge.core import executor
    env = executor.execute("geometry.mesh_from_data", {"vertices": v, "faces": f, "edges": e, "name": "D",
                                                       "allow_defects": True})
    assert env["status"] == "ok", env
    r = env["result"]
    assert r["metrics"]["defects"] == {"zero_area_faces": 1, "duplicate_faces": 2, "loose_edges": 1,
                                       "loose_vertices": 1}, r["metrics"]
    assert any("allow_defects kept" in w and "1 loose_edges" in w for w in env["warnings"]), env["warnings"]
    me = bpy.data.objects["D"].data
    assert (len(me.vertices), len(me.edges), len(me.polygons)) == (10, 4 + 3 + 1, 4)
    polys = [tuple(p.vertices) for p in me.polygons]
    assert sorted(len(p) for p in polys) == [3, 4, 4, 4]
    assert sum(1 for p in polys if set(p) == {0, 1, 2, 3}) == 3
    nz = sorted(round(p.normal.z) for p in me.polygons if len(p.vertices) == 4)
    assert nz == [-1, 1, 1], nz                                # the reversed twin really faces the other way
    assert sum(1 for p in me.polygons if p.area < 1e-12) == 1
    assert any(set(ed.vertices) == {7, 8} for ed in me.edges)
    # the independent inspector sees exactly these defects ...
    m = run("topology.inspect", object="D")["metrics"]
    assert (m["zero_area_faces"], m["duplicate_faces"], m["loose_edges"], m["loose_verts"]) == (1, 2, 1, 1), m
    # ... and repair removes all of them, leaving the single quad
    rep = run("topology.repair", object="D")
    a = rep["after"]
    assert (a["zero_area_faces"], a["duplicate_faces"], a["loose_edges"], a["loose_verts"]) == (0, 0, 0, 0), a
    assert (a["verts"], a["faces"]) == (4, 1) and rep["changes"]["loose_edges_deleted"] >= 1
    # index errors are never relaxed
    bad = run_fail("geometry.mesh_from_data", vertices=v, faces=[[0, 1, 1]], allow_defects=True)
    assert bad["error"]["code"] == "degenerate_face"
    bad = run_fail("geometry.mesh_from_data", vertices=v[:4], faces=f[:1], edges=[[0, 9]], allow_defects=True)
    assert bad["error"]["code"] == "index_out_of_range"
    bad = run_fail("geometry.mesh_from_data", vertices=v[:4], faces=f[:1], edges=[[2, 2]], allow_defects=True)
    assert bad["error"]["code"] == "degenerate_edge"
    assert run_fail("geometry.mesh_from_data", vertices=v[:4], faces=f[:1], edges=[[0, 1, 2]])["status"] == "invalid"


# ------------------------------------------------------------------ backlog #46: selector schema
def test_selector_schema_lists_region_mode_enum_and_units():
    from meshforge.core import registry
    sel = registry.get("geometry.query").describe()["params_schema"]["properties"]["select"]
    region = sel["properties"]["region"]["properties"]
    assert region["mode"]["enum"] == ["all_verts", "center"] and region["space"]["enum"] == ["object", "world"]
    assert "all_verts (default)" in region["mode"]["description"]
    assert "DEGREES" in sel["properties"]["faces_by_normal"]["properties"]["max_angle_deg"]["description"]
    assert "DEGREES" in sel["properties"]["sharp_edges"]["properties"]["min_angle_deg"]["description"]
    assert "'all_verts'" in sel["description"] and "'center'" in sel["description"]
    run("geometry.primitive", type="cube", name="SB", size=2.0)
    box = {"min": [-0.5, -2, -2], "max": [2, 2, 2]}
    a = run("geometry.query", object="SB", select={"region": dict(box, mode="all_verts")}, domain="faces")
    c = run("geometry.query", object="SB", select={"region": dict(box, mode="center")}, domain="faces")
    assert a["selection"]["count"] == 1 and c["selection"]["count"] == 5, (a["selection"], c["selection"])
    bad = run_fail("geometry.query", object="SB", select={"region": dict(box, mode="centre")})
    assert bad["status"] == "invalid" and "all_verts" in str(bad), bad       # the enum is in the schema error
    assert run_fail("geometry.query", object="SB", select={"region": dict(box, space="global")})["status"] == "invalid"
