"""Rigging: armature creation, rigid binding (B02 robotic-arm chain), limits, IK, auto weights,
weight checks/normalization, deformation test, invalid input rollback."""
import json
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


# ----------------------------------------------------------------------------- weight editing (#65) + locations (#66)
LIMB_BONES = [{"name": "b1", "head": [0, 0, 0], "tail": [0, 0, 1]},
              {"name": "b2", "head": [0, 0, 1], "tail": [0, 0, 2], "parent": "b1"}]
JOINT_BOX = {"region": {"min": [-1, -1, 0.3], "max": [1, 1, 1.7]}}


def _bend(deg):
    return {"name": f"bend{deg}", "bones": [{"bone": "b2", "rotation_euler": [math.radians(deg), 0, 0]}]}


def _weights(obj):
    """{vertex index: {group name: weight}} for weights > 0."""
    names = {g.index: g.name for g in obj.vertex_groups}
    return {v.index: {names[g.group]: round(g.weight, 6) for g in v.groups if g.weight > 0} for v in obj.data.vertices}


def _hard_limb(name="Limb", rig="LimbRig"):
    """Limb with a deliberately bad skin: a hard weight step b1 -> b2 just above the joint (no blending)."""
    limb = _tube(name, rings=16)
    run("rig.armature_create", name=rig, bones=LIMB_BONES)
    run("rig.bind_rigid", armature=rig, parts=[{"object": name, "bone": "b1"}], mode="vertex_groups")
    r = run("rig.weights_set", object=name, group="b2", weight=1.0,
            select={"region": {"min": [-1, -1, 1.01], "max": [1, 1, 3]}})
    return limb, r


