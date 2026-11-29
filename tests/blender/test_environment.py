"""Environment kit: exact grid bounds, door/stair numbers, layout instancing, grid validation,
navigation clearance, collision proxy naming, prop placement rules, lighting."""
import json
import math

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from helpers import approx, run, run_fail
from meshforge.core import executor, ids

PLAN = dict(name="Plan", map=["AABBCC", "AABBCC"],
            doors=[{"x": 1, "y": 0, "side": "E"}, {"x": 3, "y": 0, "side": "E"}])
DOOR_AB = (3.9, 1.0)
DOOR_BC = (7.9, 1.0)


def _bounds(o):
    cs = [v.co for v in o.data.vertices]
    return [min(c[i] for c in cs) for i in range(3)], [max(c[i] for c in cs) for i in range(3)]


def _manifold(o):
    bm = bmesh.new()
    bm.from_mesh(o.data)
    ok = all(e.is_manifold for e in bm.edges) and len(bm.faces) > 0
    vol = bm.calc_volume(signed=True)
    bm.free()
    return ok, vol


def _opening(o, x, y, z):
    """Distances to the solid from a point inside an opening (local space): +x, -x, +z, -z."""
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bvh = BVHTree.FromBMesh(bm)
    p = Vector((x, y, z))
    d = [bvh.ray_cast(p, Vector(v))[3] for v in ((1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1))]
    bm.free()
    return d


def _state():
    return (sorted(o.name for o in bpy.data.objects), sorted(c.name for c in bpy.data.collections),
            len(bpy.data.meshes))


def _box(name, loc, size):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co = Vector((v.co.x * size[0], v.co.y * size[1], v.co.z * size[2]))
    bm.to_mesh(me)
    bm.free()
    o = ids.new_object(name, me)
    o.location = loc
    bpy.context.view_layer.update()
    return o


def test_wall_and_door_bounds_exact():
    r = run("env.kit_module", piece="wall")
    o = bpy.data.objects[r["objects"][0]["name"]]
    lo, hi = _bounds(o)
    approx(lo, [0, 0, 0], 1e-6)
    approx(hi, [2.0, 0.2, 3.0], 1e-6)
    ok, vol = _manifold(o)
    assert ok
    approx(vol, 2.0 * 0.2 * 3.0, 1e-5)
    assert o["mf_env_kit"] == "meshforge.brutalist_kit" and o["mf_env_kit_version"] == "1.0"
    assert o["mf_env_grid"] == 2.0 and "procedural" in o["mf_env_provenance"]
    snaps = {c["mf_env_snap"]: c for c in o.children}
    assert set(snaps) == {"left", "right", "top"} and all(c.name.startswith("SNAP_") for c in o.children)
    approx(list(snaps["right"].matrix_world.translation), [2, 0, 0], 1e-6)
    out = snaps["right"].matrix_world.to_3x3() @ Vector((0, 1, 0))  # outward axis
    approx(list(out), [1, 0, 0], 1e-6)

    r = run("env.kit_module", piece="wall_door", name="Door", door_width=1.1, door_height=2.2, width=4.0)
    d = bpy.data.objects["Door"]
    lo, hi = _bounds(d)
    approx(lo, [0, 0, 0], 1e-6)
    approx(hi, [4.0, 0.2, 3.0], 1e-6)
    ok, vol = _manifold(d)
    assert ok
    approx(vol, (4.0 * 3.0 - 1.1 * 2.2) * 0.2, 1e-5)
    px, nx, pz, nz = _opening(d, 2.0, 0.1, 1.0)
    approx(px + nx, 1.1, 1e-5)
    assert nz is None  # open down to the floor
    approx(pz + 1.0, 2.2, 1e-5)
    approx(r["metrics"]["door"]["offset"], 1.45, 1e-9)
    assert r["metrics"]["door"]["clear_width"] == 1.1 and r["metrics"]["door"]["clear_height"] == 2.2
    run_fail("env.kit_module", piece="wall", width=2.5)          # not a grid multiple
    run_fail("env.kit_module", piece="wall_door", door_width=2.0)  # does not fit


def test_default_door_and_window_openings():
    run("env.kit_module", piece="wall_door", name="D")
    px, nx, pz, nz = _opening(bpy.data.objects["D"], 1.0, 0.1, 1.0)
    approx(px + nx, 1.0, 1e-5)
    approx(pz + 1.0, 2.1, 1e-5)
    run("env.kit_module", piece="wall_window", name="W")
    px, nx, pz, nz = _opening(bpy.data.objects["W"], 1.0, 0.1, 1.5)
    approx(px + nx, 1.0, 1e-5)
    approx(pz + nz, 1.2, 1e-5)
    approx(1.5 - nz, 0.9, 1e-5)


def test_brutalist_styling_real_geometry():
    plain = run("env.kit_module", piece="wall_door", name="Plain")
    r = run("env.kit_module", piece="wall_door", name="Styled", chamfer=0.02, panel_inset=0.25,
            panel_depth=0.03, ribs=2, board_form=0.15, location=[4, 0, 0])
    o = bpy.data.objects["Styled"]
    lo, hi = _bounds(o)
    approx(lo, [0, 0, 0], 1e-6)       # bounds stay exactly grid sized
    approx(hi, [2.0, 0.2, 3.0], 1e-6)
    ok, vol = _manifold(o)
    assert ok and r["metrics"]["watertight"]
    assert vol < plain["metrics"]["volume"] - 0.01, (vol, plain["metrics"]["volume"])
    assert r["metrics"]["chamfered_edges"] > 0 and r["metrics"]["style"]["grooves"] == 19
    assert len(o.data.polygons) > 10 * len(bpy.data.objects["Plain"].data.polygons)
    ys = sorted({round(v.co.y, 4) for v in o.data.vertices})
    assert 0.17 in ys and 0.194 in ys and 0.164 in ys, ys   # panel, groove, groove inside panel
    px, nx, pz, nz = _opening(o, 1.0, 0.1, 1.0)             # chamfers never narrow the clear opening
    approx(px + nx, 1.0, 1e-5)
    approx(pz + 1.0, 2.1, 1e-5)
    # both faces styled removes more material
    r2 = run("env.kit_module", piece="wall", name="Both", panel_inset=0.3, style_sides="both", location=[8, 0, 0])
    approx(r2["metrics"]["volume"], 1.2 - 2 * (1.4 * 2.4 * 0.03), 1e-5)
    run_fail("env.kit_module", piece="wall", chamfer=0.2)
    run_fail("env.kit_module", piece="wall", panel_inset=0.3, panel_depth=0.2)


