"""topology.* : B10 damaged-mesh detection/repair, remesh, surface deviation. Real geometry, numeric asserts."""
import json
import math
import pathlib
import sys
import tempfile

import bmesh
import bpy

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from fixtures import damaged  # noqa: E402

from helpers import run, run_fail, approx  # noqa: E402
from meshforge.core import executor, ids  # noqa: E402


def _obj(name, build, managed=True):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    build(bm)
    bm.to_mesh(me)
    bm.free()
    if managed:
        return ids.new_object(name, me)
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    return o


def _cube(name="Cube", size=1.0, managed=True):
    return _obj(name, lambda bm: bmesh.ops.create_cube(bm, size=size), managed)


def _sphere(name="Sphere", subdivisions=4, radius=1.0):
    return _obj(name, lambda bm: bmesh.ops.create_icosphere(bm, subdivisions=subdivisions, radius=radius))


def _grid_plane(name, z=0.0, n=4):
    def build(bm):
        bmesh.ops.create_grid(bm, x_segments=n, y_segments=n, size=0.5)
        for v in bm.verts:
            v.co.z = z
    return _obj(name, build)


def _mesh_state(o):
    me = o.data
    return (len(me.vertices), len(me.edges), len(me.polygons),
            [tuple(round(c, 6) for c in v.co) for v in me.vertices])


# ------------------------------------------------------------------ inspect
def test_clean_cube_passes_all_gates():
    o = _cube()
    o.scale = (2, 2, 2)
    bpy.context.view_layer.update()
    r = run("topology.inspect", object="Cube")
    m = r["metrics"]
    assert (m["verts"], m["edges"], m["faces"], m["triangles"]) == (8, 12, 6, 12)
    assert (m["quad_faces"], m["tri_faces"], m["ngon_faces"]) == (6, 0, 0)
    for k in ("nan_verts", "zero_area_faces", "zero_length_edges", "duplicate_verts", "duplicate_faces",
              "loose_verts", "loose_edges", "non_manifold_edges", "non_manifold_verts", "boundary_loops",
              "inconsistent_normal_edges", "inverted_shells", "self_intersecting_face_pairs"):
        assert m[k] == 0, (k, m[k])
    assert m["shells"] == 1 and m["closed_shells"] == 1 and m["is_watertight"] and m["is_manifold"]
    assert m["poles_3"] == 8 and m["poles_5plus"] == 0          # every cube corner is a 3-pole
    approx(m["closed_volume"], 8.0, 1e-4)                       # world space: scale 2 applied
    approx(m["surface_area"], 24.0, 1e-4)
    approx(m["edge_length"]["min"], 2.0, 1e-5)
    approx(m["edge_length"]["max"], 2.0, 1e-5)
    approx(m["face_aspect"]["max"], 1.0, 1e-5)
    approx(m["bbox_diagonal"], 2.0 * math.sqrt(3.0), 1e-4)
    approx(m["tolerance"], 1e-6 * 2.0 * math.sqrt(3.0), 1e-9)   # scale-aware default
    assert r["passed"] and all(v["status"] == "PASS" for v in r["verdicts"])
    assert m["uv_layers"] == []


def test_inside_out_cube_and_mirrored_object():
    def build(bm):
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
    o = _obj("Inv", build)
    r = run("topology.inspect", object="Inv")
    m = r["metrics"]
    assert m["inverted_shells"] == 1 and m["inconsistent_normal_edges"] == 0 and m["closed_volume"] < 0
    v = {x["gate"]: x for x in r["verdicts"]}
    assert v["inverted_shells"]["status"] == "FAIL" and v["inverted_shells"]["observed"] == 1
    # Blender flips winding for negative object scale at draw time, so a mirrored object keeps the
    # orientation of its mesh data: inside-out stays inside-out, a correct cube stays correct.
    o.scale = (-1, 1, 1)
    good = _cube("Good")
    good.scale = (1, -2, 1)
    bpy.context.view_layer.update()
    assert run("topology.inspect", object="Inv")["metrics"]["inverted_shells"] == 1
    mg = run("topology.inspect", object="Good")["metrics"]
    assert mg["inverted_shells"] == 0
    approx(mg["closed_volume"], 2.0, 1e-5)


