"""render.*: real renders in background mode, non-destructiveness, wireframe = real edges, contact sheet, reference IoU."""
import os
import struct

import bmesh
import bpy
import numpy as np

from helpers import run, run_fail
from meshforge.core import ids, paths
from meshforge.ops import render as R


def _mesh_obj(name="Cube", size=1.0, cuts=0, uv=False, loc=(0, 0, 0)):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    if uv:
        bm.loops.layers.uv.new("UVMap")
    bmesh.ops.create_cube(bm, size=size, calc_uvs=uv)
    if cuts:
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=cuts, use_grid_fill=True)
    bm.to_mesh(me)
    bm.free()
    o = ids.new_object(name, me)
    o.location = loc
    bpy.context.view_layer.update()
    return o


def _png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    return struct.unpack(">II", head[16:24])


def _state():
    sc = bpy.context.scene
    r = sc.render
    return {
        "ids": {k: sorted(i.name for i in getattr(bpy.data, k)) for k in
                ("objects", "meshes", "materials", "cameras", "lights", "worlds", "scenes", "images", "node_groups",
                 "collections")},
        "scene_objects": sorted(o.name for o in sc.objects),
        "camera": sc.camera.name if sc.camera else None, "world": sc.world.name if sc.world else None,
        "render": (r.engine, r.resolution_x, r.resolution_y, r.resolution_percentage, r.film_transparent, r.filepath,
                   r.image_settings.file_format, sc.view_settings.view_transform),
        "users_collection": {o.name: sorted(c.name for c in o.users_collection) for o in bpy.data.objects},
        "mats": {o.name: [m.name if m else None for m in o.data.materials] for o in bpy.data.objects if o.type == "MESH"},
        "mods": {o.name: [m.name for m in o.modifiers] for o in bpy.data.objects if o.type == "MESH"},
    }


def _lum(px):
    return px[..., :3].mean(axis=2)


def test_view_png_size_and_plausible_coverage():
    _mesh_obj()
    r = run("render.view", view="front", shading="clay", resolution=256, aspect=4 / 3)
    path = r["images"][0]
    assert os.path.isfile(path) and _png_size(path) == (256, 192), _png_size(path)
    assert r["metrics"]["resolution"] == [256, 192]
    # 1 m cube, ortho front, margin 1.12: frame is 1.4933 x 1.12 m -> expected coverage 0.598
    expected = 1.0 / (1.12 * 4 / 3 * 1.12)
    assert abs(r["metrics"]["coverage"] - expected) < 0.02, (r["metrics"], expected)
    px = R.read_image(path)
    bg = np.array([0.86, 0.87, 0.89], np.float32)
    non_bg = (np.abs(px[..., :3] - bg).max(axis=2) > 0.03).mean()
    assert abs(non_bg - expected) < 0.04, non_bg
    x0, y0, x1, y1 = r["metrics"]["bbox_px"]
    assert abs((x1 - x0) - 256 / (1.12 * 4 / 3)) < 3 and abs((y1 - y0) - 192 / 1.12) < 3, r["metrics"]
    assert r["engine"] in ("BLENDER_EEVEE_NEXT", "BLENDER_WORKBENCH", "CYCLES")


