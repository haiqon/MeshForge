"""optimization.* : LOD chain, collision meshes, triangle budget."""
import bmesh
import bpy
from mathutils import Vector

from helpers import run, run_fail, approx
from meshforge.core import executor, ids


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


def _sphere(name="S", subdivisions=5, radius=1.0, managed=True):
    return _obj(name, lambda bm: bmesh.ops.create_icosphere(bm, subdivisions=subdivisions, radius=radius), managed)


def _managed_names():
    return sorted(o.name for o in ids.managed_collection().all_objects)


def _assert_convex_closed(o):
    """Independent check on the created mesh data (not the operation's own report)."""
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.normal_update()
    assert all(len(e.link_faces) == 2 and e.is_contiguous for e in bm.edges), "hull is not a closed manifold"
    pts = [v.co.copy() for v in bm.verts]
    size = max((p - pts[0]).length for p in pts)
    worst = max((q - f.verts[0].co).dot(f.normal) for f in bm.faces for q in pts)
    assert worst <= 1e-5 * size, f"vertex {worst} outside a face plane: not convex"
    vol = bm.calc_volume(signed=True)
    bm.free()
    assert vol > 0, "hull normals point inward"
    return vol


# ------------------------------------------------------------------ LOD
def test_lod_chain_counts_decrease_by_ratio_and_deviation_is_measured():
    src = _sphere("Rock", subdivisions=5)                        # 5120 triangles
    src.location = (3.0, 0.0, 1.0)
    bpy.context.view_layer.update()
    r = run("optimization.lod", object="Rock")
    lv = r["levels"]
    assert [l["object"] for l in lv] == ["Rock_LOD0", "Rock_LOD1", "Rock_LOD2", "Rock_LOD3"]
    assert r["source_triangles"] == 5120 and lv[0]["triangles"] == 5120
    tris = [l["triangles"] for l in lv]
    assert tris == sorted(tris, reverse=True) and len(set(tris)) == 4
    for l, ratio in zip(lv, (1.0, 0.5, 0.25, 0.1)):
        assert abs(l["triangles"] - 5120 * ratio) <= 0.05 * 5120 * ratio + 2, l
        approx(l["actual_ratio"], l["triangles"] / 5120, 1e-9)
        # the report matches the real mesh in the scene, triangulated
        o = bpy.data.objects[l["object"]]
        o.data.calc_loop_triangles()
        assert len(o.data.loop_triangles) == l["triangles"]
        assert ids.is_managed(o) and o["mf_lod_level"] == l["level"]
        approx(list(o.matrix_world.translation), [3.0, 0.0, 1.0], 1e-6)
        assert l["within_limit"]
    assert lv[0]["hausdorff"] == 0.0 and lv[0]["bbox_change"] == 0.0
    assert 0.0 < lv[1]["hausdorff"] < lv[3]["hausdorff"] < r["deviation_limit"]
    approx(r["deviation_limit"], 0.03 * lv[0]["deviation_limit"] / 0.03, 1e-9)
    assert lv[3]["bbox_change"] < 0.05
    # independent cross-check of the reported deviation
    m = run("topology.surface_deviation", a="Rock_LOD0", b="Rock_LOD3")["metrics"]
    approx(m["hausdorff"], lv[3]["hausdorff"], 0.3 * lv[3]["hausdorff"] + 1e-4)
    assert len(bpy.data.objects["Rock"].data.polygons) == 5120  # source untouched


def test_lod_rejects_excessive_deviation_and_rolls_back():
    _sphere("Low", subdivisions=2)                               # 80 triangles: 10 % cannot hold the shape
    before = _managed_names()
    n_mesh = len(bpy.data.meshes)
    r = run_fail("optimization.lod", object="Low")
    assert r["error"]["code"] == "lod_deviation" and r["rolled_back"], r
    bad = [l for l in r["error"]["details"]["levels"] if not l["within_limit"]]
    assert bad and all(l["hausdorff"] > l["deviation_limit"] for l in bad)
    assert _managed_names() == before and len(bpy.data.meshes) == n_mesh
    env = executor.execute("optimization.lod", {"object": "Low", "allow_exceed": True})
    assert env["status"] == "ok" and any("exceeds the deviation limit" in w for w in env["warnings"])
    lv = env["result"]["levels"]
    assert any(not l["within_limit"] for l in lv) and len(lv) == 4
    assert all(bpy.data.objects.get(l["object"]) is not None for l in lv)
    # explicit absolute limit is honoured
    r = run_fail("optimization.lod", object="Low", ratios=[1, 0.5], max_deviation=1e-6, base_name="Tight")
    assert r["error"]["code"] == "lod_deviation" and bpy.data.objects.get("Tight_LOD0") is None