def test_b10_detection_matches_expected_counts_exactly():
    me, expected, _ = damaged.build_damaged_mesh()
    ids.new_object("B10", me)
    r = run("topology.inspect", object="B10")
    m = r["metrics"]
    mismatches = {k: (m[k], v) for k, v in expected.items() if m[k] != v}
    assert not mismatches, f"observed/expected differ: {mismatches}"
    assert not m["is_manifold"] and not m["is_watertight"] and not m["self_intersection_sampled"]
    verdicts = {v["gate"]: v for v in r["verdicts"]}
    must_fail = ["zero_area_faces", "duplicate_verts", "duplicate_faces", "loose_geometry",
                 "non_manifold_edges", "inconsistent_normals", "inverted_shells", "self_intersections"]
    for g in must_fail:
        assert verdicts[g]["status"] == "FAIL" and verdicts[g]["threshold"] == 0, verdicts[g]
    assert verdicts["nan_inf"]["status"] == "PASS" and verdicts["zero_length_edges"]["status"] == "PASS"
    assert verdicts["loose_geometry"]["observed"] == 3 and verdicts["non_manifold_edges"]["observed"] == 19
    assert not r["passed"]
    s = r["samples"]
    assert len(s["duplicate_verts"]) == 4 and len(s["loose_verts"]) == 2 and len(s["loose_edges"]) == 1
    assert len(s["zero_area_faces"]) == 1 and len(s["duplicate_faces"]) == 1
    assert len(s["boundary_edges"]) == 15 and len(s["multi_face_edges"]) == 4
    assert len(s["self_intersecting_face_pairs"]) == 4
    assert sorted(m["boundary_loop_sizes"]) == [3, 4, 4, 4]
    # sample indices really point at the defect: the zero-area face has zero area
    assert me.polygons[s["zero_area_faces"][0]].area < 1e-12
    # sample cap is honoured
    r2 = run("topology.inspect", object="B10", max_samples=2)
    assert all(len(v) <= 2 for v in r2["samples"].values())
    assert r2["metrics"]["boundary_edges"] == 15
    # declarations change verdicts, not measurements
    r3 = run("topology.inspect", object="B10", allow_open_boundaries=True, allow_self_intersections=True)
    v3 = {v["gate"]: v for v in r3["verdicts"]}
    assert v3["self_intersections"]["status"] == "PASS" and v3["self_intersections"]["observed"] == 4
    assert v3["non_manifold_edges"]["observed"] == 4 and v3["non_manifold_edges"]["status"] == "FAIL"


def test_b10_repair_yields_manifold_consistent_mesh_and_saves_metrics():
    me, expected, expected_after = damaged.build_damaged_mesh()
    ids.new_object("B10", me)
    env = executor.execute("topology.repair", {"object": "B10", "fill_holes": True, "fill_holes_max_edges": 8})
    assert env["status"] == "ok", env
    r = env["result"]
    before, after = r["before"], r["after"]
    assert {k: before[k] for k in expected} == expected
    mismatches = {k: (after[k], v) for k, v in expected_after.items() if after[k] != v}
    assert not mismatches, f"after repair observed/expected differ: {mismatches}"
    assert after["is_manifold"] and after["is_watertight"]
    approx(after["closed_volume"], 8.0 + 0.4 ** 3, 1e-4)        # both shells now outward (positive volume)
    ch = r["changes"]
    assert ch["verts_merged"] == 4 and ch["duplicate_faces_removed"] == 1
    assert ch["loose_verts_deleted"] >= 2 and ch["loose_edges_deleted"] >= 1
    assert ch["holes_filled_faces"] == 1 and ch["faces_flipped"] >= 7      # 1 flipped quad + 6 box faces
    assert r["delta"]["non_manifold_edges"] == {"before": 19, "after": 0}
    # the remaining intersection is not hidden: it is in the metrics and in a warning
    assert any("self-intersecting" in w for w in env["warnings"]), env["warnings"]
    # the repaired mesh in the scene really is what the report says
    again = run("topology.inspect", object="B10")["metrics"]
    assert again["non_manifold_edges"] == 0 and again["inconsistent_normal_edges"] == 0
    assert again["verts"] == 34 and again["faces"] == 30
    out = pathlib.Path(tempfile.mkdtemp(prefix="mf_b10_")) / "b10_before_after.json"
    out.write_text(json.dumps({"expected": expected, "before": before, "after": after, "changes": ch,
                               "delta": r["delta"]}, indent=1), encoding="utf-8")
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["before"]["non_manifold_edges"] == 19 and loaded["after"]["non_manifold_edges"] == 0
    print("B10 metrics saved to", out)


