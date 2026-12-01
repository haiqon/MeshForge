"""Export: every available format, engine profiles, round-trip verification, scene preservation, Godot smoke."""
import os
import pathlib

import bmesh
import bpy

from helpers import run, run_fail
from meshforge.core import executor, ids, paths
from meshforge.ops import export as export_mod

CUBE_TRIS = 12
CYL_TRIS = 16 * 2 + 2 * 14  # 16 side quads + two 16-gon caps
ALL_FORMATS = ("glb", "gltf", "fbx", "obj", "stl", "ply", "usd", "usdz")


def _mat(name, color):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = color
    return m


def _mesh_obj(name, build, loc=(0, 0, 0), mat=None, managed=True):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    build(bm)
    bm.to_mesh(me)
    bm.free()
    if mat is not None:
        me.materials.append(mat)
    if managed:
        o = ids.new_object(name, me)
    else:
        o = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(o)
    o.location = loc
    return o


def _cube(bm):
    bmesh.ops.create_cube(bm, size=1.0)


def _cylinder(bm):
    bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=0.5, radius2=0.5, depth=2.0)


def _big_cube(bm):
    bmesh.ops.create_cube(bm, size=4.0)


def _scene():
    """Managed cube (1 m) + cylinder (r 0.5, h 2) with two materials, plus a selected user object."""
    cube = _mesh_obj("Cube", _cube, (0, 0, 0.5), _mat("Red", (0.8, 0.1, 0.1, 1)))
    cyl = _mesh_obj("Cyl", _cylinder, (3, 1, 1.0), _mat("Blue", (0.1, 0.1, 0.8, 1)))
    user = _mesh_obj("UserObj", _big_cube, (-10, 0, 0), managed=False)
    user.select_set(True)
    bpy.context.view_layer.objects.active = user
    bpy.context.view_layer.update()
    return cube, cyl, user


def _state():
    sc = bpy.context.scene
    act = bpy.context.view_layer.objects.active
    return {
        "data_objects": sorted(o.name for o in bpy.data.objects),
        "scene_objects": sorted(o.name for o in sc.objects),
        "selected": sorted(o.name for o in sc.objects if o.select_get()),
        "active": act.name if act else None,
        "scenes": sorted(s.name for s in bpy.data.scenes),
        "window_scene": bpy.context.window.scene.name,
        "counts": {k: len(getattr(bpy.data, k)) for k in
                   ("meshes", "materials", "images", "actions", "armatures", "collections", "textures",
                    "node_groups", "cameras", "lights")},
        "frame": sc.frame_current,
        "transforms": {o.name: [round(v, 6) for row in o.matrix_world for v in row] for o in bpy.data.objects},
        "users_scene": {o.name: sorted(s.name for s in o.users_scene) for o in bpy.data.objects},
    }


def _diff(a, b):
    return {k: (a[k], b[k]) for k in a if a[k] != b[k]}


def _checks(result):
    return {c["check"]: c for c in result["verify"]["checks"]}


def test_formats_all_exporters_present():
    r = run("export.formats")
    for f in ALL_FORMATS:
        assert r["formats"][f]["export"] is True, (f, r["formats"][f])
        assert r["formats"][f]["import_for_verify"] is True, (f, r["formats"][f])
    assert set(r["profiles"]) == {"generic", "godot", "unreal", "unity"}


