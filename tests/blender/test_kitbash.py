"""kitbash.*: component library metadata, provenance, sockets, snap/attach with matrix math."""
import json
import math

import bpy
from mathutils import Vector

from helpers import approx, run, run_fail
from test_surfaces import assert_solid, managed


def wm(name):
    """Blender's own evaluated world matrix (independent of the op's parent-chain math)."""
    bpy.context.view_layer.update()
    return bpy.data.objects[name].matrix_world.copy()


def assert_mated(sock_a, sock_b, roll=0.0, offset=0.0, tol=1e-5):
    a, b = wm(sock_a), wm(sock_b)
    za, zb = a.col[2].xyz.normalized(), b.col[2].xyz.normalized()
    assert (a.translation - (b.translation + zb * offset)).length < tol, (a.translation, b.translation)
    assert abs(za.dot(zb) + 1.0) < tol, f"normals not opposed: {za.dot(zb)}"
    assert abs(a.col[0].xyz.normalized().dot(b.col[0].xyz.normalized()) - math.cos(roll)) < tol


def test_list_components_metadata():
    r = run("kitbash.list_components")
    ids_ = [c["id"] for c in r["components"]]
    assert ids_ == sorted(ids_) and r["count"] == len(ids_) >= 9
    for need in ("fastener", "spur_gear", "hinge", "ball_joint", "piston", "housing", "mount_socket", "cable",
                 "vent_panel"):
        assert need in ids_
    for c in r["components"]:
        assert c["version"].count(".") == 2
        assert c["license"] == "generated, GPL-3.0-or-later MESH FORGE"
        assert c["provenance"]["operation"].startswith("hard.")
        assert c["params_schema"]["type"] == "object" and c["params_schema"]["properties"]
        assert c["sockets"]
        assert "location" not in c["params_schema"]["properties"]
    one = run("kitbash.list_components", component="spur_gear")
    assert one["count"] == 1 and "teeth" in one["components"][0]["params_schema"]["properties"]
    assert "points" not in run("kitbash.list_components", component="fastener")["components"][0]["params_schema"]["properties"]
    run_fail("kitbash.list_components", component="nope")


def test_spawn_every_component_with_provenance_and_sockets():
    comps = run("kitbash.list_components")["components"]
    for i, c in enumerate(comps):
        name = "K_" + c["id"]
        r = run("kitbash.spawn", component=c["id"], name=name, location=[i * 0.5, 0, 0])
        root = bpy.data.objects[r["objects"][0]["name"]]
        assert root["mf_component"] == c["id"] and root["mf_component_version"] == c["version"]
        assert root["mf_license"] == c["license"]
        prov = json.loads(root["mf_provenance"])
        assert prov["operation"] == "kitbash.spawn" and prov["component"] == c["id"]
        assert prov["builder_operation"] == c["provenance"]["operation"]
        assert isinstance(prov["params"], dict) and prov["seed"] == 0
        assert r["params"] == prov["params"]
        approx(list(root.location), [i * 0.5, 0, 0], 1e-7)
        for o in r["objects"]:
            assert o["type"] == "MESH"
            assert_solid(o["name"])
        socks = r["sockets"]
        assert socks, c["id"]
        declared = [s for s in c["sockets"] if not s.startswith("<")]
        assert set(declared) <= {s["socket"] for s in socks}, (c["id"], socks)
        for s in socks:
            e = bpy.data.objects[s["object"]]
            assert e.type == "EMPTY" and e.name.startswith("SOCKET_") and e["mf_socket"] == s["socket"]
            m = wm(e.name)
            approx(list(m.translation), s["location"], 1e-5)        # op's matrix math == Blender's evaluation
            approx(list(m.col[2].xyz.normalized()), s["normal"], 1e-5)
            assert e.parent is not None and e.name in managed()
    # socket placement spot checks
    g = run("kitbash.spawn", component="spur_gear", params={"width": 0.02, "teeth": 16}, name="G2")
    top = [s for s in g["sockets"] if s["socket"] == "bore_top"][0]
    approx(top["location"], [0, 0, 0.02], 1e-6); approx(top["normal"], [0, 0, 1], 1e-6)
    p = run("kitbash.spawn", component="piston", params={"stroke": 0.2, "extension": 1.0}, name="PX")
    rod_end = [s for s in p["sockets"] if s["socket"] == "rod_end"][0]
    approx(rod_end["location"][2], p["metrics"]["length_extended"], 1e-6)   # socket rides on the rod
    assert rod_end["owner"] == "PX_Rod"