def test_repair_counts_duplicate_faces_removed_by_weld():
    # BACKLOG #5: a coincident copy of a face with its OWN vertices is deleted by the vertex weld itself;
    # it must still be reported in duplicate_faces_removed (delta shows duplicate_faces 1 -> 0).
    def build(bm, shared=False):
        bmesh.ops.create_cube(bm, size=1.0)
        bm.faces.ensure_lookup_table()
        src, src2 = bm.faces[0], bm.faces[1]
        bm.faces.new([bm.verts.new(v.co) for v in src.verts])       # unwelded duplicate (4 new verts)
        if shared:
            src2.copy(verts=False, edges=False)                     # duplicate sharing the same verts
    _obj("Dup", build)
    r = run("topology.repair", object="Dup")
    assert r["delta"]["duplicate_faces"] == {"before": 1, "after": 0}
    assert r["delta"]["faces"] == {"before": 7, "after": 6}
    ch = r["changes"]
    assert ch["verts_merged"] == 4
    assert ch["duplicate_faces_removed_by_weld"] == 1 and ch["duplicate_faces_removed"] == 1, ch
    assert r["after"]["is_manifold"] and r["after"]["is_watertight"]
    # weld only (explicit duplicate-face pass off): the welded-away face is still attributed
    _obj("Dup2", build)
    r = run("topology.repair", object="Dup2", remove_duplicate_faces=False)
    assert r["changes"]["duplicate_faces_removed"] == 1 and r["after"]["duplicate_faces"] == 0
    # both kinds together: the total equals the number of faces that disappeared, never double counted
    _obj("Dup3", lambda bm: build(bm, True))
    r = run("topology.repair", object="Dup3")
    assert r["delta"]["duplicate_faces"] == {"before": 2, "after": 0}
    assert r["delta"]["faces"] == {"before": 8, "after": 6}
    assert r["changes"]["duplicate_faces_removed"] == 2, r["changes"]
    # no weld: the explicit pass alone removes and counts the shared-vertex duplicate only
    _obj("Dup4", lambda bm: build(bm, True))
    r = run("topology.repair", object="Dup4", merge_duplicates=False)
    assert r["changes"]["duplicate_faces_removed"] == 1 and r["delta"]["faces"] == {"before": 8, "after": 7}
    # a face that merely collapses in the weld is not a duplicate
    def sliver(bm):
        bmesh.ops.create_cube(bm, size=1.0)
        a, b, c = bm.verts.new((3, 0, 0)), bm.verts.new((4, 0, 0)), bm.verts.new((4, 1e-9, 0))
        bm.faces.new((a, b, c))
    _obj("Sliver", sliver)
    r = run("topology.repair", object="Sliver")
    assert r["changes"]["duplicate_faces_removed"] == 0 and r["changes"]["verts_merged"] == 1


def test_repair_is_selective():
    me, _, _ = damaged.build_damaged_mesh()
    ids.new_object("B10", me)
    r = run("topology.repair", object="B10", merge_duplicates=False, remove_duplicate_faces=False,
            remove_degenerate=False, recalc_normals=False, fix_nan=False)       # only delete_loose
    a = r["after"]
    assert a["loose_verts"] == 0 and a["loose_edges"] == 0
    assert a["duplicate_verts"] == 4 and a["duplicate_faces"] == 1 and a["zero_area_faces"] == 1
    assert a["inconsistent_normal_edges"] == 4 and a["inverted_shells"] == 1 and a["boundary_edges"] == 15
    assert set(r["delta"]) == {"verts", "edges", "loose_verts", "loose_edges"}, r["delta"]


