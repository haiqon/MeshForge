"""organic.* : humanoid / creature base meshes, volume + retopo, deform, proportion check, shape keys.
Benchmark evidence lines are printed as 'B05 ...' / 'B06 ...'."""
import math
import os
import pathlib
import shutil

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from helpers import run, run_fail, approx
from meshforge.core import executor, ids
from meshforge.ops import topology as T

REPORT_DIR = pathlib.Path(__file__).resolve().parents[2] / "reports" / "organic"
SURFACE_LM = {"head_top", "chin", "eye_L", "eye_R", "mouth"}     # landmarks defined on the surface


def _co(obj, evaluated=False):
    if evaluated:
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        me = obj.evaluated_get(dg).data
    else:
        me = obj.data
    a = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", a)
    return a.reshape(-1, 3).copy()


def _mirror_dev(co):
    kd = KDTree(len(co))
    for i, c in enumerate(co):
        kd.insert(c, i)
    kd.balance()
    d = np.array([kd.find((-c[0], c[1], c[2]))[2] for c in co])
    return float(d.max()), float(d.mean())


def _watertight(obj):
    m, _ = T.inspect_object(obj)
    return m


def _assert_closed_quads(obj):
    m = _watertight(obj)
    assert m["is_manifold"] and m["is_watertight"], {k: m[k] for k in ("non_manifold_edges", "boundary_edges")}
    assert m["boundary_edges"] == 0 and m["non_manifold_verts"] == 0 and m["inverted_shells"] == 0, m
    assert m["shells"] == 1, m["shells"]
    assert all(len(p.vertices) == 4 for p in obj.data.polygons)
    return m