def test_lod_bakes_modifiers_and_handles_existing_names():
    o = _obj("Box", lambda bm: bmesh.ops.create_cube(bm, size=2.0))
    o.modifiers.new("s", "SUBSURF").levels = 3                   # 6 * 64 quads = 768 triangles evaluated
    r = run("optimization.lod", object="Box", ratios=[1, 0.5])
    assert r["source_triangles"] == 768 and r["levels"][1]["triangles"] <= 400
    assert len(bpy.data.objects["Box_LOD0"].modifiers) == 0 and len(bpy.data.objects["Box"].modifiers) == 1
    assert len(bpy.data.objects["Box"].data.polygons) == 6
    r = run_fail("optimization.lod", object="Box", ratios=[1, 0.5])
    assert r["error"]["code"] == "already_exists"
    r = run("optimization.lod", object="Box", ratios=[1, 0.5, 0.25], replace=True)
    assert len(r["levels"]) == 3 and _managed_names() == ["Box", "Box_LOD0", "Box_LOD1", "Box_LOD2"]
    assert run_fail("optimization.lod", object="Box", ratios=[0.5, 1.0], replace=True)["error"]["code"] == "invalid_params"
    assert executor.execute("optimization.lod", {"object": "Box", "ratios": [1, 0]})["status"] == "invalid"
    assert executor.execute("optimization.lod", {"object": "Box", "ratios": []})["status"] == "invalid"
    assert _managed_names() == ["Box", "Box_LOD0", "Box_LOD1", "Box_LOD2"]


# ------------------------------------------------------------------ collision
def test_convex_hull_of_concave_mesh_is_convex_manifold_and_named_for_engine():
    src = _obj("Suzanne", lambda bm: bmesh.ops.create_monkey(bm))
    src.location = (1.0, 2.0, 3.0)
    src.scale = (2.0, 2.0, 2.0)
    bpy.context.view_layer.update()
    r = run("optimization.collision", object="Suzanne", engine="godot")
    assert [p["object"] for p in r["parts"]] == ["Suzanne-convcolonly"]
    hull = bpy.data.objects["Suzanne-convcolonly"]
    vol = _assert_convex_closed(hull)
    approx(vol, r["parts"][0]["volume_local"], 1e-5)
    m = run("topology.inspect", object=hull.name)["metrics"]
    assert m["is_watertight"] and m["shells"] == 1 and m["inverted_shells"] == 0
    assert r["parts"][0]["convex"] and r["parts"][0]["manifold"]
    # hull encloses the source: every source vertex is inside or on the hull
    bm = bmesh.new()
    bm.from_mesh(hull.data)
    bm.normal_update()
    planes = [(f.verts[0].co.copy(), f.normal.copy()) for f in bm.faces]
    bm.free()
    worst = max((v.co - o).dot(n) for v in src.data.vertices for o, n in planes)
    assert worst <= 1e-5
    # same world placement as the source (parented, identity local transform)
    assert hull.parent == bpy.data.objects["Suzanne"]
    for a, b in zip(hull.matrix_world, bpy.data.objects["Suzanne"].matrix_world):
        approx(list(a), list(b), 1e-6)
    assert hull.display_type == "WIRE" and hull.hide_render
    assert len(bpy.data.objects["Suzanne"].data.vertices) == 507         # source untouched
    r = run("optimization.collision", object="Suzanne", engine="unreal")
    assert r["parts"][0]["object"] == "UCX_Suzanne_01"
    r = run("optimization.collision", object="Suzanne", engine="unity", parent=False)
    assert r["parts"][0]["object"] == "Suzanne_collider" and bpy.data.objects["Suzanne_collider"].parent is None
    approx(list(bpy.data.objects["Suzanne_collider"].matrix_world.translation), [1.0, 2.0, 3.0], 1e-6)