def test_wireframe_is_real_mesh_edges():
    _mesh_obj(cuts=4)      # every face is a 5 x 5 grid -> edges at k/5 of the face
    clay = run("render.view", view="front", shading="clay", resolution=320)
    wire = run("render.view", view="front", shading="wireframe", resolution=320)
    a, b = R.read_image(clay["images"][0]), R.read_image(wire["images"][0])
    assert np.abs(a - b).mean() > 0.01, "wireframe must differ from clay"
    dark_w, dark_c = (_lum(b) < 0.45).mean(), (_lum(a) < 0.45).mean()
    assert dark_c < 0.002, dark_c
    assert 0.02 < dark_w < 0.15, f"edge pixel fraction {dark_w} outside thin-line band"
    face_px = 320 / 1.12
    row, col = _lum(b)[160], _lum(b)[:, 160]           # through the centre of the middle grid cells
    for line in (row, col):
        for k in range(0, 6):
            x = min(max(160 + (k / 5 - 0.5) * face_px, 0), 319)
            lo = line[int(max(0, x - 3)):int(x + 4)].min()
            assert lo < 0.45, f"no edge line at expected mesh edge {k}: {lo}"
        for k in range(5):
            x = int(160 + ((k + 0.5) / 5 - 0.5) * face_px)
            assert line[x] > 0.5, f"cell interior {k} should not be dark: {line[x]}"
    # a cube without subdivisions has no interior lines at those positions
    bpy.data.objects.remove(bpy.data.objects["Cube"])
    _mesh_obj("Plain")
    plain = R.read_image(run("render.view", view="front", shading="wireframe", resolution=320)["images"][0])
    x = int(160 + (2 / 5 - 0.5) * face_px)
    assert _lum(plain)[160, x - 3:x + 4].min() > 0.5


def test_shading_modes_material_uv_normals():
    o = _mesh_obj(uv=True)
    mat = bpy.data.materials.new("Red")
    mat.use_nodes = True
    mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.8, 0.02, 0.02, 1)
    o.data.materials.append(mat)
    res = {}
    for sh in ("clay", "material", "uv_checker", "normals"):
        r = run("render.view", view="front", shading=sh, resolution=160)
        px = R.read_image(r["images"][0])
        res[sh] = px[40:120, 40:120, :3].reshape(-1, 3)       # inside the cube face
    m = res["material"].mean(0)
    assert m[0] > 0.3 and m[0] > 3 * m[1] and m[0] > 3 * m[2], f"material render should be red: {m}"
    c = res["clay"].mean(0)
    assert abs(c[0] - c[1]) < 0.03 and 0.2 < c[0] < 0.8, f"clay should be neutral grey, darker than background: {c}"
    assert res["uv_checker"].std(0).max() > 0.12, "uv checker should show a multi-coloured grid"
    n = res["normals"].mean(0)                                # normal facing camera -> (0.5, 0.5, 1) linear
    assert n[2] > 0.9 and 0.6 < n[0] < 0.85 and 0.6 < n[1] < 0.85, n
    side = R.read_image(run("render.view", view="three_quarter", shading="normals", resolution=160)["images"][0])
    assert side[..., :3].reshape(-1, 3).std(0).max() > 0.05, "3/4 normals must show several face orientations"


def test_contact_sheet_grid_views_and_before_after():
    _mesh_obj(cuts=1, uv=True)
    r = run("render.contact_sheet", cell_resolution=128)
    sheet = r["images"][0]
    assert r["grid"]["cols"] == 4 and r["grid"]["rows"] == 3 and r["grid"]["cells"] == 10 and r["grid"]["cell"] == 128
    assert _png_size(sheet) == tuple(r["grid"]["size"]) and r["grid"]["size"][0] <= 2048
    assert _png_size(sheet) == (4 * 128 + 5 * 6, 26 + 3 * (128 + 20) + 4 * 6)
    assert os.path.getsize(sheet) < 4_000_000
    want = {"front", "back", "side", "top", "three_quarter", "clay", "wireframe", "material", "uv_checker", "normals"}
    assert set(r["views"]) == want and set(r["cameras"]) == want and len(r["legend"]) == 10
    assert "NORMALS/BACKFACE (RED=FLIPPED)" in r["legend"]
    for name, p in r["views"].items():
        assert _png_size(p) == (128, 128) and r["metrics"]["coverage"][name] > 0.1, name
    px = R.read_image(sheet)
    for label, cell in r["legend"].items():                    # every cell contains a rendered object, label has text
        x, y, w, h = cell["rect"]
        assert px[y:y + h, x:x + w, :3].std() > 0.02, label
        strip = px[y - 20:y, x:x + w, :3]
        assert (strip > 0.9).mean() > 0.01, f"label text missing for {label}"
    assert r["camera"] == r["cameras"]["three_quarter"]
    # second sheet: same cameras, before images and one detail crop -> 4 columns
    bpy.data.objects["Cube"].scale = (1, 1, 0.5)
    bpy.context.view_layer.update()
    r2 = run("render.contact_sheet", cell_resolution=128, cameras=r["cameras"],
             before_views={"three_quarter": r["views"]["three_quarter"], "wireframe": r["views"]["wireframe"]},
             detail_crops=[{"name": "corner", "min": [0.2, -0.5, 0.0], "max": [0.5, -0.2, 0.25], "shading": "wireframe"}])
    assert r2["cameras"]["three_quarter"] == r["cameras"]["three_quarter"], "before/after must share the camera"
    assert r2["grid"]["cells"] == 13 and r2["grid"]["cols"] == 4 and r2["grid"]["rows"] == 4
    assert "detail_corner" in r2["views"] and "BEFORE THREE QUARTER" in r2["legend"]
    assert r2["metrics"]["coverage"]["front"] < r["metrics"]["coverage"]["front"] * 0.6   # same camera, half height
    assert _png_size(r2["images"][0])[0] <= 2048