def test_weights_set_paints_region_gradient_modes_and_rolls_back():
    limb, r = _hard_limb()
    assert r["group_created"] is True and r["vertices_selected"] == 128 == r["vertices_changed"], r
    assert r["weights"]["status"] == "PASS" and r["weights"]["unweighted_vertices"] == 0
    w = _weights(limb)
    for v in limb.data.vertices:            # replace + normalize: the other group is pushed out completely
        assert w[v.index] == ({"b2": 1.0} if v.co.z > 1.01 else {"b1": 1.0}), (v.co.z, w[v.index])
    ring = {"region": {"min": [-1, -1, 0.99], "max": [1, 1, 1.01]}}
    ring_idx = [v.index for v in limb.data.vertices if abs(v.co.z - 1.0) < 1e-6]
    assert len(ring_idx) == 16
    r = run("rig.weights_set", object="Limb", group="b2", weight=0.25, mode="add", select=ring)
    assert r["vertices_selected"] == 16 and r["mode"] == "add"
    w = _weights(limb)
    for i in ring_idx:
        approx(w[i]["b2"], 0.25, 1e-5), approx(w[i]["b1"], 0.75, 1e-5)
    run("rig.weights_set", object="Limb", group="b2", weight=0.1, mode="subtract", select=ring)
    w = _weights(limb)
    for i in ring_idx:
        approx(w[i]["b2"], 0.15, 1e-5), approx(w[i]["b1"], 0.85, 1e-5)
    run("rig.weights_set", object="Limb", group="b2", weight=1.0, mode="subtract", select=ring)
    assert all(_weights(limb)[i] == {"b1": 1.0} for i in ring_idx)       # zero weight leaves the group
    # a vertex whose only influence is the painted group cannot go below 1 when normalized (nothing to give to)
    top = [v.index for v in limb.data.vertices if v.co.z > 1.9]
    run("rig.weights_set", object="Limb", group="b2", weight=0.3, select={"region": {"min": [-1, -1, 1.9], "max": [1, 1, 3]}})
    assert top and all(_weights(limb)[i] == {"b2": 1.0} for i in top)
    # linear gradient across the joint: 0 at z=0.5 .. 1 at z=1.5 (clamped outside), painted over an all-b1 skin
    run("rig.weights_set", object="Limb", group="b1", weight=1.0, select={"all": True})
    assert all(x == {"b1": 1.0} for x in _weights(limb).values())
    r = run("rig.weights_set", object="Limb", group="b2", select={"all": True},
            gradient={"start": [0, 0, 0.5], "end": [0, 0, 1.5], "start_weight": 0.0, "end_weight": 1.0,
                      "smooth": False})
    assert r["vertices_selected"] == len(limb.data.vertices) and r["weights"]["status"] == "PASS"
    approx(r["group_weight_min"], 0.0), approx(r["group_weight_max"], 1.0)
    w = _weights(limb)
    for v in limb.data.vertices:
        want = min(1.0, max(0.0, v.co.z - 0.5))
        approx(w[v.index].get("b2", 0.0), want, 1e-5)
        approx(w[v.index].get("b1", 0.0), 1.0 - want, 1e-5)
    # normalize=false leaves the sum broken and says so
    r = run("rig.weights_set", object="Limb", group="b1", weight=1.0, select=ring, normalize=False)
    assert r["weights"]["status"] == "FAIL" and r["weights"]["vertices_not_normalized"] == 16
    run("rig.normalize_weights", object="Limb")
    before = _weights(limb)
    rev = limb[ids.REV_KEY]
    # invalid requests change nothing
    assert run_fail("rig.weights_set", object="Limb", group="b2")["error"]["code"] == "invalid_params"
    assert run_fail("rig.weights_set", object="Limb", group="b2", weight=1.0,
                    gradient={"start": [0, 0, 0], "end": [0, 0, 1]})["error"]["code"] == "invalid_params"
    assert run_fail("rig.weights_set", object="Limb", group="nope", weight=1.0)["error"]["code"] == "not_found"
    assert run_fail("rig.weights_set", object="Limb", group="b2", weight=1.0,
                    select={"region": {"min": [5, 5, 5], "max": [6, 6, 6]}})["error"]["code"] == "empty_selection"
    assert run_fail("rig.weights_set", object="Limb", group="b2", weight=2.0)["status"] == "invalid"
    assert run_fail("rig.weights_smooth", object="Limb", groups=["nope"])["error"]["code"] == "not_found"
    limb = bpy.data.objects["Limb"]         # a rolled-back operation re-creates the managed objects
    assert _weights(limb) == before and limb[ids.REV_KEY] == rev and "nope" not in limb.vertex_groups
    # atomic recipe: a later failing step rolls the weight edit back
    env = executor.run_steps([("rig.weights_smooth", {"object": "Limb", "iterations": 5}),
                              ("rig.weights_set", {"object": "Limb", "group": "nope", "weight": 1.0})])
    assert env["status"] == "failed" and env["rolled_back"] is True, env
    assert _weights(bpy.data.objects["Limb"]) == before
    # user meshes outside MESHFORGE are never edited
    me = bpy.data.meshes.new("UserMesh")
    me.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    user = bpy.data.objects.new("UserMesh", me)
    bpy.context.scene.collection.objects.link(user)
    user.vertex_groups.new(name="g")
    for op, kw in (("rig.weights_set", {"group": "g", "weight": 1.0}), ("rig.weights_smooth", {}),
                   ("rig.weights_mirror", {}), ("rig.weights_transfer", {"source": "Limb"})):
        assert run_fail(op, object="UserMesh", **kw)["error"]["code"] == "not_managed", op
    assert _weights(user) == {0: {}, 1: {}, 2: {}}