def test_box_collision_matches_bounds():
    def build(bm):
        bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0)
        for v in bm.verts:
            v.co.x *= 2.0
            v.co.z *= 0.5
    _obj("Pill", build)
    r = run("optimization.collision", object="Pill", method="box", engine="unreal")
    assert r["parts"][0]["object"] == "UBX_Pill_01" and r["parts"][0]["verts"] == 8 and r["parts"][0]["faces"] == 6
    box = bpy.data.objects["UBX_Pill_01"]
    src = bpy.data.objects["Pill"]
    for axis in range(3):
        approx(min(v.co[axis] for v in box.data.vertices), min(v.co[axis] for v in src.data.vertices), 1e-6)
        approx(max(v.co[axis] for v in box.data.vertices), max(v.co[axis] for v in src.data.vertices), 1e-6)
    approx(_assert_convex_closed(box), r["parts"][0]["volume_local"], 1e-5)
    assert run("topology.inspect", object="UBX_Pill_01")["metrics"]["is_watertight"]


def test_convex_parts_one_hull_per_loose_part():
    def build(bm):
        bmesh.ops.create_cube(bm, size=1.0)
        r = bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.5)
        bmesh.ops.translate(bm, verts=r["verts"], vec=Vector((3.0, 0.0, 0.0)))
    _obj("Two", build)
    r = run("optimization.collision", object="Two", method="convex_parts", engine="godot")
    names = [p["object"] for p in r["parts"]]
    assert names == ["Two_01-convcolonly", "Two_02-convcolonly"]
    vols = sorted(_assert_convex_closed(bpy.data.objects[n]) for n in names)
    approx(vols[1], 1.0, 1e-5)                                  # the cube part
    assert 0.35 < vols[0] < 4.0 / 3.0 * 3.14159 * 0.125         # icosphere hull < true sphere volume
    cube_part = next(p for p in r["parts"] if abs(p["volume_local"] - 1.0) < 1e-4)
    assert cube_part["verts"] == 8 and cube_part["faces"] == 6  # coplanar triangles merged
    assert run_fail("optimization.collision", object="Two", method="convex_parts", max_parts=1,
                    replace=True)["error"]["code"] == "too_many_parts"
    assert bpy.data.objects.get("Two_01-convcolonly") is not None   # rollback restored the replaced ones
    assert run_fail("optimization.collision", object="Two", method="convex_parts")["error"]["code"] == "already_exists"


def test_collision_invalid_inputs_create_nothing():
    _obj("Flat", lambda bm: bmesh.ops.create_grid(bm, x_segments=2, y_segments=2, size=1.0))
    _sphere("Out", subdivisions=1, managed=False)
    before = sorted(o.name for o in bpy.data.objects)
    n_mesh = len(bpy.data.meshes)
    assert run_fail("optimization.collision", object="Flat")["error"]["code"] == "degenerate_hull"
    assert run_fail("optimization.collision", object="Flat", method="box")["error"]["code"] == "degenerate_hull"
    assert run_fail("optimization.collision", object="Out")["error"]["code"] == "not_managed"
    assert run_fail("optimization.collision", object="Nope")["error"]["code"] == "not_found"
    assert executor.execute("optimization.collision", {"object": "Flat", "engine": "cryengine"})["status"] == "invalid"
    assert sorted(o.name for o in bpy.data.objects) == before and len(bpy.data.meshes) == n_mesh


# ------------------------------------------------------------------ triangle budget
def test_triangle_budget_report_only_does_not_modify():
    _sphere("S", subdivisions=4)                                 # 1280 triangles
    r = run("optimization.triangle_budget", object="S", budget=5000)
    assert r["total_before"] == 1280 and r["within_budget"] and not r["applied"]
    r = run("optimization.triangle_budget", object="S", budget=500)
    assert r["within_budget"] is False and r["within_budget_before"] is False and not r["applied"]
    assert len(bpy.data.objects["S"].data.polygons) == 1280
    # report works on user objects outside the managed collection, apply does not
    _sphere("Out", subdivisions=3, managed=False)
    assert run("optimization.triangle_budget", object="Out", budget=100)["total_before"] == 320
    assert run_fail("optimization.triangle_budget", object="Out", budget=100, apply=True)["error"]["code"] == "not_managed"
    assert len(bpy.data.objects["Out"].data.polygons) == 320