def test_stairs_rise_run_limits():
    r = run("env.kit_module", piece="stairs")
    st = r["metrics"]["stairs"]
    assert st["steps"] == 17
    approx(st["rise"], 3.0 / 17, 1e-9)
    approx(st["run"], 6.0 / 17, 1e-9)
    assert st["rise"] <= 0.18 and st["run"] >= 0.28
    o = bpy.data.objects[r["objects"][0]["name"]]
    lo, hi = _bounds(o)
    approx(lo, [0, 0, 0], 1e-6)
    approx(hi, [2.0, 6.0, 3.0], 1e-6)
    ok, vol = _manifold(o)
    assert ok
    approx(vol, 2.0 * st["run"] * st["rise"] * 17 * 18 / 2, 1e-4)
    zs = sorted({round(v.co.z, 5) for v in o.data.vertices})
    assert len(zs) == 18 and max(b - a for a, b in zip(zs, zs[1:])) <= 0.18 + 1e-5
    before = _state()
    f = run_fail("env.kit_module", piece="stairs", steps=10)
    assert f["error"]["code"] == "stair_rise_too_high", f
    f = run_fail("env.kit_module", piece="stairs", stair_length=4.0)
    assert f["error"]["code"] == "stair_run_too_short", f
    assert _state() == before
    r = run("env.kit_module", piece="ramp", name="Ramp")
    approx(r["metrics"]["ramp"]["slope"], 1 / 12, 1e-9)
    approx(r["metrics"]["size"], [2.0, 6.0, 0.5], 1e-6)
    assert run_fail("env.kit_module", piece="ramp", ramp_length=2.0)["error"]["code"] == "ramp_too_steep"
    run("env.kit_module", piece="ramp", name="Steep", ramp_length=2.0, accessible=False)


def test_other_pieces_watertight():
    exp = {"floor": [2, 2, 0.2], "ceiling": [2, 2, 0.2], "corner_inner": [2, 2, 3], "corner_outer": [0.2, 0.2, 3],
           "pillar": [0.4, 0.4, 3], "doorway_frame": [1.2, 0.2, 2.2], "railing": [2, 0.05, 1.0]}
    for i, (piece, size) in enumerate(exp.items()):
        r = run("env.kit_module", piece=piece, name=f"P_{piece}", location=[4 * i, 0, 0], chamfer=0.01)
        o = bpy.data.objects[f"P_{piece}"]
        lo, hi = _bounds(o)
        approx([hi[k] - lo[k] for k in range(3)], size, 1e-6)
        ok, vol = _manifold(o)
        assert ok and vol > 0, piece
        assert len(o.children) == len(r["metrics"]["snap_points"]) >= 2
    px, nx, pz, nz = _opening(bpy.data.objects["P_doorway_frame"], 0.6, 0.1, 1.0)
    approx(px + nx, 1.0, 1e-5)
    approx(pz + 1.0, 2.1, 1e-5)
    lo, hi = _bounds(bpy.data.objects["P_floor"])
    approx([lo[2], hi[2]], [-0.2, 0.0], 1e-6)   # floor top is the level datum


def test_layout_three_rooms_grid_and_instancing():
    r = run("env.layout", **PLAN)
    m = r["metrics"]
    assert m["modules"] == 40 and m["pieces"] == {"floor": 12, "wall": 18, "wall_door": 2,
                                                  "corner_outer": 8}, m
    # 4 room corners + 4 T-junctions get a post; wall meshes: untrimmed + left/right trimmed variants
    assert m["corner_posts"] == {"joint": 8, "fill": 0} and m["trimmed_wall_ends"] == 16
    assert m["unique_meshes"] == 6 and sorted(m["instancing"]) == [
        "corner_outer", "floor", "wall", "wall_door_tL", "wall_tL", "wall_tR"], m["instancing"]
    assert sum(v["users"] for v in m["instancing"].values()) == 40
    assert r["rooms"] == ["A", "B", "C"] and len(r["doors"]) == 2
    col = bpy.data.collections["Plan"]
    assert col.name in ids.managed_collection().children
    objs = list(col.objects)
    assert len(objs) == 40
    for o in objs:
        for i in (0, 1):
            assert abs(o.location[i] / 2.0 - round(o.location[i] / 2.0)) * 2.0 <= 1e-6, (o.name, o.location)
        assert abs(o.location.z) <= 1e-6
        assert o.data.users > 1
    meshes = {o.data.name for o in objs}
    assert len(meshes) == 6
    assert bpy.data.objects["Plan_floor_0_0_0_0"].data.users == 12
    assert bpy.data.objects["Plan_floor_0_0_0_0"].data is bpy.data.objects["Plan_floor_5_1_0_0"].data
    d = bpy.data.objects["Plan_wall_door_1_0_0_90"]
    approx(list(d.location), [4, 0, 0], 1e-6)
    c = d.matrix_world @ Vector((1.0, 0.1, 0))
    approx([c.x, c.y], list(DOOR_AB), 1e-6)
    v = run("env.validate_grid", collection="Plan")
    assert v["passed"] and v["off_grid"] == [] and v["overlaps"] == [] and v["gaps"] == [] \
        and v["duplicates"] == [], v
    assert v["corner_joints"] == 0 and v["corner_overlaps"] == []      # corner posts: nothing interpenetrates


