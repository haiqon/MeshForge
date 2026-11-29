"""Asset library: save/list/describe/load/delete round-trip with metadata, name validation."""
import json
import pathlib

import bmesh
import bpy

from helpers import approx, run, run_fail
from meshforge.core import executor, ids, paths
from meshforge.ops import assets as assets_mod


def _box(name, center=(0, 0, 0), size=1.0):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    bm.to_mesh(me)
    bm.free()
    mat = bpy.data.materials.new(name + "_mat")
    me.materials.append(mat)
    o = ids.new_object(name, me)
    o.location = center
    return o


def _png(name="preview.png"):
    img = bpy.data.images.new("prev", 8, 8)
    img.pixels = [0.5, 0.5, 0.5, 1.0] * 64
    p = paths.outputs() / name
    img.filepath_raw = str(p)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    return p


def _managed():
    col = bpy.data.collections.get(ids.COLLECTION)
    return sorted(o.name for o in col.all_objects) if col else []


def _lib_files():
    return sorted(str(f.relative_to(assets_mod.library_root())) for f in assets_mod.library_root().rglob("*"))


def _cleanup(*names):
    for n in names:
        if (assets_mod.library_root() / n / "meta.json").exists():
            run("assets.manage", action="delete", name=n)


def test_save_list_describe_load_delete_roundtrip():
    _cleanup("bolt_m8")
    bolt = _box("Bolt", (0, 0, 0.5))
    sock = ids.new_object("socket_top", None)
    sock.location = (0, 0, 1.0)
    sock.parent = bolt
    bpy.context.view_layer.update()
    orig_uuid = bolt[ids.UUID_KEY]
    prev = _png()
    r = run("assets.manage", action="save", name="bolt_m8", objects=["Bolt", "socket_top"], version="1.2.0",
            license="CC0-1.0", provenance="unit test, built with bmesh", description="test bolt",
            parameters={"diameter": 0.008, "length": 0.03}, tags=["fastener"],
            sockets=[{"name": "thread", "location": [0, 0, 0]}], preview=str(prev))
    a = r["asset"]
    blend = pathlib.Path(a["blend_path"])
    assert blend.is_file() and blend.parent == assets_mod.library_root() / "bolt_m8" and r["file_size"] > 1000
    assert assets_mod.library_root() == (paths.home() / "library").resolve()
    assert pathlib.Path(a["preview_path"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and r["images"] == [a["preview_path"]]
    meta = json.loads((blend.parent / "meta.json").read_text(encoding="utf-8"))
    assert meta["name"] == "bolt_m8" and meta["version"] == "1.2.0" and meta["license"] == "CC0-1.0"
    assert meta["provenance"] == "unit test, built with bmesh" and meta["parameters"] == {"diameter": 0.008, "length": 0.03}
    assert meta["triangles"] == 12 and meta["objects"] == ["Bolt", "socket_top"] and meta["created"]
    approx(meta["dimensions"], [1, 1, 1], 1e-6)
    socks = {s["name"]: s for s in meta["sockets"]}
    assert set(socks) == {"thread", "socket_top"}
    approx(socks["socket_top"]["location"], [0, 0, 1.5], 1e-6)   # child of the bolt at z=0.5
    lst = run("assets.manage", action="list")
    assert lst["count"] == 1 and lst["assets"][0]["name"] == "bolt_m8" and lst["assets"][0]["license"] == "CC0-1.0"
    assert run("assets.list")["assets"] == lst["assets"]
    d = run("assets.manage", action="describe", name="bolt_m8")
    assert d["asset"]["parameters"]["length"] == 0.03 and d["asset"]["triangles"] == 12 and d["images"]
    # load twice: new objects, new UUIDs, same geometry, offset applied to the root only
    before = _managed()
    l1 = run("assets.manage", action="load", name="bolt_m8", location=[2, 0, 0])
    l2 = run("assets.manage", action="load", name="bolt_m8", location=[4, 0, 0])
    assert l1["license"] == "CC0-1.0" and l1["provenance"] == "unit test, built with bmesh"
    uuids = set()
    for res, x in ((l1, 2.0), (l2, 4.0)):
        objs = {o["type"]: o for o in res["objects"]}
        assert set(objs) == {"MESH", "EMPTY"}, res["objects"]
        mesh = bpy.data.objects[objs["MESH"]["name"]]
        empty = bpy.data.objects[objs["EMPTY"]["name"]]
        assert ids.is_managed(mesh) and ids.is_managed(empty) and mesh.name != "Bolt"
        assert len(mesh.data.vertices) == 8 and len(mesh.data.polygons) == 6
        assert mesh.data.materials[0] is not None and mesh.data.materials[0].name.startswith("Bolt_mat")
        approx(list(mesh.location), [x, 0, 0.5], 1e-6)
        assert empty.parent == mesh
        bpy.context.view_layer.update()
        approx(list(empty.matrix_world.translation), [x, 0, 1.5], 1e-6)
        assert mesh["mf_asset"] == "bolt_m8@1.2.0"
        uuids |= {mesh[ids.UUID_KEY], empty[ids.UUID_KEY]}
    assert len(uuids) == 4 and orig_uuid not in uuids and sock[ids.UUID_KEY] not in uuids
    assert len(_managed()) == len(before) + 4
    approx(list(bolt.location), [0, 0, 0.5], 1e-9)  # original untouched
    run("assets.manage", action="delete", name="bolt_m8")
    assert not blend.parent.exists() and run("assets.list")["count"] == 0
    assert run_fail("assets.manage", action="load", name="bolt_m8")["error"]["code"] == "not_found"


def test_overwrite_and_required_fields():
    _cleanup("crate")
    _box("Crate")
    assert run_fail("assets.manage", action="save", name="crate", objects=["Crate"])["error"]["code"] == "invalid_params"
    assert _lib_files() == []
    run("assets.manage", action="save", name="crate", objects=["Crate"], license="proprietary")
    f = run_fail("assets.manage", action="save", name="crate", objects=["Crate"], license="proprietary")
    assert f["error"]["code"] == "already_exists"
    bm = bmesh.new()
    bm.from_mesh(bpy.data.objects["Crate"].data)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=1)
    bm.to_mesh(bpy.data.objects["Crate"].data)
    bm.free()
    r = run("assets.manage", action="save", name="crate", objects=["Crate"], license="proprietary",
            version="2.0.0", overwrite=True)
    assert r["asset"]["version"] == "2.0.0" and r["asset"]["triangles"] > 12 and r["asset"]["preview_path"] is None
    assert run("assets.list")["count"] == 1
    loaded = run("assets.manage", action="load", name="crate")["objects"][0]
    assert loaded["mesh"]["triangles"] == r["asset"]["triangles"]
    assert run_fail("assets.manage", action="save", name="crate2", objects=["Ghost"], license="x")["error"]["code"] \
        == "not_found"
    assert run_fail("assets.manage", action="save", name="crate3", objects=["Crate"], license="x",
                    preview="no_such.png")["error"]["code"] == "not_found"
    assert run_fail("assets.manage", action="save", name="crate4", objects=["Crate"], license="x",
                    preview="C:\\Windows\\win.ini")["error"]["code"] == "path_not_allowed"
    assert run("assets.list")["count"] == 1
    _cleanup("crate")


def test_name_validation_blocks_traversal():
    _box("Thing")
    files = _lib_files()
    outside_before = sorted(p.name for p in paths.home().iterdir() if p.name != "tx")  # tx = internal rollback temp
    for bad in ("../evil", "..\\evil", "a/b", "C:\\x", "..", "x..y/..", ""):
        r = executor.execute("assets.manage", {"action": "save", "name": bad, "objects": ["Thing"], "license": "x"})
        assert r["status"] in ("invalid", "failed"), (bad, r)
    for bad in ("..", ".hidden", "trail.", "CON", "nul.txt", "a..b", " lead"):
        for action in ("save", "load", "delete", "describe"):
            r = executor.execute("assets.manage", {"action": action, "name": bad, "objects": ["Thing"],
                                                   "license": "x"})
            assert r["status"] in ("invalid", "failed"), (bad, action, r)
            if r["status"] == "failed":
                assert r["error"]["code"] == "invalid_name", (bad, action, r)
    assert _lib_files() == files
    _after = sorted(p.name for p in paths.home().iterdir() if p.name != "tx"); assert _after == outside_before, (outside_before, _after)
    assert not any((paths.home() / "tx").glob("*")) if (paths.home() / "tx").exists() else True
    assert run_fail("assets.manage", action="delete", name="never_saved")["error"]["code"] == "not_found"
    assert run_fail("assets.manage", action="describe")["error"]["code"] == "invalid_params"
    assert sorted(o.name for o in bpy.data.objects) == ["Thing"]