def test_triangle_budget_apply_reaches_budget_without_over_decimating():
    _sphere("A", subdivisions=4)                                 # 1280
    b = _sphere("B", subdivisions=3)                             # 320
    b.location.x = 3.0
    bpy.context.view_layer.update()
    r = run("optimization.triangle_budget", objects=["A", "B"], budget=800, apply=True)
    assert r["applied"] and r["total_before"] == 1600 and r["within_budget"]
    assert 0.85 * 800 <= r["total_after"] <= 800, r["total_after"]
    real = 0
    for n in ("A", "B"):
        me = bpy.data.objects[n].data
        me.calc_loop_triangles()
        assert len(me.loop_triangles) == r["after"][n]
        real += len(me.loop_triangles)
        assert run("topology.inspect", object=n)["metrics"]["is_watertight"]
        assert r["deviation"][n]["hausdorff_relative"] < 0.05
    assert real == r["total_after"]
    assert bpy.data.objects["A"].data.name == "A"               # datablock name kept, no orphans left
    assert not [m.name for m in bpy.data.meshes if m.users == 0]


def test_triangle_budget_apply_failures_roll_back():
    o = _sphere("M", subdivisions=3)
    o.modifiers.new("s", "SUBSURF").levels = 1                   # 320 tris -> 960 quads -> 1920 tris evaluated
    r = run("optimization.triangle_budget", object="M", budget=5000)
    assert r["total_before"] == 1920
    r = run_fail("optimization.triangle_budget", object="M", budget=200, apply=True)
    assert r["error"]["code"] == "has_modifiers" and len(bpy.data.objects["M"].data.polygons) == 320
    _sphere("Tiny", subdivisions=2)                              # 80 triangles -> 8 destroys the shape
    r = run_fail("optimization.triangle_budget", object="Tiny", budget=8, apply=True)
    assert r["error"]["code"] in ("budget_deviation", "remesh_empty", "budget_unreachable"), r["error"]
    assert r["rolled_back"] and len(bpy.data.objects["Tiny"].data.polygons) == 80
    assert executor.execute("optimization.triangle_budget", {"object": "Tiny"})["status"] == "invalid"
    assert executor.execute("optimization.triangle_budget", {"object": "Tiny", "budget": 1})["status"] == "invalid"


# ------------------------------------------------------------------ backlog #15 / #21
def _warped_box(bm):
    """1 m cube whose top is slightly non-planar: one corner raised 0.5 mm (dihedral ~0.7 mrad < planar merge)."""
    bmesh.ops.create_cube(bm, size=1.0)
    v = max(bm.verts, key=lambda v: (v.co.z, v.co.x, v.co.y))
    v.co.z += 5e-4


def test_convex_hull_tolerance_is_relative_to_part_size():
    _obj("Warp", _warped_box)
    r = run("optimization.collision", object="Warp", method="convex_hull", engine="none")
    part = r["parts"][0]
    diag = 3 ** 0.5
    # the merged top quad is non-planar: a real, measured out-of-plane distance far above the old 1e-5*diag limit
    assert part["planar_simplified"] and part["max_outside"] > 1e-5 * diag, part
    assert part["max_outside"] <= part["tolerance"] and part["convex"] and part["manifold"]
    approx(part["tolerance"], 1e-3 * (diag + 0.0003), 1e-6)
    o = bpy.data.objects[part["object"]]
    assert len(o.data.polygons) == 6
    # every source vertex is inside the hull within the same relative tolerance
    src = [v.co.copy() for v in bpy.data.objects["Warp"].data.vertices]
    worst = max((q - o.data.vertices[pl.vertices[0]].co).dot(pl.normal) for pl in o.data.polygons for q in src)
    assert worst <= part["tolerance"], worst
    # the tolerance scales with the part: the same shape 100x smaller is held to a 100x tighter limit
    small = _obj("WarpS", _warped_box)
    for v in small.data.vertices:
        v.co *= 0.01
    ps = run("optimization.collision", object="WarpS", engine="none")["parts"][0]
    approx(ps["tolerance"], part["tolerance"] * 0.01, 1e-7)
    assert ps["convex"] and ps["max_outside"] <= ps["tolerance"]