def test_layout_cells_rotation_and_levels():
    cells = [{"x": 0, "y": 0, "piece": "floor"}]
    cells += [{"x": 0, "y": 0, "piece": "wall", "rotation": r} for r in (0, 90, 180, 270)]
    cells += [{"x": 0, "y": 0, "level": 1, "piece": "floor"}, {"x": 1, "y": 0, "piece": "stairs"}]
    r = run("env.layout", name="L", cells=cells)
    exp = {0: ([0, 0], [2, 0.2]), 90: ([1.8, 0], [2, 2]), 180: ([0, 1.8], [2, 2]), 270: ([0, 0], [0.2, 2])}
    for rot, (lo, hi) in exp.items():
        o = bpy.data.objects[f"L_wall_0_0_0_{rot}"]
        pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
        approx([min(q.x for q in pts), min(q.y for q in pts)], lo, 1e-6)
        approx([max(q.x for q in pts), max(q.y for q in pts)], hi, 1e-6)
    approx(bpy.data.objects["L_floor_0_0_1_0"].location.z, 3.2, 1e-6)
    st = json.loads(bpy.data.objects["L_stairs_1_0_0_0"]["mf_env_extra"])["stairs"]
    approx(st["height"], 3.2, 1e-9)       # stairs span the level pitch
    assert st["rise"] <= 0.18 and st["steps"] == 18
    assert r["metrics"]["modules"] == 7


def test_layout_invalid_no_scene_change():
    run("env.kit_module", piece="pillar", name="Keep")
    before = _state()
    f = run_fail("env.layout", name="Bad", cells=[{"x": 0, "y": 0, "piece": "floor"},
                                                   {"x": 0, "y": 0, "piece": "floor"}])
    assert f["error"]["code"] == "occupancy_overlap", f
    f = run_fail("env.layout", name="Bad", cells=[{"x": 0, "y": 0, "piece": "stairs"},
                                                   {"x": 0, "y": 2, "piece": "ramp"}])
    assert f["error"]["code"] == "occupancy_overlap", f      # 3-cell stairs footprint hits the ramp
    f = run_fail("env.layout", name="Bad", map=["AB"], doors=[{"x": 0, "y": 0, "side": "E"},
                                                               {"x": 1, "y": 0, "side": "W"}])
    assert f["error"]["code"] == "occupancy_overlap", f
    assert run_fail("env.layout", name="Bad", map=["A"], doors=[{"x": 5, "y": 0, "side": "E"}])["error"]["code"] \
        == "no_wall_on_edge"
    assert run_fail("env.layout", name="Bad", map=["A"], origin=[0.5, 0, 0])["error"]["code"] == "off_grid"
    assert run_fail("env.layout", name="Bad", map=["A"], kit={"door_width": 5.0},
                    doors=[{"x": 0, "y": 0, "side": "N"}])["error"]["code"] == "door_does_not_fit"
    assert run_fail("env.layout", name="Bad", map=["A"], cells=[{"x": 0, "y": 0, "piece": "tower"}])["status"] \
        == "invalid"
    assert _state() == before
    assert run_fail("env.place_props", object="Nope")["error"]["code"] == "not_found"
    assert _state() == before


def test_validate_grid_detects_offgrid_overlap_duplicate_gap():
    run("env.layout", **PLAN)
    assert run("env.validate_grid")["passed"]
    w = bpy.data.objects["Plan_wall_2_1_0_180"]
    w.location.x += 0.013
    run("env.kit_module", piece="wall", name="Long", width=4.0, snap_empties=False)      # on grid, overlapping
    run("env.kit_module", piece="floor", name="Twin", location=[4, 2, 0], snap_empties=False)  # coincident
    v = run("env.validate_grid", collection="MESHFORGE")      # layout + loose modules (default: the layout only)
    assert not v["passed"]
    assert [e["name"] for e in v["off_grid"]] == [w.name], v["off_grid"]
    approx(v["off_grid"][0]["position_error"], 0.013, 1e-6)
    pairs = {frozenset((e["a"], e["b"])) for e in v["overlaps"]}
    assert frozenset(("Long", "Plan_wall_0_0_0_0")) in pairs and frozenset(("Long", "Plan_wall_1_0_0_0")) in pairs
    assert frozenset((w.name, "Plan_wall_3_1_0_180")) in pairs          # shifted wall runs into its neighbour
    gaps = {frozenset((e["a"], e["b"])): e for e in v["gaps"]}
    g = gaps[frozenset((w.name, "Plan_corner_outer_1_1_0_180"))]     # the T-junction post it used to touch
    assert g["axis"] == "x"
    approx(g["gap"], 0.013, 1e-6)
    assert [frozenset((e["a"], e["b"])) for e in v["duplicates"]] == [frozenset(("Twin", "Plan_floor_2_1_0_0"))]
    assert all("Long" not in (e["a"], e["b"]) for e in v["duplicates"])
    assert all(e["name"] != "Long" for e in v["off_grid"])


def test_snap_aligns_matrices():
    run("env.kit_module", piece="wall", name="A", location=[2, 4, 0], rotation=90)
    run("env.kit_module", piece="wall_door", name="B", location=[11.3, -3, 1])
    r = run("env.snap", object="B", snap="left", target="A", target_snap="right")
    assert r["metrics"]["residual"] < 1e-6
    b = bpy.data.objects["B"]
    approx(list(b.location), [2, 6, 0], 1e-6)
    approx(b.rotation_euler.z % (2 * math.pi), math.pi / 2, 1e-6)
    v = run("env.validate_grid")
    assert v["passed"], v
    run("env.snap", object="B", snap="right", target="A", target_snap="right")   # mirrored mate
    approx(list(b.location), [2, 8, 0], 1e-6)
    approx(b.rotation_euler.z % (2 * math.pi), 1.5 * math.pi, 1e-6)
    before = list(b.location)
    assert run_fail("env.snap", object="B", snap="nope", target="A", target_snap="right")["error"]["code"] \
        == "snap_not_found"
    approx(list(bpy.data.objects["B"].location), before, 1e-9)