def test_spawn_snaps_to_target_socket_with_opposed_normals():
    run("hard.socket", socket="arm", name="Base", location=[0.3, 0.2, 0.1], rotation=[0.4, 0.3, 1.0])
    r = run("kitbash.spawn", component="spur_gear", params={"teeth": 18, "module": 0.002, "bore": 0.008},
            name="Gear", socket="bore_bottom", target={"object": "Base", "socket": "arm"})
    assert_mated("SOCKET_bore_bottom", "SOCKET_arm")
    snap = r["snap"]
    assert snap["position_error"] < 1e-6 and abs(snap["normal_dot"] + 1) < 1e-6 and abs(snap["x_axis_dot"] - 1) < 1e-6
    gear = bpy.data.objects["Gear"]
    assert gear.parent == bpy.data.objects["Base"] and r["snap"]["parented_to"] == "Base"
    # the gear really sits on the flange face: its axis is the socket normal and it extends away from it
    b = wm("SOCKET_arm")
    n = b.col[2].xyz.normalized()
    d = [(gear.matrix_world @ v.co - b.translation).dot(n) for v in gear.data.vertices]
    approx(min(d), 0.0, 1e-6); approx(max(d), 0.01, 1e-6)
    # moving the base keeps the mate (parented)
    bpy.data.objects["Base"].location = (1, 1, 1)
    assert_mated("SOCKET_bore_bottom", "SOCKET_arm")
    # roll and offset, no parenting
    r = run("kitbash.spawn", component="fastener", params={"size": "M6"}, name="Bolt",
            target={"object": "Gear", "socket": "bore_top"}, roll=0.5, offset=0.002, parent=False)
    assert_mated("SOCKET_seat", "SOCKET_bore_top", roll=0.5, offset=0.002)
    assert bpy.data.objects["Bolt"].parent is None


def test_attach_between_existing_objects_and_list_sockets():
    run("kitbash.spawn", component="housing", name="HA", location=[0.2, 0, 0], rotation=[0, 0, 0.7],
        params={"height": 0.05})
    run("kitbash.spawn", component="housing", name="HB", location=[-1, 2, 3], rotation=[1.0, 0.5, 0.2],
        params={"height": 0.03, "width": 0.06, "depth": 0.04})
    ls = run("kitbash.list_sockets", object="HA_Body")
    assert ls["count"] == 2 and sorted(s["socket"] for s in ls["sockets"]) == ["bottom", "top"]
    top_a = [s for s in ls["sockets"] if s["socket"] == "top"][0]
    approx(top_a["location"], [0.2, 0, 0.05], 1e-6); approx(top_a["normal"], [0, 0, 1], 1e-6)
    r = run("kitbash.attach", object="HB_Body", socket="bottom", target_object="HA_Body", target_socket="top")
    sa = r["sockets"][0]["object"]; sb = r["sockets"][1]["object"]
    assert_mated(sa, sb)
    hb = bpy.data.objects["HB_Body"]
    assert hb.parent == bpy.data.objects["HA_Lid"]              # parented to the owner of the target socket
    bpy.context.view_layer.update()
    zs = [(hb.matrix_world @ v.co).z for v in hb.data.vertices]
    approx(min(zs), 0.05, 1e-6)                                    # stacked exactly on top
    lid = bpy.data.objects["HB_Lid"]
    approx(max((lid.matrix_world @ v.co).z for v in lid.data.vertices), 0.08, 1e-6)
    # nested listing sees the attached component's sockets too
    assert run("kitbash.list_sockets", object="HA_Body")["count"] == 2
    assert run("kitbash.list_sockets", object="HA_Body", nested=True)["count"] == 4
    # attach through a moving part: a hinge leaf onto the piston rod end
    run("kitbash.spawn", component="piston", name="PS", params={"extension": 0.5}, location=[2, 0, 0])
    run("kitbash.spawn", component="hinge", name="HG")
    r = run("kitbash.attach", object="HG_A", socket="leaf_a", target_object="PS_Rod", target_socket="rod_end",
            roll=math.pi / 2)
    assert_mated(r["sockets"][0]["object"], r["sockets"][1]["object"], roll=math.pi / 2)
    assert bpy.data.objects["HG_A"].parent == bpy.data.objects["PS_Rod"]
    bpy.data.objects["PS_Rod"].location.z += 0.03                  # extend the actuator: hinge follows
    assert_mated(r["sockets"][0]["object"], r["sockets"][1]["object"], roll=math.pi / 2)