def test_camera_is_deterministic():
    _mesh_obj(loc=(0.3, -0.2, 0.1))
    kw = dict(view="custom", azimuth=0.7, elevation=0.35, projection="perspective", resolution=96)
    a, b = run("render.view", **kw), run("render.view", **kw)
    assert a["camera"] == b["camera"] and a["camera"]["matrix_world"] == b["camera"]["matrix_world"]
    c = run("render.view", **{**kw, "azimuth": 0.8})
    assert c["camera"]["matrix_world"] != a["camera"]["matrix_world"]
    d = run("render.view", camera=a["camera"], resolution=96)       # explicit camera is used verbatim
    assert d["camera"]["matrix_world"] == a["camera"]["matrix_world"]
    assert abs(d["metrics"]["coverage"] - a["metrics"]["coverage"]) < 0.003
    m = a["camera"]["matrix_world"]
    cam_pos = np.array([m[0][3], m[1][3], m[2][3]])
    fwd = -np.array([m[0][2], m[1][2], m[2][2]])
    to_center = np.array([0.3, -0.2, 0.1]) - cam_pos
    assert np.allclose(to_center / np.linalg.norm(to_center), fwd, atol=1e-4), "camera must look at bounds centre"
    front = R.compute_camera((-1, -1, -1), (1, 1, 1), 0.0, 0.0, "orthographic", 1.0)
    assert np.allclose(front["matrix_world"], [[1, 0, 0, 0], [0, 0, -1, -front["distance"]], [0, 1, 0, 0], [0, 0, 0, 1]],
                       atol=1e-6)
    assert abs(front["ortho_scale"] - 2 * 1.12) < 1e-6