def test_navigation_path_through_doors():
    run("env.layout", **PLAN)
    s = bpy.data.objects.new("START", None)
    bpy.context.scene.collection.objects.link(s)
    s.location = (1.0, 3.0, 0)
    r = run("env.navigation_check", collection="Plan", start="START", goal=[5, 0])
    assert r["reachable"] and r["passed"] and r["blocking_elements"] == [], r["blocking_elements"]
    straight = math.hypot(11 - 1, 1 - 3)
    assert straight <= r["path_length"] <= straight * 1.25, r["path_length"]
    approx(r["path"][0], [1.0, 3.0], 1e-6)
    approx(r["path"][-1], [11.0, 1.0], 1e-6)
    assert len(r["doors"]) == 2
    for d in r["doors"]:
        approx(d["clear_width"], 1.0, 1e-3)
        approx(d["clear_height"], 2.1, 1e-3)
        approx(d["required_width"], 0.65, 1e-9)
        assert d["passed"] and d["required_height"] == 1.8
    assert r["metrics"]["blocked_nodes"] > 0
    # the same plan without the second door: structural wall reported
    run("env.layout", name="Closed", map=PLAN["map"], doors=PLAN["doors"][:1], origin=[0, 20, 0])
    r = run("env.navigation_check", collection="Closed", start=[0, 0], goal=[5, 0])
    assert not r["reachable"] and r["path_length"] is None and not r["passed"]
    assert r["blocking_elements"] and all(b["kind"] == "module" for b in r["blocking_elements"])
    assert all("Closed_wall" in b["name"] for b in r["blocking_elements"])


def test_navigation_blocked_door_reports_blocker():
    run("env.layout", **PLAN)
    assert run("env.navigation_check", collection="Plan", start=[0, 0], goal=[5, 1])["reachable"]
    _box("Blocker", (DOOR_BC[0], DOOR_BC[1], 0.75), (0.6, 0.98, 1.5))
    r = run("env.navigation_check", collection="Plan", start=[0, 0], goal=[5, 1])
    assert not r["reachable"] and not r["passed"]
    assert {"name": "Blocker", "kind": "obstacle"} in r["blocking_elements"], r["blocking_elements"]
    doors = {d["object"]: d for d in r["doors"]}
    assert doors["Plan_wall_door_1_0_0_90"]["passed"]
    bad = doors["Plan_wall_door_3_0_0_90"]
    assert not bad["passed"] and bad["clear_width"] < 0.05 and bad["clear_height"] < 1.8, bad
    # room B is still reachable from A
    assert run("env.navigation_check", collection="Plan", start=[0, 0], goal=[3, 1])["reachable"]
    # a low box (below max_step) does not block
    bpy.data.objects["Blocker"].scale.z = 0.1
    bpy.data.objects["Blocker"].location.z = 0.075
    bpy.context.view_layer.update()
    assert run("env.navigation_check", collection="Plan", start=[0, 0], goal=[5, 1])["reachable"]


def test_navigation_narrow_door_fails_clearance():
    run("env.layout", kit={"door_width": 0.5}, **PLAN)
    r = run("env.navigation_check", collection="Plan", start=[0, 0], goal=[5, 0])
    assert len(r["doors"]) == 2 and not r["doors_ok"] and not r["passed"]
    for d in r["doors"]:
        approx(d["clear_width"], 0.5, 1e-3)
        assert not d["width_ok"] and d["height_ok"] and not d["passed"]
    assert not r["reachable"]
    assert any("wall_door" in b["name"] for b in r["blocking_elements"]), r["blocking_elements"]
    # a slimmer agent passes
    r = run("env.navigation_check", collection="Plan", start=[0, 0], goal=[5, 0], agent_radius=0.2)
    assert r["reachable"] and r["doors_ok"] and r["passed"]
    # a low door fails on height
    run("env.layout", name="Low", kit={"door_height": 1.6}, map=PLAN["map"], doors=PLAN["doors"], origin=[0, 20, 0])
    r = run("env.navigation_check", collection="Low", start=[0, 0], goal=[5, 0])
    assert all(not d["height_ok"] and d["width_ok"] for d in r["doors"]) and not r["reachable"]
    for d in r["doors"]:
        approx(d["clear_height"], 1.6, 1e-3)


def test_navigation_stair_limits_reported():
    run("env.layout", name="S", cells=[{"x": 0, "y": 0, "piece": "floor"}, {"x": 1, "y": 0, "piece": "floor"},
                                       {"x": 3, "y": 0, "piece": "stairs"}])
    r = run("env.navigation_check", collection="S", start=[0, 0], goal=[1, 0])
    assert r["reachable"] and len(r["stairs"]) == 1 and r["stairs"][0]["passed"] and r["stairs_ok"]
    approx(r["path_length"], 2.0, 1e-6)
    r = run("env.navigation_check", collection="S", start=[0, 0], goal=[1, 0], max_step=0.15)
    assert not r["stairs_ok"] and not r["passed"] and r["reachable"]


def test_collision_proxies_naming():
    run("env.layout", **PLAN)
    before_mod = len(bpy.data.collections["Plan"].objects)
    r = run("env.collision_proxies", collection="Plan", engine="godot")
    assert r["metrics"]["proxies"] == 12 + 18 + 2 * 3 + 8 and r["metrics"]["unique_meshes"] == 8
    assert all(n.endswith("-col") for n in r["proxies"])
    assert "Plan_wall_0_0_0_0_00-col" in r["proxies"]
    door = bpy.data.objects["Plan_wall_door_1_0_0_90"]
    prox = [c for c in door.children if "mf_env_collision_of" in c]
    assert len(prox) == 3 and all(ids.is_managed(c) for c in prox)
    bpy.context.view_layer.update()
    centre = Vector((DOOR_AB[0], DOOR_AB[1], 1.0))
    vol = 0.0
    for c in prox:
        pts = [c.matrix_world @ Vector(b) for b in c.bound_box]
        lo = [min(q[i] for q in pts) for i in range(3)]
        hi = [max(q[i] for q in pts) for i in range(3)]
        assert not all(lo[i] - 1e-6 <= centre[i] <= hi[i] + 1e-6 for i in range(3)), c.name
        vol += (hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2])
    approx(vol, (1.8 * 3 - 1.0 * 2.1) * 0.2, 1e-5)    # exactly the (corner-trimmed) wall minus the door opening
    # proxies do not disturb navigation
    assert run("env.navigation_check", collection="Plan", start=[0, 0], goal=[5, 0])["reachable"]
    r = run("env.collision_proxies", collection="Plan", engine="unreal")
    assert r["metrics"]["removed"] == 44 and len(r["proxies"]) == 44
    assert all(n.startswith("UCX_") and n[-3] == "_" and n[-2:].isdigit() for n in r["proxies"])
    assert "UCX_Plan_wall_door_1_0_0_90_02" in r["proxies"]
    assert not [o for o in bpy.data.objects if o.name.endswith("-col")]
    assert len([o for o in bpy.data.collections["Plan"].objects if "mf_env_collision_of" not in o]) == before_mod
    run("env.kit_module", piece="stairs", name="St", location=[20, 0, 0], snap_empties=False)
    r = run("env.collision_proxies", objects=["St"], engine="godot", godot_suffix="-convcol")
    assert r["proxies"] == ["St_00-convcol"] and r["metrics"]["convex"] == 1
    c = bpy.data.objects["St_00-convcol"]
    assert len(c.data.vertices) == 10
    ok, vol = _manifold(c)
    assert ok and vol > _manifold(bpy.data.objects["St"])[1]


