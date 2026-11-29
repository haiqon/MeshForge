"""Animation: keyframes (object + pose bone), actions, NLA push, cyclic curves, GLB/FBX animation round-trip."""
import bmesh
import bpy

from helpers import approx, run, run_fail
from meshforge.core import ids
from meshforge.ops.animation import _fcurves


def _box(name, center=(0, 0, 0), size=(0.3, 0.3, 0.4)):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, verts=bm.verts, vec=size)
    bm.to_mesh(me)
    bm.free()
    o = ids.new_object(name, me)
    o.location = center
    return o


def _rig():
    _box("Base", (0, 0, 0.25))
    _box("Upper", (0, 0, 1.0))
    run("rig.armature_create", name="Rig", bones=[
        {"name": "base", "head": [0, 0, 0], "tail": [0, 0, 0.5]},
        {"name": "upper", "head": [0, 0, 0.5], "tail": [0, 0, 1.5], "parent": "base", "connected": True}])
    run("rig.bind_rigid", armature="Rig", parts=[{"object": "Base", "bone": "base"},
                                                {"object": "Upper", "bone": "upper"}])
    return bpy.data.objects["Rig"]


def _checks(result):
    return {c["check"]: c for c in result["verify"]["checks"]}


def test_object_keyframes_linear_interpolation():
    cube = _box("Cube")
    r = run("anim.keyframe", object="Cube", interpolation="LINEAR", action="Slide", keys=[
        {"frame": 1, "location": [0, 0, 0]}, {"frame": 21, "location": [0, 0, 2], "scale": [1, 1, 1]}])
    assert r["action"]["name"] == "Slide" and r["keys_inserted"] == 2
    assert r["action"]["frame_range"] == [1.0, 21.0] and r["channels"] == ["location", "scale"]
    act = cube.animation_data.action
    assert act.name == "Slide"
    fcs = [f for f in _fcurves(act) if f.data_path == "location"]
    assert len(fcs) == 3 and all(len(f.keyframe_points) == 2 for f in fcs)
    assert all(k.interpolation == "LINEAR" for f in fcs for k in f.keyframe_points)
    sc = bpy.context.scene
    sc.frame_set(11)
    approx(cube.location.z, 1.0, 1e-5)   # halfway, linear
    sc.frame_set(21)
    approx(cube.location.z, 2.0, 1e-6)
    sc.frame_set(1)
    lst = run("anim.list")
    assert [a["name"] for a in lst["actions"]] == ["Slide"]
    assert lst["objects"] == [{"object": "Cube", "action": "Slide", "nla_tracks": []}]
    # more keys into the same action with another interpolation
    run("anim.keyframe", object="Cube", interpolation="CONSTANT", keys=[{"frame": 31, "location": [0, 0, 5]}])
    assert len(bpy.data.actions) == 1
    z = [f for f in _fcurves(act) if f.data_path == "location" and f.array_index == 2][0]
    assert [k.interpolation for k in z.keyframe_points] == ["LINEAR", "LINEAR", "CONSTANT"]