def test_glb_roundtrip_exact_and_scene_untouched():
    _scene()
    before = _state()
    r = run("export.asset", path="rt/asset.glb", format="glb", profile="godot")
    after = _state()
    assert before == after, _diff(before, after)
    p = pathlib.Path(r["path"])
    assert p.is_file() and p.suffix == ".glb" and r["file_size"] == p.stat().st_size > 500
    assert paths.outputs().resolve() in p.parents
    assert p.read_bytes()[:4] == b"glTF"
    assert r["exported_objects"] == ["Cube", "Cyl"], r["exported_objects"]  # user object not exported
    assert r["source"]["triangles"] == CUBE_TRIS + CYL_TRIS
    v = r["verify"]
    assert v["status"] == "PASS", v
    c = _checks(r)
    assert c["object_count"]["observed"] == 2 and c["object_count"]["status"] == "PASS"
    assert c["triangle_count"]["observed"] == c["triangle_count"]["expected"] == CUBE_TRIS + CYL_TRIS
    assert c["bounds"]["status"] == "PASS" and c["bounds"]["observed"]["max_error"] <= 1e-4, c["bounds"]
    # known world bounds: cube x -0.5..0.5 z 0..1; cylinder r 0.5 at (3, 1), z 0..2
    ob = c["bounds"]["observed"]
    assert abs(ob["min"][0] + 0.5) <= 1e-4 and abs(ob["max"][0] - 3.5) <= 1e-4, ob
    assert abs(ob["min"][2]) <= 1e-4 and abs(ob["max"][2] - 2.0) <= 1e-4, ob
    assert abs(ob["min"][1] + 0.5) <= 1e-4 and abs(ob["max"][1] - 1.5) <= 1e-4, ob
    assert c["material_count"]["status"] == "PASS" and c["material_count"]["observed"] == 2
    assert len(v["imported"]["materials"]) == 2
    assert c["image_references"]["status"] == "PASS"
    assert c["bone_count"]["status"] == "NOT_APPLICABLE" and c["action_count"]["status"] == "NOT_APPLICABLE"
    import json
    json.dumps(r)  # result must be JSON-serializable for MCP


def test_every_format_exports_and_reimports():
    _scene()
    before = _state()
    for fmt in ALL_FORMATS:
        r = run("export.asset", path=f"all/asset_{fmt}", format=fmt)
        p = pathlib.Path(r["path"])
        assert p.is_file() and p.suffix == "." + fmt and p.stat().st_size > 100, (fmt, r["path"])
        c = _checks(r)
        assert r["verify"]["status"] == "PASS", (fmt, r["verify"])
        assert c["triangle_count"]["observed"] == CUBE_TRIS + CYL_TRIS, (fmt, c["triangle_count"])
        assert c["object_count"]["observed"] == (1 if fmt in ("stl", "ply") else 2), (fmt, c["object_count"])
        assert c["bounds"]["status"] == "PASS" and c["bounds"]["observed"]["max_error"] <= 1e-4, (fmt, c["bounds"])
        if fmt in ("stl", "ply"):
            assert c["material_count"]["status"] == "NOT_APPLICABLE"
        else:
            assert c["material_count"]["status"] == "PASS" and c["material_count"]["observed"] == 2, (fmt, c)
        if fmt == "gltf":
            assert any(s.endswith(".bin") for s in r["sidecar_files"]), r["sidecar_files"]
        if fmt == "obj":
            assert any(s.endswith(".mtl") for s in r["sidecar_files"]), r["sidecar_files"]
    after = _state()
    assert after == before, _diff(before, after)


def test_engine_profiles_and_collision_names():
    _scene()
    _mesh_obj("UCX_Cube_00", _cylinder, (0, 0, 1.0))  # not coincident with Cube: STL import dedupes identical faces
    _mesh_obj("Cyl-colonly", _big_cube, (3, 1, 2.0))
    bpy.context.view_layer.update()
    r = run("export.asset", path="prof/u.fbx", format="fbx", profile="unreal")
    assert r["verify"]["status"] == "PASS", r["verify"]
    assert r["exporter_options"]["apply_scale_options"] == "FBX_SCALE_NONE"
    assert r["exporter_options"]["mesh_smooth_type"] == "FACE" and r["exporter_options"]["add_leaf_bones"] is False
    assert r["collision_objects"] == ["UCX_Cube_00"], r["collision_objects"]
    r = run("export.asset", path="prof/unity.fbx", format="fbx", profile="unity")
    assert r["verify"]["status"] == "PASS", r["verify"]
    assert r["exporter_options"]["apply_scale_options"] == "FBX_SCALE_UNITS"
    assert r["exporter_options"]["bake_space_transform"] is True
    r = run("export.asset", path="prof/g.glb", format="glb", profile="godot")
    assert r["verify"]["status"] == "PASS" and r["collision_objects"] == ["Cyl-colonly"]
    assert r["exporter_options"]["export_yup"] is True
    for prof in ("godot", "unreal", "unity"):
        for fmt in ("obj", "stl", "ply"):
            r = run("export.asset", path=f"prof/{prof}_{fmt}", format=fmt, profile=prof)
            assert r["verify"]["status"] == "PASS", (prof, fmt, r["verify"])
            assert r["exporter_options"]["up_axis"] == "Y"
    # explicit scale is honoured and verified (bounds x2)
    r = run("export.asset", path="prof/scaled.obj", format="obj", scale=2.0, objects=["Cube"])
    c = _checks(r)
    assert c["bounds"]["status"] == "PASS" and abs(c["bounds"]["observed"]["max"][2] - 2.0) <= 1e-4, c["bounds"]
    assert run_fail("export.asset", path="prof/bad.glb", format="glb", scale=2.0)["error"]["code"] == "invalid_params"