def _props_scene():
    run("env.layout", **PLAN)
    _box("Crate", (0, -10, 0.25), (0.5, 0.5, 0.5))


def test_place_props_keep_clear_and_determinism():
    path = [[1.0, 1.0], [11.0, 1.0]]
    zone = {"center": [10.0, 3.0], "radius": 1.0}
    args = dict(object="Crate", collection="Plan", count=40, spacing=1.2, door_clearance=1.0,
                paths=[path], path_clearance=0.5, keep_clear=[zone], seed=7)
    _props_scene()
    a = run("env.place_props", **args)
    n = a["metrics"]["placed"]
    assert 6 <= n < 40 and a["collection"] == "ENV_PROPS"
    R = 0.25
    pts = [pl["location"] for pl in a["placements"]]
    for x, y, z in pts:
        assert abs(z) < 1e-6
        for dx, dy in (DOOR_AB, DOOR_BC):
            assert math.hypot(x - dx, y - dy) >= 1.0 + R - 1e-6
        assert math.hypot(x - min(max(x, 1.0), 11.0), y - 1.0) >= 0.5 + R - 1e-6   # distance to the path
        assert math.hypot(x - 10.0, y - 3.0) >= 1.0 + R - 1e-6
        assert 0.2 + R <= x <= 12 - 0.2 - R + 1e-6 and 0.2 + R <= y <= 4 - 0.2 - R + 1e-6   # inside rooms
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            assert math.hypot(pts[i][0] - pts[j][0], pts[i][1] - pts[j][1]) >= 1.2 - 1e-6
    crate = bpy.data.objects["Crate"]
    assert crate.data.users == n + 1 and len(pts) == n
    assert all(o.data is crate.data and ids.is_managed(o) for o in bpy.data.collections["ENV_PROPS"].objects)
    assert a["metrics"]["rejected"]["door"] > 0 and a["metrics"]["rejected"]["path"] > 0
    # props keep the route walkable
    assert run("env.navigation_check", collection="Plan", start=[0, 0], goal=[5, 0])["reachable"]
    # same seed in a fresh scene -> identical placement; other seed -> different
    bpy.ops.wm.read_homefile(use_empty=True)
    _props_scene()
    b = run("env.place_props", **args)
    assert b["placements"] == a["placements"]
    bpy.ops.wm.read_homefile(use_empty=True)
    _props_scene()
    c = run("env.place_props", **{**args, "seed": 8})
    assert c["placements"] != a["placements"]
    # in_rooms mode respects walls and rejects impossible requests without changing the scene
    d = run("env.place_props", object="Crate", collection="Plan", mode="in_rooms", count=5, spacing=1.5,
            into="ROOM_PROPS", seed=1)
    assert d["metrics"]["placed"] == 5
    before = _state()
    f = run_fail("env.place_props", object="Crate", collection="Plan", count=3, min_count=3, spacing=1.0,
                 keep_clear=[{"center": [6, 2], "radius": 50}], into="NEW_PROPS")
    assert f["error"]["code"] == "no_valid_placement" and _state() == before


def test_lighting_setup_inside_managed_collection():
    run("env.layout", **PLAN)
    run("env.kit_module", piece="pillar", name="Landmark", location=[6, 2, 0], snap_empties=False)
    r = run("env.lighting_setup", collection="Plan", every=2, energy=150, color_temperature=3000,
            landmark={"target": "Landmark", "energy": 800})
    assert r["metrics"]["practical"] == 3 and r["metrics"]["lights"] == 4
    approx(r["metrics"]["total_power_w"], 3 * 150 + 800, 1e-3)
    lights = [o for o in bpy.data.objects if o.type == "LIGHT"]
    assert len(lights) == 4 and all(ids.is_managed(o) for o in lights)
    prac = [o for o in lights if o["mf_env_light"] == "practical"]
    assert all(o.data.type == "AREA" and o.data.energy == 150 for o in prac)
    assert sorted(tuple(round(v, 4) for v in o.location) for o in prac) == \
        [(1.0, 1.0, 2.85), (5.0, 1.0, 2.85), (9.0, 1.0, 2.85)]
    col = prac[0].data.color
    assert col[0] > col[1] > col[2] > 0      # 3000 K is warm
    spot = next(o for o in lights if o["mf_env_light"] == "landmark")
    bpy.context.view_layer.update()
    aim = (spot.matrix_world.to_3x3() @ Vector((0, 0, -1))).normalized()
    to = (Vector((6, 2, 0)) - spot.matrix_world.translation).normalized()
    assert aim.dot(to) > 0.9999 and spot.data.type == "SPOT" and spot.data.energy == 800
    cold = run("env.lighting_setup", collection="Plan", into="COLD", light_type="POINT", color_temperature=8000)
    assert cold["metrics"]["lights"] == 12
    c2 = cold["metrics"]["color_linear_rgb"]
    assert c2[2] > c2[0]
    before = _state()
    run_fail("env.lighting_setup", collection="Missing")
    run_fail("env.lighting_setup", collection="Plan", energy=-5)
    assert _state() == before