def _lens(bm):
    bmesh.ops.create_icosphere(bm, subdivisions=5, radius=1.0)
    for v in bm.verts:
        v.co.z *= 0.02


def test_convex_hull_of_gently_curved_part_passes_and_fallback_keeps_triangle_hull():
    from meshforge.ops import optimization as O
    _obj("Lens", _lens)
    part = run("optimization.collision", object="Lens", engine="none")["parts"][0]
    # merged near-coplanar faces are measurably non-planar (the B04 failure range), yet within 0.1% of the size
    assert part["planar_simplified"] and 2e-5 < part["max_outside"] <= part["tolerance"], part
    simplified_faces = part["faces"]
    old = O.HULL_REL_EPS
    O.HULL_REL_EPS = 1e-5              # the old, too tight limit: simplified hull is rejected -> exact hull is kept
    try:
        r = executor.execute("optimization.collision", {"object": "Lens", "engine": "none", "replace": True})
    finally:
        O.HULL_REL_EPS = old
    assert r["status"] == "ok", r
    p2 = r["result"]["parts"][0]
    assert not p2["planar_simplified"] and p2["convex"] and p2["max_outside"] <= p2["tolerance"] < 1e-4, p2
    assert p2["faces"] == p2["triangles"] > simplified_faces
    assert any("unsimplified hull" in w for w in r["warnings"]), r["warnings"]
    _assert_convex_closed(bpy.data.objects[p2["object"]])


def test_lod_and_collision_objects_are_tagged_and_left_out_of_default_render_and_qa():
    bpy.context.scene[ids.ASSET_KEY] = "t_aux"
    src = _sphere("Rock", subdivisions=4)
    lods = [l["object"] for l in run("optimization.lod", object="Rock", ratios=[1.0, 0.5])["levels"]]
    col = run("optimization.collision", object="Rock", engine="godot")["parts"][0]["object"]
    assert [bpy.data.objects[n]["mf_role"] for n in lods] == ["lod", "lod"]
    assert bpy.data.objects[col]["mf_role"] == "collision" and "mf_role" not in src
    assert all(ids.is_auxiliary(bpy.data.objects[n]) for n in lods + [col]) and not ids.is_auxiliary(src)
    asset = {o.name for o in ids.active_asset_collection().all_objects}
    assert asset == {"Rock", col, *lods}                                   # helpers do live in the asset
    v = run("render.view", view="front", resolution=96)
    assert v["objects"] == ["Rock"] and v["excluded_auxiliary"] == lods, v["objects"]
    s = run("render.contact_sheet", cell_resolution=128)
    assert s["objects"] == ["Rock"] and s["excluded_auxiliary"] == lods
    assert s["metrics"]["triangles"] == v["metrics"]["triangles"] == 1280
    # on request: flag for LODs, explicit names for anything
    w = run("render.view", view="front", resolution=96, include_auxiliary=True)
    assert w["objects"] == ["Rock", *lods] and w["excluded_auxiliary"] == []
    e = run("render.view", view="front", resolution=96, objects=[lods[1]])
    assert e["objects"] == [lods[1]] and e["metrics"]["triangles"] < 1280
    # QA default = the asset itself
    q = run("quality.validate", profile="custom", triangle_budget=100000, require_uv=False)
    assert q["report"]["objects"] == ["Rock"] and sorted(q["excluded_auxiliary"]) == sorted(lods + [col])
    q2 = run("quality.validate", profile="custom", triangle_budget=100000, require_uv=False, include_auxiliary=True)
    assert sorted(q2["report"]["objects"]) == sorted(["Rock", col, *lods]) and q2["excluded_auxiliary"] == []