def test_bone_keyframes_action_management_and_nla():
    arm = _rig()
    r = run("anim.keyframe", object="Rig", bone="upper", interpolation="LINEAR", keys=[
        {"frame": 1, "rotation_euler": [0, 0, 0]}, {"frame": 11, "rotation_euler": [1.0, 0, 0]}])
    assert r["channels"] == ['pose.bones["upper"].rotation_euler']
    first = arm.animation_data.action.name
    sc = bpy.context.scene
    sc.frame_set(6)
    approx(arm.pose.bones["upper"].rotation_euler.x, 0.5, 1e-5)
    # the rigidly bound part follows the animated bone
    bpy.context.view_layer.update()
    z_mid = bpy.data.objects["Upper"].matrix_world.translation.copy()
    assert z_mid.y < -0.2 and z_mid.z < 1.0, z_mid
    run("anim.action", action="rename", name=first, new_name="Wave")
    assert arm.animation_data.action.name == "Wave"
    p = run("anim.action", action="push_nla", object="Rig", track="WaveTrack")
    assert arm.animation_data.action is None and p["track"] == "WaveTrack"
    assert p["object"]["nla_tracks"][0]["strips"][0]["action"] == "Wave"
    assert p["strip"]["frame_start"] == 1.0 and p["strip"]["frame_end"] == 11.0
    sc.frame_set(11)
    approx(arm.pose.bones["upper"].rotation_euler.x, 1.0, 1e-5)   # NLA strip still drives the bone
    # second action
    c = run("anim.action", action="create", name="Nod", object="Rig")
    assert c["action"]["name"] == "Nod" and arm.animation_data.action.name == "Nod"
    run("anim.keyframe", object="Rig", bone="base", keys=[
        {"frame": 1, "rotation_quaternion": [1, 0, 0, 0]}, {"frame": 9, "rotation_quaternion": [0.9238795, 0, 0, 0.3826834]}])
    assert arm.pose.bones["base"].rotation_mode == "QUATERNION"
    lst = run("anim.list")
    by = {a["name"]: a for a in lst["actions"]}
    assert set(by) == {"Wave", "Nod"} and by["Nod"]["fcurves"] == 4 and by["Wave"]["fcurves"] == 3
    run("anim.action", action="unassign", object="Rig")
    assert arm.animation_data.action is None
    run("anim.action", action="assign", object="Rig", name="Nod")
    assert arm.animation_data.action.name == "Nod"
    sc.frame_set(9)
    approx(list(arm.pose.bones["base"].rotation_quaternion), [0.9238795, 0, 0, 0.3826834], 1e-5)
    run("anim.action", action="unassign", object="Rig")
    run("anim.action", action="delete", name="Nod")
    assert [a.name for a in bpy.data.actions] == ["Wave"]
    sc.frame_set(1)


def test_cycle_modifier_repeats_and_can_be_removed():
    cube = _box("Cube")
    run("anim.keyframe", object="Cube", interpolation="LINEAR", keys=[
        {"frame": 1, "location": [0, 0, 0]}, {"frame": 11, "location": [0, 0, 1]},
        {"frame": 21, "location": [0, 0, 0.4]}])
    act = cube.animation_data.action
    z = [f for f in _fcurves(act) if f.data_path == "location" and f.array_index == 2][0]
    approx(z.evaluate(41), 0.4, 1e-6)   # no cycling: holds the last value
    r = run("anim.cycle", object="Cube", match_ends=True)
    assert r["fcurves_modified"] == 3 and r["action"]["cyclic"] is True
    assert [m.type for m in z.modifiers] == ["CYCLES"] and z.modifiers[0].mode_after == "REPEAT"
    approx(z.evaluate(21), 0.0, 1e-6)   # match_ends closed the loop
    approx(z.evaluate(31), 1.0, 1e-5)   # 11 + period 20
    approx(z.evaluate(26), z.evaluate(6), 1e-5)
    approx(z.evaluate(-14), z.evaluate(6), 1e-5)
    run("anim.cycle", object="Cube")    # idempotent: still exactly one modifier
    assert len(z.modifiers) == 1
    r = run("anim.cycle", object="Cube", remove=True)
    assert len(z.modifiers) == 0 and r["action"]["cyclic"] is False
    approx(z.evaluate(31), 0.0, 1e-6)


def test_glb_export_with_object_animation_roundtrip():
    _box("Cube", size=(1, 1, 1))
    run("anim.keyframe", object="Cube", keys=[{"frame": 1, "location": [0, 0, 0]},
                                               {"frame": 24, "location": [0, 0, 2]}])
    n_actions = len(bpy.data.actions)
    r = run("export.asset", path="anim/cube.glb")
    c = _checks(r)
    assert r["verify"]["status"] == "PASS", r["verify"]
    assert c["action_count"]["status"] == "PASS" and c["action_count"]["observed"]["count"] >= 1, c["action_count"]
    assert c["bounds"]["status"] == "NOT_APPLICABLE" and c["triangle_count"]["status"] == "PASS"
    assert len(bpy.data.actions) == n_actions and bpy.context.scene.frame_current == 1
    approx(list(bpy.data.objects["Cube"].location), [0, 0, 0], 1e-6)
    # without animations nothing is exported as action and bounds are comparable again
    r = run("export.asset", path="anim/cube_static.glb", animations=False)
    c = _checks(r)
    assert c["action_count"]["status"] == "NOT_APPLICABLE" and c["bounds"]["status"] == "PASS", c