def test_nan_vertex_detected_and_removed():
    me, exp = damaged.build_nan_mesh()
    ids.new_object("Nan", me)
    r = run("topology.inspect", object="Nan")
    assert r["metrics"]["nan_verts"] == exp["nan_verts"] and r["metrics"]["nan_faces"] == exp["nan_faces"]
    assert {v["gate"]: v["status"] for v in r["verdicts"]}["nan_inf"] == "FAIL"
    assert math.isfinite(r["metrics"]["bbox_diagonal"])
    rep = run("topology.repair", object="Nan")
    assert rep["changes"]["nan_verts_deleted"] == 1
    assert rep["after"]["nan_verts"] == 0 and rep["after"]["faces"] == 1 and rep["after"]["verts"] == 4


def test_repair_preserves_uv_and_sharp_edges():
    def build(bm):
        bmesh.ops.create_cube(bm, size=1.0)
        uv = bm.loops.layers.uv.new("UVMap")
        bm.faces.index_update()
        for f in bm.faces:
            for i, l in enumerate(f.loops):
                l[uv].uv = (0.1 * f.index + 0.05 * i, 0.5)
        bm.edges.ensure_lookup_table()
        bm.edges[0].smooth = False
        bm.edges[5].smooth = False
        bm.verts.new((5, 5, 5))
    o = _obj("UVCube", build)
    uv0 = [tuple(round(c, 5) for c in d.uv) for d in o.data.uv_layers["UVMap"].data]
    assert len(set(uv0)) > 6
    r = run("topology.repair", object="UVCube")
    assert r["changes"]["loose_verts_deleted"] == 1 and r["after"]["verts"] == 8
    o = bpy.data.objects["UVCube"]
    assert [tuple(round(c, 5) for c in d.uv) for d in o.data.uv_layers["UVMap"].data] == uv0
    assert sum(1 for e in o.data.edges if e.use_edge_sharp) == 2


def test_invalid_inputs_do_not_change_scene():
    o = _cube("Keep")
    outside = _cube("Outside", managed=False)
    state, state_out, n_obj = _mesh_state(o), _mesh_state(outside), len(bpy.data.objects)
    r = run_fail("topology.inspect", object="Nope")
    assert r["error"]["code"] == "not_found"
    assert run_fail("topology.inspect")["error"]["code"] == "invalid_params"
    assert executor.execute("topology.repair", {"object": "Keep", "bogus": 1})["status"] == "invalid"
    assert executor.execute("topology.remesh", {"object": "Keep", "mode": "magic"})["status"] == "invalid"
    assert executor.execute("topology.remesh", {"object": "Keep", "mode": "voxel", "voxel_size": 0})["status"] == "invalid"
    r = run_fail("topology.repair", object="Outside")           # never modify user objects
    assert r["error"]["code"] == "not_managed"
    r = run_fail("topology.remesh", object="Outside", mode="voxel")
    assert r["error"]["code"] == "not_managed"
    empty = bpy.data.objects.new("Empty", None)
    ids.managed_collection().objects.link(empty)
    assert run_fail("topology.inspect", object="Empty")["error"]["code"] == "wrong_type"
    assert _mesh_state(bpy.data.objects["Keep"]) == state
    assert _mesh_state(bpy.data.objects["Outside"]) == state_out
    assert len(bpy.data.objects) == n_obj + 1                   # only the Empty we added ourselves
    # read-only inspection of a user object outside the managed collection is allowed
    assert run("topology.inspect", object="Outside")["metrics"]["faces"] == 6


def test_inspect_evaluated_uses_modifiers():
    o = _cube("Sub")
    o.modifiers.new("s", "SUBSURF").levels = 1
    assert run("topology.inspect", object="Sub")["metrics"]["faces"] == 6
    assert run("topology.inspect", object="Sub", evaluated=True)["metrics"]["faces"] == 24


def test_self_intersection_sampling_is_reported():
    _sphere("S", subdivisions=3)                                 # 320 tris, clean
    r = run("topology.inspect", object="S", max_intersection_tris=200)
    m = r["metrics"]
    assert m["self_intersection_sampled"]
    approx(m["self_intersection_sample_fraction"], 200 / 320, 1e-9)
    assert m["self_intersecting_face_pairs"] == 0
    assert "sampled" in {v["gate"]: v for v in r["verdicts"]}["self_intersections"].get("note", "")