# ------------------------------------------------------------------ backlog #57 / #63 (B08)
def test_godot_box_collision_uses_the_convex_collision_only_suffix():
    _obj("Crate", lambda bm: bmesh.ops.create_cube(bm, size=1.0))
    box = run("optimization.collision", object="Crate", method="box", engine="godot")
    hull = run("optimization.collision", object="Crate", method="convex_hull", engine="godot", name="CrateHull")
    assert box["parts"][0]["object"] == "Crate-convcolonly" and hull["parts"][0]["object"] == "CrateHull-convcolonly"
    assert bpy.data.objects["Crate-convcolonly"]["mf_collision_kind"] == "box"
    # the environment proxies use the same suffix for their boxes by default
    run("env.kit_module", piece="wall", name="W", location=[4, 0, 0], snap_empties=False)
    prox = run("env.collision_proxies", objects=["W"])["proxies"]
    assert prox == ["W_00-convcolonly"] and bpy.data.objects[prox[0]]["mf_env_collision_shape"] == "box"
    from meshforge.ops import export as X
    import re
    pat = re.compile(X._PROFILE["godot"]["collision"])
    assert all(pat.match(n) for n in prox + ["Crate-convcolonly", "CrateHull-convcolonly"])


def test_box_collision_from_explicit_bounds():
    src = _obj("Slab", lambda bm: bmesh.ops.create_cube(bm, size=2.0))
    src.location = (10.0, 0.0, 1.0)
    src.rotation_euler = (0.0, 0.0, 0.5)
    bpy.context.view_layer.update()
    # local-space bounds: follows the source like the automatic box, but with the given size
    r = run("optimization.collision", object="Slab", method="box", engine="godot", name="SlabLow",
            bounds={"min": [-1, -1, -1], "max": [1, 1, -0.5]})
    o = bpy.data.objects["SlabLow-convcolonly"]
    assert r["bounds"]["space"] == "local" and o.parent == src and o["mf_role"] == "collision"
    assert o["mf_collision_for"] == src["mf_uuid"] and o["mf_collision_bounds"] == "local"
    lo = [min(v.co[i] for v in o.data.vertices) for i in range(3)]
    hi = [max(v.co[i] for v in o.data.vertices) for i in range(3)]
    approx(lo, [-1, -1, -1], 1e-6)
    approx(hi, [1, 1, -0.5], 1e-6)
    approx(_assert_convex_closed(o), 2 * 2 * 0.5, 1e-5)
    approx(list(o.matrix_world.translation), [10.0, 0.0, 1.0], 1e-6)
    # world-space bounds with a source: world placement is exact although the source is rotated
    r = run("optimization.collision", object="Slab", method="box", engine="unreal", name="SlabW",
            bounds={"min": [8, -2, 0], "max": [12, 2, 0.1]}, bounds_space="world")
    w = bpy.data.objects["UBX_SlabW_01"]
    pts = [w.matrix_world @ v.co for v in w.data.vertices]
    approx([min(q[i] for q in pts) for i in range(3)], [8, -2, 0], 1e-5)
    approx([max(q[i] for q in pts) for i in range(3)], [12, 2, 0.1], 1e-5)
    assert w.parent == src and r["bounds"]["space"] == "world"
    # free-standing: no source object at all (e.g. one floor box under a whole room)
    before = _managed_names()
    r = run("optimization.collision", method="box", name="RoomFloor", bounds={"min": [0, 0, -0.2], "max": [8, 6, 0]})
    f = bpy.data.objects["RoomFloor-convcolonly"]
    assert r["source"] is None and f.parent is None and "mf_collision_for" not in f and ids.is_managed(f)
    assert f["mf_role"] == "collision" and f.display_type == "WIRE" and f.hide_render
    pts = [f.matrix_world @ v.co for v in f.data.vertices]
    approx([min(q[i] for q in pts) for i in range(3)], [0, 0, -0.2], 1e-6)
    approx([max(q[i] for q in pts) for i in range(3)], [8, 6, 0], 1e-6)
    approx(r["parts"][0]["volume_local"], 8 * 6 * 0.2, 1e-5)
    assert _managed_names() == sorted(before + ["RoomFloor-convcolonly"])
    assert run("topology.inspect", object="RoomFloor-convcolonly")["metrics"]["is_watertight"]
    # invalid requests create nothing
    state = _managed_names()
    assert run_fail("optimization.collision", method="box", bounds={"min": [0, 0, 0], "max": [1, 1, 1]}
                    )["error"]["code"] == "invalid_params"                       # no name
    assert run_fail("optimization.collision", method="box", name="Flat",
                    bounds={"min": [0, 0, 0], "max": [1, 1, 0]})["error"]["code"] == "degenerate_hull"
    assert run_fail("optimization.collision", object="Slab", method="convex_hull", name="X",
                    bounds={"min": [0, 0, 0], "max": [1, 1, 1]})["error"]["code"] == "invalid_params"
    assert run_fail("optimization.collision", method="box", name="X")["error"]["code"] == "invalid_params"
    assert _managed_names() == state