# ------------------------------------------------------------------ backlog #37 #38 #39 #43 #44 #47 (B07)
def _world_box(o):
    pts = [o.matrix_world @ v.co for v in o.data.vertices]
    return [min(q[i] for q in pts) for i in range(3)], [max(q[i] for q in pts) for i in range(3)]


def _solid_overlaps(objs, tol=1e-6):
    """Pairs of module meshes whose real (vertex) world boxes interpenetrate."""
    boxes = [(o.name, *_world_box(o)) for o in objs]
    out = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i], boxes[j]
            if all(min(a[2][k], b[2][k]) - max(a[1][k], b[1][k]) > tol for k in range(3)):
                out.append((a[0], b[0]))
    return out


def test_layout_corner_posts_remove_wall_overlap():
    """#37/#38: a room's walls no longer interpenetrate at the corners; a post takes each corner."""
    r = run("env.layout", name="Room", map=["A"])
    m = r["metrics"]
    assert m["pieces"] == {"floor": 1, "wall": 4, "corner_outer": 4}, m
    assert m["corner_posts"] == {"joint": 4, "fill": 0} and m["trimmed_wall_ends"] == 8
    assert m["corner_joints"] == 0 and m["z_fighting_corners"] == 0 and m["overlaps"] == 0 and m["gaps"] == 0
    objs = [o for o in bpy.data.collections["Room"].objects if o["mf_env_kind"] != "floor"]
    assert _solid_overlaps(objs) == []
    # exact geometry: the S wall spans x 0.2..1.8, the posts fill the four 0.2 x 0.2 corner squares
    lo, hi = _world_box(bpy.data.objects["Room_wall_0_0_0_0"])
    approx(lo, [0.2, 0.0, 0.0], 1e-6)
    approx(hi, [1.8, 0.2, 3.0], 1e-6)
    exp = {0: ([0, 0], [0.2, 0.2]), 90: ([1.8, 0], [2, 0.2]), 180: ([1.8, 1.8], [2, 2]), 270: ([0, 1.8], [0.2, 2])}
    for rot, (plo, phi) in exp.items():
        post = bpy.data.objects[f"Room_corner_outer_0_0_0_{rot}"]
        assert post["mf_env_corner_post"] == "joint"
        lo, hi = _world_box(post)
        approx(lo[:2], plo, 1e-6)
        approx(hi[:2], phi, 1e-6)
        approx([lo[2], hi[2]], [0.0, 3.0], 1e-6)
    # walls + posts tile the wall ring exactly: total volume = ring area * height
    vol = sum(_manifold(o)[1] for o in objs)
    approx(vol, (2 * 2 - 1.6 * 1.6) * 3.0, 1e-5)
    assert all(_manifold(o)[0] for o in objs)
    # pivots stay on the grid and the trimmed walls keep their grid snap points
    w = bpy.data.objects["Room_wall_0_0_0_0"]
    approx(list(w.location), [0, 0, 0], 1e-9)
    assert json.loads(w["mf_env_snaps"])["right"][0] == [2.0, 0, 0]
    assert json.loads(w["mf_env_bounds"]) == [[0.2, 0, 0], [1.8, 0.2, 3.0]]
    v = run("env.validate_grid", collection="Room")
    assert v["passed"] and v["corner_joints"] == 0 and v["corner_overlaps"] == [] and v["gaps"] == []


def test_layout_legacy_overlap_is_reported_as_z_fighting():
    """#37: the legacy mode still builds, but the real overlap is counted and warned about."""
    env = executor.execute("env.layout", {"name": "Old", "map": ["A"], "corners": "overlap"})
    assert env["status"] == "ok", env
    m = env["result"]["metrics"]
    assert m["pieces"] == {"floor": 1, "wall": 4} and m["corner_posts"] == {"joint": 0, "fill": 0}
    assert m["corner_joints"] == 4 and m["z_fighting_corners"] == 4
    approx(m["corner_overlap_volume"], 4 * 0.2 * 0.2 * 3.0, 1e-6)
    assert any("z-fighting" in w for w in env["warnings"]), env["warnings"]
    walls = [o for o in bpy.data.collections["Old"].objects if o["mf_env_kind"] == "wall"]
    assert len(_solid_overlaps(walls)) == 4
    env = executor.execute("env.validate_grid", {"collection": "Old"})
    v = env["result"]
    assert v["passed"] and len(v["corner_overlaps"]) == 4 and v["metrics"]["z_fighting_corners"] == 4
    assert any("z-fighting" in w for w in env["warnings"])
    c = v["corner_overlaps"][0]
    approx(c["extent"], [0.2, 0.2, 3.0], 1e-6)
    approx(c["volume"], 0.12, 1e-6)
    assert "+z" in c["coplanar_faces"] and "-z" in c["coplanar_faces"] and len(c["coplanar_faces"]) >= 3
    strict = run("env.validate_grid", collection="Old", strict_corners=True)
    assert not strict["passed"]


def test_layout_outer_corner_notch_gets_a_post():
    """#38: the reflex corner of an L-shaped room is filled by a post instead of leaving a 0.2 m notch."""
    r = run("env.layout", name="L", map=["A.", "AA"])
    m = r["metrics"]
    assert m["corner_posts"] == {"joint": 5, "fill": 1}, m
    fill = [o for o in bpy.data.collections["L"].objects if o.get("mf_env_corner_post") == "fill"]
    assert [o.name for o in fill] == ["L_corner_outer_0_0_0_180"]
    lo, hi = _world_box(fill[0])
    approx(lo[:2], [1.8, 1.8], 1e-6)          # the notch square at the reflex vertex (2, 2), inside cell (0, 0)
    approx(hi[:2], [2.0, 2.0], 1e-6)
    # the two walls ending at the notch touch the post face to face (no gap, no overlap)
    n_wall = _world_box(bpy.data.objects["L_wall_1_0_0_180"])
    e_wall = _world_box(bpy.data.objects["L_wall_0_1_0_90"])
    approx(n_wall[0][0], 2.0, 1e-6)
    approx([n_wall[0][1], n_wall[1][1]], [1.8, 2.0], 1e-6)
    approx(e_wall[0][1], 2.0, 1e-6)
    approx([e_wall[0][0], e_wall[1][0]], [1.8, 2.0], 1e-6)
    objs = [o for o in bpy.data.collections["L"].objects if o["mf_env_kind"] != "floor"]
    assert _solid_overlaps(objs) == []
    v = run("env.validate_grid", collection="L")
    assert v["passed"] and v["corner_joints"] == 0
    legacy = run("env.layout", name="L2", map=["A.", "AA"], corners="overlap", origin=[20, 0, 0])
    assert legacy["metrics"]["corner_posts"] == {"joint": 0, "fill": 0} and legacy["metrics"]["corner_joints"] == 5
    # the door of a trimmed door wall stays where the untrimmed module has it
    run("env.layout", name="D", map=["A"], doors=[{"x": 0, "y": 0, "side": "S"}], origin=[40, 0, 0])
    d = bpy.data.objects["D_wall_door_0_0_0_0"]
    x0, dw, dh, t = json.loads(d["mf_env_extra"])["door"]
    approx([x0, dw, dh], [0.5, 1.0, 2.1], 1e-9)
    free = _opening(d, 1.0, 0.1, 1.0)
    approx(free[0], 0.5, 1e-5)
    approx(free[1], 0.5, 1e-5)
    nav = run("env.navigation_check", collection="D", start=[0, 0], goal=[0, 0])
    approx(nav["doors"][0]["clear_width"], 1.0, 1e-3)