# ------------------------------------------------------------------ remesh
def test_voxel_remesh_is_watertight_and_close_to_input():
    me, _, _ = damaged.build_damaged_mesh()                     # open, non-manifold, self-intersecting input
    ids.new_object("B10", me)
    r = run("topology.repair", object="B10", fill_holes=True)   # voxel needs a volume; intersection remains
    assert r["after"]["self_intersecting_face_pairs"] == 4
    r = run("topology.remesh", object="B10", mode="voxel", voxel_size=0.08)
    m = run("topology.inspect", object="B10")["metrics"]
    assert m["is_watertight"] and m["non_manifold_edges"] == 0 and m["inconsistent_normal_edges"] == 0
    assert m["self_intersecting_face_pairs"] == 0 and m["shells"] == 1 and m["inverted_shells"] == 0
    assert m["faces"] > 1000 and r["after"]["faces"] == m["faces"]
    # union of the 2 m cube and the part of the 0.4 m box that sticks out 0.2 m: 8 + 0.2*0.4*0.4
    approx(m["closed_volume"], 8.032, 0.08)
    # the buried half of the box disappears: its inner face centre is 0.2 m behind the wall and 0.2 m
    # from the rim of the box footprint -> expected one-sided max ~ sqrt(0.2^2 + 0.2^2) = 0.283
    # (measured 0.338 with 0.08 m voxels: the voxel surface is rounded at the junction)
    assert 0.25 < r["deviation"]["a_to_b"]["max"] < 0.283 + 0.08, r["deviation"]
    assert r["deviation"]["b_to_a"]["max"] < 0.08               # new surface stays on the old one
    assert r["deviation"]["a_to_b"]["mean"] < 0.03


def test_voxel_remesh_sphere_volume_and_keep_original():
    _sphere("S", subdivisions=4)
    r = run("topology.remesh", object="S", mode="voxel", voxel_size=0.1, keep_original=True, output_name="S_vox")
    assert len(bpy.data.objects["S"].data.polygons) == 1280      # source untouched
    m = run("topology.inspect", object="S_vox")["metrics"]
    assert m["is_watertight"] and m["tri_faces"] == 0
    approx(m["closed_volume"], 4.0 / 3.0 * math.pi, 0.12)
    assert r["deviation"]["hausdorff"] < 0.1
    assert r["objects"][0]["name"] == "S_vox"


def test_remesh_empty_mesh_fails_and_thin_input_warns():
    ids.new_object("E", bpy.data.meshes.new("E"))
    r = run_fail("topology.remesh", object="E", mode="voxel")
    assert r["error"]["code"] == "empty_mesh"
    assert len(bpy.data.objects["E"].data.vertices) == 0 and "mf_tmp_modifier" not in bpy.data.objects
    # a voxel larger than the thinnest dimension is not an error in Blender, but it must be flagged
    _sphere("S", subdivisions=2)
    env = executor.execute("topology.remesh", {"object": "S", "mode": "voxel", "voxel_size": 5.0})
    assert env["status"] == "ok" and any("voxel_size" in w for w in env["warnings"]), env["warnings"]


def test_quadriflow_produces_quads_in_background():
    """QuadriFlow DOES run in `blender -b` on this build; asserted for real (not an 'unavailable' path)."""
    _sphere("S", subdivisions=4)
    r = run("topology.remesh", object="S", mode="quadriflow", target_faces=600)
    m = run("topology.inspect", object="S")["metrics"]
    assert m["quad_faces"] == m["faces"] and 300 <= m["faces"] <= 1200, m["faces"]
    assert m["is_watertight"] and m["shells"] == 1
    assert r["after"]["quads"] == m["faces"]
    assert r["deviation"]["hausdorff"] < 0.08
    approx(m["closed_volume"], 4.0 / 3.0 * math.pi, 0.25)


def test_quadriflow_rejects_broken_mesh_cleanly():
    me, _, _ = damaged.build_damaged_mesh()
    ids.new_object("B10", me)
    r = run_fail("topology.remesh", object="B10", mode="quadriflow", target_faces=200)
    assert r["error"]["code"] in ("quadriflow_failed", "quadriflow_unavailable"), r["error"]
    assert r["rolled_back"]
    assert len(bpy.data.objects["B10"].data.polygons) == 31 and len(bpy.data.objects["B10"].data.vertices) == 45


