"""Rigging: armature creation, rigid binding (B02 robotic-arm chain), limits, IK, auto weights,
weight checks/normalization, deformation test, invalid input rollback."""
import math

import bmesh
import bpy
from mathutils import Matrix, Vector

from helpers import approx, run, run_fail
from meshforge.core import executor, ids

ARM_BONES = [
    {"name": "base", "head": [0, 0, 0], "tail": [0, 0, 0.5]},
    {"name": "upper", "head": [0, 0, 0.5], "tail": [0, 0, 1.5], "parent": "base", "connected": True},
    {"name": "fore", "head": [0, 0, 1.5], "tail": [0, 0, 2.3], "parent": "upper", "connected": True},
]
PARTS = {"Base": (0, 0, 0.25), "Upper": (0, 0, 1.0), "Fore": (0, 0, 1.9)}


def _box(name, center, size=(0.3, 0.3, 0.4)):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, verts=bm.verts, vec=size)
    bm.to_mesh(me)
    bm.free()
    o = ids.new_object(name, me)
    o.location = center
    return o


def _tube(name="Tube", height=2.0, radius=0.2, rings=8, segments=16):
    """Closed cylinder along +Z from z=0 with evenly spaced edge rings (deformable)."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=segments, radius1=radius, radius2=radius, depth=height)
    bmesh.ops.translate(bm, verts=bm.verts, vec=(0, 0, height / 2))
    for i in range(1, rings):
        geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
        bmesh.ops.bisect_plane(bm, geom=geom, plane_co=(0, 0, height * i / rings), plane_no=(0, 0, 1))
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
    bm.to_mesh(me)
    bm.free()
    return ids.new_object(name, me)


def _managed():
    col = bpy.data.collections.get(ids.COLLECTION)
    return sorted(o.name for o in col.all_objects) if col else []


def _world(name):
    bpy.context.view_layer.update()
    return list(bpy.data.objects[name].matrix_world.translation)


def _rx(a):
    return Matrix.Rotation(a, 4, "X")


def _expected_arm(a_upper, a_fore):
    """FK by hand: joints rotate about world X (bones point +Z with roll 0 => bone X == world X)."""
    pivot_u = Vector((0, 0, 0.5))
    up = pivot_u + _rx(a_upper) @ Vector((0, 0, 0.5))
    elbow = pivot_u + _rx(a_upper) @ Vector((0, 0, 1.0))
    fore = elbow + _rx(a_upper) @ _rx(a_fore) @ Vector((0, 0, 0.4))
    tip = elbow + _rx(a_upper) @ _rx(a_fore) @ Vector((0, 0, 0.8))
    return up, fore, tip


def _robot_arm():
    for n, c in PARTS.items():
        _box(n, c)
    run("rig.armature_create", name="ArmRig", bones=ARM_BONES)
    run("rig.bind_rigid", armature="ArmRig",
        parts=[{"object": "Base", "bone": "base"}, {"object": "Upper", "bone": "upper"},
               {"object": "Fore", "bone": "fore"}])
    run("rig.limits", armature="ArmRig", limits=[
        {"bone": "base", "min": [0, 0, 0], "max": [0, 0, 0]},
        {"bone": "upper", "min": [-1.0, 0, 0], "max": [1.0, 0, 0]},
        {"bone": "fore", "min": [0, 0, 0], "max": [2.0, 0, 0]}])


def test_armature_create_structure():
    r = run("rig.armature_create", name="ArmRig", location=[1, 2, 3], bones=ARM_BONES + [
        {"name": "helper", "head": [0.5, 0, 0], "tail": [0.5, 0, 0.2], "deform": False, "roll": 0.3}])
    arm = bpy.data.objects["ArmRig"]
    assert arm.type == "ARMATURE" and ids.is_managed(arm) and len(arm.data.bones) == 4
    assert r["objects"][0]["uuid"] == arm[ids.UUID_KEY]
    approx(list(arm.location), [1, 2, 3])
    b = arm.data.bones
    assert b["upper"].parent == b["base"] and b["fore"].parent == b["upper"] and b["upper"].use_connect
    assert b["helper"].parent is None and b["helper"].use_deform is False and b["base"].use_deform is True
    approx(b["upper"].length, 1.0, 1e-6)
    approx(list(b["fore"].tail_local), [0, 0, 2.3], 1e-6)
    assert all(pb.rotation_mode == "XYZ" for pb in arm.pose.bones)
    assert bpy.context.mode == "OBJECT" and bpy.context.view_layer.objects.active is None
    by = {x["name"]: x for x in r["bones"]}
    assert by["fore"]["parent"] == "upper" and abs(by["fore"]["length"] - 0.8) < 1e-6


def test_b02_rigid_arm_three_poses_follow_bones():
    _robot_arm()
    arm = bpy.data.objects["ArmRig"]
    for n, c in PARTS.items():  # binding keeps world placement
        o = bpy.data.objects[n]
        assert o.parent == arm and o.parent_type == "BONE", n
        approx(_world(n), list(c), 1e-6)
    assert bpy.data.objects["Fore"].parent_bone == "fore"
    for a_u, a_f in ((0.5, 0.0), (-0.8, 1.2), (1.0, 2.0)):
        r = run("rig.pose", armature="ArmRig", reset=True, bones=[
            {"bone": "upper", "rotation_euler": [a_u, 0, 0]}, {"bone": "fore", "rotation_euler": [a_f, 0, 0]}])
        up, fore, tip = _expected_arm(a_u, a_f)
        approx(_world("Base"), [0, 0, 0.25], 1e-5)
        approx(_world("Upper"), list(up), 1e-5)
        approx(_world("Fore"), list(fore), 1e-5)
        by = {b["bone"]: b for b in r["bones"]}
        approx(by["fore"]["tail_world"], list(tip), 1e-5)
        approx(by["upper"]["effective_rotation_euler"], [a_u, 0, 0], 1e-5)
        approx(by["fore"]["effective_rotation_euler"], [a_f, 0, 0], 1e-5)
    # the three poses genuinely move the parts
    assert (Vector(_world("Fore")) - Vector(PARTS["Fore"])).length > 0.5


def test_b02_limits_clamp_out_of_range_rotation():
    _robot_arm()
    arm = bpy.data.objects["ArmRig"]
    con = arm.pose.bones["upper"].constraints["MF_LimitRotation"]
    assert con.type == "LIMIT_ROTATION" and con.owner_space == "LOCAL"
    assert con.use_limit_x and con.use_limit_y and con.use_limit_z
    approx([con.min_x, con.max_x], [-1.0, 1.0], 1e-6)
    pb = arm.pose.bones["fore"]
    assert pb.use_ik_limit_x and pb.lock_ik_y and pb.lock_ik_z and not pb.lock_ik_x
    approx([pb.ik_min_x, pb.ik_max_x], [0.0, 2.0], 1e-6)
    # request far outside the limits on every axis
    r = run("rig.pose", armature="ArmRig", reset=True, bones=[
        {"bone": "upper", "rotation_euler": [3.0, 0.7, -0.4]}, {"bone": "fore", "rotation_euler": [-1.5, 0, 0]},
        {"bone": "base", "rotation_euler": [0.9, 0.9, 0.9]}])
    by = {b["bone"]: b for b in r["bones"]}
    approx(by["upper"]["effective_rotation_euler"], [1.0, 0, 0], 1e-5)   # clamped to max
    approx(by["fore"]["effective_rotation_euler"], [0.0, 0, 0], 1e-5)    # clamped to min
    approx(by["base"]["effective_rotation_euler"], [0.0, 0, 0], 1e-5)    # fully locked
    up, fore, tip = _expected_arm(1.0, 0.0)
    approx(_world("Upper"), list(up), 1e-5)
    approx(_world("Fore"), list(fore), 1e-5)
    approx(_world("Base"), [0, 0, 0.25], 1e-5)
    # BACKLOG #9: the requested angles are clamped per axis before being written (no 2*pi wrap), and reported
    approx(list(arm.pose.bones["upper"].rotation_euler), [1.0, 0.0, 0.0], 1e-6)
    approx(by["upper"]["requested"], [3.0, 0.7, -0.4], 1e-6); approx(by["upper"]["applied"], [1.0, 0, 0], 1e-5)
    assert by["upper"]["clamped"] and by["fore"]["clamped"] and by["base"]["clamped"]
    f = run_fail("rig.limits", armature="ArmRig", limits=[{"bone": "upper", "min": [1, 0, 0], "max": [0, 0, 0]}])
    assert f["error"]["code"] == "invalid_params"


def test_pose_out_of_range_euler_is_clamped_not_wrapped():
    # BACKLOG #9: yaw 3.5 rad with a +-2.967 rad (170 deg) limit must stop at the limit, not wrap to 3.5 - 2*pi
    lim = 2.967
    for axis in (0, 1, 2):
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o)
        run("rig.armature_create", name="Turret", bones=[
            {"name": "root", "head": [0, 0, 0], "tail": [0, 0, 0.3]},
            {"name": "yaw", "head": [0, 0, 0.3], "tail": [0, 0, 0.8], "parent": "root", "connected": True}])
        lo, hi = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
        lo[axis], hi[axis] = -lim, lim
        run("rig.limits", armature="Turret", limits=[{"bone": "yaw", "min": lo, "max": hi}])
        arm = bpy.data.objects["Turret"]

        def pose(angle):
            e = [0.0, 0.0, 0.0]
            e[axis] = angle
            env = executor.execute("rig.pose", {"armature": "Turret", "bones": [{"bone": "yaw", "rotation_euler": e}]})
            assert env["status"] == "ok", env
            by = {b["bone"]: b for b in env["result"]["bones"]}
            return env, by["yaw"], by["root"]

        def local_rotation():          # evaluated (constraints applied) bone rotation relative to rest
            bpy.context.view_layer.update()
            ae = arm.evaluated_get(bpy.context.evaluated_depsgraph_get())
            pb = ae.pose.bones["yaw"]
            return ae.convert_space(pose_bone=pb, matrix=pb.matrix, from_space="POSE",
                                    to_space="LOCAL").to_3x3()

        def same(m, angle):
            ref = Matrix.Rotation(angle, 3, "XYZ"[axis])
            return max(abs(a - b) for ra, rb in zip(m, ref) for a, b in zip(ra, rb)) < 1e-5

        r, b, root = pose(3.5)
        approx(b["requested"][axis], 3.5, 1e-6)
        approx(b["applied"][axis], lim, 1e-5)
        assert b["clamped"] is True, b
        assert [abs(round(v, 5)) for i, v in enumerate(b["applied"]) if i != axis] == [0.0, 0.0], b
        assert same(local_rotation(), lim) and not same(local_rotation(), 3.5 - 2 * math.pi), f"axis {axis}"
        assert any("clamped" in w for w in r["warnings"])
        assert root["requested"] is None and root["clamped"] is False
        r, b, _ = pose(-3.5)
        approx(b["applied"][axis], -lim, 1e-5)
        assert b["clamped"] is True and same(local_rotation(), -lim)
        # in range: untouched, not flagged
        r, b, _ = pose(2.5)
        approx(b["requested"][axis], 2.5, 1e-6); approx(b["applied"][axis], 2.5, 1e-5)
        assert b["clamped"] is False and same(local_rotation(), 2.5) and not r["warnings"]
    # bone without limits: nothing is clamped, large angles are reported as requested
    run("rig.armature_create", name="Free", bones=[{"name": "b", "head": [0, 0, 0], "tail": [0, 0, 1]}])
    r = run("rig.pose", armature="Free", bones=[{"bone": "b", "rotation_euler": [0, 0, 3.5]}])
    b = r["bones"][0]
    approx(b["applied"], [0, 0, 3.5], 1e-5)
    assert b["clamped"] is False


def test_ik_reaches_target():
    run("rig.armature_create", name="IKRig", bones=[
        {"name": "a", "head": [0, 0, 0], "tail": [0, 0.05, 1]},
        {"name": "b", "head": [0, 0.05, 1], "tail": [0, 0, 2], "parent": "a", "connected": True}])
    target = [0.8, 0.0, 1.2]
    r = run("rig.ik", armature="IKRig", bone="b", chain_length=2, target=target)
    assert r["distance_to_target"] <= 1e-3, r
    approx(r["effector_world"], target, 1e-3)
    arm = bpy.data.objects["IKRig"]
    con = arm.pose.bones["b"].constraints["MF_IK"]
    tgt = bpy.data.objects[r["target"]]
    assert con.type == "IK" and con.chain_count == 2 and con.target == tgt and ids.is_managed(tgt)
    # moving the target moves the effector (evaluated pose)
    tgt.location = (0.0, -1.0, 1.0)
    r2 = run("rig.pose", armature="IKRig")
    by = {b["bone"]: b for b in r2["bones"]}
    approx(by["b"]["tail_world"], [0.0, -1.0, 1.0], 1e-3)
    # unreachable target: reported honestly as a non-zero distance
    r3 = run("rig.ik", armature="IKRig", bone="b", chain_length=2, target=[5, 0, 0])
    assert r3["distance_to_target"] > 2.9 and len(arm.pose.bones["b"].constraints) == 1
    assert run_fail("rig.ik", armature="IKRig", bone="b")["error"]["code"] == "invalid_params"
    assert run_fail("rig.ik", armature="IKRig", bone="zz", target=[0, 0, 1])["error"]["code"] == "not_found"


def test_rigid_vertex_groups_and_join():
    for n, c in PARTS.items():
        _box(n, c)
    run("rig.armature_create", name="ArmRig", bones=ARM_BONES)
    parts = [{"object": "Base", "bone": "base"}, {"object": "Upper", "bone": "upper"},
             {"object": "Fore", "bone": "fore"}]
    r = run("rig.bind_rigid", armature="ArmRig", mode="vertex_groups", parts=parts, join_as="ArmSkin")
    skin = bpy.data.objects["ArmSkin"]
    assert len(skin.data.vertices) == 24 and len(skin.data.polygons) == 18
    assert [g.name for g in skin.vertex_groups] == ["base", "upper", "fore"]
    assert skin.parent == bpy.data.objects["ArmRig"] and any(m.type == "ARMATURE" for m in skin.modifiers)
    assert bpy.data.objects["Upper"].parent is None  # parts untouched
    w = run("rig.weights_check", object="ArmSkin")
    assert w["status"] == "PASS" and w["weights"]["max_normalization_error"] == 0.0, w
    assert w["weights"]["unweighted_vertices"] == 0 and w["weights"]["armature"] == "ArmRig"
    # every vertex has exactly one influence of weight 1 on the right bone
    names = {g.index: g.name for g in skin.vertex_groups}
    for v in skin.data.vertices:
        assert len(v.groups) == 1 and v.groups[0].weight == 1.0
        z = (skin.matrix_world @ v.co).z
        assert names[v.groups[0].group] == ("base" if z < 0.5 else "upper" if z < 1.5 else "fore"), z
    # rigid skin: posing must not stretch any edge and must keep the volume
    d = run("rig.deformation_test", object="ArmSkin", poses=[
        {"name": "p1", "bones": [{"bone": "upper", "rotation_euler": [0.9, 0, 0]}]},
        {"name": "p2", "bones": [{"bone": "upper", "rotation_euler": [-0.5, 0, 0]},
                                 {"bone": "fore", "rotation_euler": [1.4, 0, 0]}]},
        {"name": "p3", "bones": [{"bone": "fore", "rotation_quaternion": [0.7071068, 0, 0, 0.7071068]}]}])
    assert d["status"] == "PASS" and len(d["poses"]) == 3, d
    for pose in d["poses"]:
        assert pose["edge_stretch_max"] < 1e-5 and abs(pose["volume_change"]) < 1e-5, pose
        assert pose["max_displacement"] > 0.2, pose
    # per-object mode
    run("rig.bind_rigid", armature="ArmRig", mode="vertex_groups", parts=parts)
    up = bpy.data.objects["Upper"]
    assert [g.name for g in up.vertex_groups] == ["upper"] and up.parent == bpy.data.objects["ArmRig"]
    approx(_world("Upper"), list(PARTS["Upper"]), 1e-6)
    run("rig.pose", armature="ArmRig", bones=[{"bone": "upper", "rotation_euler": [0.5, 0, 0]}])
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev = up.evaluated_get(dg)
    center = sum(((ev.matrix_world @ v.co) for v in ev.data.vertices), Vector()) / len(ev.data.vertices)
    approx(list(center), list(_expected_arm(0.5, 0.0)[0]), 1e-5)


def test_auto_weights_normalized_and_deformation_metrics():
    _tube()
    run("rig.armature_create", name="TubeRig", bones=[
        {"name": "b1", "head": [0, 0, 0], "tail": [0, 0, 1]},
        {"name": "b2", "head": [0, 0, 1], "tail": [0, 0, 2], "parent": "b1", "connected": False}])
    env = executor.execute("rig.bind_auto", {"object": "Tube", "armature": "TubeRig"})
    # Documented expectation for this environment: bone heat works headless in Blender 4.5.
    assert env["status"] == "ok", env
    r = env["result"]
    tube = bpy.data.objects["Tube"]
    assert sorted(g.name for g in tube.vertex_groups) == ["b1", "b2"]
    assert r["weights"]["status"] == "PASS", r["weights"]
    assert r["weights"]["max_normalization_error"] <= 1e-4 and r["weights"]["unweighted_vertices"] == 0
    w = run("rig.weights_check", object="Tube")
    assert w["status"] == "PASS" and w["weights"]["max_normalization_error"] <= 1e-4, w
    assert w["weights"]["vertices_over_influence_limit"] == 0 and w["weights"]["groups_without_bones"] == []
    # weights are a real gradient: bottom ring belongs to b1, top ring to b2
    names = {g.index: g.name for g in tube.vertex_groups}

    def weight(v, bone):
        return sum(g.weight for g in v.groups if names[g.group] == bone)
    bottom = [v for v in tube.data.vertices if v.co.z < 1e-6]
    top = [v for v in tube.data.vertices if v.co.z > 2 - 1e-6]
    assert bottom and top and all(weight(v, "b1") > 0.9 for v in bottom) and all(weight(v, "b2") > 0.9 for v in top)
    assert bpy.context.view_layer.objects.active is None and not tube.select_get()
    d = run("rig.deformation_test", object="Tube", poses=[
        {"name": "bend45", "bones": [{"bone": "b2", "rotation_euler": [math.radians(45), 0, 0]}]},
        {"name": "bend90", "bones": [{"bone": "b2", "rotation_euler": [math.radians(90), 0, 0]}]},
        {"name": "twist", "bones": [{"bone": "b2", "rotation_euler": [0, math.radians(60), 0]}]}])
    assert d["closed"] is True and abs(d["rest_volume"] - math.pi * 0.2 ** 2 * 2.0) < 0.01, d["rest_volume"]
    p45, p90, tw = d["poses"]
    for pose in d["poses"]:
        for k in ("edge_stretch_max", "edge_stretch_mean", "edge_ratio_min", "edge_ratio_max", "volume_change"):
            assert isinstance(pose[k], float) and math.isfinite(pose[k]), (k, pose)
        assert pose["collapsed_edges"] == 0 and pose["torn_edges"] == 0, pose
        assert 0 < pose["edge_stretch_mean"] <= pose["edge_stretch_max"], pose
    assert p90["edge_stretch_max"] > p45["edge_stretch_max"] > 1e-3
    assert p90["volume_change"] < p45["volume_change"] < 0  # linear blend skinning loses volume in a bend
    assert p45["status"] == "PASS", p45
    import json
    json.dumps([d, r, w])  # results must be JSON-serializable for MCP
    # pose restored after the (read-only) test
    approx(list(bpy.data.objects["TubeRig"].pose.bones["b2"].rotation_euler), [0, 0, 0], 1e-9)
    # extreme case must be flagged, not passed
    bad = run("rig.deformation_test", object="Tube", poses=[
        {"name": "pulled", "bones": [{"bone": "b2", "location": [0, 6.0, 0]}]}])
    assert bad["status"] == "FAIL" and "tearing" in bad["poses"][0]["flags"], bad
    assert bad["poses"][0]["torn_edges"] > 0 and bad["poses"][0]["edge_ratio_max"] > 3.0


def test_weights_check_detects_and_normalize_fixes():
    tube = _tube()
    run("rig.armature_create", name="R", bones=[
        {"name": f"b{i}", "head": [0, 0, i * 0.4], "tail": [0, 0, i * 0.4 + 0.4]} for i in range(5)] + [
        {"name": "ctrl", "head": [1, 0, 0], "tail": [1, 0, 0.3], "deform": False}])
    arm = bpy.data.objects["R"]
    m = tube.modifiers.new("Armature", "ARMATURE")
    m.object = arm
    n = len(tube.data.vertices)
    for i in range(5):
        tube.vertex_groups.new(name=f"b{i}")
    tube.vertex_groups.new(name="ctrl")       # exists as bone but non-deform
    tube.vertex_groups.new(name="orphan")     # no such bone
    vg = tube.vertex_groups
    vg["b0"].add(list(range(2, n)), 0.5, "REPLACE")
    vg["b1"].add(list(range(2, n)), 0.2, "REPLACE")          # sum 0.7 -> error 0.3
    for i, w in enumerate((0.4, 0.3, 0.2, 0.06, 0.04)):      # vertex 1: five influences
        vg[f"b{i}"].add([1], w, "REPLACE")
    vg["orphan"].add([0], 1.0, "REPLACE")                    # vertex 0: no deform weight at all
    w = run("rig.weights_check", object="Tube")["weights"]
    assert w["status"] == "FAIL"
    approx(w["max_normalization_error"], 0.3, 1e-6)
    assert w["unweighted_vertices"] == 1 and w["vertices_over_influence_limit"] == 1
    assert w["vertices_not_normalized"] == n - 2
    assert w["groups_without_bones"] == ["ctrl", "orphan"] and w["deform_bones_without_groups"] == []
    r = run("rig.normalize_weights", object="Tube", max_influences=4)
    assert r["normalize"]["influences_removed"] == 1 and r["normalize"]["vertices_changed"] == n - 1
    w = run("rig.weights_check", object="Tube")["weights"]
    assert w["max_normalization_error"] <= 1e-6 and w["vertices_over_influence_limit"] == 0
    assert w["unweighted_vertices"] == 1 and w["status"] == "FAIL"  # unweighted vertex stays reported
    names = {g.index: g.name for g in tube.vertex_groups}
    v1 = {names[g.group]: g.weight for g in tube.data.vertices[1].groups}
    assert "b4" not in v1 and len(v1) == 4
    approx(v1["b0"], 0.4 / 0.96, 1e-6)
    v5 = {names[g.group]: g.weight for g in tube.data.vertices[5].groups}
    approx([v5["b0"], v5["b1"]], [0.5 / 0.7, 0.2 / 0.7], 1e-6)
    approx(tube.data.vertices[0].groups[0].weight, 1.0)  # non-deform group untouched


def test_invalid_inputs_leave_scene_unchanged():
    _box("Part", (0, 0, 0.25))
    before = (_managed(), len(bpy.data.armatures), len(bpy.data.objects))
    cyc = [{"name": "a", "head": [0, 0, 0], "tail": [0, 0, 1], "parent": "c"},
           {"name": "b", "head": [0, 0, 1], "tail": [0, 0, 2], "parent": "a"},
           {"name": "c", "head": [0, 0, 2], "tail": [0, 0, 3], "parent": "b"}]
    r = run_fail("rig.armature_create", name="Cyc", bones=cyc)
    assert r["error"]["code"] == "parent_cycle", r
    r = run_fail("rig.armature_create", name="Self", bones=[
        {"name": "a", "head": [0, 0, 0], "tail": [0, 0, 1], "parent": "a"}])
    assert r["error"]["code"] == "parent_cycle", r
    for bones, code in (
            ([{"name": "a", "head": [0, 0, 0], "tail": [0, 0, 1], "parent": "ghost"}], "invalid_params"),
            ([{"name": "a", "head": [0, 0, 0], "tail": [0, 0, 0]}], "invalid_params"),
            ([{"name": "a", "head": [0, 0, 0], "tail": [0, 0, 1]},
              {"name": "a", "head": [0, 0, 1], "tail": [0, 0, 2]}], "invalid_params")):
        r = run_fail("rig.armature_create", name="Bad", bones=bones)
        assert r["error"]["code"] == code, r
    assert executor.execute("rig.armature_create", {"name": "E", "bones": []})["status"] == "invalid"
    assert (_managed(), len(bpy.data.armatures), len(bpy.data.objects)) == before
    # failed binding must not leave a half-parented part
    run("rig.armature_create", name="Rig", bones=ARM_BONES)
    _box("Part2", (0, 0, 1.0))
    r = run_fail("rig.bind_rigid", armature="Rig", parts=[{"object": "Part", "bone": "base"},
                                                         {"object": "Part2", "bone": "nope"}])
    assert r["error"]["code"] == "not_found", r
    assert bpy.data.objects["Part"].parent is None and bpy.data.objects["Part2"].parent is None
    assert run_fail("rig.bind_rigid", armature="Part", parts=[{"object": "Part", "bone": "base"}]
                    )["error"]["code"] == "wrong_type"
    assert run_fail("rig.pose", armature="Rig", bones=[{"bone": "nope", "rotation_euler": [0, 0, 0]}]
                    )["error"]["code"] == "not_found"
    assert run_fail("rig.deformation_test", object="Part", poses=[
        {"bones": [{"bone": "base", "rotation_euler": [1, 0, 0]}]}])["error"]["code"] == "no_armature"
    # a user armature outside MESHFORGE is never modified
    data = bpy.data.armatures.new("UserArm")
    user = bpy.data.objects.new("UserArm", data)
    bpy.context.scene.collection.objects.link(user)
    assert run_fail("rig.pose", armature="UserArm", bones=[])["error"]["code"] == "not_managed"


def test_pose_location_on_connected_bone_is_rejected():
    run("rig.armature_create", name="Rig", bones=ARM_BONES)
    r = run_fail("rig.pose", armature="Rig", bones=[{"bone": "upper", "location": [0, 1, 0]}])
    assert r["error"]["code"] == "invalid_params" and "connected" in r["error"]["message"], r
    r = run("rig.pose", armature="Rig", bones=[{"bone": "base", "location": [0, 0.5, 0]}])  # root: allowed
    by = {b["bone"]: b for b in r["bones"]}
    approx(by["base"]["head_world"], [0, 0, 0.5], 1e-6)  # bone-local +Y is world +Z for this bone


def test_bone_axes_reported_by_create_and_inspect():
    bones = [{"name": "up", "head": [0, 0, 0], "tail": [0, 0, 0.5]},
             {"name": "diag", "head": [0, 0, 0.5], "tail": [0.3, -0.4, 1.1], "parent": "up", "roll": 0.7},
             {"name": "side", "head": [0.2, 0, 0], "tail": [-0.6, 0.1, 0.0], "roll": -1.2}]
    r = run("rig.armature_create", name="AxRig", location=[1, 2, 3], bones=bones, rotation_mode="QUATERNION")
    arm = bpy.data.objects["AxRig"]

    def check(rep, world):
        assert [b["name"] for b in rep] == [b["name"] for b in bones]
        for b, spec in zip(rep, bones):
            x, y, z = Vector(b["x_axis"]), Vector(b["y_axis"]), Vector(b["z_axis"])
            d = world.to_3x3() @ (Vector(spec["tail"]) - Vector(spec["head"]))
            approx(list(y), list(d.normalized()), 1e-5)                       # y axis = bone direction
            for v in (x, y, z):
                approx(v.length, 1.0, 1e-5)
            approx([x.dot(y), y.dot(z), x.dot(z)], [0, 0, 0], 1e-5)           # orthonormal, right-handed
            approx(list(x.cross(y)), list(z), 1e-5)
            approx(b["head_world"], list(world @ Vector(spec["head"])), 1e-5)
            approx(b["tail_world"], list(world @ Vector(spec["tail"])), 1e-5)
            assert b["rotation_mode"] == "QUATERNION" and b["limits"] == {"x": None, "y": None, "z": None}

    check(r["bones"], Matrix.Translation((1, 2, 3)))
    up = r["bones"][0]                       # Blender convention: +Z bone with roll 0 has X = +X, Z = -Y
    approx(up["x_axis"], [1, 0, 0], 1e-5)
    approx(up["z_axis"], [0, -1, 0], 1e-5)
    # the reported x axis really is the pose rotation axis: rotate 'side' about local X and watch its child-free tail
    arm.rotation_euler = (0.3, -0.5, 1.1)
    bpy.context.view_layer.update()
    before = [o.name for o in bpy.data.objects]
    ri = run("rig.inspect", armature="AxRig")
    assert ri["armature"] == "AxRig" and [o.name for o in bpy.data.objects] == before
    check(ri["bones"], arm.matrix_world)
    pb = arm.pose.bones["diag"]
    pb.rotation_mode = "XYZ"
    pb.rotation_euler = (0.9, 0, 0)
    bpy.context.view_layer.update()
    rep = {b["name"]: b for b in ri["bones"]}["diag"]
    axis, head = Vector(rep["x_axis"]), Vector(rep["head_world"])
    want = head + Matrix.Rotation(0.9, 3, axis) @ (Vector(rep["tail_world"]) - head)
    approx(list(arm.matrix_world @ pb.tail), list(want), 1e-4)
    # limits and rotation mode are reported after rig.limits
    run("rig.limits", armature="AxRig", limits=[{"bone": "side", "min": [-0.5, 0, 0], "max": [0.25, 0, 0]}])
    side = {b["name"]: b for b in run("rig.inspect", armature="AxRig")["bones"]}["side"]
    assert side["rotation_mode"] == "XYZ"
    approx(side["limits"]["x"], [-0.5, 0.25], 1e-6)
    assert run_fail("rig.inspect", armature="NoSuchRig")["error"]["code"] in ("not_found", "object_not_found")
    _box("NotArm", (0, 0, 0))
    assert run_fail("rig.inspect", armature="NotArm")["status"] != "ok"