def test_rigged_animation_export_glb_and_fbx():
    arm = _rig()
    run("anim.keyframe", object="Rig", bone="upper", keys=[
        {"frame": 1, "rotation_euler": [0, 0, 0]}, {"frame": 12, "rotation_euler": [0.9, 0, 0]},
        {"frame": 24, "rotation_euler": [0, 0, 0]}])
    run("anim.action", action="push_nla", object="Rig", track="Swing")
    run("anim.keyframe", object="Rig", bone="base", action="Turn", keys=[
        {"frame": 1, "rotation_euler": [0, 0, 0]}, {"frame": 24, "rotation_euler": [0, 1.2, 0]}])
    before = (sorted(o.name for o in bpy.data.objects), len(bpy.data.actions), len(bpy.data.armatures),
              bpy.context.scene.frame_current, [round(v, 6) for v in arm.pose.bones["upper"].rotation_euler])
    for fmt in ("glb", "fbx"):
        # only the meshes are requested: the armature must be auto-included
        r = run("export.asset", path=f"anim/rig.{fmt}", format=fmt, objects=["Base", "Upper"])
        c = _checks(r)
        assert "Rig" in r["exported_objects"], r["exported_objects"]
        assert r["verify"]["status"] == "PASS", (fmt, r["verify"])
        assert c["armature_count"]["status"] == "PASS" and c["armature_count"]["observed"] == 1, (fmt, c)
        assert c["bone_count"]["status"] == "PASS" and c["bone_count"]["observed"] == 2, (fmt, c["bone_count"])
        assert c["action_count"]["status"] == "PASS" and c["action_count"]["observed"]["count"] >= 1, (fmt, c)
        assert sorted(c["action_count"]["expected"]["source_actions"]) == sorted(r["source_actions"])
        assert len(r["source_actions"]) == 2, r["source_actions"]
        assert c["triangle_count"]["observed"] == 24 and c["object_count"]["observed"] == 2, (fmt, c)
        assert c["bounds"]["status"] == "PASS", (fmt, c["bounds"])
    after = (sorted(o.name for o in bpy.data.objects), len(bpy.data.actions), len(bpy.data.armatures),
             bpy.context.scene.frame_current, [round(v, 6) for v in arm.pose.bones["upper"].rotation_euler])
    assert before == after, (before, after)


def test_invalid_animation_inputs_change_nothing():
    _box("Cube")
    assert run_fail("anim.keyframe", object="Cube", keys=[{"frame": 1}])["error"]["code"] == "invalid_params"
    assert run_fail("anim.keyframe", object="Cube", bone="x", keys=[{"frame": 1, "location": [0, 0, 0]}]
                    )["error"]["code"] == "wrong_type"
    assert run_fail("anim.keyframe", object="Cube", keys=[
        {"frame": 1, "rotation_euler": [0, 0, 0], "rotation_quaternion": [1, 0, 0, 0]}])["error"]["code"] \
        == "invalid_params"
    assert run_fail("anim.action", action="assign", object="Cube", name="Ghost")["error"]["code"] == "not_found"
    assert run_fail("anim.action", action="push_nla", object="Cube")["error"]["code"] == "no_action"
    assert run_fail("anim.action", action="rename", name="Ghost")["error"]["code"] == "invalid_params"
    assert run_fail("anim.cycle", object="Cube")["error"]["code"] == "no_action"
    assert run_fail("anim.keyframe", object="Ghost", keys=[{"frame": 1, "location": [0, 0, 0]}]
                    )["error"]["code"] == "not_found"
    assert len(bpy.data.actions) == 0
    cube = bpy.data.objects["Cube"]
    assert cube.animation_data is None or cube.animation_data.action is None
    # user objects outside MESHFORGE cannot be keyed
    me = bpy.data.meshes.new("u")
    user = bpy.data.objects.new("UserObj", me)
    bpy.context.scene.collection.objects.link(user)
    assert run_fail("anim.keyframe", object="UserObj", keys=[{"frame": 1, "location": [0, 0, 1]}]
                    )["error"]["code"] == "not_managed"
    assert user.animation_data is None and list(user.location) == [0, 0, 0]