def test_kit_module_trim_parameters():
    r = run("env.kit_module", piece="wall_window", name="TW", trim_left=0.2, trim_right=0.3)
    assert r["metrics"]["bounds_min"] == [0.2, 0, 0] and r["metrics"]["bounds_max"] == [1.7, 0.2, 3.0]
    lo, hi = _bounds(bpy.data.objects["TW"])
    approx(lo, [0.2, 0, 0], 1e-6)
    approx(hi, [1.7, 0.2, 3.0], 1e-6)
    assert r["metrics"]["window"][0] == 0.5 and r["metrics"]["watertight"]
    free = _opening(bpy.data.objects["TW"], 1.0, 0.1, 1.5)
    approx(free[:2], [0.5, 0.5], 1e-5)
    assert run_fail("env.kit_module", piece="wall", trim_left=1.5, trim_right=0.5)["error"]["code"] == "trim_too_large"
    assert run_fail("env.kit_module", piece="wall_door", trim_left=0.6)["error"]["code"] == "door_does_not_fit"


def test_snap_empty_names_are_stable_per_module():
    """#47: SNAP empties carry the module name, so a second module does not get SNAP_left.001."""
    a = run("env.kit_module", piece="wall", name="WA")
    b = run("env.kit_module", piece="wall", name="WB", location=[2, 0, 0])
    assert a["snap_empties"] == ["SNAP_WA_left", "SNAP_WA_right", "SNAP_WA_top"]
    assert b["snap_empties"] == ["SNAP_WB_left", "SNAP_WB_right", "SNAP_WB_top"]
    assert not any(".0" in o.name for o in bpy.data.objects)
    for n in a["snap_empties"] + b["snap_empties"]:
        e = bpy.data.objects[n]
        assert e.parent.name == n.split("_")[1] and n.endswith("_" + e["mf_env_snap"])
    r = run("env.layout", name="S", map=["A"], snap_empties=True, origin=[10, 0, 0])
    assert bpy.data.objects["SNAP_S_wall_0_0_0_90_left"].parent.name == "S_wall_0_0_0_90"
    assert not any(".0" in o.name for o in bpy.data.objects)


def test_scene_instance_shares_mesh_data():
    """#39: linked-data instances of a customised module, managed and rolled back on failure."""
    run("env.kit_module", piece="wall_door", name="Custom", chamfer=0.02)
    src = bpy.data.objects["Custom"]
    r = run("scene.instance", object="Custom",
            placements=[{"location": [2, 0, 0]}, {"location": [4, 2, 0], "rotation": [0, 0, math.pi / 2]},
                        {"location": [6, 0, 0], "name": "Named"}])
    assert r["instance_names"] == ["Custom_inst_001", "Custom_inst_002", "Named"]
    assert r["metrics"] == {"instances": 3, "shared_data": src.data.name, "data_users": 4}
    for n in r["instance_names"]:
        o = bpy.data.objects[n]
        assert o.data is src.data and ids.is_managed(o) and o.parent is None
        assert o[ids.UUID_KEY] != src[ids.UUID_KEY] and o["mf_instance_of"] == "Custom"
        assert o["mf_env_kind"] == "wall_door" and o["mf_env_bounds"] == src["mf_env_bounds"]
        snaps = sorted(c.name for c in o.children)
        assert snaps == [f"SNAP_{n}_left", f"SNAP_{n}_right", f"SNAP_{n}_top"], snaps
    o2 = bpy.data.objects["Custom_inst_002"]
    approx(list(o2.location), [4, 2, 0], 1e-9)
    approx(o2.rotation_euler.z, math.pi / 2, 1e-6)
    q = bpy.data.objects["SNAP_Custom_inst_002_right"].matrix_world.translation
    approx([q.x, q.y, q.z], [4, 4, 0], 1e-5)                  # snap follows the instance transform
    assert len(set(o[ids.UUID_KEY] for o in bpy.data.objects if ids.UUID_KEY in o)) == \
        len([o for o in bpy.data.objects if ids.UUID_KEY in o])
    # the instances are real kit modules: grid validation and snapping work on them
    v = run("env.validate_grid")
    assert v["metrics"]["modules"] == 4 and v["off_grid"] == [] and v["scope"]["source"] == "all_modules"
    run("env.snap", object="Named", snap="left", target="Custom_inst_001", target_snap="right")
    approx(list(bpy.data.objects["Named"].location), [4, 0, 0], 1e-6)
    # an edit of the shared mesh shows up in every instance
    nv = len(src.data.vertices)
    run("geometry.transform_elements", object="Custom_inst_001", select={"all": True}, translate=[0, 0, 0.25])
    assert len(src.data.vertices) == nv and abs(min(v.co.z for v in src.data.vertices) - 0.25) < 1e-6
    run("geometry.transform_elements", object="Custom", select={"all": True}, translate=[0, 0, -0.25])
    # failures change nothing; an undo-style rollback removes created instances
    before = _state()
    assert run_fail("scene.instance", object="Custom", placements=[{"location": [0, 0, 0], "name": "Named"}]
                    )["error"]["code"] == "already_exists"
    assert run_fail("scene.instance", object="Custom", placements=[{"location": [8, 0, 0], "name": "X1"},
                                                                  {"location": [9, 0, 0], "name": "X1"}]
                    )["error"]["code"] == "already_exists"
    assert run_fail("scene.instance", object="Custom", placements=[{"location": [0, 0, 0]}],
                    collection="NoSuchCol")["error"]["code"] == "not_found"
    assert run_fail("scene.instance", object="Custom", placements=[])["status"] == "invalid"
    assert _state() == before
    user = bpy.data.objects.new("UserObj", bpy.data.meshes.new("um"))
    bpy.context.scene.collection.objects.link(user)
    assert run_fail("scene.instance", object="UserObj", placements=[{"location": [0, 0, 0]}]
                    )["error"]["code"] == "not_managed"
    # without snap empties, into a named sub-collection
    run("env.layout", name="Tgt", map=["A"], origin=[20, 0, 0])
    r = run("scene.instance", object="Custom", placements=[{"location": [30, 0, 0]}], collection="Tgt",
            snap_empties=False)
    o = bpy.data.objects[r["instance_names"][0]]
    assert r["snap_empties"] == [] and len(o.children) == 0 and o.name in bpy.data.collections["Tgt"].objects