def test_invalid_kitbash_inputs_leave_scene_unchanged():
    run("kitbash.spawn", component="mount_socket", name="M")
    run("kitbash.spawn", component="spur_gear", name="G")
    names, nmesh, nobj = managed(), len(bpy.data.meshes), len(bpy.data.objects)
    gm = wm("G")
    cases = [
        ("kitbash.spawn", {"component": "warp_drive"}),
        ("kitbash.spawn", {"component": "spur_gear", "params": {"teeth": 2}}),
        ("kitbash.spawn", {"component": "spur_gear", "params": {"bogus": 1}}),
        ("kitbash.spawn", {"component": "fastener", "params": {"points": [[1, 1, 1]]}}),
        ("kitbash.spawn", {"component": "spur_gear", "params": {"location": [1, 1, 1]}}),
        ("kitbash.spawn", {"component": "vent_panel", "params": {"depth": 1.0}}),
        ("kitbash.spawn", {"component": "spur_gear", "target": {"object": "M", "socket": "nope"}}),
        ("kitbash.spawn", {"component": "spur_gear", "socket": "nope", "target": {"object": "M"}}),
        ("kitbash.spawn", {"component": "spur_gear", "target": {"object": "Missing"}}),
        ("kitbash.attach", {"object": "G", "target_object": "G"}),
        ("kitbash.attach", {"object": "G", "socket": "bore_top", "target_object": "G", "target_socket": "bore_bottom"}),
        ("kitbash.attach", {"object": "G", "target_object": "M", "target_socket": "zzz"}),
        ("kitbash.list_sockets", {"object": "Missing"}),
    ]
    for op, params in cases:
        r = run_fail(op, **params)
        assert r["status"] in ("invalid", "failed"), (op, r)
        assert managed() == names and len(bpy.data.meshes) == nmesh and len(bpy.data.objects) == nobj, (op, managed())
        m2 = wm("G")
        assert all(abs(m2[i][j] - gm[i][j]) < 1e-7 for i in range(4) for j in range(4)), op
    # an object without sockets is reported clearly
    run("surface.revolve", name="Plain", profile=[[1, 0], [1, 1]], segments=8)
    f = run_fail("kitbash.attach", object="Plain", target_object="M")
    assert f["error"]["code"] == "no_socket"
    assert run("kitbash.list_sockets", object="Plain")["count"] == 0


def test_scene_delete_removes_child_socket_empties():
    """Backlog #24: deleting an object must not leave its SOCKET_* empties behind."""
    run("hard.socket", socket="arm", name="Flange", location=[0.2, 0, 0.1])
    run("hard.socket", socket="leg", name="Other", location=[1.0, 0, 0.1])
    run("kitbash.spawn", component="housing", name="HA", location=[0, 1, 0], params={"height": 0.05})
    assert bpy.data.objects["SOCKET_arm"].parent == bpy.data.objects["Flange"]
    run("hard.fastener", type="hex_bolt", size="M8", points=[[0, 0, 0]], name="Rider")
    run("scene.transform", object="Rider", location=[0.2, 0.1, 0.3], parent="Flange")
    before = wm("Rider").translation.copy()
    r = run("scene.delete", objects=["Flange"])
    assert r["deleted"] == ["Flange"] and r["deleted_sockets"] == ["SOCKET_arm"], r
    assert "Flange" not in bpy.data.objects and "SOCKET_arm" not in bpy.data.objects
    # non-socket children survive in place; other objects' sockets are untouched
    rider = bpy.data.objects["Rider"]
    assert rider.parent is None
    approx(list(wm("Rider").translation), list(before), 1e-6)
    assert bpy.data.objects["SOCKET_leg"].parent == bpy.data.objects["Other"]
    assert run("kitbash.list_sockets", object="Other")["count"] == 1
    # naming the child socket together with its parent is not an error and is not reported twice
    r = run("scene.delete", objects=["HA_Body", "SOCKET_bottom"])
    assert r["deleted"] == ["HA_Body", "SOCKET_bottom"] and r["deleted_sockets"] == [], r
    assert "SOCKET_bottom" not in bpy.data.objects
    lid = bpy.data.objects["HA_Lid"]                      # kept child: its own socket stays with it
    assert lid.parent is None and bpy.data.objects["SOCKET_top"].parent == lid
    assert not [o.name for o in bpy.data.objects if "mf_socket" in o and o.parent is None], "orphan socket empties"