def test_bad_weights_fail_with_locations_at_the_joint_and_smooth_fixes():
    limb, _ = _hard_limb()
    d = run("rig.deformation_test", object="Limb", poses=[_bend(45), _bend(90)])
    assert d["status"] == "FAIL" and d["self_intersection_checked"] is True
    assert d["rest_self_intersecting_face_pairs"] == 0
    p45, p90 = d["poses"]
    assert p45["flags"] == ["stretch"] and p45["edge_stretch_max"] > 1.0, p45
    assert {"tearing", "stretch", "self_intersection"} <= set(p90["flags"]), p90["flags"]
    assert p90["new_self_intersecting_face_pairs"] > 0 == p45["new_self_intersecting_face_pairs"]
    assert p90["self_intersecting_face_pairs"] == p90["new_self_intersecting_face_pairs"]
    # ---- locations: worst edges first, real edges of the mesh, at the joint z = 1
    edges = {tuple(sorted(e.vertices)): e.index for e in limb.data.edges}
    locs = p45["locations"]
    assert set(locs) == {"stretch"} and 0 < len(locs["stretch"]) <= 8, locs.keys()
    approx(abs(locs["stretch"][0]["ratio"] - 1.0), p45["edge_stretch_max"], 1e-5)
    dev = [abs(row["ratio"] - 1.0) for row in locs["stretch"]]
    assert dev == sorted(dev, reverse=True) and all(x > 0.5 for x in dev)
    for metric in ("stretch", "tearing"):
        for row in p90["locations"][metric]:
            assert edges[tuple(sorted(row["verts"]))] == row["edge"], row
            assert row["bone"] == "b1|b2" and row["nearest_bone"] in ("b1", "b2"), row
            assert 0.95 < row["rest_position"][2] < 1.2 and abs(row["position"][2] - 1.0) < 0.3, row
            assert math.hypot(row["position"][0], row["position"][1]) < 0.45, row
    assert all(row["ratio"] > 3.0 for row in p90["locations"]["tearing"])
    assert len(p90["locations"]["tearing"]) == min(8, p90["torn_edges"])
    npoly = len(limb.data.polygons)
    si = p90["locations"]["self_intersection"]
    assert 0 < len(si) <= 8
    for row in si:
        assert len(row["faces"]) == 2 and all(0 <= f < npoly for f in row["faces"]), row
        assert (Vector(row["position"]) - Vector((0, 0, 1))).length < 0.45, row
        assert row["nearest_bone"] in ("b1", "b2") and "b" in row["bone"]
    # ---- per-region summary: only the joint region fails, the pure-bone regions are undeformed
    reg = {r["region"]: r for r in p90["regions"]}
    assert set(reg) == {"b1", "b2", "b1|b2"} and p90["regions"][0]["region"] == "b1|b2", reg.keys()
    assert p90["failing_regions"] == ["b1|b2"] and reg["b1|b2"]["status"] == "FAIL"
    approx(reg["b1|b2"]["edge_stretch_max"], p90["edge_stretch_max"], 1e-5)
    assert reg["b1|b2"]["torn_edges"] == p90["torn_edges"]
    assert reg["b1|b2"]["self_intersecting_pairs"] + reg["b1"]["self_intersecting_pairs"] \
        + reg["b2"]["self_intersecting_pairs"] == p90["new_self_intersecting_face_pairs"]
    for n in ("b1", "b2"):
        assert reg[n]["edge_stretch_max"] < 1e-4 and reg[n]["torn_edges"] == 0, reg[n]
    assert sum(r["edges"] for r in reg.values()) == d["edges"]
    # ---- recorded for the QA gate; no scene change (read-only op)
    rec = json.loads(open(d["record"], encoding="utf-8").read())
    assert rec["result"]["status"] == "FAIL" and len(rec["fingerprint"]) == 40 and len(rec["pose_specs"]) == 2
    approx(list(bpy.data.objects["LimbRig"].pose.bones["b2"].rotation_euler), [0, 0, 0], 1e-9)
    quiet = run("rig.deformation_test", object="Limb", poses=[_bend(90)], max_locations=0, self_intersection=False,
                record=False)
    assert quiet["poses"][0]["locations"] == {} and quiet["record"] is None
    assert quiet["poses"][0]["new_self_intersecting_face_pairs"] is None
    assert "self_intersection" not in quiet["poses"][0]["flags"]
    loose = run("rig.deformation_test", object="Limb", poses=[_bend(90)], max_self_intersections=1000,
                max_stretch=5.0, tear_ratio=10.0, record=False)
    assert loose["status"] == "PASS" and loose["poses"][0]["locations"] == {}, loose["poses"][0]["flags"]
    # ---- fix: smooth the weights around the joint
    hard = _weights(limb)
    s = run("rig.weights_smooth", object="Limb", iterations=8, factor=0.5, select=JOINT_BOX)
    assert s["weights"]["status"] == "PASS" and s["vertices_changed"] > 0 and s["groups"] == ["b1", "b2"]
    w = _weights(limb)
    for v in limb.data.vertices:
        approx(sum(w[v.index].values()), 1.0, 1e-5)
        if not (0.3 <= v.co.z <= 1.7):
            assert w[v.index] == hard[v.index], (v.co.z, w[v.index])    # outside the selector: untouched
    blended = [v for v in limb.data.vertices if 0.0 < w[v.index].get("b2", 0.0) < 1.0]
    assert len(blended) >= 6 * 16 and all(0.3 <= v.co.z <= 1.7 for v in blended), len(blended)
    d2 = run("rig.deformation_test", object="Limb", poses=[_bend(45), _bend(90)])
    q45, q90 = d2["poses"]
    assert q45["status"] == "PASS" and q45["edge_stretch_max"] < 0.5 < p45["edge_stretch_max"], q45
    assert q45["locations"] == {} and q45["failing_regions"] == []
    assert q90["edge_stretch_max"] < 0.5 * p90["edge_stretch_max"], (q90["edge_stretch_max"], p90["edge_stretch_max"])
    assert q90["torn_edges"] == 0 and q90["new_self_intersecting_face_pairs"] < p90["new_self_intersecting_face_pairs"]
    json.dumps([d, d2, s])