def test_scene_set_role_tags_hand_made_collision_as_auxiliary():
    bpy.context.scene[ids.ASSET_KEY] = "t_role"
    _sphere("Console", subdivisions=3)
    col = _obj("Console_hand-convcolonly", lambda bm: bmesh.ops.create_cube(bm, size=2.2))
    assert not ids.is_auxiliary(col)
    # untagged, the hand-made collision mesh is rendered and validated like a real part of the asset
    assert run("render.view", view="front", resolution=96)["objects"] == ["Console", col.name]
    r = run("scene.set_role", objects=[col.name], role="collision", collision_for="Console")
    assert r["tagged"] == [{"name": col.name, "role": "collision", "walkable": False, "auxiliary": True}]
    assert col["mf_role"] == "collision" and col["mf_collision_for"] == bpy.data.objects["Console"]["mf_uuid"]
    assert col.display_type == "WIRE" and col.hide_render and r["objects"][0]["role"] == "collision"
    v = run("render.view", view="front", resolution=96)
    assert v["objects"] == ["Console"] and v["excluded_auxiliary"] == []          # collision is never a render default
    q = run("quality.validate", profile="custom", triangle_budget=100000, require_uv=False)
    assert q["report"]["objects"] == ["Console"] and q["excluded_auxiliary"] == [col.name]
    ins = run("scene.inspect", include_auxiliary=False)
    assert [o["name"] for o in ins["objects"]] == ["Console"] and ins["auxiliary"] == {"count": 1, "included": False}
    # LOD role, and clearing
    lod = _sphere("Console_LOD1_hand", subdivisions=1)
    run("scene.set_role", objects=[lod.name], role="lod")
    assert lod["mf_role"] == "lod" and lod.display_type == "TEXTURED" and not lod.hide_render
    assert run("render.view", view="front", resolution=96)["excluded_auxiliary"] == [lod.name]
    rev = int(col["mf_rev"])
    r = run("scene.set_role", objects=[col.name, lod.name], role="none")
    assert "mf_role" not in col and "mf_collision_for" not in col and "mf_role" not in lod
    assert col.display_type == "TEXTURED" and not col.hide_render and int(col["mf_rev"]) == rev + 1
    assert [t["auxiliary"] for t in r["tagged"]] == [False, False]
    assert run("render.view", view="front", resolution=96)["objects"] == ["Console", col.name, lod.name]
    # invalid requests change nothing
    _sphere("UserMesh", subdivisions=1, managed=False)
    cn = col.name                      # a rolled-back operation invalidates Python object references
    assert run_fail("scene.set_role", objects=["UserMesh"], role="collision")["error"]["code"] == "not_managed"
    assert run_fail("scene.set_role", objects=[cn])["error"]["code"] == "invalid_params"
    bad = run_fail("scene.set_role", objects=[cn], role="lod", collision_for="Console")
    assert bad["error"]["code"] == "invalid_params"
    bad = run_fail("scene.set_role", objects=[cn], role="collision", walkable=True)
    assert bad["error"]["code"] == "invalid_params"
    assert run_fail("scene.set_role", objects=[cn], role="banana")["status"] != "ok"
    col, user = bpy.data.objects[cn], bpy.data.objects["UserMesh"]
    assert "mf_role" not in col and "mf_role" not in user and "mf_walkable" not in col