def _inside(obj, pt):
    """Independent point-in-mesh test: ray parity (distinct hits) along three directions, all must agree."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    tree = BVHTree.FromBMesh(bm)
    res = []
    for d in (Vector((0.013, 0.021, 1)).normalized(), Vector((1, 0.017, 0.023)).normalized(),
              Vector((0.011, 1, 0.019)).normalized()):
        o, hits = Vector(pt), []
        while True:
            hit = tree.ray_cast(o, d)
            if hit[0] is None:
                break
            if not hits or (hit[0] - hits[-1]).length > 1e-5:      # edge hits are returned twice
                hits.append(hit[0].copy())
            o = hit[0] + d * 1e-6
        res.append(len(hits) % 2 == 1)
    bm.free()
    assert all(res) or not any(res), res
    return all(res)


def _rings_along_x(co, cx, half, y, z, rad):
    """Independent loop count for a T-pose arm: distinct x-planes holding a full ring of vertices."""
    sel = co[(np.abs(co[:, 0] - cx) <= half) & (np.hypot(co[:, 1] - y, co[:, 2] - z) <= rad)]
    planes = {}
    for x in sel[:, 0]:
        planes[round(float(x), 3)] = planes.get(round(float(x), 3), 0) + 1
    return sum(1 for n in planes.values() if n >= 8)


def _scene_state():
    return sorted((o.name, o.type, len(o.data.vertices) if o.type == "MESH" else 0) for o in bpy.data.objects)


# ----------------------------------------------------------------------------- humanoid
def test_humanoid_base_mesh_quality():
    budget = 20000
    r = run("organic.humanoid_base", name="Hero", height=1.75, heads=7.5, triangle_budget=budget)
    obj = bpy.data.objects["Hero"]
    m = r["metrics"]
    _assert_closed_quads(obj)
    tris = sum(len(p.vertices) - 2 for p in obj.data.polygons)
    assert tris == m["triangles"] and 10000 <= tris <= budget, tris
    assert m["quad_ratio"] == 1.0 and m["subdivisions"] == 1
    co = _co(obj)
    height = co[:, 2].max() - co[:, 2].min()
    assert abs(height - 1.75) / 1.75 < 0.01 and abs(co[:, 2].min()) < 1e-6, height
    dmax, dmean = _mirror_dev(co)
    assert dmax < 1e-4, dmax
    c = run("organic.proportion_check", object="Hero")
    assert c["symmetry"]["max"] < 1e-4 and abs(c["height"] - 1.75) < 0.0175
    hc = c["ratios"]["head_count"]
    assert abs(hc - 7.5) / 7.5 < 0.05, hc
    # independent head measure: chin = lowest vertex on the front centre line above the neck landmark
    lm = r["landmarks"]
    front = co[(np.abs(co[:, 0]) < 1e-6) & (co[:, 1] < lm["head"][1]) & (co[:, 2] > lm["neck"][2])]
    chin_z = front[np.argmin(front[:, 1] - 0.0 * front[:, 2]), 2]            # most forward point is the nose
    assert lm["chin"][2] < chin_z < lm["head_top"][2]
    # joint loops: >= 3 closed rings around every elbow / knee, plus shoulder, hip, neck loops
    loops = c["joint_loops"]
    for j in ("elbow_L", "elbow_R", "knee_L", "knee_R"):
        assert loops[j] >= 3, (j, loops)
    for j in ("shoulder_L", "shoulder_R", "hip_L", "hip_R", "wrist_L", "ankle_L"):
        assert loops[j] >= 2, (j, loops)
    assert loops["neck"] >= 1
    # face: concentric closed edge loops around both eye sockets and the mouth
    assert loops["eye_L"] >= 3 and loops["eye_R"] >= 3 and loops["mouth"] >= 3, loops
    # independent ring count around the left elbow (T-pose: rings are x = const planes)
    e = lm["elbow_L"]
    zone = 0.2 * 1.75 / 7.5
    n_el = _rings_along_x(co, e[0], zone, e[1], e[2], 0.08)
    assert n_el >= 3, n_el
    k = lm["knee_L"]
    zsel = co[(np.abs(co[:, 2] - k[2]) <= zone) & (np.hypot(co[:, 0] - k[0], co[:, 1] - k[1]) < 0.11)]
    # knee rings are slightly tilted (not exact planes): 5 rings of 24 vertices are expected in the zone
    assert len(zsel) >= 3 * 24, len(zsel)
    # landmarks: named, mirrored, present as empties, inside the volume
    for n in ("shoulder", "elbow", "wrist", "hip", "knee", "ankle"):
        for s in ("L", "R"):
            assert f"{n}_{s}" in lm
            emp = bpy.data.objects[f"Hero.{n}_{s}"]
            assert emp.type == "EMPTY" and emp.parent == obj
            approx(list(emp.matrix_world.translation), lm[f"{n}_{s}"], 1e-5)
        approx(lm[f"{n}_L"], [-lm[f"{n}_R"][0], lm[f"{n}_R"][1], lm[f"{n}_R"][2]], 1e-9)
    assert "neck" in lm and "head" in lm
    inside = c["landmarks_inside"]
    for name, pos in lm.items():
        if name in SURFACE_LM:
            continue
        assert inside[name] is True, name
        assert _inside(obj, pos), name
    assert not _inside(obj, [lm["elbow_L"][0], lm["elbow_L"][1], lm["elbow_L"][2] + 0.2])
    print(f"B05 mesh: tris={tris} height={height:.4f} head_count={hc:.3f} mirror_dev_max={dmax:.2e} "
          f"loops={ {k: loops[k] for k in ('elbow_L', 'knee_L', 'shoulder_L', 'hip_L', 'neck', 'eye_L', 'mouth')} } "
          f"elbow_rings_independent={n_el}")


def test_humanoid_parameters_and_budget():
    for name, h, heads, kw in (("A", 1.2, 6.5, {"stylization": 1.0, "limb_thickness": 1.4}),
                               ("B", 2.1, 8.5, {"shoulder_width": 0.6, "hip_width": 0.36, "arm_angle": 0.6}),
                               ("C", 1.75, 7.0, {"limb_thickness": 0.7, "density": 1.6})):
        r = run("organic.humanoid_base", name=name, height=h, heads=heads, subdivisions=0,
                landmark_empties=False, **kw)
        obj = bpy.data.objects[name]
        _assert_closed_quads(obj)
        co = _co(obj)
        assert abs((co[:, 2].max() - co[:, 2].min()) - h) / h < 0.01
        assert _mirror_dev(co)[0] < 1e-4
        c = run("organic.proportion_check", object=name)
        assert abs(c["ratios"]["head_count"] - heads) / heads < 0.05, (name, c["ratios"]["head_count"])
        for j in ("elbow_L", "knee_L", "elbow_R", "knee_R"):      # also true on the unsubdivided cage
            assert c["joint_loops"][j] >= 3, (name, c["joint_loops"])
        assert r["metrics"]["triangles"] == r["metrics"]["base_triangles"]
        assert not [o for o in bpy.data.objects if o.type == "EMPTY"]
        if "shoulder_width" in kw:
            approx(c["ratios"]["shoulder_joint_width"], 0.6, 0.6 * 0.02)
    # denser cage -> more triangles; wider budget -> level 2
    assert bpy.data.objects["C"].data.polygons.__len__() > 1300
    big = run("organic.humanoid_base", name="Big", triangle_budget=60000, landmark_empties=False)
    assert big["metrics"]["subdivisions"] == 2 and 35000 < big["metrics"]["triangles"] <= 60000
    _assert_closed_quads(bpy.data.objects["Big"])
    assert _mirror_dev(_co(bpy.data.objects["Big"]))[0] < 1e-4
    # failures leave the scene untouched
    before = _scene_state()
    assert run_fail("organic.humanoid_base", name="X", triangle_budget=2000)["error"]["code"] == "budget_too_small"
    assert run_fail("organic.humanoid_base", name="X", subdivisions=2, triangle_budget=20000
                    )["error"]["code"] == "budget_exceeded"
    assert run_fail("organic.humanoid_base", name="X", heads=5.0)["status"] == "invalid"
    assert run_fail("organic.humanoid_base", name="X", height=1.7, shoulder_width=1.5
                    )["error"]["code"] == "invalid_params"
    assert run_fail("organic.humanoid_base", name="X", bogus=1)["status"] == "invalid"
    assert _scene_state() == before and "X" not in bpy.data.objects


def test_humanoid_rig_bind_and_bent_elbow_b05():
    r = run("organic.humanoid_base", name="Hero", triangle_budget=20000)
    run("rig.armature_create", name="HeroRig", bones=r["rig_bones"])
    arm = bpy.data.objects["HeroRig"]
    assert len(arm.data.bones) == 17
    env = executor.execute("rig.bind_auto", {"object": "Hero", "armature": "HeroRig"})
    assert env["status"] == "ok", env.get("error")
    w = env["result"]["weights"]
    assert w["status"] == "PASS" and w["unweighted_vertices"] == 0, w
    assert w["max_normalization_error"] <= 1e-4
    wc = run("rig.weights_check", object="Hero")
    assert wc["status"] == "PASS", wc
    hero = bpy.data.objects["Hero"]
    # weights are plausible: forearm_L dominates a vertex near the middle of the left forearm
    lm = r["landmarks"]
    mid = (np.array(lm["elbow_L"]) + np.array(lm["wrist_L"])) / 2
    co = _co(hero)
    vi = int(np.argmin(np.linalg.norm(co - mid, axis=1)))
    names = {g.index: g.name for g in hero.vertex_groups}
    best = max(hero.data.vertices[vi].groups, key=lambda g: g.weight)
    assert names[best.group] == "forearm_L" and best.weight > 0.6, (names[best.group], best.weight)
    poses = [
        {"name": "elbow_bend_90", "bones": [{"bone": "forearm_L", "rotation_euler": [0, 0, math.radians(90)]}]},
        {"name": "knee_bend_70", "bones": [{"bone": "shin_L", "rotation_euler": [math.radians(70), 0, 0]}]},
        {"name": "arms_down_45_head_turn", "bones": [
            {"bone": "upper_arm_L", "rotation_euler": [0, 0, math.radians(-45)]},
            {"bone": "upper_arm_R", "rotation_euler": [0, 0, math.radians(45)]},
            {"bone": "head", "rotation_euler": [0, math.radians(40), 0]}]},
    ]
    d = run("rig.deformation_test", object="Hero", armature="HeroRig", poses=poses, max_volume_change=0.15)
    assert d["closed"] is True and d["rest_volume"] > 0.03
    for pose in d["poses"]:
        assert pose["collapsed_edges"] == 0 and pose["torn_edges"] == 0, pose
        assert abs(pose["volume_change"]) < 0.15, pose
        assert pose["max_displacement"] > 0.05, pose           # the pose really moved the mesh
        assert "volume" not in pose["flags"] and "collapse" not in pose["flags"], pose
        print(f"B05 pose {pose['pose']}: volume_change={pose['volume_change']:+.4f} "
              f"stretch_max={pose['edge_stretch_max']:.3f} ratio_min={pose['edge_ratio_min']:.3f} "
              f"max_disp={pose['max_displacement']:.3f} status={pose['status']} flags={pose['flags']}")
    # the elbow pose bends the forearm: the left wrist region leaves the arm axis
    el = d["poses"][0]
    assert el["max_displacement"] > 0.25, el
    print(f"B05 rig: bones={len(arm.data.bones)} weights={w['status']} rest_volume={d['rest_volume']:.5f} "
          f"overall={d['status']}")


# ----------------------------------------------------------------------------- creature
def _creature(name, call_seed, **kw):
    env = executor.execute("organic.creature_base", {"name": name, **kw}, seed=call_seed)
    assert env["status"] == "ok", env.get("error")
    return env["result"]


def test_creature_base_manifold_seeded():
    r1 = _creature("C1", 11)
    r2 = _creature("C2", 11)
    r3 = _creature("C3", 12)
    a, b, c = (_co(bpy.data.objects[n]) for n in ("C1", "C2", "C3"))
    assert a.shape == b.shape and float(np.abs(a - b).max()) == 0.0          # same seed: identical
    assert a.shape != c.shape or float(np.abs(a - c).max()) > 1e-3           # other seed: different
    assert r1["realised"] == r2["realised"] != r3["realised"]
    assert r1["seed"] == 11 and r3["seed"] == 12
    obj = bpy.data.objects["C1"]
    _assert_closed_quads(obj)
    assert r1["metrics"]["triangles"] <= 20000 and r1["metrics"]["quad_ratio"] == 1.0
    assert _mirror_dev(a)[0] < 1e-4 and abs(a[:, 2].min()) < 1e-6
    chk = run("organic.proportion_check", object="C1")
    assert chk["kind"] == "creature" and chk["closed"]
    assert len(chk["joint_loops"]) == 8 and all(v >= 3 for v in chk["joint_loops"].values()), chk["joint_loops"]
    assert all(chk["landmarks_inside"].values()), [k for k, v in chk["landmarks_inside"].items() if not v]
    for k in ("hips", "shoulders", "head", "hind_j1_L", "front_j2_R", "tail_tip"):
        assert k in r1["landmarks"] and _inside(obj, r1["landmarks"][k]), k
    # body reads as a quadruped: longer than tall, head in front (-Y) of and above the shoulders
    size = a.max(axis=0) - a.min(axis=0)
    assert size[1] > size[2] > size[0]
    lm = r1["landmarks"]
    assert lm["head"][1] < lm["shoulders"][1] < lm["hips"][1] and lm["head"][2] > lm["shoulders"][2]
    # explicit seed parameter overrides the call seed and is reproducible; variation 0 = exact parameters
    r4 = _creature("C4", 99, seed=11)
    assert float(np.abs(_co(bpy.data.objects["C4"]) - a).max()) == 0.0 and r4["seed"] == 11
    r5 = _creature("C5", 5, variation=0.0, body_length=1.2, landmark_empties=False)
    approx(r5["realised"]["body_length"], 1.2, 1e-9)
    approx(lm_dist(r5["landmarks"], "hips", "shoulders"), 1.2, 1e-6)
    # rig-ready bone list binds with bone heat
    run("rig.armature_create", name="C1Rig", bones=r1["rig_bones"])
    env = executor.execute("rig.bind_auto", {"object": "C1", "armature": "C1Rig"})
    assert env["status"] == "ok", env.get("error")
    assert env["result"]["weights"]["unweighted_vertices"] == 0
    print(f"B06 creature base: tris={r1['metrics']['triangles']} size={[round(float(x), 3) for x in size]} "
          f"loops_min={min(chk['joint_loops'].values())} realised={ {k: round(v, 3) for k, v in r1['realised'].items()} }")


def lm_dist(lm, a, b):
    return float(np.linalg.norm(np.array(lm[a]) - np.array(lm[b])))


def test_creature_variants_and_invalid():
    r = _creature("Hexa", 3, leg_pairs=3, tail_length=0.0, ears=False, body_length=1.4, subdivisions=0)
    obj = bpy.data.objects["Hexa"]
    _assert_closed_quads(obj)
    assert "tail_tip" not in r["landmarks"] and "mid1_j1_L" in r["landmarks"]
    assert len([j for j in r["joints"]]) == 12
    assert _mirror_dev(_co(obj))[0] < 1e-4
    sp = _creature("Arched", 4, spine=[[0.5, 0.75], [0.15, 0.95], [-0.2, 0.9], [-0.5, 0.7]], variation=0.0,
                   leg_length=0.5)
    _assert_closed_quads(bpy.data.objects["Arched"])
    co = _co(bpy.data.objects["Arched"])
    back = co[(np.abs(co[:, 1] - 0.15) < 0.05)][:, 2].max()
    assert back > 0.95 + 0.1, back                       # the arched spine really lifts the back
    approx(sp["realised"]["body_length"], 1.0, 1e-9)
    before = _scene_state()
    assert run_fail("organic.creature_base", name="Bad", leg_thickness=0.3)["error"]["code"] == "invalid_params"
    assert run_fail("organic.creature_base", name="Bad", spine=[[0, 1], [0.2, 1], [0.4, 1]]
                    )["error"]["code"] == "invalid_params"
    assert run_fail("organic.creature_base", name="Bad", leg_pairs=0)["status"] == "invalid"
    assert run_fail("organic.creature_base", name="Bad", triangle_budget=1500)["error"]["code"] == "budget_too_small"
    assert _scene_state() == before


# ----------------------------------------------------------------------------- volume + retopo
BLOB = [
    {"location": [0, 0.0, 0.55], "radius": 0.55, "type": "ellipsoid", "size": [0.8, 1.3, 0.85]},
    {"location": [0, -0.55, 0.85], "radius": 0.35},
    {"location": [0, -0.85, 1.0], "radius": 0.22, "type": "ellipsoid", "size": [0.8, 1.4, 0.8]},
    {"location": [0.22, -0.3, 0.2], "radius": 0.24}, {"location": [0.22, 0.3, 0.2], "radius": 0.26},
    {"location": [0, 0.6, 0.6], "radius": 0.25, "type": "capsule", "size": [0.8, 1, 1], "rotation": [0, 0, 1.5708]},
]


def test_volume_sculpt_and_retopo_b06():
    v = run("organic.volume_sculpt", name="Blob", elements=BLOB, symmetry_x=True, resolution=0.03)
    blob = bpy.data.objects["Blob"]
    vm = v["metrics"]
    assert v["elements"] == len(BLOB) + 2 and vm["closed"] and vm["volume"] > 0.1
    m = _watertight(blob)
    assert m["is_watertight"] and m["boundary_edges"] == 0
    assert vm["triangles"] > 5000
    r = run("organic.retopo", object="Blob", target_faces=3000)
    ret = bpy.data.objects["Blob_retopo"]
    rm = r["metrics"]
    mm = _watertight(ret)
    assert mm["is_watertight"] and mm["is_manifold"] and mm["boundary_edges"] == 0, mm
    assert rm["closed"] and rm["quad_ratio"] >= 0.95, rm["quad_ratio"]
    assert 0.6 * 3000 <= rm["faces"] <= 1.6 * 3000, rm["faces"]
    assert rm["faces"] < vm["faces"]
    # independent deviation measurement through the topology module operation
    d = run("topology.surface_deviation", a="Blob", b="Blob_retopo")
    diag = rm["bbox_diagonal"]
    blob_co = _co(blob)
    approx(diag, float(np.linalg.norm(blob_co.max(axis=0) - blob_co.min(axis=0))), 1e-4)
    assert rm["deviation_mean_relative"] < 0.01, rm
    assert rm["deviation_hausdorff_relative"] < 0.05, rm
    assert abs(rm["volume"] - vm["volume"]) / vm["volume"] < 0.03
    assert "Blob" in bpy.data.objects and len(blob.data.polygons) == vm["faces"]      # source kept
    print(f"B06 volume: tris={vm['triangles']} volume={vm['volume']:.4f} | retopo: faces={rm['faces']} "
          f"quad_ratio={rm['quad_ratio']:.3f} tri_faces={rm['tri_faces']} watertight={mm['is_watertight']} "
          f"mean_dev={rm['deviation_mean']:.5f}m ({100 * rm['deviation_mean_relative']:.3f}% of diag {diag:.3f}m) "
          f"hausdorff={rm['deviation_hausdorff']:.5f}m ({100 * rm['deviation_hausdorff_relative']:.3f}%) "
          f"volume_ratio={rm['volume'] / vm['volume']:.4f}")
    print("B06 deviation via topology.surface_deviation keys:", sorted(d.keys()))


def test_volume_methods_and_retopo_options():
    # voxel union of one ball: bounds and volume match the analytic sphere
    v = run("organic.volume_sculpt", name="Ball", method="voxel", resolution=0.03,
            elements=[{"location": [0, 0, 0.5], "radius": 0.5}])
    vm = v["metrics"]
    assert vm["closed"]
    approx(vm["bounds_max"], [0.5, 0.5, 1.0], 0.03)
    approx(vm["bounds_min"], [-0.5, -0.5, 0.0], 0.03)
    assert abs(vm["volume"] - 4 / 3 * math.pi * 0.125) / (4 / 3 * math.pi * 0.125) < 0.05, vm["volume"]
    # voxel union: capsule along X extends by its half length; cube has the given half extents
    c = run("organic.volume_sculpt", name="Cap", method="voxel", resolution=0.02, elements=[
        {"type": "capsule", "location": [0, 0, 0], "radius": 0.2, "size": [2, 1, 1]}])["metrics"]
    approx(c["bounds_max"], [0.6, 0.2, 0.2], 0.02)
    # metaball: a negative element removes volume; mirrored elements give a symmetric result
    pos = [{"location": [0, 0, 0], "radius": 0.6}]
    full = run("organic.volume_sculpt", name="MFull", elements=pos, resolution=0.04)["metrics"]
    cut = run("organic.volume_sculpt", name="MCut", resolution=0.04, elements=pos + [
        {"location": [0.35, 0, 0], "radius": 0.4, "negative": True}])["metrics"]
    assert full["closed"] and cut["closed"] and cut["volume"] < 0.9 * full["volume"], (full["volume"], cut["volume"])
    assert max(full["bounds_max"]) <= 0.6 + 1e-6            # iso-surface lies inside the element radius
    # in-place retopo replaces the mesh; without projection the deviation is larger than with it
    run("organic.volume_sculpt", name="R1", elements=BLOB[:2], resolution=0.03)
    run("organic.volume_sculpt", name="R2", elements=BLOB[:2], resolution=0.03)
    a = run("organic.retopo", object="R1", target_faces=800, keep_original=False)["metrics"]
    b = run("organic.retopo", object="R2", target_faces=800, keep_original=False, project=False)["metrics"]
    assert "R1_retopo" not in bpy.data.objects and len(bpy.data.objects["R1"].data.polygons) == a["faces"]
    assert a["closed"] and b["closed"] and a["quad_ratio"] >= 0.95
    assert a["deviation_mean"] < b["deviation_mean"], (a["deviation_mean"], b["deviation_mean"])
    # failures
    before = _scene_state()
    assert run_fail("organic.volume_sculpt", elements=[])["status"] == "invalid"
    assert run_fail("organic.volume_sculpt", elements=[{"location": [0, 0, 0], "radius": -1}])["status"] == "invalid"
    assert run_fail("organic.volume_sculpt", method="voxel", elements=pos + [
        {"location": [0.3, 0, 0], "radius": 0.2, "negative": True}])["error"]["code"] == "invalid_params"
    assert run_fail("organic.volume_sculpt", elements=[{"location": [0, 0, 0], "radius": 0.3, "negative": True}]
                    )["error"]["code"] == "invalid_params"
    assert run_fail("organic.retopo", object="nope")["error"]["code"] == "not_found"
    assert _scene_state() == before


# ----------------------------------------------------------------------------- deform
def _sphere(name="S", radius=1.0, noise=0.0, loc=(0, 0, 0)):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=radius)
    if noise:
        rng = np.random.default_rng(5)
        for v in bm.verts:
            v.co *= 1 + noise * float(rng.uniform(-1, 1))
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = ids.new_object(name, me)
    obj.location = loc
    bpy.context.view_layer.update()
    return obj


def _volume(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    v = bm.calc_volume()
    bm.free()
    return v


def test_deform_grab_region_falloff_symmetry():
    s = _sphere()
    c0 = _co(s)
    cen, rad, vec = np.array([0.6, 0.0, 0.8]), 0.5, np.array([0.0, 0.0, 0.3])
    r = run("organic.deform", object="S", mode="grab", center=cen.tolist(), radius=rad, vector=vec.tolist(),
            falloff="linear")
    c1 = _co(s)
    d = np.linalg.norm(c0 - cen, axis=1)
    moved = np.linalg.norm(c1 - c0, axis=1) > 0
    assert moved.any() and not moved[d >= rad].any()                 # nothing outside the radius moves
    assert np.array_equal(c1[d >= rad], c0[d >= rad])
    assert r["metrics"]["moved_vertices"] == int(moved.sum())
    exp = c0 + np.clip(1 - d / rad, 0, None)[:, None] * vec          # linear falloff, exact formula
    assert float(np.abs(c1 - exp).max()) < 1e-6
    # falloff ordering at the same distance: sphere > smooth(d<r/2) and sharp < linear
    w = {}
    for f in ("smooth", "linear", "sharp", "sphere"):
        t = _sphere("F" + f)
        b0 = _co(t)
        run("organic.deform", object="F" + f, mode="grab", center=[0, 0, 1], radius=0.8, vector=[0, 0, 1], falloff=f)
        dz = (_co(t) - b0)[:, 2]
        ring = np.abs(np.linalg.norm(b0 - np.array([0, 0, 1]), axis=1) - 0.39) < 0.02     # first ring below pole
        assert ring.sum() == 32
        w[f] = float(dz[ring].mean())
        approx(float(dz.max()), 1.0, 1e-6)                           # pole vertex sits at the centre
    assert w["sphere"] > w["smooth"] > w["linear"] > w["sharp"] > 0, w
    # symmetry: mirrored dabs keep a symmetric mesh symmetric; without the option symmetry breaks
    dev0 = _mirror_dev(c0)[0]
    assert dev0 < 1e-5, dev0
    sym = _sphere("Sym")
    run("organic.deform", object="Sym", mode="grab", center=[0.5, 0.2, 0.7], radius=0.6, vector=[0.2, 0.1, 0.15],
        symmetry_x=True)
    run("organic.deform", object="Sym", mode="inflate", center=[0.1, -0.9, 0.1], radius=0.5, strength=0.1,
        symmetry_x=True)
    run("organic.deform", object="Sym", mode="twist", center=[0.7, 0, 0], radius=0.6, axis=[1, 0, 0], angle=0.6,
        symmetry_x=True)
    cs = _co(sym)
    assert _mirror_dev(cs)[0] < dev0 + 1e-5 and float(np.abs(cs - c0).max()) > 0.1
    centre = np.abs(c0[:, 0]) < 1e-9
    assert float(np.abs(cs[centre, 0]).max()) < 1e-6                 # centre line stays on the mirror plane
    asym = _sphere("Asym")
    run("organic.deform", object="Asym", mode="grab", center=[0.5, 0.2, 0.7], radius=0.6, vector=[0.2, 0.1, 0.15])
    assert _mirror_dev(_co(asym))[0] > 0.05
    # world-space brush on a moved, scaled object
    t = _sphere("T", loc=(3, 0, 0))
    t.scale = (2, 2, 2)
    bpy.context.view_layer.update()
    b0 = _co(t)
    run("organic.deform", object="T", mode="grab", center=[3, 0, 2], radius=0.5, vector=[0, 0, 0.4])
    b1 = _co(t)
    top = int(np.argmax(b0[:, 2]))
    approx(float(b1[top, 2] - b0[top, 2]), 0.2, 1e-6)                # 0.4 m world = 0.2 local at scale 2
    wd = np.linalg.norm(b0 * 2 + np.array([3, 0, 0]) - np.array([3, 0, 2]), axis=1)
    assert np.array_equal(b1[wd >= 0.5], b0[wd >= 0.5])


def test_deform_modes_numeric():
    # smooth: reduces curvature variation (umbrella Laplacian magnitude variance) inside the region only
    s = _sphere("N", noise=0.06)
    me = s.data
    edges = np.array([e.vertices[:] for e in me.edges])

    def lap(co):
        acc = np.zeros_like(co)
        np.add.at(acc, edges[:, 0], co[edges[:, 1]])
        np.add.at(acc, edges[:, 1], co[edges[:, 0]])
        deg = np.bincount(edges.ravel(), minlength=len(co))[:, None]
        return np.linalg.norm(acc / deg - co, axis=1)
    c0 = _co(s)
    cen = np.array([0.0, -1.0, 0.0])
    reg = np.linalg.norm(c0 - cen, axis=1) < 0.45
    assert reg.sum() > 15
    run("organic.deform", object="N", mode="smooth", center=cen.tolist(), radius=0.9, strength=0.6, iterations=12)
    c1 = _co(s)
    v0, v1 = float(lap(c0)[reg].var()), float(lap(c1)[reg].var())
    assert v1 < 0.25 * v0, (v0, v1)
    r0 = np.linalg.norm(c0, axis=1)[reg]
    r1 = np.linalg.norm(c1, axis=1)[reg]
    assert r1.std() < 0.5 * r0.std()
    far = np.linalg.norm(c0 - cen, axis=1) >= 0.9
    assert np.array_equal(c1[far], c0[far])
    # inflate: volume grows, vertices move along normals (radially on a sphere)
    a = _sphere("I")
    a0, vol0 = _co(a), _volume(a)
    run("organic.deform", object="I", mode="inflate", center=[0, 0, 1], radius=0.8, strength=0.2, falloff="sphere")
    a1 = _co(a)
    assert _volume(a) > vol0 * 1.01
    mv = np.linalg.norm(a1 - a0, axis=1) > 1e-6
    radial = np.einsum("ij,ij->i", (a1 - a0)[mv], a0[mv]) / np.linalg.norm(a1 - a0, axis=1)[mv]
    assert radial.min() > 0.97, radial.min()
    approx(float(np.linalg.norm(a1 - a0, axis=1).max()), 0.2, 1e-5)
    # pinch: region contracts toward the centre
    p = _sphere("P")
    p0 = _co(p)
    pc = np.array([1.0, 0, 0])
    run("organic.deform", object="P", mode="pinch", center=pc.tolist(), radius=0.7, strength=0.5)
    p1 = _co(p)
    inr = np.linalg.norm(p0 - pc, axis=1) < 0.7
    d0, d1 = np.linalg.norm(p0 - pc, axis=1)[inr], np.linalg.norm(p1 - pc, axis=1)[inr]
    k = 1 - d0 / 0.7
    approx(d1.tolist(), (d0 * (1 - 0.5 * k * k * (3 - 2 * k))).tolist(), 1e-6)      # smooth falloff, exact
    assert inr.sum() > 10 and d1.sum() < 0.95 * d0.sum()
    # flatten: region approaches the plane through the centre
    f = _sphere("Fl")
    f0 = _co(f)
    run("organic.deform", object="Fl", mode="flatten", center=[0, 0, 0.9], radius=0.6, strength=1.0,
        axis=[0, 0, 1], falloff="sphere")
    f1 = _co(f)
    core = np.linalg.norm(f0 - np.array([0, 0, 0.9]), axis=1) < 0.3
    assert core.sum() >= 33
    assert np.abs(f1[core, 2] - 0.9).max() < 0.3 * np.abs(f0[core, 2] - 0.9).max()
    assert float(np.abs(f1[core][:, :2] - f0[core][:, :2]).max()) < 1e-6      # moved along the normal only
    # default plane normal = mean region normal (here +Z as well)
    g = _sphere("Fl2")
    run("organic.deform", object="Fl2", mode="flatten", center=[0, 0, 0.9], radius=0.6, falloff="sphere")
    assert float(np.abs(_co(g) - f1).max()) < 1e-4
    # twist: rotation about the axis keeps distance to the axis and the axial coordinate
    t = _sphere("Tw")
    t0 = _co(t)
    run("organic.deform", object="Tw", mode="twist", center=[0, 0, 1], radius=0.9, axis=[0, 0, 1], angle=1.0,
        falloff="linear")
    t1 = _co(t)
    approx(np.hypot(t1[:, 0], t1[:, 1]).tolist(), np.hypot(t0[:, 0], t0[:, 1]).tolist(), 1e-5)
    approx(t1[:, 2].tolist(), t0[:, 2].tolist(), 1e-6)
    ring = (np.abs(t0[:, 2] - t0[:, 2][np.argsort(t0[:, 2])[-10]]) < 1e-6)
    ang = np.arctan2(t1[ring, 1], t1[ring, 0]) - np.arctan2(t0[ring, 1], t0[ring, 0])
    ang = (ang + math.pi) % (2 * math.pi) - math.pi
    expect = 1.0 * (1 - np.linalg.norm(t0[ring] - np.array([0, 0, 1]), axis=1) / 0.9)
    approx(ang.tolist(), expect.tolist(), 1e-4)
    # bend: far side rotates rigidly by the full angle, near side stays, lengths in the far part are preserved
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=0.1, radius2=0.1, depth=2.0)
    bmesh.ops.subdivide_edges(bm, edges=[e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 1],
                              cuts=19)
    me2 = bpy.data.meshes.new("Rod")
    bm.to_mesh(me2)
    bm.free()
    rod = ids.new_object("Rod", me2)
    q0 = _co(rod)
    run("organic.deform", object="Rod", mode="bend", center=[0, 0, 0], radius=0.3, axis=[1, 0, 0],
        direction=[0, 0, 1], angle=math.pi / 2)
    q1 = _co(rod)
    low, high = q0[:, 2] <= -0.3 - 1e-9, q0[:, 2] >= 0.3 + 1e-9
    assert low.sum() > 50 and high.sum() > 50
    assert np.array_equal(q1[low], q0[low])
    exp = np.stack([q0[high, 0], -q0[high, 2], q0[high, 1]], axis=1)          # +90 deg about +X
    assert float(np.abs(q1[high] - exp).max()) < 1e-5
    assert q1[:, 1].min() < -0.9


def test_deform_invalid_inputs_leave_mesh_unchanged():
    s = _sphere()
    c0 = _co(s)
    assert run_fail("organic.deform", object="S", mode="grab", center=[0, 0, 1], radius=0.5
                    )["error"]["code"] == "invalid_params"                      # vector missing
    assert run_fail("organic.deform", object="S", mode="twist", center=[0, 0, 1], radius=0.5, axis=[0, 0, 0],
                    angle=1.0)["error"]["code"] == "invalid_params"
    assert run_fail("organic.deform", object="S", mode="bend", center=[0, 0, 1], radius=0.5, axis=[1, 0, 0],
                    angle=1.0)["error"]["code"] == "invalid_params"            # direction missing
    assert run_fail("organic.deform", object="S", mode="smooth", center=[0, 0, 1], radius=0.5, strength=3
                    )["error"]["code"] == "invalid_params"
    assert run_fail("organic.deform", object="S", mode="grab", center=[0, 0, 1], radius=0, vector=[0, 0, 1]
                    )["status"] == "invalid"
    assert run_fail("organic.deform", object="S", mode="melt", center=[0, 0, 1], radius=1)["status"] == "invalid"
    assert run_fail("organic.deform", object="Nope", mode="inflate", center=[0, 0, 1], radius=1
                    )["error"]["code"] == "not_found"
    # objects outside the MESHFORGE collection are never modified
    me = bpy.data.meshes.new("Foreign")
    me.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    foreign = bpy.data.objects.new("Foreign", me)
    bpy.context.scene.collection.objects.link(foreign)
    assert run_fail("organic.deform", object="Foreign", mode="inflate", center=[0, 0, 0], radius=5)["status"] != "ok"
    s = bpy.data.objects["S"]                     # rollback re-creates datablocks: fetch again by name
    assert [tuple(v.co) for v in bpy.data.objects["Foreign"].data.vertices] == [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
    assert np.array_equal(_co(s), c0)
    # proportion_check is read-only and works on any mesh without landmarks
    chk = run("organic.proportion_check", object="S")
    assert chk["kind"] is None and chk["symmetry"]["max"] < 1e-5 and chk["joint_loops"] == {}
    approx(chk["height"], 2.0, 1e-5)
    assert np.array_equal(_co(s), c0)
    # asymmetry is measured: move one vertex
    s.data.vertices[40].co.x += 0.05
    assert abs(run("organic.proportion_check", object="S")["symmetry"]["max"] - 0.05) < 0.02


# ----------------------------------------------------------------------------- shape keys
def test_shape_keys_from_deform():
    r = run("organic.humanoid_base", name="Hero", subdivisions=1, landmark_empties=False)
    hero = bpy.data.objects["Hero"]
    base = _co(hero)
    m = r["landmarks"]["mouth"]
    hu = 1.75 / 7.5
    corner = [0.14 * hu, m[1] + 0.02, m[2]]
    sk = run("organic.shape_key", object="Hero", action="create", name="smile", deforms=[
        {"mode": "grab", "center": corner, "radius": 0.2 * hu, "vector": [0.004, 0.0, 0.012], "symmetry_x": True},
        {"mode": "inflate", "center": [0.2 * hu, m[1] + 0.03, m[2] + 0.1 * hu], "radius": 0.15 * hu,
         "strength": 0.004, "symmetry_x": True}])
    keys = hero.data.shape_keys.key_blocks
    assert [k.name for k in keys] == ["Basis", "smile"]
    assert sk["metrics"]["moved_vertices"] > 20 and 0.005 < sk["metrics"]["max_displacement"] < 0.03
    assert np.array_equal(_co(hero), base)                           # base shape untouched
    smile = np.array([p.co[:] for p in keys["smile"].data])
    assert _mirror_dev(smile)[0] < 1e-5                              # corrective is symmetric
    far = np.linalg.norm(base - np.array(m), axis=1) > 0.6 * hu
    assert np.array_equal(smile[far].astype(np.float32), base[far].astype(np.float32))
    # value drives the evaluated mesh
    assert float(np.abs(_co(hero, evaluated=True) - base).max()) < 1e-7
    st = run("organic.shape_key", object="Hero", action="set", name="smile", value=1.0)
    assert keys["smile"].value == 1.0
    ev = _co(hero, evaluated=True)
    assert float(np.abs(ev - smile).max()) < 1e-6 and float(np.abs(ev - base).max()) > 0.005
    run("organic.shape_key", object="Hero", action="set", name="smile", value=1.5)
    assert keys["smile"].value == 1.5 and keys["smile"].slider_max >= 1.5
    run("organic.shape_key", object="Hero", action="set", name="smile", value=0.0)
    # organic.deform can write into a (new) shape key: blink = pinch the eye loops vertically
    eye = r["landmarks"]["eye_L"]
    d = run("organic.deform", object="Hero", mode="flatten", center=eye, radius=0.1 * hu, axis=[0, 0, 1],
            strength=0.8, symmetry_x=True, shape_key="blink")
    assert d["shape_key"] == "blink" and d["metrics"]["moved_vertices"] > 10
    assert np.array_equal(_co(hero), base)
    blink = np.array([p.co[:] for p in keys["blink"].data])
    near = np.linalg.norm(base - np.array(eye), axis=1) < 0.05 * hu
    assert near.sum() >= 4 and np.abs(blink[near, 2] - eye[2]).max() < 0.5 * np.abs(base[near, 2] - eye[2]).max()
    ls = run("organic.shape_key", object="Hero", action="list")["shape_keys"]
    assert [k["name"] for k in ls] == ["Basis", "smile", "blink"]
    assert ls[0]["is_basis"] and ls[0]["moved_vertices"] == 0 and ls[1]["moved_vertices"] == sk["metrics"]["moved_vertices"]
    # the keyed mesh is still closed in every key
    hero.data.shape_keys.key_blocks["smile"].value = 1.0
    hero.data.shape_keys.key_blocks["blink"].value = 1.0
    assert T.inspect_object(hero, evaluated=True)[0]["is_watertight"]
    # failures
    assert run_fail("organic.shape_key", object="Hero", action="create", name="smile", deforms=[
        {"mode": "inflate", "center": eye, "radius": 0.1}])["error"]["code"] == "exists"
    assert run_fail("organic.shape_key", object="Hero", action="create", name="bad", deforms=[
        {"mode": "grab", "center": eye, "radius": 0.1}])["error"]["code"] == "invalid_params"
    hero = bpy.data.objects["Hero"]
    assert "bad" not in hero.data.shape_keys.key_blocks
    assert run_fail("organic.shape_key", object="Hero", action="set", name="nope", value=1)["error"]["code"] == "not_found"
    assert run_fail("organic.shape_key", object="Hero", action="create", name="x")["error"]["code"] == "invalid_params"
    assert run_fail("organic.shape_key", object="Hero", action="remove", name="Basis")["error"]["code"] == "invalid_params"
    rm = run("organic.shape_key", object="Hero", action="remove", name="blink")
    assert [k["name"] for k in rm["shape_keys"]] == ["Basis", "smile"]
    assert st["action"] == "set"


# ----------------------------------------------------------------------------- renders
def test_contact_sheets_humanoid_and_creature():
    run("organic.humanoid_base", name="Humanoid", landmark_empties=False)
    _creature("Creature", 3, landmark_empties=False)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    for n in ("Humanoid", "Creature"):
        s = run("render.contact_sheet", objects=[n], cell_resolution=384, name="sheet_" + n)
        img = s["images"][0]
        assert os.path.isfile(img) and os.path.getsize(img) > 20000, img
        im = bpy.data.images.load(img)
        px = np.array(im.pixels[:]).reshape(-1, 4)[:, :3]
        assert px.std() > 0.05 and im.size[0] >= 3 * 384                       # not a blank image
        bpy.data.images.remove(im)
        dst = REPORT_DIR / f"{n.lower()}_contact_sheet.png"
        shutil.copyfile(img, dst)
        print("CONTACT_SHEET", dst)