def test_checks_default_to_the_layout_not_every_kit_module():
    """#43: validate_grid / navigation_check without 'collection' use the single layout, not showroom modules."""
    run("env.layout", **PLAN)
    # showroom kit modules that are NOT part of the layout: one overlaps a layout wall, one blocks door A|B
    run("env.kit_module", piece="wall", name="Show_wall", width=4.0, snap_empties=False)
    run("env.kit_module", piece="pillar", name="Show_pillar", location=[4, 0, 0], pillar_size=2.0,
        snap_empties=False)
    run("env.kit_module", piece="floor", name="Show_floor", location=[40, 40, 0], snap_empties=False)
    v = run("env.validate_grid")
    assert v["passed"] and v["metrics"]["modules"] == 40, v["metrics"]
    assert v["scope"] == {"collection": "Plan", "source": "single_layout", "within": "MESHFORGE"}
    everything = run("env.validate_grid", collection="MESHFORGE")
    assert not everything["passed"] and everything["metrics"]["modules"] == 43
    assert any("Show_wall" in (e["a"], e["b"]) for e in everything["overlaps"])
    nav = run("env.navigation_check", start=[0, 0], goal=[5, 0])
    assert nav["reachable"] and nav["passed"] and nav["scope"]["collection"] == "Plan"
    assert nav["metrics"]["modules"] == 40
    approx(nav["path"][-1], [11.0, 1.0], 1e-6)
    same = run("env.navigation_check", collection="Plan", start=[0, 0], goal=[5, 0])
    assert same["path_length"] == nav["path_length"] and same["metrics"]["nodes"] == nav["metrics"]["nodes"]
    # asked for every module, the showroom pillar in the doorway does block
    allnav = run("env.navigation_check", collection="MESHFORGE", start=[0, 0], goal=[5, 0])
    assert not allnav["reachable"]
    assert allnav["blocking_elements"] and allnav["metrics"]["modules"] == 43
    assert allnav["metrics"]["collision_objects"] == nav["metrics"]["collision_objects"] + 3
    assert allnav["metrics"]["blocked_nodes"] > nav["metrics"]["blocked_nodes"]          # the 2 x 2 m pillar
    # a non-kit obstacle still blocks the default scope
    _box("Crate", (DOOR_AB[0], DOOR_AB[1], 0.75), (0.6, 0.98, 1.5))
    assert not run("env.navigation_check", start=[0, 0], goal=[5, 0])["reachable"]
    # two layouts: the default is ambiguous and says so
    run("env.layout", name="Other", map=["A"], origin=[0, 20, 0])
    f = run_fail("env.validate_grid")
    assert f["error"]["code"] == "ambiguous_collection" and f["error"]["details"]["layouts"] == ["Other", "Plan"]
    assert run_fail("env.navigation_check", start=[0, 0], goal=[1, 0])["error"]["code"] == "ambiguous_collection"
    assert run("env.validate_grid", collection="Other")["metrics"]["modules"] == 9


def test_layout_lives_inside_the_active_asset():
    """#44: asset.objects lists the modules of an env.layout made while the asset is active;
    #43: with an active asset the checks default to that asset's layout."""
    run("env.layout", name="Foreign", map=["AA"], origin=[0, 40, 0])          # before the asset: not part of it
    run("asset.create", asset="corridor_t", brief={"what": "test"})
    run("env.kit_module", piece="pillar", name="Loose", location=[20, 0, 0], snap_empties=False)
    r = run("env.layout", name="Kit", map=["A"])
    col = bpy.data.collections["Kit"]
    assert col.name in bpy.data.collections["MF_corridor_t"].children
    a = run("asset.objects")
    names = {o["name"] for o in a["objects"]}
    assert set(r["module_names"]) <= names and "Loose" in names and a["count"] == len(names) == 10
    assert a["direct_objects"] == ["Loose"] and sorted(a["sub_collections"]["Kit"]) == sorted(r["module_names"])
    assert not any(n.startswith("Foreign") for n in names)
    assert all(ids.is_managed(bpy.data.objects[n]) for n in r["module_names"])
    scoped = run("scene.inspect", scope="asset")
    assert scoped["count"] == 10
    v = run("env.validate_grid")
    assert v["scope"] == {"collection": "Kit", "source": "single_layout", "within": "MF_corridor_t"}
    assert v["metrics"]["modules"] == 9 and v["passed"]
    nav = run("env.navigation_check", start=[0, 0], goal=[0, 0])
    assert nav["scope"]["collection"] == "Kit" and nav["metrics"]["modules"] == 9
    run("asset.activate", asset=None)
    assert run_fail("env.validate_grid")["error"]["code"] == "ambiguous_collection"