def test_user_scene_is_untouched_all_engines():
    o = _mesh_obj(uv=True)
    sc = bpy.context.scene
    cam = bpy.data.objects.new("UserCam", bpy.data.cameras.new("UserCam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    sc.world = bpy.data.worlds.new("UserWorld")
    sun = bpy.data.objects.new("UserSun", bpy.data.lights.new("UserSun", "SUN"))
    sc.collection.objects.link(sun)
    sc.render.resolution_x, sc.render.resolution_y, sc.render.engine = 1234, 567, "CYCLES"
    sc.render.filepath = "//user_out"
    o.modifiers.new("UserBevel", "BEVEL")
    before = _state()
    mw = [list(r) for r in o.matrix_world]
    for eng, ident in (("eevee", "BLENDER_EEVEE_NEXT"), ("workbench", "BLENDER_WORKBENCH"), ("cycles", "CYCLES")):
        for sh in R.SHADINGS:
            if (eng, sh) == ("workbench", "backface"):   # documented: Workbench cannot colour back faces
                assert run_fail("render.view", shading=sh, resolution=96, engine=eng)["error"]["code"] == "unsupported_engine"
                continue
            r = run("render.view", shading=sh, resolution=96, engine=eng, samples=4)
            assert r["engine"] == ident and r["engine_fallbacks"] == [], (eng, sh, r["engine_fallbacks"])
            assert r["metrics"]["coverage"] > 0.1, (eng, sh, r["metrics"])
    sheet = run("render.contact_sheet", cell_resolution=128)
    run("render.compare_reference", reference=sheet["views"]["front"], view="front", resolution=128)
    assert _state() == before
    assert [list(r) for r in o.matrix_world] == mw and sc.camera == cam and bpy.context.scene == sc
    assert not [i.name for i in bpy.data.images], "no temp images / Render Result may be left behind"
    assert not list(paths.sub("tmp").glob("mf_render_*")), "temporary render files must be removed"


def test_compare_reference_iou_self_and_shifted():
    o = _mesh_obj()
    ref = run("render.view", view="front", shading="clay", resolution=256)
    same = run("render.compare_reference", reference=ref["images"][0], view="front", resolution=256)
    m = same["metrics"]
    assert m["iou_raw"] > 0.985 and m["iou_aligned"] > 0.985, m
    assert m["reference_mask_mode"] == "background_difference" and m["resolution"] == [256, 256]
    assert _png_size(same["images"][0]) == (256, 256) and os.path.isfile(same["render"])
    o.location.x = 0.05
    bpy.context.view_layer.update()
    shifted = run("render.compare_reference", reference=ref["images"][0], camera=ref["camera"], resolution=256)
    ms = shifted["metrics"]
    expected = 0.95 / 1.05                                 # 1 m squares offset by 0.05 m
    assert abs(ms["iou_raw"] - expected) < 0.03, ms
    assert ms["iou_aligned"] > 0.97, "same shape: bbox-normalised IoU stays high"
    assert abs(ms["centroid_offset_px"][0] - 0.05 * 256 / 1.12) < 1.5 and abs(ms["centroid_offset_px"][1]) < 1.5, ms
    over = R.read_image(shifted["images"][0])[..., :3]
    assert ((over[..., 0] > 0.5) & (over[..., 2] < 0.45)).mean() > 0.02, "render-only area should be tinted red"
    assert ((over[..., 2] > 0.5) & (over[..., 0] < 0.45)).mean() > 0.02, "reference-only area should be tinted blue"
    # non-square reference: the comparison follows the reference aspect
    wide = run("render.view", view="front", resolution=200, aspect=2.0)
    cw = run("render.compare_reference", reference=wide["images"][0], camera=wide["camera"], resolution=200)
    assert cw["metrics"]["resolution"] == [200, 100] and cw["metrics"]["iou_raw"] > 0.98


def test_invalid_inputs_fail_without_scene_change():
    _mesh_obj()
    before = _state()
    assert run_fail("render.view", resolution=0)["status"] == "invalid"
    assert run_fail("render.view", resolution=4096)["status"] == "invalid"
    assert run_fail("render.view", shading="painted")["status"] == "invalid"
    r = run_fail("render.view", path="C:/Windows/Temp/mf_evil.png")
    assert r["error"]["code"] == "path_not_allowed", r
    assert run_fail("render.view", path="x.jpg")["error"]["code"] == "invalid_params"
    r = run_fail("render.compare_reference", reference="C:/Windows/win.ini")
    assert r["error"]["code"] == "path_not_allowed", r
    assert run_fail("render.compare_reference", reference="missing.png")["error"]["code"] == "not_found"
    assert run_fail("render.view", objects=["Nope"])["error"]["code"] == "not_found"
    assert run_fail("render.contact_sheet", asset_dir="C:/Windows/Temp/x")["error"]["code"] == "path_not_allowed"
    assert run_fail("render.contact_sheet", before_views={"front": "nope.png"})["error"]["code"] == "not_found"
    assert _state() == before
    bpy.data.objects.remove(bpy.data.objects["Cube"])
    assert run_fail("render.view")["error"]["code"] == "nothing_to_render"
    empty = ids.new_object("Empty", None)
    assert run_fail("render.view", objects=[empty.name])["error"]["code"] == "wrong_type"


def _box(name, dims, uv=False):
    o = _mesh_obj(name, uv=uv)
    for v in o.data.vertices:
        v.co.x *= dims[0]
        v.co.y *= dims[1]
        v.co.z *= dims[2]
    o.data.update()
    bpy.context.view_layer.update()
    return o


BG = np.array([0.86, 0.87, 0.89], np.float32)


def test_contact_sheet_ortho_views_share_one_scale():
    _box("Box", (0.4, 0.3, 0.2), uv=True)
    r = run("render.contact_sheet", cell_resolution=128)
    ortho = ("front", "back", "side", "top")
    scales = {n: r["cameras"][n]["ortho_scale"] for n in ortho}
    assert len(set(scales.values())) == 1, scales
    expect = 0.4 * 1.12                                        # largest extent across the ortho views
    assert abs(scales["front"] - expect) < 1e-5 and r["ortho_scale"] == scales["front"]
    # same pixels-per-metre in every ortho cell: measured silhouette sizes follow the real dimensions
    ppm = 128 / expect
    size = {}
    for n in ortho:
        m = R.read_image(r["views"][n])[..., :3]
        ys, xs = np.where(np.abs(m - BG).max(axis=2) > 0.03)
        size[n] = (xs.max() - xs.min() + 1, ys.max() - ys.min() + 1)
    for n, (w, h) in {"front": (0.4, 0.2), "back": (0.4, 0.2), "side": (0.3, 0.2), "top": (0.4, 0.3)}.items():
        assert abs(size[n][0] - w * ppm) < 2.5 and abs(size[n][1] - h * ppm) < 2.5, (n, size[n], w * ppm, h * ppm)
    # before/after: reused cameras keep the scale even when the object grows
    for v in bpy.data.objects["Box"].data.vertices:
        v.co.z *= 3
    bpy.data.objects["Box"].data.update()
    r2 = run("render.contact_sheet", cell_resolution=128, cameras=r["cameras"])
    assert {r2["cameras"][n]["ortho_scale"] for n in ortho} == {scales["front"]}
    # without reused cameras the grown object gets a new, still shared, scale
    r4 = run("render.contact_sheet", cell_resolution=128)
    assert {round(r4["cameras"][n]["ortho_scale"], 5) for n in ortho} == {round(0.6 * 1.12, 5)}
    # opt-out: per-view framing
    r3 = run("render.contact_sheet", cell_resolution=128, consistent_scale=False)
    s3 = {n: r3["cameras"][n]["ortho_scale"] for n in ortho}
    assert r3["ortho_scale"] is None and len(set(s3.values())) > 1, s3


def test_uv_checker_auto_uv_when_object_has_none():
    from meshforge.core import executor
    o = _box("NoUV", (0.4, 0.3, 0.2))
    assert len(o.data.uv_layers) == 0
    n_meshes = len(bpy.data.meshes)
    r = run("render.contact_sheet", cell_resolution=512)
    assert "UV CHECKER (AUTO UV - OBJECT HAS NONE)" in r["legend"] and "UV CHECKER" not in r["legend"], list(r["legend"])
    assert r["auto_uv"] == ["NoUV"]
    px = R.read_image(r["views"]["uv_checker"])[..., :3]
    mask = np.abs(px - BG).max(axis=2) > 0.03
    assert px[mask].std(axis=0).max() > 0.08, "auto-UV checker cell must not be a flat colour"
    hues = {tuple(c) for c in (px[mask] * 4).astype(int)}
    assert len(hues) >= 6, f"expected several checker colours, got {len(hues)}"
    o = bpy.data.objects["NoUV"]
    assert len(o.data.uv_layers) == 0 and len(bpy.data.meshes) == n_meshes, "the managed mesh must stay untouched"
    env = executor.execute("render.view", {"shading": "uv_checker", "resolution": 128})
    assert env["status"] == "ok" and env["result"]["auto_uv"] == ["NoUV"]
    assert any("AUTO UV" in w for w in env["warnings"]), env["warnings"]
    assert len(bpy.data.objects["NoUV"].data.uv_layers) == 0
    # an object that has UVs is not flagged
    _box("HasUV", (0.2, 0.2, 0.2), uv=True)
    r = run("render.contact_sheet", objects=["HasUV"], cell_resolution=128)
    assert r["auto_uv"] == [] and "UV CHECKER" in r["legend"]


def test_render_calls_never_overwrite_earlier_passes():
    _mesh_obj(uv=True)
    r1 = run("render.contact_sheet", cell_resolution=128, asset_dir="ovr_asset")
    first = {k: open(v, "rb").read() for k, v in r1["views"].items()}
    bpy.data.objects["Cube"].scale = (1, 1, 0.4)
    bpy.context.view_layer.update()
    r2 = run("render.contact_sheet", cell_resolution=128, asset_dir="ovr_asset", before_views=r1["views"])
    assert r1["output_dir"] != r2["output_dir"] and r1["images"][0] != r2["images"][0]
    assert os.path.dirname(os.path.dirname(r1["output_dir"])) == os.path.dirname(os.path.dirname(r2["output_dir"]))
    for k, v in r1["views"].items():
        assert r2["views"][k] != v and open(v, "rb").read() == first[k], f"pass-1 view {k} was overwritten"
    assert open(r2["views"]["front"], "rb").read() != first["front"]
    a = run("render.view", view="front", resolution=96, asset_dir="ovr_asset")
    b = run("render.view", view="front", resolution=96, asset_dir="ovr_asset")
    assert a["images"][0] != b["images"][0] and os.path.isfile(a["images"][0]) and os.path.isfile(b["images"][0])
    run("render.view", view="front", resolution=96, path="ovr_asset/explicit.png")
    assert run_fail("render.view", view="front", resolution=96, path="ovr_asset/explicit.png")["error"]["code"] == "file_exists"
    run("render.view", view="front", resolution=96, path="ovr_asset/explicit.png", overwrite=True)
    c1 = run("render.compare_reference", reference=a["images"][0], view="front", resolution=96, asset_dir="ovr_asset")
    c2 = run("render.compare_reference", reference=a["images"][0], view="front", resolution=96, asset_dir="ovr_asset")
    assert c1["images"][0] != c2["images"][0] and c1["render"] != c2["render"]


def test_detail_crop_aims_at_object_face_and_point():
    import math
    from mathutils import Vector
    o = _box("Body", (0.4, 0.2, 0.1))
    o.location = (1.0, 2.0, 0.5)
    o.rotation_euler = (0, 0, math.pi / 2)          # local -X end face now faces world -Y
    bpy.context.view_layer.update()
    _box("Other", (0.1, 0.1, 0.1))
    r = run("render.contact_sheet", cell_resolution=128, detail_crops=[
        {"name": "end", "object": "Body", "normal": [-1, 0, 0], "oblique": 0},
        {"name": "end_tilt", "object": "Body", "normal": [-1, 0, 0]},
        {"name": "pt", "object": "Body", "point": [0.2, 0.0, 0.0], "size": 0.05, "oblique": 0},
        {"name": "whole", "object": "Body", "view": "top"}])
    c = r["crops"]["detail_end"]
    assert c["faces"] == 1 and max(abs(a - b) for a, b in zip(c["normal_world"], (0, -1, 0))) < 1e-5, c
    pad = 0.2 * 0.02                                 # end face is 0.2 x 0.1 at world y = 2 - 0.2
    for got, want in zip(c["frame_min"] + c["frame_max"], (0.9 - pad, 1.8 - pad, 0.45 - pad, 1.1 + pad, 1.8 + pad, 0.55 + pad)):
        assert abs(got - want) < 1e-5, c
    cam = r["cameras"]["detail_end"]
    m = cam["matrix_world"]
    back = Vector((m[0][2], m[1][2], m[2][2]))       # camera +Z = towards the viewer = face normal
    assert (back - Vector((0, -1, 0))).length < 1e-4, back
    assert m[1][3] < 1.8 and abs(m[0][3] - 1.0) < 1e-4 and abs(m[2][3] - 0.5) < 1e-4
    assert r["metrics"]["coverage"]["detail_end"] > 0.4, "aimed face must fill the crop"
    mt = r["cameras"]["detail_end_tilt"]["matrix_world"]
    bt = Vector((mt[0][2], mt[1][2], mt[2][2]))
    assert abs(math.degrees(bt.angle(Vector((0, -1, 0)))) - math.degrees(0.3)) < 0.5
    cp = r["crops"]["detail_pt"]                     # local +X end -> world (1.0, 2.2, 0.5), normal +Y
    assert max(abs(a - b) for a, b in zip(cp["normal_world"], (0, 1, 0))) < 1e-5, cp
    assert abs(cp["frame_min"][0] - (1.0 - 0.025 - 0.001)) < 1e-5 and abs(cp["frame_max"][1] - (2.2 + 0.025 + 0.001)) < 1e-5
    cw = r["crops"]["detail_whole"]
    assert "normal_world" not in cw and r["cameras"]["detail_whole"]["view"] == "top"
    assert abs(cw["frame_min"][0] - (0.9 - 0.008)) < 1e-5 and abs(cw["frame_max"][1] - (2.2 + 0.008)) < 1e-5
    v = run("render.view", resolution=96, target={"object": "Body", "normal": [0, 0, 1], "oblique": 0})
    assert v["target"]["faces"] == 1 and abs(v["camera"]["matrix_world"][2][2] - 1.0) < 1e-5
    assert v["metrics"]["coverage"] > 0.3
    # failures
    e = run_fail("render.contact_sheet", cell_resolution=128, detail_crops=[
        {"name": "x", "object": "Body", "normal": [1, 1, 1], "normal_tolerance": 0.05}])
    assert e["error"]["code"] == "no_matching_face", e
    e = run_fail("render.contact_sheet", cell_resolution=128, objects=["Other"],
                 detail_crops=[{"name": "x", "object": "Body"}])
    assert e["error"]["code"] == "invalid_params", e
    assert run_fail("render.contact_sheet", cell_resolution=128, detail_crops=[{"name": "x"}])["error"]["code"] == "invalid_params"
    assert run_fail("render.contact_sheet", cell_resolution=128, detail_crops=[
        {"name": "x", "min": [0, 0, 0], "max": [1, 1, 1], "object": "Body"}])["error"]["code"] == "invalid_params"


def test_default_objects_are_the_active_asset():
    _box("Stale", (3.0, 3.0, 3.0))
    bpy.context.scene[ids.ASSET_KEY] = "t_asset"
    _box("Part", (0.2, 0.2, 0.2))
    assert bpy.data.objects["Part"].name in ids.active_asset_collection().all_objects
    r = run("render.view", view="front", resolution=96)
    assert r["objects"] == ["Part"] and abs(r["bounds"]["max"][0] - 0.1) < 1e-5, r["bounds"]
    s = run("render.contact_sheet", cell_resolution=128)
    assert s["objects"] == ["Part"] and abs(s["bounds"]["max"][2] - 0.1) < 1e-5
    both = run("render.view", view="front", resolution=96, objects=["Stale", "Part"])
    assert abs(both["bounds"]["max"][0] - 1.5) < 1e-5
    bpy.data.objects.remove(bpy.data.objects["Part"])
    assert run_fail("render.view", resolution=96)["error"]["code"] == "nothing_to_render"   # empty active asset
    del bpy.context.scene[ids.ASSET_KEY]
    r = run("render.view", view="front", resolution=96)
    assert r["objects"] == ["Stale"]


def _red_fraction(sheet_result):
    """Red-ish share of the object pixels inside the NORMALS/BACKFACE cell of the composed sheet."""
    px = R.read_image(sheet_result["images"][0])
    x, y, w, h = sheet_result["legend"]["NORMALS/BACKFACE (RED=FLIPPED)"]["rect"]
    c = px[y:y + h, x:x + w, :3]
    r, g, b = c[..., 0], c[..., 1], c[..., 2]
    red = (r > 0.3) & (r > 2 * g) & (r > 2 * b)
    blue = (b > 0.3) & (b > 1.3 * r)
    return float(red.sum()) / max(1, int(red.sum() + blue.sum())), float(blue.mean())


def test_contact_sheet_normals_cell_shows_flipped_faces_red():
    from meshforge.core import executor
    o = _mesh_obj()
    env = executor.execute("render.contact_sheet", {"cell_resolution": 256})
    assert env["status"] == "ok", env
    good = env["result"]
    red, blue = _red_fraction(good)
    assert red < 0.005 and blue > 0.1, f"correct cube must be blue without red: red={red} blue={blue}"
    assert good["metrics"]["backface_fraction"] < 0.005 and good["metrics"]["coverage"]["normals"] > 0.05
    assert not any("back-facing" in str(w) for w in env["warnings"]), env["warnings"]
    # flip the +X and -Y faces (both visible in the front-right half of the cell)
    flip = [p for p in o.data.polygons if p.normal.x > 0.9 or p.normal.y < -0.9]
    assert len(flip) == 2
    for p in flip:
        p.flip()
    o.data.update()
    assert sum(1 for p in o.data.polygons if p.center.dot(p.normal) < 0) == 2, "two faces must point inwards"
    state = _state()
    env = executor.execute("render.contact_sheet", {"cell_resolution": 256})
    assert env["status"] == "ok", env
    bad = env["result"]
    red, blue = _red_fraction(bad)
    assert red > 0.2 and blue > 0.1, f"two flipped faces must show as red: red={red} blue={blue}"
    assert bad["metrics"]["backface_fraction"] > 0.2
    assert any("back-facing" in str(w) for w in env["warnings"]), env["warnings"]
    assert _state() == state, "normals cell must not change the user scene"
    assert not any(m.name.startswith(R.TMP_PREFIX) for m in bpy.data.materials)
    # the cell is optional: without it the sheet is the classic 3 x 3
    off = run("render.contact_sheet", cell_resolution=128, include_normals_cell=False)
    assert off["grid"]["cols"] == 3 and off["grid"]["cells"] == 9 and "normals" not in off["views"]
    assert off["metrics"]["backface_fraction"] is None
    # single view with the same shading; Workbench cannot colour back faces -> explicit error
    v = R.read_image(run("render.view", view="three_quarter", shading="backface", resolution=160)["images"][0])
    assert ((v[..., 0] > 0.3) & (v[..., 0] > 2 * v[..., 1]) & (v[..., 3] > 0.9)).mean() > 0.05
    assert run_fail("render.view", shading="backface", engine="workbench", resolution=96)["error"]["code"] == "unsupported_engine"
    # explicit workbench sheet still gets a working normals cell (rendered with EEVEE/Cycles)
    wb = run("render.contact_sheet", cell_resolution=128, engine="workbench")
    assert wb["engine"] == "BLENDER_WORKBENCH" and wb["metrics"]["backface_fraction"] > 0.2