def test_subset_modifiers_and_collection():
    cube, cyl, user = _scene()
    m = cube.modifiers.new("Sub", "SUBSURF")
    m.levels = 1
    bpy.context.view_layer.update()
    before = _state()
    r = run("export.asset", path="sub/cube.glb", objects=["Cube"])
    c = _checks(r)
    assert r["exported_objects"] == ["Cube"] and c["object_count"]["observed"] == 1
    assert c["triangle_count"]["expected"] == c["triangle_count"]["observed"] == 6 * 4 * 2  # subdivided once
    assert r["verify"]["status"] == "PASS", r["verify"]
    r = run("export.asset", path="sub/cube_base.glb", objects=["Cube"], apply_modifiers=False)
    assert _checks(r)["triangle_count"]["observed"] == CUBE_TRIS and r["verify"]["status"] == "PASS"
    # a non-managed object can be exported explicitly (read-only) and stays where it was
    r = run("export.asset", path="sub/user.stl", format="stl", objects=["UserObj"])
    assert r["verify"]["status"] == "PASS" and _checks(r)["triangle_count"]["observed"] == 12
    r = run("export.asset", path="sub/col.ply", format="ply", collection=ids.COLLECTION)
    assert r["verify"]["status"] == "PASS" and sorted(r["exported_objects"]) == ["Cube", "Cyl"]
    after = _state()
    assert after == before, _diff(before, after)
    assert len(cube.modifiers) == 1