def test_decimate_collapse_and_planar():
    _sphere("S", subdivisions=4)                                 # 1280 tris
    r = run("topology.remesh", object="S", mode="decimate_collapse", ratio=0.25)
    assert abs(r["after"]["triangles"] - 320) <= 16, r["after"]
    assert r["before"]["triangles"] == 1280
    assert r["deviation"]["hausdorff"] < 0.05
    assert run("topology.inspect", object="S")["metrics"]["is_watertight"]

    def grid_cube(bm):
        bmesh.ops.create_cube(bm, size=2.0)
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=3, use_grid_fill=True)
    _obj("G", grid_cube)
    assert len(bpy.data.objects["G"].data.polygons) == 96
    r = run("topology.remesh", object="G", mode="decimate_planar", planar_angle=math.radians(1.0))
    assert r["after"]["faces"] == 6 and r["after"]["verts"] == 8
    approx(r["deviation"]["hausdorff"], 0.0, 1e-5)


# ------------------------------------------------------------------ surface deviation
def test_surface_deviation_self_is_zero():
    _sphere("S", subdivisions=3)
    m = run("topology.surface_deviation", a="S", b="S")["metrics"]
    approx(m["hausdorff"], 0.0, 1e-6)
    approx(m["a_to_b"]["rms"], 0.0, 1e-6)
    approx(m["b_to_a"]["mean"], 0.0, 1e-6)
    assert m["a_to_b"]["samples"] == 162 + 320 + 2000


def test_surface_deviation_offset_copy_equals_offset():
    _grid_plane("P0", z=0.0)
    _grid_plane("P1", z=0.25)
    m = run("topology.surface_deviation", a="P0", b="P1")["metrics"]
    for side in ("a_to_b", "b_to_a"):
        approx(m[side]["mean"], 0.25, 1e-5)
        approx(m[side]["max"], 0.25, 1e-5)
        approx(m[side]["rms"], 0.25, 1e-5)
    approx(m["hausdorff"], 0.25, 1e-5)
    # translated closed cube (object transform, not mesh data): Hausdorff distance equals the shift
    _cube("C0")
    c1 = _cube("C1")
    c1.location.x = 0.3
    bpy.context.view_layer.update()
    m = run("topology.surface_deviation", a="C0", b="C1")["metrics"]
    approx(m["hausdorff"], 0.3, 1e-5)
    assert 0.0 < m["a_to_b"]["mean"] < 0.3 and m["a_to_b"]["rms"] <= 0.3 + 1e-6


def test_surface_deviation_invalid():
    _cube("C0")
    ids.new_object("EmptyMesh", bpy.data.meshes.new("E"))
    assert run_fail("topology.surface_deviation", a="C0", b="EmptyMesh")["error"]["code"] == "empty_mesh"
    assert run_fail("topology.surface_deviation", a="C0", b="Missing")["error"]["code"] == "not_found"
    assert executor.execute("topology.surface_deviation", {"a": "C0"})["status"] == "invalid"


def _sliver_strip(t_junction):
    """Left quad L on edge A-B, zero-area triangle (A, C, B) with C in the middle of A-B.
    t_junction=True: two quads on the right use A-C and C-B, so C is a real T-junction once the sliver is gone.
    t_junction=False: nothing else uses C, so after the sliver is dissolved C is a stray vertex on L's edge."""
    def build(bm):
        co = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (1, 0.5, 0), (2, 0, 0), (2, 0.5, 0), (2, 1, 0)]
        v = [bm.verts.new(c) for c in co]
        bm.faces.new((v[0], v[1], v[2], v[3]))                 # L
        bm.faces.new((v[1], v[4], v[2]))                       # sliver A, C, B
        if t_junction:
            bm.faces.new((v[1], v[5], v[6], v[4]))
            bm.faces.new((v[4], v[6], v[7], v[2]))
        else:
            for x in (v[5], v[6], v[7]):
                bm.verts.remove(x)
        bm.faces.new([bm.verts.new((x, y, 3)) for x, y in ((0, 0), (1, 0), (1.5, 0.5), (1, 1), (0, 1))])  # old 5-gon
    return build