def _bar(name="Bar", length=2.0, radius=0.15, rings=16, segments=12):
    """Closed cylinder along X centred on the origin (symmetric about X = 0, with a ring exactly at x = 0)."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=segments, radius1=radius, radius2=radius, depth=length)
    bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.radians(90), 3, "Y"))
    for i in range(1, rings):
        geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
        bmesh.ops.bisect_plane(bm, geom=geom, plane_co=(-length / 2 + length * i / rings, 0, 0), plane_no=(1, 0, 0))
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
    bm.to_mesh(me)
    bm.free()
    return ids.new_object(name, me)


def test_weights_mirror_left_right_names_centre_and_unmatched():
    from meshforge.ops import weights as W
    assert W.mirror_name("arm.L") == "arm.R" and W.mirror_name("arm_r") == "arm_l"
    assert W.mirror_name("HandLeft") == "HandRight" and W.mirror_name("spine") is None
    bar = _bar()
    run("rig.armature_create", name="BarRig", bones=[
        {"name": "spine", "head": [0, 0, -0.1], "tail": [0, 0, 0.1]},
        {"name": "arm.L", "head": [0.2, 0, 0], "tail": [1, 0, 0], "parent": "spine"},
        {"name": "arm.R", "head": [-0.2, 0, 0], "tail": [-1, 0, 0], "parent": "spine"}])
    run("rig.bind_rigid", armature="BarRig", parts=[{"object": "Bar", "bone": "spine"}], mode="vertex_groups")
    run("rig.weights_set", object="Bar", group="arm.L", select={"region": {"min": [0.2, -1, -1], "max": [2, 1, 1]}},
        gradient={"start": [0.2, 0, 0], "end": [0.8, 0, 0], "start_weight": 0.0, "end_weight": 1.0})
    assert "arm.R" not in bar.vertex_groups
    left = _weights(bar)
    assert all(left[v.index] == {"spine": 1.0} for v in bar.data.vertices if v.co.x < 0.2)
    r = run("rig.weights_mirror", object="Bar", source_side="+x")
    n_neg = sum(1 for v in bar.data.vertices if v.co.x < -1e-5)
    n_mid = sum(1 for v in bar.data.vertices if abs(v.co.x) <= 1e-5)
    assert n_mid == 12 and r["vertices_mirrored"] == n_neg and r["center_vertices"] == n_mid, r
    assert r["unmatched_vertices"] == 0 and r["groups_created"] == ["arm.R"] and r["mapping"] == "nearest_vertex"
    assert r["group_pairs"] == [["arm.L", "arm.R"]] and r["weights"]["status"] == "PASS"
    w = _weights(bar)
    by_pos = {tuple(round(c, 5) for c in v.co): v.index for v in bar.data.vertices}
    checked = 0
    for v in bar.data.vertices:
        if v.co.x > 1e-5:
            assert w[v.index] == left[v.index]                          # source side untouched
            m = w[by_pos[(round(-v.co.x, 5), round(v.co.y, 5), round(v.co.z, 5))]]
            assert "arm.L" not in m
            approx(m.get("arm.R", 0.0), w[v.index].get("arm.L", 0.0), 1e-5)
            approx(m.get("spine", 0.0), w[v.index].get("spine", 0.0), 1e-5)
            checked += 1
    assert checked == n_neg and any(0.05 < x.get("arm.R", 0) < 0.95 for x in w.values())
    # mirrored weights deform symmetrically
    d = run("rig.deformation_test", object="Bar", record=False, poses=[
        {"name": "L", "bones": [{"bone": "arm.L", "rotation_euler": [0, 0, 0.8]}]},
        {"name": "R", "bones": [{"bone": "arm.R", "rotation_euler": [0, 0, 0.8]}]}])
    approx(d["poses"][0]["edge_stretch_max"], d["poses"][1]["edge_stretch_max"], 1e-4)
    approx(d["poses"][0]["volume_change"], d["poses"][1]["volume_change"], 1e-4)
    # centre line: asymmetric centre weights are averaged with their swapped counterpart
    mid = {"region": {"min": [-0.01, -1, -1], "max": [0.01, 1, 1]}}
    run("rig.weights_set", object="Bar", group="arm.L", weight=0.4, select=mid)
    r = run("rig.weights_mirror", object="Bar", source_side="+x", select=mid)
    assert r["vertices_mirrored"] == 0 and r["center_vertices"] == 12
    w2 = _weights(bar)
    for v in bar.data.vertices:
        if abs(v.co.x) <= 1e-5:
            approx(w2[v.index]["arm.L"], 0.2, 1e-5), approx(w2[v.index]["arm.R"], 0.2, 1e-5)
            approx(w2[v.index]["spine"], 0.6, 1e-5)
        else:
            assert w2[v.index] == w[v.index]                            # select restricts what is written
    # other direction: paint the -x tip to spine, mirror -x -> +x
    tip = {"region": {"min": [-2, -1, -1], "max": [-0.9, 1, 1]}}
    run("rig.weights_set", object="Bar", group="spine", weight=1.0, select=tip)
    r = run("rig.weights_mirror", object="Bar", source_side="-x")
    w3 = _weights(bar)
    assert all(w3[v.index] == {"spine": 1.0} for v in bar.data.vertices if abs(v.co.x) > 0.9)
    assert r["unmatched_vertices"] == 0
    # asymmetric geometry: the vertex without a mirror partner is left alone and reported
    moved = next(v for v in bar.data.vertices if 0.4 < v.co.x < 0.6)
    moved.co.y += 0.05
    keep = dict(w3[moved.index])
    run("rig.weights_set", object="Bar", group="spine", weight=1.0, select={"region": {"min": [-2, -1, -1], "max": [0, 1, 1]}})
    env = executor.execute("rig.weights_mirror", {"object": "Bar", "source_side": "-x"})
    assert env["status"] == "ok" and env["result"]["unmatched_vertices"] == 1, env["result"]
    assert env["result"]["unmatched_sample"] == [moved.index] and any("no mirrored source" in x for x in env["warnings"])
    w4 = _weights(bar)
    assert w4[moved.index] == keep
    assert all(w4[v.index] == {"spine": 1.0} for v in bar.data.vertices if v.co.x > 1e-5 and v.index != moved.index)
    # no counterpart bone / no symmetric geometry -> clear errors, nothing changed
    _bar("Solo")
    run("rig.armature_create", name="SoloRig", bones=[
        {"name": "spine", "head": [0, 0, -0.1], "tail": [0, 0, 0.1]},
        {"name": "arm.L", "head": [0.2, 0, 0], "tail": [1, 0, 0], "parent": "spine"}])
    run("rig.bind_rigid", armature="SoloRig", parts=[{"object": "Solo", "bone": "spine"}], mode="vertex_groups")
    run("rig.weights_set", object="Solo", group="arm.L", weight=1.0, select={"region": {"min": [0.5, -1, -1], "max": [2, 1, 1]}})
    solo = bpy.data.objects["Solo"]
    before = _weights(solo)
    assert run_fail("rig.weights_mirror", object="Solo")["error"]["code"] == "no_mirror_group"
    solo = bpy.data.objects["Solo"]
    assert _weights(solo) == before and "arm.R" not in solo.vertex_groups
    off = _tube("Off")                                                   # x in [-0.2, 0.2] but mirrored at 5 m away
    for v in off.data.vertices:
        v.co.x += 5.0
    off.vertex_groups.new(name="g").add(list(range(len(off.data.vertices))), 1.0, "REPLACE")
    assert run_fail("rig.weights_mirror", object="Off")["error"]["code"] == "no_symmetry"


def test_weights_transfer_nearest_face_interpolated_binds_shell():
    limb, _ = _hard_limb()
    run("rig.weights_set", object="Limb", group="b1", weight=1.0, select={"all": True})
    run("rig.weights_set", object="Limb", group="b2", select={"all": True},
        gradient={"start": [0, 0, 0.5], "end": [0, 0, 1.5], "start_weight": 0.0, "end_weight": 1.0, "smooth": False})
    sleeve = _tube("Sleeve", radius=0.25, rings=11)        # other radius and ring spacing: no vertex correspondence
    src_rev, src_w = limb[ids.REV_KEY], _weights(limb)
    assert run_fail("rig.weights_transfer", object="Sleeve", source="Limb", max_distance=0.01
                    )["error"]["code"] == "out_of_range"
    sleeve, limb = bpy.data.objects["Sleeve"], bpy.data.objects["Limb"]
    assert len(sleeve.vertex_groups) == 0 and sleeve.parent is None and not sleeve.modifiers   # rolled back
    r = run("rig.weights_transfer", object="Sleeve", source="Limb", max_distance=0.08)
    assert r["bound"] is True and r["armature"] == "LimbRig" and r["method"] == "nearest_face_interpolated"
    assert r["groups"] == ["b1", "b2"] and sorted(r["groups_created"]) == ["b1", "b2"]
    assert r["vertices_transferred"] == len(sleeve.data.vertices) and r["vertices_out_of_range"] == 0
    assert 0.04 < r["max_distance_used"] < 0.08 and r["weights"]["status"] == "PASS", r
    assert sleeve.parent.name == "LimbRig" and [m.object.name for m in sleeve.modifiers] == ["LimbRig"]
    assert limb[ids.REV_KEY] == src_rev and _weights(limb) == src_w                         # source untouched
    w = _weights(sleeve)
    for v in sleeve.data.vertices:          # the source weight field is linear in z -> interpolation is exact
        want = min(1.0, max(0.0, v.co.z - 0.5))
        approx(w[v.index].get("b2", 0.0), want, 2e-3)
        approx(w[v.index].get("b1", 0.0), 1.0 - want, 2e-3)
    assert any(0.1 < x.get("b2", 0) < 0.9 for x in w.values())          # rings between the source rings exist
    # the shell now follows the rig like the body
    body = run("rig.deformation_test", object="Limb", poses=[_bend(45)], record=False)["poses"][0]
    shell = run("rig.deformation_test", object="Sleeve", poses=[_bend(45)], record=False)["poses"][0]
    assert shell["max_displacement"] > 0.5 and abs(shell["volume_change"] - body["volume_change"]) < 0.03
    # restricted to a selector + one group: only those vertices / that group are replaced
    run("rig.weights_set", object="Sleeve", group="b1", weight=1.0, select={"all": True})
    assert all(x == {"b1": 1.0} for x in _weights(sleeve).values())
    top = {"region": {"min": [-1, -1, 1.2], "max": [1, 1, 3]}}
    r = run("rig.weights_transfer", object="Sleeve", source="Limb", select=top, groups=["b2"])
    assert r["bound"] is False and r["groups"] == ["b2"] and r["groups_created"] == []
    assert 0 < r["vertices_transferred"] < len(sleeve.data.vertices)
    w = _weights(sleeve)
    for v in sleeve.data.vertices:
        if v.co.z < 1.2 - 1e-6:
            assert w[v.index] == {"b1": 1.0}
        else:
            approx(w[v.index].get("b2", 0.0), min(1.0, v.co.z - 0.5), 2e-3)
            approx(sum(w[v.index].values()), 1.0, 1e-5)
    assert run_fail("rig.weights_transfer", object="Sleeve", source="Limb", groups=["zz"])["error"]["code"] == "not_found"
    assert run_fail("rig.weights_transfer", object="Limb", source="Limb")["error"]["code"] == "invalid_params"
    _tube("Bare")
    assert run_fail("rig.weights_transfer", object="Sleeve", source="Bare")["error"]["code"] == "no_weights"