def test_textures_embedded_and_missing_image_detected():
    cube, cyl, _ = _scene()
    img = bpy.data.images.new("Tex", 16, 16)
    img.pixels = [0.2, 0.6, 0.3, 1.0] * (16 * 16)
    tex_path = paths.outputs() / "tex" / "tex.png"
    tex_path.parent.mkdir(parents=True, exist_ok=True)
    img.filepath_raw = str(tex_path)
    img.file_format = "PNG"
    img.save()
    mat = cube.data.materials[0]
    node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = img
    mat.node_tree.links.new(node.outputs["Color"], mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
    cube.data.uv_layers.new(name="UVMap")
    r = run("export.asset", path="tex/tex.glb")
    c = _checks(r)
    assert r["verify"]["status"] == "PASS", r["verify"]
    assert c["image_references"]["observed"]["images_after_import"] >= 1, c["image_references"]
    assert c["image_references"]["observed"]["missing_after_import"] == []
    # break the reference: verification must FAIL, and strict mode must fail the operation
    img2 = bpy.data.images.new("Lost", 4, 4)
    img2.source = "FILE"
    img2.filepath = str(paths.outputs() / "tex" / "does_not_exist.png")
    node.image = img2
    r = run("export.asset", path="tex/missing.glb")
    c = _checks(r)
    assert r["verify"]["status"] == "FAIL" and "image_references" in r["verify"]["failed"], r["verify"]
    assert c["image_references"]["observed"]["missing_in_source"] == ["Lost"]
    f = run_fail("export.asset", path="tex/missing_strict.glb", strict=True)
    assert f["error"]["code"] == "verify_failed", f


def test_usdz_roundtrip_textures_packed_and_scene_untouched():
    import zipfile
    cube, cyl, _ = _scene()
    img = bpy.data.images.new("UsdTex", 16, 16)
    img.pixels = [0.7, 0.3, 0.1, 1.0] * (16 * 16)
    tex_path = paths.outputs() / "usdz" / "usd_tex.png"
    tex_path.parent.mkdir(parents=True, exist_ok=True)
    img.filepath_raw = str(tex_path)
    img.file_format = "PNG"
    img.save()
    mat = cube.data.materials[0]
    node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = img
    mat.node_tree.links.new(node.outputs["Color"], mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
    cube.data.uv_layers.new(name="UVMap")
    bpy.context.view_layer.update()
    before = _state()
    r = run("export.asset", path="usdz/asset.usdz", format="usdz", triangulate=False)
    after = _state()
    assert before == after, _diff(before, after)
    p = pathlib.Path(r["path"])
    assert p.is_file() and p.suffix == ".usdz" and r["file_size"] == p.stat().st_size > 500
    assert zipfile.is_zipfile(p)                                    # a real USDZ package, not a renamed .usd
    with zipfile.ZipFile(p) as z:
        names = z.namelist()
        assert names[0].lower().endswith((".usdc", ".usd", ".usda")), names   # root layer comes first
        assert any(n.lower().endswith(".png") for n in names), names         # texture packed inside
        assert all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist())  # USDZ: stored, no compression
    c = _checks(r)
    assert r["verify"]["status"] == "PASS", r["verify"]
    assert r["exported_objects"] == ["Cube", "Cyl"]
    assert c["object_count"]["observed"] == 2
    assert c["triangle_count"]["expected"] == c["triangle_count"]["observed"] == CUBE_TRIS + CYL_TRIS
    assert c["bounds"]["status"] == "PASS" and c["bounds"]["observed"]["max_error"] <= 1e-4, c["bounds"]
    assert c["material_count"]["status"] == "PASS" and c["material_count"]["observed"] == 2
    assert c["image_references"]["status"] == "PASS", c["image_references"]
    assert c["image_references"]["observed"]["images_after_import"] >= 1, c["image_references"]
    assert c["armature_count"]["status"] == "NOT_APPLICABLE"
    # plain .usd of a subset; options the format cannot honour are rejected before anything is written
    r = run("export.asset", path="usdz/cube.usd", format="usd", objects=["Cube"])
    assert pathlib.Path(r["path"]).suffix == ".usd" and r["verify"]["status"] == "PASS", r["verify"]
    assert _checks(r)["triangle_count"]["observed"] == CUBE_TRIS
    for bad in ({"scale": 2.0}, {"apply_modifiers": False}):
        f = run_fail("export.asset", path="usdz/bad.usdz", format="usdz", **bad)
        assert f["error"]["code"] == "invalid_params", f
    assert not (paths.outputs() / "usdz" / "bad.usdz").exists()
    assert _state() == before


def test_save_blend_copy_and_verify_off():
    _scene()
    before = _state()
    r = run("export.asset", path="blend/a.glb", save_blend=True, verify=False)
    assert r["verify"]["status"] == "NOT_RUN"
    b = pathlib.Path(r["source_blend"])
    assert b.is_file() and b.suffix == ".blend" and b.stat().st_size > 1000
    assert bpy.data.filepath == ""  # copy=True must not re-target the session file
    with bpy.data.libraries.load(str(b)) as (src, dst):
        names = list(src.objects)
    assert {"Cube", "Cyl", "UserObj"} <= set(names), names
    after = _state()
    assert after == before, _diff(before, after)


def test_invalid_inputs_change_nothing():
    _scene()
    before = _state()
    out_root = paths.outputs()
    files_before = sorted(str(f) for f in out_root.rglob("*"))
    r = executor.execute("export.asset", {"path": "x.abc", "format": "abc"})
    assert r["status"] == "invalid", r
    r = run_fail("export.asset", path="..\\..\\x.glb")
    assert r["error"]["code"] == "path_not_allowed", r
    assert not (paths.home().parent / "x.glb").exists()
    r = run_fail("export.asset", path="C:\\Windows\\Temp\\mf_escape.glb")
    assert r["error"]["code"] == "path_not_allowed" and not os.path.exists("C:\\Windows\\Temp\\mf_escape.glb")
    assert run_fail("export.asset", path="a.glb", objects=["NoSuchObject"])["error"]["code"] == "not_found"
    assert run_fail("export.asset", path="a.glb", collection="NoSuchCollection")["error"]["code"] == "not_found"
    assert run_fail("export.asset", path="a.glb", objects=["Cube"], collection="MESHFORGE")["error"]["code"] \
        == "invalid_params"
    assert sorted(str(f) for f in out_root.rglob("*")) == files_before
    after = _state()
    assert after == before, _diff(before, after)


def test_nothing_to_export_on_empty_scene():
    r = run_fail("export.asset", path="empty.glb")
    assert r["error"]["code"] == "nothing_to_export", r
    assert [s.name for s in bpy.data.scenes] == ["Scene"]


def test_default_objects_are_the_active_asset_and_qa_is_updated():
    import json
    _scene()                                                    # stale managed Cube + Cyl outside any asset
    run("asset.create", asset="exp_asset", brief={"what": "part"})
    _mesh_obj("Part", _cube, (0, 0, 0.5))                       # lands in MESHFORGE/MF_exp_asset
    adir = paths.outputs() / "exp_asset"
    r = run("export.asset", path="exp_asset/exports/part.glb")
    assert r["exported_objects"] == ["Part"] and r["source"]["triangles"] == CUBE_TRIS
    assert r["verify"]["status"] == "PASS"
    rec = json.loads((adir / "export_last.json").read_text(encoding="utf-8"))
    assert rec["path"] == r["path"] and rec["verify"]["status"] == "PASS"
    assert r["qa"]["qa_path"] is None and not (adir / "qa.json").exists()     # no qa.json yet: nothing invented
    q = run("quality.validate", require_uv=False)
    assert {c["name"]: c["status"] for c in q["report"]["checks"]}["export"] == "PASS"
    # qa.json exists now: a later export rewrites its export check (verify off -> NOT_RUN, never PASS)
    r = run("export.asset", path="exp_asset/exports/part2.glb", verify=False)
    assert r["qa"]["qa_export_status"] == "NOT_RUN"
    data = json.loads((adir / "qa.json").read_text(encoding="utf-8"))
    row = next(c for c in data["checks"] if c["name"] == "export")
    assert row["status"] == "NOT_RUN" and "export" in data["summary"]["not_run"]
    r = run("export.asset", path="exp_asset/exports/part3.glb")
    data = json.loads((adir / "qa.json").read_text(encoding="utf-8"))
    row = next(c for c in data["checks"] if c["name"] == "export")
    assert row["status"] == "PASS" and "part3.glb" in row["evidence"] and data["summary"]["not_run"] == []
    # explicit objects still win; an empty active asset is an error, not a silent "everything"
    r = run("export.asset", path="exp_asset/exports/cube.glb", objects=["Cube"])
    assert r["exported_objects"] == ["Cube"]
    bpy.data.objects.remove(bpy.data.objects["Part"])
    assert run_fail("export.asset", path="exp_asset/exports/none.glb")["error"]["code"] == "nothing_to_export"
    run("asset.activate", asset=None)
    r = run("export.asset", path="all.glb")
    assert sorted(r["exported_objects"]) == ["Cube", "Cyl"] and "qa" not in r


def test_godot_smoke_real_or_not_run():
    _scene()
    r = run("export.asset", path="godot/asset.glb", profile="godot")
    exe, searched = export_mod.find_godot()
    s = run("export.godot_smoke", path=r["path"], expect_triangles=r["source"]["triangles"])
    if exe is None:
        assert s["status"] == "NOT_RUN" and s["godot"] is None, s
        assert "no Godot executable found" in s["reason"] and len(s["searched"]) > 5, s
        print("GODOT_SMOKE: NOT_RUN -", s["reason"])
    else:
        assert s["status"] == "PASS", s
        assert s["counts"]["meshes"] == 2 and s["counts"]["triangles"] == r["source"]["triangles"], s
        print("GODOT_SMOKE: RAN with", exe, s["counts"])
    # an explicit path that is not a Godot executable is NOT_RUN too, never a pass
    # godot_path is no longer a request parameter (P22: no client-chosen executables)
    assert run_fail("export.godot_smoke", path=r["path"], godot_path="cmd.exe")["status"] == "invalid"
    assert run_fail("export.godot_smoke", path="godot/missing.glb")["error"]["code"] == "not_found"