def _sides(name):
    return sorted(len(p.vertices) for p in bpy.data.objects[name].data.polygons)


def test_repair_fixes_ngons_left_by_degenerate_removal():
    # BACKLOG #6: dissolving a sliver leaves its apex on the neighbour's edge (quad -> 5-gon)
    kw = dict(recalc_normals=False, delete_loose=False)
    # the defect is real: with the fix off the neighbour becomes an n-gon
    _obj("N0", _sliver_strip(True))
    r = run("topology.repair", object="N0", fix_new_ngons="none", **kw)
    assert r["before"]["zero_area_faces"] == 1 and r["before"]["ngon_faces"] == 1
    assert r["after"]["zero_area_faces"] == 0 and r["after"]["ngon_faces"] == 2, r["after"]
    ch = r["changes"]
    assert ch["ngons_created_by_degenerate_removal"] == 1 and ch["new_ngons_remaining"] == 1, ch
    assert _sides("N0") == [4, 4, 5, 5]
    # default ('quads'): T-junction 5-gon -> quad + triangle; the pre-existing 5-gon is not touched
    _obj("N1", _sliver_strip(True))
    r = run("topology.repair", object="N1", **kw)
    ch = r["changes"]
    assert ch["ngons_created_by_degenerate_removal"] == 1 and ch["ngons_triangulated"] == 1, ch
    assert ch["ngon_stray_verts_dissolved"] == 0 and ch["ngon_tris_joined_to_quads"] == 1, ch
    assert ch["new_ngons_remaining"] == 0 and r["after"]["ngon_faces"] == 1
    assert _sides("N1") == [3, 4, 4, 4, 5], _sides("N1")
    assert r["after"]["zero_area_faces"] == 0 and r["after"]["verts"] == r["before"]["verts"]
    me = bpy.data.objects["N1"].data
    approx(sum(p.area for p in me.polygons if p.center.z < 1), 2.0, 1e-6)      # same surface, no gaps/overlaps
    assert r["after"]["non_manifold_edges"] == r["after"]["boundary_edges"]    # only open borders remain
    # 'triangulate': three triangles instead of the 5-gon
    _obj("N2", _sliver_strip(True))
    r = run("topology.repair", object="N2", fix_new_ngons="triangulate", **kw)
    assert _sides("N2") == [3, 3, 3, 4, 4, 5] and r["changes"]["new_ngons_remaining"] == 0
    assert "ngon_tris_joined_to_quads" not in r["changes"]
    # stray apex (no other face uses it): the vertex is dissolved and the original quad comes back
    _obj("N3", _sliver_strip(False))
    r = run("topology.repair", object="N3", **kw)
    ch = r["changes"]
    assert ch["ngons_created_by_degenerate_removal"] == 1 and ch["ngon_stray_verts_dissolved"] == 1, ch
    assert ch["ngons_triangulated"] == 0 and ch["new_ngons_remaining"] == 0
    assert _sides("N3") == [4, 5] and r["after"]["verts"] == 9 and r["after"]["tri_faces"] == 0
    co = sorted(tuple(round(c, 6) for c in v.co) for v in bpy.data.objects["N3"].data.vertices if v.co.z < 1)
    assert co == [(0, 0, 0), (0, 1, 0), (1, 0, 0), (1, 1, 0)], co
    # a clean mesh reports zero and is unchanged
    _cube("NC")
    r = run("topology.repair", object="NC")
    assert r["changes"]["ngons_created_by_degenerate_removal"] == 0 and r["changes"]["new_ngons_remaining"] == 0
    assert _sides("NC") == [4] * 6 and "_mf_sides" not in bpy.data.objects["NC"].data.attributes
    assert executor.execute("topology.repair", {"object": "NC", "fix_new_ngons": "retopo"})["status"] == "invalid"



def _two_touching_cubes(name="Pair"):
    """One mesh, two closed unit cubes sharing the x = 0.5 face: 4 coincident vertex pairs, 2 shells."""
    def build(bm):
        bmesh.ops.create_cube(bm, size=1.0)
        r = bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.translate(bm, verts=r["verts"], vec=(1.0, 0.0, 0.0))
    return _obj(name, build)


