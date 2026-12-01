"""Job retry / system.estimate, render.snapshot (whole scene, read-only), scene.measure, anim.retarget."""
import math
import os
import threading
import time

import bmesh
import bpy
from mathutils import Matrix, Quaternion, Vector

from helpers import approx, run, run_fail
from meshforge.core import executor, ids
from meshforge.core import jobs as J
from meshforge.core.dispatch import Dispatcher
from meshforge.ops import animation as A
from meshforge.ops import render as R


# ----------------------------------------------------------------------------- helpers

def _user_cube(name, size=1.0, location=(0, 0, 0), scale=(1, 1, 1)):
    """A USER object: linked to the scene collection, outside MESHFORGE, no mf id."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    ob.location, ob.scale = location, scale
    bpy.context.view_layer.update()
    return ob


def _wait(cond, timeout=10.0, pump=None):
    end = time.time() + timeout
    while time.time() < end:
        if pump is not None:
            pump.pump(0.01)
        if cond():
            return True
        time.sleep(0.005)
    return cond()


# ----------------------------------------------------------------------------- job retry

def test_retry_policy_validation_and_defaults():
    p = J.RetryPolicy()
    assert p.max_attempts == 1 and p.to_dict()["backoff_base"] == 1.0          # default: retries off
    assert [J.RetryPolicy(5, 1.5).delay(a) for a in (1, 2, 3)] == [1.5, 3.0, 6.0]
    assert J.RetryPolicy(5, 50).delay(4) == J.MAX_BACKOFF
    for bad in (0, 6, 2.5, True, "3"):
        try:
            J.RetryPolicy(max_attempts=bad)
        except ValueError:
            continue
        raise AssertionError(f"max_attempts={bad!r} accepted")
    try:
        J.RetryPolicy(2, backoff_base=-1)
        raise AssertionError("negative backoff accepted")
    except ValueError:
        pass


def test_retry_fires_on_busy_main_thread_then_succeeds():
    disp, store = Dispatcher(), J.JobStore()
    job, new = store.create("operation", "retry-me")
    calls = []
    store.start(job, lambda j: calls.append(1) or {"status": "ok", "value": 42}, disp,
                J.RetryPolicy(max_attempts=3, backoff_base=0.05, start_timeout=0.1))
    # main thread "busy": nobody pumps, so attempt 1 is abandoned and attempt 2 gets queued
    assert _wait(lambda: job.attempts == 2, 5), job.to_dict()
    assert calls == [] and job.last_error["code"] == "main_thread_busy" and job.last_error["attempt"] == 1
    assert _wait(lambda: job.done_event.is_set(), 5, pump=disp)
    d = job.to_dict()
    assert d["status"] == "done" and d["attempts"] == 2 and d["max_attempts"] == 3, d
    assert d["result"] == {"status": "ok", "value": 42} and d["next_retry_at"] is None
    assert calls == [1], "the abandoned first attempt must never run"


def test_retry_exhausted_and_off_by_default():
    disp, store = Dispatcher(), J.JobStore()
    job, _ = store.create("operation", "never-pumped")
    store.start(job, lambda j: {"status": "ok"}, disp, J.RetryPolicy(2, backoff_base=0.02, start_timeout=0.05))
    assert job.done_event.wait(5)
    d = job.to_dict()
    assert d["status"] == "failed" and d["attempts"] == 2 and d["error"]["code"] == "main_thread_busy", d
    assert d["error"]["details"] == {"attempts": 2, "max_attempts": 2}
    job2, _ = store.create("operation", "default-policy")
    store.start(job2, lambda j: {"status": "ok"}, disp, J.RetryPolicy(start_timeout=0.05))
    assert job2.done_event.wait(5)
    assert job2.status == "failed" and job2.attempts == 1 and job2.error["code"] == "main_thread_busy"
    assert disp.pump(0.05) == 0, "abandoned calls must not run later"


def test_retry_not_for_operation_errors_but_for_transient_codes():
    disp, store = Dispatcher(), J.JobStore()
    pol = J.RetryPolicy(max_attempts=4, backoff_base=0.01, start_timeout=5)
    # a real operation error (object not found) through the executor: exactly one attempt
    job, _ = store.create("operation", "scene.measure")
    store.start(job, lambda j: executor.execute("scene.measure", {"mode": "bbox", "objects": ["Nope"]}, job=j),
                disp, pol)
    assert _wait(lambda: job.done_event.is_set(), 10, pump=disp)
    assert job.status == "failed" and job.attempts == 1 and job.last_error is None, job.to_dict()
    assert job.result["error"]["code"] == "not_found"
    # an unexpected exception: internal_error, not retried
    job, _ = store.create("operation", "boom")
    store.start(job, lambda j: 1 / 0, disp, pol)
    assert _wait(lambda: job.done_event.is_set(), 10, pump=disp)
    assert job.status == "failed" and job.attempts == 1 and job.error["code"] == "internal_error"
    # transient twice (once raised, once as an envelope code), then success: three attempts
    seq = []

    def flaky(j):
        seq.append(len(seq))
        if len(seq) == 1:
            raise J.TransientError("renderer busy")
        if len(seq) == 2:
            return {"status": "failed", "error": {"code": "dispatch_timeout", "message": "try later"}}
        return {"status": "ok"}
    job, _ = store.create("operation", "flaky")
    store.start(job, flaky, disp, pol)
    assert _wait(lambda: job.done_event.is_set(), 10, pump=disp)
    assert job.status == "done" and job.attempts == 3 and seq == [0, 1, 2], job.to_dict()
    assert job.last_error["code"] == "dispatch_timeout" and job.last_error["attempt"] == 2


def test_cancel_stops_retries():
    disp, store = Dispatcher(), J.JobStore()
    calls = []
    job, _ = store.create("operation", "cancel-me")
    store.start(job, lambda j: calls.append(1) or {"status": "ok"}, disp,
                J.RetryPolicy(max_attempts=5, backoff_base=30.0, start_timeout=0.05))
    assert _wait(lambda: job.next_retry_at is not None, 5), job.to_dict()
    d = job.to_dict()
    assert d["status"] == "queued" and d["attempts"] == 1 and d["next_retry_at"] > time.time() + 20
    assert "retry 2/5" in d["message"]
    t0 = time.time()
    store.cancel(job.id)
    assert job.done_event.wait(2) and time.time() - t0 < 2, "cancel must not wait for the backoff"
    time.sleep(0.3)
    disp.pump(0.05)
    d = job.to_dict()
    assert d["status"] == "cancelled" and d["attempts"] == 1 and d["next_retry_at"] is None, d
    assert d["error"]["code"] == "cancelled" and calls == []
    assert not any(t.name == f"meshforge-{job.id}" and t.is_alive() for t in threading.enumerate())
    # cancel between attempts while the work is transiently failing: no further attempt
    n = []
    job2, _ = store.create("operation", "cancel-flaky")

    def flaky(j):
        n.append(1)
        raise J.TransientError("busy")
    store.start(job2, flaky, disp, J.RetryPolicy(max_attempts=5, backoff_base=30.0, start_timeout=5))
    assert _wait(lambda: job2.next_retry_at is not None, 5, pump=disp)
    store.cancel(job2.id)
    assert job2.done_event.wait(2)
    time.sleep(0.2)
    disp.pump(0.05)
    assert job2.status == "cancelled" and job2.attempts == 1 and n == [1]


# ----------------------------------------------------------------------------- system.estimate

def test_estimate_returns_rolling_average():
    J.DURATIONS.clear("scene.measure")
    args = {"mode": "angle", "a": [1, 0, 0], "b": [0, 0, 0], "c": [0, 1, 0]}
    e = run("system.estimate", operation="scene.measure", params=args)
    assert e["valid"] and e["mutates"] is False and e["expected_seconds"] is None and e["samples"] == 0
    assert e["basis"] == "no_history" and e["params"]["method"] == "origin"      # defaults filled, nothing run
    for _ in range(3):
        run("scene.measure", **args)
    e = run("system.estimate", operation="scene.measure", params=args)
    assert e["samples"] == 3 and e["basis"] == "rolling_average"
    assert 0 <= e["min_seconds"] <= e["expected_seconds"] <= e["max_seconds"] < 5
    J.DURATIONS.clear("scene.measure")
    for v in (1.0, 2.0, 6.0):
        J.DURATIONS.record("scene.measure", v)
    e = run("system.estimate", operation="scene.measure", params=args)
    approx(e["expected_seconds"], 3.0, 1e-9)
    assert (e["min_seconds"], e["max_seconds"], e["last_seconds"]) == (1.0, 6.0, 6.0)
    for _ in range(40):                                   # window: only the last 20 runs count
        J.DURATIONS.record("scene.measure", 0.5)
    approx(run("system.estimate", operation="scene.measure", params=args)["expected_seconds"], 0.5, 1e-9)
    J.DURATIONS.clear("scene.measure")
    # failed runs are not recorded; mutating ops are flagged; invalid requests are rejected without running
    run_fail("scene.measure", mode="bbox", objects=["Nope"])
    assert run("system.estimate", operation="scene.measure", params=args)["samples"] == 0
    assert run("system.estimate", operation="anim.retarget", params={"source": "a", "target": "b"})["mutates"] is True
    r = run_fail("system.estimate", operation="scene.measure", params={"mode": "nonsense"})
    assert r["error"]["code"] == "invalid_params"
    assert run_fail("system.estimate", operation="no.such_op")["error"]["code"] == "unknown_operation"


# ----------------------------------------------------------------------------- render.snapshot

def _state():
    vl = bpy.context.view_layer
    sc = bpy.context.scene
    return {"objects": {o.name: ([round(v, 7) for row in o.matrix_world for v in row], o.select_get(),
                                 o.hide_render, o.hide_get(), sorted(o.keys()), o.data.name if o.data else None)
                        for o in vl.objects},
            "active": vl.objects.active.name if vl.objects.active else None,
            "camera": sc.camera.name if sc.camera else None, "world": sc.world.name if sc.world else None,
            "frame": sc.frame_current, "engine": sc.render.engine,
            "res": (sc.render.resolution_x, sc.render.resolution_y), "filepath": sc.render.filepath,
            "data": {k: sorted(x.name for x in getattr(bpy.data, k))
                     for k in ("objects", "meshes", "cameras", "lights", "materials", "worlds", "scenes", "images")}}


def test_snapshot_renders_whole_scene_and_leaves_it_unchanged():
    sc = bpy.context.scene
    a = _user_cube("UserA", 1.0, (-1.2, 0, 0.5))
    b = _user_cube("UserB", 1.0, (1.2, 0.3, 0.5), scale=(1, 1, 2))
    hidden = _user_cube("UserHidden", 1.0, (0, 0, 30))
    hidden.hide_render = True
    me = bpy.data.meshes.new("Managed")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=0.6)
    bm.to_mesh(me)
    bm.free()
    m = ids.new_object("Managed", me)
    m.location = (0, 0, 2.0)
    cam = bpy.data.objects.new("UserCam", bpy.data.cameras.new("UserCam"))
    sc.collection.objects.link(cam)
    cam.location, cam.rotation_euler = (0, -9, 1.2), (math.radians(90), 0, 0)
    sc.camera = cam
    sc.world = bpy.data.worlds.new("UserWorld")
    sc.render.resolution_x, sc.render.resolution_y = 640, 480
    a.select_set(True)
    b.select_set(False)
    bpy.context.view_layer.objects.active = a
    bpy.context.view_layer.update()
    before, fp = _state(), R.scene_fingerprint()

    r = run("render.snapshot", resolution=256)
    assert r["scene_unchanged"] is True and r["camera_source"] == "auto"
    assert os.path.isfile(r["path"]) and r["images"] == [r["path"]]
    assert os.path.normcase(str(R.paths.outputs())) in os.path.normcase(r["path"])
    px = R.read_image(r["path"])
    assert px.shape[:2] == (256, 256) and r["metrics"]["resolution"] == [256, 256]
    assert 0.02 < r["metrics"]["coverage"] < 0.9, r["metrics"]
    assert sorted(r["objects"]) == ["Managed", "UserA", "UserB"]                 # hidden-for-render excluded
    assert r["user_count"] == 2 and r["managed_count"] == 1
    approx(r["bounds"]["min"], [-1.7, -0.5, -0.5], 1e-5)                         # whole scene incl. user objects
    approx(r["bounds"]["max"], [1.7, 0.8, 2.3], 1e-5)
    assert _state() == before, "snapshot modified the scene"
    assert R.fingerprint_diff(fp, R.scene_fingerprint()) == []
    assert ids.UUID_KEY not in a.keys() and ids.UUID_KEY not in cam.keys(), "user objects must not be tagged"
    assert not [o.name for o in bpy.data.objects if o.name.startswith(R.TMP_PREFIX)]

    # through the user's camera: scene aspect 4:3, camera only read
    r2 = run("render.snapshot", camera="UserCam", resolution=320, shading="clay")
    assert r2["camera_source"] == "UserCam" and r2["metrics"]["resolution"] == [320, 240]
    assert r2["camera"]["projection"] == "perspective" and r2["metrics"]["coverage"] > 0.01
    box = r2["metrics"]["bbox_px"]
    assert box[0] > 20 and box[2] < 300, f"cubes should sit inside the frame of the camera at -Y: {box}"
    r3 = run("render.snapshot", use_scene_camera=True, resolution=320, shading="clay")
    assert r3["camera"]["matrix_world"] == r2["camera"]["matrix_world"]
    assert _state() == before and R.fingerprint_diff(fp, R.scene_fingerprint()) == []
    # hidden objects on request; resolution cap; bad camera
    r4 = run("render.snapshot", resolution=128, include_hidden=True, view="front", projection="orthographic")
    assert "UserHidden" in r4["objects"] and r4["bounds"]["max"][2] > 30
    assert run_fail("render.snapshot", resolution=4096)["status"] == "invalid"
    assert run_fail("render.snapshot", camera="UserA")["error"]["code"] == "wrong_type"
    assert run_fail("render.snapshot", camera="Ghost")["error"]["code"] == "not_found"
    assert _state() == before


def test_snapshot_empty_scene_fails_cleanly():
    r = run_fail("render.snapshot")
    assert r["error"]["code"] == "nothing_to_render"
    assert len(bpy.data.scenes) == 1 and not [o for o in bpy.data.objects]


# ----------------------------------------------------------------------------- scene.measure

def test_measure_exact_on_known_cubes():
    a = _user_cube("A", 2.0)                                     # [-1, 1]^3
    _user_cube("B", 1.0, (4, 0, 0))                              # x 3.5 .. 4.5
    _user_cube("D", 1.0, (3, 3, 0))                              # diagonal neighbour of A
    _user_cube("S", 1.0, (0, 0, 10), scale=(2, 1, 3))            # scaled: 2 x 1 x 3
    _user_cube("X", 1.0, (1.2, 0, 0))                            # intersects A
    keys = {o.name: sorted(o.keys()) for o in bpy.data.objects}

    d = run("scene.measure", mode="distance", a="A", b="B")
    approx(d["distance"], 4.0, 1e-9)
    approx(d["delta"], [4, 0, 0], 1e-9)
    assert d["method"] == "origin" and d["a"]["managed"] is False
    d = run("scene.measure", mode="distance", a="A", b="B", method="bbox")
    approx(d["distance"], 2.5, 1e-9)
    approx(d["point_a"][0], 1.0, 1e-9)
    approx(d["point_b"][0], 3.5, 1e-9)
    assert d["overlapping"] is False
    d = run("scene.measure", mode="distance", a="A", b="B", method="surface")
    approx(d["distance"], 2.5, 1e-6)
    assert d["intersecting"] is False
    approx([d["point_a"][0], d["point_b"][0]], [1.0, 3.5], 1e-6)
    # diagonal: closest features are the two facing vertical edges (1,1,z) and (2.5,2.5,z)
    for method in ("bbox", "surface"):
        d = run("scene.measure", mode="distance", a="A", b="D", method=method)
        approx(d["distance"], 1.5 * math.sqrt(2), 1e-6)
    # point <-> object
    d = run("scene.measure", mode="distance", a=[0, 0, 5], b="A", method="surface")
    approx(d["distance"], 4.0, 1e-6)
    approx(d["point_b"], [0, 0, 1], 1e-6)
    d = run("scene.measure", mode="distance", a=[0, 0, 5], b="A", method="bbox")
    approx(d["distance"], 4.0, 1e-9)
    d = run("scene.measure", mode="distance", a=[1, 2, 3], b=[4, 6, 3])
    approx(d["distance"], 5.0, 1e-9)
    # intersecting / overlapping
    d = run("scene.measure", mode="distance", a="A", b="X", method="surface")
    assert d["distance"] == 0.0 and d["intersecting"] is True
    d = run("scene.measure", mode="distance", a="A", b="X", method="bbox")
    assert d["distance"] == 0.0 and d["overlapping"] is True

    # bounding boxes
    bb = run("scene.measure", mode="bbox", objects=["A", "B", "S"])
    by = {o["object"]: o for o in bb["objects"]}
    approx(by["A"]["dimensions"], [2, 2, 2], 1e-6)
    approx(by["S"]["dimensions"], [2, 1, 3], 1e-6)
    approx(by["S"]["center"], [0, 0, 10], 1e-6)
    approx(bb["min"], [-1, -1, -1], 1e-6)
    approx(bb["max"], [4.5, 1, 11.5], 1e-6)
    approx(bb["dimensions"], [5.5, 2, 12.5], 1e-6)
    # rotated 45 deg about Z: world AABB grows, local dimensions stay
    a.rotation_euler = (0, 0, math.radians(45))
    bpy.context.view_layer.update()
    rot = run("scene.measure", mode="bbox", objects=["A"])["objects"][0]
    approx(rot["dimensions"], [2 * math.sqrt(2), 2 * math.sqrt(2), 2], 1e-5)
    approx(rot["local_dimensions"], [2, 2, 2], 1e-5)
    a.rotation_euler = (0, 0, 0)
    bpy.context.view_layer.update()

    # area / volume (world scale included)
    mm = run("scene.measure", mode="mesh", objects=["A", "S"])
    by = {o["object"]: o for o in mm["objects"]}
    approx(by["A"]["area"], 24.0, 1e-5)
    approx(by["A"]["volume"], 8.0, 1e-5)
    approx(by["S"]["area"], 2 * (2 * 1 + 2 * 3 + 1 * 3), 1e-5)
    approx(by["S"]["volume"], 6.0, 1e-5)
    assert by["A"]["closed"] and by["A"]["faces"] == 6
    approx(mm["total_volume"], 14.0, 1e-5)
    approx(mm["total_area"], 46.0, 1e-5)
    # open mesh: volume flagged invalid
    plane = bpy.data.meshes.new("P")
    plane.from_pydata([(0, 0, 0), (2, 0, 0), (2, 3, 0), (0, 3, 0)], [], [(0, 1, 2, 3)])
    po = bpy.data.objects.new("P", plane)
    bpy.context.scene.collection.objects.link(po)
    bpy.context.view_layer.update()
    r = executor.execute("scene.measure", {"mode": "mesh", "objects": ["P"]})
    assert r["status"] == "ok" and r["warnings"]
    approx(r["result"]["objects"][0]["area"], 6.0, 1e-6)
    assert r["result"]["objects"][0]["volume_valid"] is False and r["result"]["total_volume"] == 0.0

    # angle between three points / object origins
    g = run("scene.measure", mode="angle", a=[1, 0, 0], b=[0, 0, 0], c=[0, 1, 0])
    approx(g["angle"], math.pi / 2, 1e-9)
    approx(g["angle_degrees"], 90.0, 1e-6)
    g = run("scene.measure", mode="angle", a="B", b="A", c="D")            # (4,0,0) - origin - (3,3,0)
    approx(g["angle_degrees"], 45.0, 1e-6)
    g = run("scene.measure", mode="angle", a=[1, 0, 0], b=[0, 0, 0], c=[-1, 1, 0])
    approx(g["angle_degrees"], 135.0, 1e-6)
    assert run_fail("scene.measure", mode="angle", a=[0, 0, 0], b=[0, 0, 0], c=[1, 0, 0])["error"]["code"] == "degenerate"
    assert run_fail("scene.measure", mode="distance", a="A")["error"]["code"] == "invalid_params"
    assert run_fail("scene.measure", mode="distance", a="A", b="Ghost")["error"]["code"] == "not_found"
    # read-only on user objects: no id tag, no transform change, flagged as non-mutating
    assert {o.name: sorted(o.keys()) for o in bpy.data.objects if o.name in keys} == keys
    assert all(ids.UUID_KEY not in o.keys() for o in bpy.data.objects)
    from meshforge.core import registry
    assert registry.get("scene.measure").mutates is False


def test_measure_modifiers_and_non_mesh_targets():
    c = _user_cube("C", 1.0)
    mod = c.modifiers.new("Arr", "ARRAY")           # evaluated: 3 cubes in a row along X, merged faces kept
    mod.count, mod.relative_offset_displace = 3, (2.0, 0, 0)
    e = bpy.data.objects.new("Empty", None)
    bpy.context.scene.collection.objects.link(e)
    e.location = (0, 0, 7)
    bpy.context.view_layer.update()
    bb = run("scene.measure", mode="bbox", objects=["C"])
    approx(bb["dimensions"], [5, 1, 1], 1e-5)
    approx(run("scene.measure", mode="mesh", objects=["C"])["total_volume"], 3.0, 1e-5)
    approx(run("scene.measure", mode="distance", a="Empty", b="C", method="surface")["distance"], 6.5, 1e-6)
    approx(run("scene.measure", mode="distance", a="Empty", b="C", method="bbox")["distance"], 6.5, 1e-6)
    assert run_fail("scene.measure", mode="mesh", objects=["Empty"])["error"]["code"] == "wrong_type"
    assert len(c.modifiers) == 1 and len(c.data.vertices) == 8


# ----------------------------------------------------------------------------- anim.retarget

MIXAMO = {"hips": "Hips", "spine": "Spine", "chest": "Spine1", "neck": "Neck", "head": "Head",
          "shoulder": "{S}Shoulder", "upper_arm": "{S}Arm", "lower_arm": "{S}ForeArm", "hand": "{S}Hand",
          "upper_leg": "{S}UpLeg", "lower_leg": "{S}Leg", "foot": "{S}Foot", "toes": "{S}ToeBase"}
UNREAL = {"hips": "pelvis", "spine": "spine_01", "chest": "spine_02", "neck": "neck_01", "head": "head",
          "shoulder": "clavicle_{s}", "upper_arm": "upperarm_{s}", "lower_arm": "lowerarm_{s}", "hand": "hand_{s}",
          "upper_leg": "thigh_{s}", "lower_leg": "calf_{s}", "foot": "foot_{s}", "ball": "ball_{s}",
          "toes": "ball_{s}"}


def _humanoid(obj_name, names, leg, arm, roll=0.0, flip=False, root=None, extra=None):
    """T-pose humanoid facing -Y (left = +X); flip=True builds it facing +Y. Returns {slot key: bone name}."""
    H = 2 * leg + 0.08
    f = -1.0 if flip else 1.0

    def P(x, y, z):
        return [f * x, f * y, z]
    bones, slots = [], {}

    def add(slot, side, head, tail, parent, r=0.0):
        nm = names[slot].format(S={"L": "Left", "R": "Right"}.get(side, ""), s=(side or "").lower())
        key = slot if side is None else f"{slot}.{side}"
        slots[key] = nm
        b = {"name": nm, "head": P(*head), "tail": P(*tail), "roll": r}
        if parent:
            b["parent"] = parent
        bones.append(b)
        return nm
    if root:
        bones.append({"name": root, "head": [0, 0, 0], "tail": [0, 0.2, 0]})
    hips = add("hips", None, (0, 0, H), (0, 0, H + 0.1), root)
    spine = add("spine", None, (0, 0, H + 0.1), (0, 0, H + 0.25), hips)
    chest = add("chest", None, (0, 0, H + 0.25), (0, 0, H + 0.45), spine)
    neck = add("neck", None, (0, 0, H + 0.45), (0, 0, H + 0.55), chest)
    add("head", None, (0, 0, H + 0.55), (0, 0, H + 0.75), neck)
    for side, sx in (("L", 1.0), ("R", -1.0)):
        z = H + 0.42
        sh = add("shoulder", side, (sx * 0.02, 0, z), (sx * 0.15, 0, z), chest, roll)
        ua = add("upper_arm", side, (sx * 0.15, 0, z), (sx * (0.15 + arm), 0, z), sh, roll)
        la = add("lower_arm", side, (sx * (0.15 + arm), 0, z), (sx * (0.15 + 2 * arm), 0, z), ua, -roll)
        hand = add("hand", side, (sx * (0.15 + 2 * arm), 0, z), (sx * (0.23 + 2 * arm), 0, z), la, roll)
        ul = add("upper_leg", side, (sx * 0.1, 0, H), (sx * 0.1, 0, H - leg), hips, roll)
        ll = add("lower_leg", side, (sx * 0.1, 0, H - leg), (sx * 0.1, 0, 0.08), ul, -roll)
        ft = add("foot", side, (sx * 0.1, 0, 0.08), (sx * 0.1, -0.15, 0.0), ll, roll)
        add("toes", side, (sx * 0.1, -0.15, 0.0), (sx * 0.1, -0.22, 0.0), ft)
        if extra and side == "R":
            bones.append({"name": extra, "head": P(sx * (0.23 + 2 * arm), 0, z), "tail": P(sx * (0.23 + 2 * arm), 0, z + 0.3),
                          "parent": hand})
    run("rig.armature_create", name=obj_name, bones=bones)
    return bpy.data.objects[obj_name], slots


def _source_rig(**kw):
    """Mixamo-like source, moved OUT of the MESHFORGE collection (a user rig) and given a namespace prefix."""
    src, slots = _humanoid("Src", MIXAMO, leg=0.45, arm=0.28, **kw)
    for col in list(src.users_collection):
        col.objects.unlink(src)
    bpy.context.scene.collection.objects.link(src)
    for b in src.data.bones:
        if b.name != "Prop":
            b.name = "mixamorig:" + b.name
    slots = {k: "mixamorig:" + v for k, v in slots.items()}
    assert not ids.is_managed(src)
    return src, slots


def _animate_source(src, s):
    pb = src.pose.bones
    keys = {
        s["upper_arm.L"]: [(1, (0, 0, 0)), (21, (0.0, 0.3, 1.2))],             # arm raise
        s["lower_arm.L"]: [(1, (0, 0, 0)), (21, (0.6, 0.0, 0.4))],
        s["upper_leg.R"]: [(1, (0, 0, 0)), (11, (0.7, 0, 0)), (21, (-0.3, 0, 0.2))],
        s["spine"]: [(1, (0, 0, 0)), (21, (0.2, 0.3, 0.0))],
        s["hips"]: [(1, (0, 0, 0)), (21, (0.0, 0.5, 0.0))],                      # twist about the hips bone axis
    }
    for name, ks in keys.items():
        pb[name].rotation_mode = "XYZ"
        for fr, eul in ks:
            pb[name].rotation_euler = eul
            pb[name].keyframe_insert("rotation_euler", frame=fr)
    for fr, loc in ((1, (0, 0, 0)), (11, (0.2, 0.15, -0.4)), (21, (0.5, -0.1, -0.9))):
        pb[s["hips"]].location = loc
        pb[s["hips"]].keyframe_insert("location", frame=fr)
    return src.animation_data.action


def _world_pose(obj, bone):
    dg = bpy.context.evaluated_depsgraph_get()
    e = obj.evaluated_get(dg)
    m = e.matrix_world @ e.pose.bones[bone].matrix
    return m.translation.copy(), m.col[1].xyz.normalized()


def _key_count(act):
    return sum(len(f.keyframe_points) for f in A._fcurves(act))


def test_classify_bone_naming_schemes():
    cases = {
        "mixamorig:Hips": ("hips", None), "mixamorig:LeftArm": ("upper_arm", "L"),
        "mixamorig:RightForeArm": ("lower_arm", "R"), "mixamorig:LeftUpLeg": ("upper_leg", "L"),
        "mixamorig:RightLeg": ("lower_leg", "R"), "mixamorig:LeftToeBase": ("toes", "L"),
        "mixamorig:Spine2": ("spine#2", None), "mixamorig:LeftHandThumb1": (None, None),
        "upper_arm.L": ("upper_arm", "L"), "forearm.R": ("lower_arm", "R"), "shin.L.001": ("lower_leg", "L"),
        "DEF-thigh.L": ("upper_leg", "L"), "ORG-thigh.L": (None, None), "MCH-foot_ik.R": (None, None),
        "thigh_l": ("upper_leg", "L"), "calf_r": ("lower_leg", "R"), "ball_l": ("toes", "L"),
        "clavicle_r": ("shoulder", "R"), "upperarm_l": ("upper_arm", "L"), "lowerarm_r": ("lower_arm", "R"),
        "pelvis": ("hips", None), "spine_01": ("spine#1", None), "neck_01": ("neck", None), "head": ("head", None),
        "Left Arm": ("upper_arm", "L"), "Right_Foot": ("foot", "R"), "hand-left": ("hand", "L"),
        "RThigh": ("upper_leg", "R"), "armL": ("upper_arm", "L"), "Bip01 L UpperArm": ("upper_arm", "L"),
        "LowerArm": (None, None), "Arm": (None, None), "Root": (None, None), "upperarm_twist_01_l": (None, None),
        "Chest": ("chest", None), "UpperChest": ("upper_chest", None),
    }
    got = {n: A.classify_bone(n) for n in cases}
    assert got == cases, {n: (got[n], cases[n]) for n in cases if got[n] != cases[n]}


def test_retarget_arm_raise_and_scaled_root_motion():
    sc = bpy.context.scene
    src, s = _source_rig()
    tgt, t = _humanoid("Tgt", UNREAL, leg=0.6, arm=0.2, roll=0.7, root="root")
    src_act = _animate_source(src, s)
    sc.frame_set(3)
    prefs = bpy.context.preferences.edit
    pref_before = (prefs.keyframe_new_interpolation_type, prefs.keyframe_new_handle_type)
    src_keys, src_world = _key_count(src_act), src.matrix_world.copy()
    src_modes = {pb.name: pb.rotation_mode for pb in src.pose.bones}

    r = run("anim.retarget", source="Src", target="Tgt")
    assert r["mapped_count"] == 21, r["mapped_slots"]
    assert {m["slot"]: (m["source"], m["target"]) for m in r["mapped_slots"]} == {k: (s[k], t[k]) for k in s}
    assert r["unmapped_target_bones"] == ["root"] and r["unmapped_source_bones"] == []
    assert r["unmapped_slots"] == ["upper_chest"]
    assert r["frames"] == {"start": 1, "end": 21, "step": 1, "count": 21}
    assert r["verify"]["max_error_degrees"] < 0.05, r["verify"]
    assert set(r["verify"]["per_slot"]) == set(s) and r["verify"]["sample_frames"] == [1, 6, 11, 16, 21]
    approx(r["root_motion"]["scale"], (2 * 0.6) / (2 * 0.45), 1e-5)              # leg-length ratio 1.3333
    assert r["root_motion"]["enabled"] and r["root_motion"]["bone"] == "pelvis"
    assert r["root_motion"]["scale_basis"] == "leg_length_ratio.L"
    approx(r["facing"]["yaw"], 0.0, 1e-6)

    # nothing global or on the source was changed
    assert (prefs.keyframe_new_interpolation_type, prefs.keyframe_new_handle_type) == pref_before
    assert sc.frame_current == 3
    assert src.animation_data.action == src_act and _key_count(src_act) == src_keys
    assert src.matrix_world == src_world and not ids.is_managed(src)
    assert {pb.name: pb.rotation_mode for pb in src.pose.bones} == src_modes

    # baked action: quaternion keys on every mapped bone for every frame, linear, location on the hips only
    act = tgt.animation_data.action
    assert act.name == r["action"]["name"] == "Tgt_from_" + src_act.name
    fcs = A._fcurves(act)
    assert len(fcs) == 21 * 4 + 3 and all(len(f.keyframe_points) == 21 for f in fcs)
    assert all(k.interpolation == "LINEAR" for f in fcs for k in f.keyframe_points)
    assert sorted({f.data_path for f in fcs if f.data_path.endswith("location")}) == ['pose.bones["pelvis"].location']

    # world-space check against the source at sample frames
    scale = r["root_motion"]["scale"]
    sc.frame_set(1)
    s_rest_pos, _ = _world_pose(src, s["hips"])
    t_rest_pos, _ = _world_pose(tgt, t["hips"])
    worst = 0.0
    for fr in (1, 6, 11, 16, 21):
        sc.frame_set(fr)
        for k in s:
            _, ds = _world_pose(src, s[k])
            _, dt = _world_pose(tgt, t[k])
            ang = math.degrees(ds.angle(dt))
            worst = max(worst, ang)
            assert ang < 2.0, f"frame {fr} slot {k}: bone direction differs by {ang:.3f} deg"
        ps, _ = _world_pose(src, s["hips"])
        pt, _ = _world_pose(tgt, t["hips"])
        want = (ps - s_rest_pos) * scale
        assert ((pt - t_rest_pos) - want).length < 1e-4, (fr, pt - t_rest_pos, want)
    assert worst < 0.1, worst
    sc.frame_set(21)
    ps, _ = _world_pose(src, s["hips"])
    pt, _ = _world_pose(tgt, t["hips"])
    assert (ps - s_rest_pos).length > 0.5 and abs((pt - t_rest_pos).length / (ps - s_rest_pos).length - scale) < 1e-3
    _, arm_dir = _world_pose(tgt, t["upper_arm.L"])
    assert arm_dir.angle(Vector((1, 0, 0))) > math.radians(30), "target arm did not move"
    approx(r["root_motion"]["max_travel"], (pt - t_rest_pos).length, 1e-4)


def test_retarget_facing_alignment_bone_map_and_options():
    sc = bpy.context.scene
    src, s = _source_rig(extra="Prop")
    tgt, t = _humanoid("Tgt", UNREAL, leg=0.3, arm=0.35, roll=-0.4, flip=True, extra="weapon")   # faces +Y
    src_act = _animate_source(src, s)
    src.pose.bones["Prop"].rotation_mode = "XYZ"
    for fr, e in ((1, (0, 0, 0)), (21, (0.9, 0, 0))):
        src.pose.bones["Prop"].rotation_euler = e
        src.pose.bones["Prop"].keyframe_insert("rotation_euler", frame=fr)
    sc.frame_set(1)
    r = run("anim.retarget", source="Src", target="Tgt", bone_map={"Prop": "weapon"}, frame_step=5,
            action="Flipped", verify_samples=3)
    assert abs(abs(r["facing"]["yaw"]) - math.pi) < 1e-5 and r["facing"]["aligned"]
    assert r["mapped_count"] == 22 and {"slot": "custom:Prop", "source": "Prop", "target": "weapon"} in r["mapped_slots"]
    assert r["frames"]["count"] == 5 and r["action"]["name"] == "Flipped"
    assert r["verify"]["max_error_degrees"] < 0.05 and r["verify"]["sample_frames"] == [1, 11, 21]
    approx(r["root_motion"]["scale"], 0.6 / 0.9, 1e-5)
    flip = Quaternion((0, 0, 1), math.pi)
    sc.frame_set(1)
    s0, _ = _world_pose(src, s["hips"])
    t0, _ = _world_pose(tgt, t["hips"])
    pairs = dict({k: (s[k], t[k]) for k in s}, prop=("Prop", "weapon"))
    for fr in (1, 6, 11, 16, 21):                      # keyed frames (step 5): exact
        sc.frame_set(fr)
        for k, (sb, tb) in pairs.items():
            _, ds = _world_pose(src, sb)
            _, dt = _world_pose(tgt, tb)
            ang = math.degrees((flip @ ds).angle(dt))
            assert ang < 2.0, f"frame {fr} slot {k}: {ang:.3f} deg"
        ps, _ = _world_pose(src, s["hips"])
        pt, _ = _world_pose(tgt, t["hips"])
        assert ((pt - t0) - (flip @ (ps - s0)) * r["root_motion"]["scale"]).length < 1e-4
    sc.frame_set(1)

    # rotations only: hips stay in place, no location curves; explicit scale; previous action kept
    r2 = executor.execute("anim.retarget", {"source": "Src", "target": "Tgt", "root_motion": False,
                                            "frame_start": 1, "frame_end": 11, "action": "NoRoot"})
    assert r2["status"] == "ok" and any("Flipped" in w for w in r2["warnings"]), r2["warnings"]
    assert bpy.data.actions["Flipped"].use_fake_user and tgt.animation_data.action.name == "NoRoot"
    assert not [f for f in A._fcurves(tgt.animation_data.action) if f.data_path.endswith("location")]
    assert r2["result"]["root_motion"]["enabled"] is False and r2["result"]["frames"]["count"] == 11
    sc.frame_set(11)
    pt, _ = _world_pose(tgt, t["hips"])
    assert (pt - t0).length < 1e-6
    sc.frame_set(1)
    r3 = run("anim.retarget", source="Src", target="Tgt", root_scale=2.0, align_facing=False, frame_end=5)
    assert r3["root_motion"]["scale_basis"] == "explicit" and r3["root_motion"]["scale"] == 2.0
    assert r3["facing"]["yaw"] == 0.0 and r3["frames"]["end"] == 5

    # errors: non-managed target, wrong types, unknown bones, no shared slots; failures leave the target as is
    act_before = tgt.animation_data.action.name
    assert run_fail("anim.retarget", source="Tgt", target="Src")["error"]["code"] == "not_managed"
    assert run_fail("anim.retarget", source="Tgt", target="Tgt")["error"]["code"] == "invalid_params"
    assert run_fail("anim.retarget", source="Ghost", target="Tgt")["error"]["code"] == "not_found"
    assert run_fail("anim.retarget", source="Src", target="Tgt", bone_map={"Nope": "weapon"})["error"]["code"] == "not_found"
    assert run_fail("anim.retarget", source="Src", target="Tgt", frame_start=9, frame_end=2)["error"]["code"] == "invalid_params"
    run("rig.armature_create", name="Crane", bones=[{"name": "boom", "head": [0, 0, 0], "tail": [0, 0, 1]}])
    assert run_fail("anim.retarget", source="Src", target="Crane")["error"]["code"] == "no_mapping"
    src.animation_data.action = None
    assert run_fail("anim.retarget", source="Src", target="Tgt")["error"]["code"] == "no_action"
    # (a rolled-back failure may re-create datablocks: compare by name)
    assert bpy.data.objects["Tgt"].animation_data.action.name == act_before
    assert _key_count(bpy.data.actions[act_before]) > 0 and "Flipped" in bpy.data.actions


# ----------------------------------------------------------------------------- retry through the MCP provider

def test_mcp_provider_retry_argument_and_attempts_in_replies():
    from meshforge.core.dispatch import DISPATCHER
    from meshforge.mcp.tools import Provider
    prov = Provider()
    op = {"operation": "scene.measure", "params": {"mode": "angle", "a": [1, 0, 0], "b": [0, 0, 0], "c": [0, 1, 0]}}
    tool = next(t for t in prov.list_tools() if t["name"] == "meshforge_execute_operation")
    assert tool["inputSchema"]["properties"]["retry"]["properties"]["max_attempts"]["maximum"] == 5
    # schema: bad policies are rejected before any job exists
    for bad in ({"max_attempts": 6}, {"max_attempts": 0}, {"backoff_base": -1}, {"attempts": 2}, 3):
        r = prov.call("meshforge_execute_operation", {**op, "retry": bad}, "s")
        assert r.is_error and r.data["status"] == "invalid" and "job_id" not in r.data, (bad, r.data)
    DISPATCHER.pump(0.05)                       # drain anything left by earlier tests
    # main thread busy (nobody pumps): attempt 1 is abandoned, the reply shows the backoff state
    r = prov.call("meshforge_execute_operation",
                  {**op, "wait_seconds": 0, "retry": {"max_attempts": 3, "backoff_base": 0.2, "start_timeout": 0.1}}, "s")
    assert r.data["status"] == "queued" and r.data["attempts"] <= 1 and r.data["max_attempts"] == 3, r.data
    job = J.JOBS.get(r.data["job_id"])
    assert _wait(lambda: job.next_retry_at is not None, 5)
    st = prov.call("meshforge_get_job_status", {"job_id": job.id}, "s").data
    assert st["status"] == "queued" and st["attempts"] == 1 and st["last_error"]["code"] == "main_thread_busy", st
    assert st["next_retry_at"] > time.time() - 1 and "retry 2/3" in st["message"]
    assert _wait(lambda: job.attempts == 2, 5)
    assert _wait(lambda: job.done_event.is_set(), 5, pump=DISPATCHER)
    done = prov.call("meshforge_get_job_status", {"job_id": job.id}, "s")
    assert not done.is_error and done.data["status"] == "ok", done.data
    assert done.data["attempts"] == 2 and done.data["max_attempts"] == 3
    assert done.data["last_error"]["code"] == "main_thread_busy"
    approx(done.data["result"]["angle_degrees"], 90.0, 1e-6)
    # an operation error is not retried even with a policy
    out = {}
    bad_op = {"operation": "scene.measure", "params": {"mode": "bbox", "objects": ["Nope"]},
              "retry": {"max_attempts": 4, "backoff_base": 0.01}, "wait_seconds": 10}
    t = threading.Thread(target=lambda: out.setdefault("r", prov.call("meshforge_execute_operation", bad_op, "s")))
    t.start()
    assert _wait(lambda: not t.is_alive(), 10, pump=DISPATCHER)
    assert out["r"].is_error and out["r"].data["error"]["code"] == "not_found" and out["r"].data["attempts"] == 1
    # exhausted retries: failed with the transient code; cancel during backoff stops the job
    r = prov.call("meshforge_execute_operation",
                  {**op, "wait_seconds": 5, "retry": {"max_attempts": 2, "backoff_base": 0.05, "start_timeout": 0.05}}, "s")
    assert r.is_error and r.data["status"] == "failed" and r.data["error"]["code"] == "main_thread_busy", r.data
    assert r.data["attempts"] == 2
    r = prov.call("meshforge_execute_operation",
                  {**op, "wait_seconds": 0, "retry": {"max_attempts": 5, "backoff_base": 30, "start_timeout": 0.05}}, "s")
    job = J.JOBS.get(r.data["job_id"])
    assert _wait(lambda: job.next_retry_at is not None, 5)
    c = prov.call("meshforge_cancel_job", {"job_id": job.id}, "s")
    assert c.data["job"]["status"] == "cancelled" and c.data["job"]["attempts"] == 1
    assert DISPATCHER.pump(0.05) == 0
    # without 'retry': legacy single submission, attempts = 1 in the reply
    out2 = {}
    t = threading.Thread(target=lambda: out2.setdefault("r", prov.call("meshforge_execute_operation",
                                                                       {**op, "wait_seconds": 10}, "s")))
    t.start()
    assert _wait(lambda: not t.is_alive(), 10, pump=DISPATCHER)
    assert out2["r"].data["status"] == "ok" and out2["r"].data["attempts"] == 1 and "max_attempts" not in out2["r"].data