def test_repair_does_not_weld_separate_closed_shells():
    """Backlog #27: merge_duplicates welded the coincident corners of two touching solids -> 3-face edges, ok."""
    _two_touching_cubes("Pair")
    m0 = run("topology.inspect", object="Pair")["metrics"]
    assert m0["shells"] == 2 and m0["closed_shells"] == 2 and m0["non_manifold_edges"] == 0
    assert m0["duplicate_verts"] == 4 and m0["duplicate_verts_between_shells"] == 4
    r = executor.execute("topology.repair", {"object": "Pair"})
    assert r["status"] == "ok", r
    res = r["result"]
    assert res["changes"]["verts_merged"] == 0 and res["changes"]["coincident_verts_kept_between_shells"] == 4
    assert res["changes"]["non_manifold_edges_created_by_weld"] == 0 and res["introduced_non_manifold"] is False
    a = res["after"]
    assert a["verts"] == 16 and a["faces"] == 12 and a["shells"] == 2 and a["closed_shells"] == 2
    assert a["non_manifold_edges"] == 0 and a["multi_face_edges"] == 0 and a["is_manifold"]
    assert any("NOT welded" in w for w in r["warnings"]), r["warnings"]
    # forcing the weld is possible, but the damage is counted and reported instead of a silent ok
    r2 = executor.execute("topology.repair", {"object": "Pair", "merge_across_shells": True})
    assert r2["status"] == "ok", r2
    res2 = r2["result"]
    assert res2["changes"]["verts_merged"] == 4
    assert res2["changes"]["non_manifold_edges_created_by_weld"] == 4 == res2["after"]["multi_face_edges"]
    assert res2["introduced_non_manifold"] is True
    assert any("CREATED 4 non-manifold" in w for w in r2["warnings"]), r2["warnings"]


def test_repair_still_welds_open_patches_and_face_soup():
    """The shell guard must not stop the actual repair: unstitched open patches and face soup are welded."""
    def soup(bm):                                   # cube as 6 unconnected quads (24 verts, 6 open components)
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.split_edges(bm, edges=list(bm.edges))
    _obj("Soup", soup)
    m0 = run("topology.inspect", object="Soup")["metrics"]
    assert m0["verts"] == 24 and m0["duplicate_verts"] == 16 and m0["duplicate_verts_between_shells"] == 0
    res = run("topology.repair", object="Soup")
    assert res["changes"]["verts_merged"] == 16 and res["changes"]["coincident_verts_kept_between_shells"] == 0
    assert res["after"]["verts"] == 8 and res["after"]["is_watertight"] and res["after"]["closed_shells"] == 1

    def mixed(bm):                                  # closed cube + an unwelded open two-quad strip far away
        bmesh.ops.create_cube(bm, size=1.0)
        a = [bm.verts.new(c) for c in ((3, 0, 0), (4, 0, 0), (4, 1, 0), (3, 1, 0))]
        b = [bm.verts.new(c) for c in ((4, 0, 0), (5, 0, 0), (5, 1, 0), (4, 1, 0))]
        bm.faces.new(a)
        bm.faces.new(b)
    _obj("Mixed", mixed)
    res = run("topology.repair", object="Mixed")
    assert res["changes"]["verts_merged"] == 2 and res["after"]["verts"] == 8 + 6
    assert res["after"]["duplicate_verts"] == 0 and res["after"]["multi_face_edges"] == 0


def test_inspect_duplicate_verdict_respects_declared_overlaps():
    """Backlog #28 (inspect side): coincident verts between closed shells pass once overlaps are declared."""
    _two_touching_cubes("Pair2")
    v = {x["gate"]: x for x in run("topology.inspect", object="Pair2")["verdicts"]}
    assert v["duplicate_verts"]["status"] == "FAIL" and v["duplicate_verts"]["observed"] == 4
    assert "between separate closed shells" in v["duplicate_verts"]["note"]
    v = {x["gate"]: x for x in run("topology.inspect", object="Pair2", allow_self_intersections=True)["verdicts"]}
    assert v["duplicate_verts"]["status"] == "PASS" and v["duplicate_verts"]["observed"] == 0
