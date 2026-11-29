"""material.*: presets, procedural layers (verified by rendering), assignment selectors, texture generation."""
import os
import struct

import bmesh
import bpy
import numpy as np

from helpers import approx, run, run_fail
from meshforge.core import ids
from meshforge.ops import materials as M
from meshforge.ops import render as R


def _cube(name="Cube", size=1.0, loc=(0, 0, 0), bevel=0.0):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bm.loops.layers.uv.new("UVMap")
    bmesh.ops.create_cube(bm, size=size, calc_uvs=True)
    if bevel:
        bmesh.ops.bevel(bm, geom=bm.edges[:] + bm.verts[:], offset=bevel, segments=2, affect="EDGES")
    bm.to_mesh(me)
    bm.free()
    o = ids.new_object(name, me)
    o.location = loc
    bpy.context.view_layer.update()
    return o


def _png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", head[16:24])


def _render(objects, engine="eevee", view="three_quarter", res=160, **kw):
    r = run("render.view", objects=objects, shading="material", view=view, resolution=res, engine=engine,
            samples=8, background=[0.0, 0.0, 1.0], **kw)
    px = R.read_image(r["images"][0])[..., :3]
    mask = ~((px[..., 2] > 0.9) & (px[..., 0] < 0.1) & (px[..., 1] < 0.1))      # everything that is not pure blue
    return px, mask


def test_every_preset_builds_valid_principled_tree_and_renders():
    names = []
    for i, preset in enumerate(sorted(M.PRESETS)):
        r = run("material.create", name=f"P_{preset}", preset=preset)
        mat = bpy.data.materials[f"P_{preset}"]
        nt = mat.node_tree
        bsdf = M.principled(mat)
        out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
        assert bsdf is not None and out.inputs["Surface"].links[0].from_node == bsdf, preset
        assert all(l.is_valid for l in nt.links), preset
        assert r["material"] == f"P_{preset}" and r["created"] is True and r["replaced"] is False
        assert r["preset"] == preset and r["values"]["preset"] == preset and mat[M.PRESET_KEY] == preset
        for sock, val in M.PRESETS[preset].items():
            if sock == "detail" or bsdf.inputs[sock].is_linked:
                continue
            got = bsdf.inputs[sock].default_value
            approx(list(got)[:3] if hasattr(got, "__len__") else got, list(val) if isinstance(val, tuple) else val, 1e-5)
        o = _cube(f"C_{preset}", 0.8, loc=(i % 5, 0, i // 5))
        run("material.assign", object=o.name, material=mat.name)
        names.append(o.name)
    assert len(names) == 13
    for engine in ("eevee", "cycles"):          # shader trees must actually compile and shade in both engines
        px, mask = _render(names, engine, view="front", res=320)
        assert 0.25 < mask.mean() < 0.6, (engine, mask.mean())
        assert not ((px[..., 0] > 0.9) & (px[..., 1] < 0.1) & (px[..., 2] > 0.9))[mask].mean() > 0.01, "magenta = shader error"
    # emissive preset is bright cyan, rubber is dark
    e = _render(["C_emissive"], view="front", res=64)[0][20:44, 20:44].reshape(-1, 3).mean(0)
    rb = _render(["C_rubber"], view="front", res=64)[0][20:44, 20:44].reshape(-1, 3).mean(0)
    assert e[1] > 0.9 and e[2] > 0.9 and e[0] < e[1], e
    assert rb.max() < 0.25, rb
    lst = run("material.list", only_meshforge=True)
    assert lst["count"] == 13 and set(lst["presets"]) == set(M.PRESETS)


def test_overrides_replace_and_invalid_inputs():
    r = run("material.create", name="Hull", preset="painted_metal", base_color=[0.1, 0.3, 0.2], roughness=0.7,
            metallic=0.25, emission_color=[1, 0, 0], emission_strength=2.5, detail=False)
    bsdf = M.principled(bpy.data.materials["Hull"])
    approx(list(bsdf.inputs["Base Color"].default_value), [0.1, 0.3, 0.2, 1.0], 1e-6)
    approx(bsdf.inputs["Roughness"].default_value, 0.7, 1e-6)
    approx(bsdf.inputs["Metallic"].default_value, 0.25, 1e-6)
    approx(bsdf.inputs["Emission Strength"].default_value, 2.5, 1e-6)
    assert r["material"] == "Hull" and r["created"] is True and r["preset"] == "painted_metal"
    assert r["values"]["base_color"] == [0.1, 0.3, 0.2, 1.0] and r["values"]["roughness"] == 0.7
    assert len(bpy.data.materials["Hull"].node_tree.nodes) == 2, "detail=False -> only BSDF + output"
    n_mats = len(bpy.data.materials)
    assert run_fail("material.create", name="X", preset="unobtainium")["status"] == "invalid"
    assert run_fail("material.create", name="X", preset="glass", roughness=1.5)["status"] == "invalid"
    assert run_fail("material.create", name="X", preset="glass", base_color=[1, 0])["status"] == "invalid"
    assert run_fail("material.create", name="Hull", preset="glass")["error"]["code"] == "already_exists"
    assert run_fail("material.create", name="X", preset="glass",
                    layers=[{"type": "decal", "pattern": "image", "image": "C:/Windows/win.ini"}])["error"]["code"] == "path_not_allowed"
    assert run_fail("material.add_layer", material="Nope", layer={"type": "dirt"})["error"]["code"] == "not_found"
    assert len(bpy.data.materials) == n_mats and "X" not in bpy.data.materials
    approx(bsdf.inputs["Roughness"].default_value, 0.7, 1e-6)
    r2 = run("material.create", name="Hull", preset="glass", replace=True)
    assert r2 == {**r2, "material": "Hull", "created": False, "replaced": True, "preset": "glass"}
    r3 = run("material.create", name="Fresh", preset="glass", replace=True)     # replace=true but nothing to replace
    assert r3["created"] is True and r3["replaced"] is False
    bpy.data.materials.remove(bpy.data.materials["Fresh"])
    assert len(bpy.data.materials) == n_mats
    approx(M.principled(bpy.data.materials["Hull"]).inputs["Transmission Weight"].default_value, 1.0, 1e-6)


def test_edge_wear_and_dirt_masks_work_in_eevee_and_cycles():
    o = _cube("Part", 1.0, bevel=0.04)
    run("material.create", name="Plain", preset="plastic_matte", base_color=[0.6, 0.02, 0.02], detail=False)
    r = run("material.create", name="Worn", preset="plastic_matte", base_color=[0.6, 0.02, 0.02], detail=False,
            layers=[{"type": "edge_wear", "color": [0.9, 0.9, 0.9], "metallic": 0.0, "roughness": 0.6, "amount": 0.8,
                     "width": 0.05}])
    assert r["layers"][0]["type"] == "edge_wear" and r["values"]["base_color"] == "linked"
    assert "MF_EdgeWearMask.v1" in bpy.data.node_groups
    for engine in ("eevee", "cycles"):
        run("material.assign", object="Part", material="Plain")
        a, mask = _render(["Part"], engine)
        run("material.assign", object="Part", material="Worn")
        b, _ = _render(["Part"], engine)
        whitish = lambda px: ((px[..., 1] > 0.35) & (px[..., 2] > 0.35))[mask].mean()   # noqa: E731
        wa, wb = whitish(a), whitish(b)
        assert wa < 0.01, (engine, wa)
        assert 0.02 < wb < 0.6, f"{engine}: edge wear should whiten edges only, got fraction {wb}"
        # worn pixels concentrate near the silhouette/edges, not in the middle of the big faces
        ys, xs = np.where(mask)
        cy, cx = int(ys.mean()), int(xs.mean())
        centre = b[cy + 15:cy + 35, cx - 30:cx - 10]           # inside the left front face
        assert ((centre[..., 1] > 0.35) & (centre[..., 2] > 0.35)).mean() < 0.05, engine
    # dirt in a concave corner: floor + wall
    me = bpy.data.meshes.new("Corner")
    bm = bmesh.new()
    v = [bm.verts.new(c) for c in ((-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0), (1, 1, 1.5), (-1, 1, 1.5))]
    bm.faces.new(v[:4])
    bm.faces.new((v[3], v[2], v[4], v[5]))
    bm.to_mesh(me)
    bm.free()
    ids.new_object("Corner", me)
    run("material.create", name="Dirty", preset="plastic_matte", base_color=[0.8, 0.8, 0.8], detail=False,
        layers=[{"type": "dirt", "color": [0.0, 0.0, 0.0], "amount": 0.9, "width": 0.6}])
    run("material.assign", object="Corner", material="Dirty")
    for engine in ("eevee", "cycles"):
        px, mask = _render(["Corner"], engine, view="custom", azimuth=0.0, elevation=0.6, res=128)
        lum = px.mean(axis=2)
        ys, xs = np.where(mask)
        rows = [lum[y][mask[y]].mean() for y in range(ys.min() + 2, ys.max() - 2)]
        assert min(rows) < 0.6 * max(rows), f"{engine}: cavity should be darker than open areas ({min(rows)}, {max(rows)})"


def test_scratches_and_decals():
    _cube("Part", 1.0)
    run("material.create", name="Base", preset="plastic_matte", base_color=[0.02, 0.3, 0.02], detail=False)
    run("material.create", name="Haz", preset="plastic_matte", base_color=[0.02, 0.3, 0.02], detail=False,
        layers=[{"type": "decal", "pattern": "hazard", "scale": 4.0, "roughness": 0.6,
                 "region_min": [-1, -1, -0.25], "region_max": [1, 1, 0.25]}])
    run("material.assign", object="Part", material="Haz")
    px, mask = _render(["Part"], view="front", res=200)
    yellow = (px[..., 0] > 0.6) & (px[..., 1] > 0.5) & (px[..., 2] < 0.35)
    black = px.max(axis=2) < 0.3
    green = (px[..., 1] > px[..., 0] * 2) & (px[..., 1] > 0.15)
    band = slice(100 - 20, 100 + 20)            # region z in [-0.25, 0.25] -> middle rows of the face
    assert yellow[band][mask[band]].mean() > 0.25 and black[band][mask[band]].mean() > 0.25, "hazard stripes in region"
    assert green[20:55][mask[20:55]].mean() > 0.9 and yellow[20:55].mean() < 0.01, "outside the region: base colour"
    # stripes are diagonal: the yellow/black pattern changes along a row AND along a column inside the band
    assert np.abs(np.diff(yellow[100, 30:170].astype(int))).sum() >= 3
    assert (yellow[85, 30:170] != yellow[115, 30:170]).mean() > 0.1, "stripes must be diagonal (shift with height)"
    # scratches: thin bright marks covering a small fraction
    r = run("material.add_layer", material="Base", layer={"type": "scratches", "color": [1, 1, 1], "amount": 0.8,
                                                         "scale": 3.0, "bump": 0.0})
    assert r["material"]["layers"] == ["scratches"] and "MF_ScratchMask.v1" in bpy.data.node_groups
    run("material.assign", object="Part", material="Base")
    px, mask = _render(["Part"], view="front", res=256)
    bright = (px.min(axis=2) > 0.4)[mask].mean()
    assert 0.003 < bright < 0.35, f"scratch coverage {bright}"
    # image decal from a generated texture
    tex = run("material.texture_generate", name="decal_src", resolution=256, maps=["base_color"],
              base_color=[1.0, 0.0, 1.0], color_variation=0.0)
    run("material.create", name="Img", preset="plastic_matte", base_color=[0.02, 0.3, 0.02], detail=False,
        layers=[{"type": "decal", "pattern": "image", "image": tex["textures"]["base_color"]["path"], "coords": "uv"}])
    d = run("material.describe", material="Img")
    assert any(n["type"] == "ShaderNodeTexImage" for n in d["nodes"]) and not d["gltf_friendly"]
    run("material.assign", object="Part", material="Img")
    px, mask = _render(["Part"], view="front", res=64)
    c = px[20:44, 20:44].reshape(-1, 3).mean(0)
    assert c[0] > 0.3 and c[2] > 0.3 and c[1] < 0.5 * c[0], f"image decal (magenta) should cover the face: {c}"


def test_assign_selectors_and_protection():
    o = _cube("Box", 2.0)
    for n, col in (("A", [1, 0, 0]), ("B", [0, 1, 0]), ("C", [0, 0, 1])):
        run("material.create", name=n, preset="plastic_matte", base_color=col)
    rev = ids.describe(o)["revision"]
    r = run("material.assign", object="Box", material="A")
    assert r["metrics"] == {"faces_assigned": 6, "faces_total": 6, "slot": 0}
    assert [m.name for m in o.data.materials] == ["A"] and r["objects"][0]["revision"] > rev
    r = run("material.assign", object="Box", material="B", selector={"mode": "normal", "normal": [0, 0, 1], "angle": 0.2})
    assert r["metrics"]["faces_assigned"] == 1 and r["metrics"]["slot"] == 1
    top_i = [p.index for p in o.data.polygons if p.normal.z > 0.9][0]
    mi = lambda: bpy.data.objects["Box"].data.polygons[top_i].material_index  # never hold RNA refs across ops
    assert mi() == 1 and sum(p.material_index == 1 for p in o.data.polygons) == 1
    r = run("material.assign", object="Box", material="C", selector={"mode": "bbox", "min": [0.9, -2, -2], "max": [1.1, 2, 2]})
    assert r["metrics"]["faces_assigned"] == 1
    assert [p.material_index for p in o.data.polygons if p.normal.x > 0.9] == [2]
    r = run("material.assign", object="Box", material="C", selector={"mode": "material_index", "material_index": 1})
    assert r["metrics"]["faces_assigned"] == 1 and mi() == 2
    # world-space normal selector follows the object rotation
    o.rotation_euler = (0, 1.5707963, 0)            # local +Z now points to world +X
    bpy.context.view_layer.update()
    r = run("material.assign", object="Box", material="A",
            selector={"mode": "normal", "normal": [1, 0, 0], "angle": 0.2, "space": "world"})
    assert r["metrics"]["faces_assigned"] == 1, r
    assert mi() == 0
    idx = [p.material_index for p in o.data.polygons]
    f = run_fail("material.assign", object="Box", material="B", selector={"mode": "bbox", "min": [5, 5, 5], "max": [6, 6, 6]})
    assert f["error"]["code"] == "empty_selection"
    assert run_fail("material.assign", object="Box", material="Missing")["error"]["code"] == "not_found"
    assert run_fail("material.assign", object="Box", material="A", selector={"mode": "sphere"})["status"] == "invalid"
    o = bpy.data.objects["Box"]          # failed operations roll the managed collection back (new datablocks)
    assert [p.material_index for p in o.data.polygons] == idx and [m.name for m in o.data.materials] == ["A", "B", "C"]
    user = bpy.data.objects.new("UserObj", o.data.copy())
    bpy.context.scene.collection.objects.link(user)
    assert run_fail("material.assign", object="UserObj", material="B")["error"]["code"] == "not_managed"
    assert [m.name for m in user.data.materials] == ["A", "B", "C"]


def test_describe_reports_tree():
    run("material.create", name="D", preset="concrete", layers=[{"type": "dirt"}, {"type": "edge_wear"}])
    d = run("material.describe", material="D")
    assert d["material"]["preset"] == "concrete" and d["material"]["layers"] == ["dirt", "edge_wear"]
    types = [n["type"] for n in d["nodes"]]
    assert "ShaderNodeBsdfPrincipled" in types and "ShaderNodeOutputMaterial" in types
    assert {n.get("group") for n in d["nodes"] if n["type"] == "ShaderNodeGroup"} == {"MF_DirtMask.v1", "MF_EdgeWearMask.v1"}
    assert d["node_count"] == len(bpy.data.materials["D"].node_tree.nodes)
    assert d["link_count"] == len(bpy.data.materials["D"].node_tree.links) > 10
    assert "linked_from" in d["principled_inputs"]["Base Color"] and "linked_from" in d["principled_inputs"]["Normal"]
    assert d["gltf_friendly"] is False and any("Base Color" in i for i in d["gltf_issues"])
    assert run_fail("material.describe", material="Nope")["error"]["code"] == "not_found"


def test_texture_generate_files_colorspaces_determinism():
    kw = dict(name="conc", pattern="concrete", resolution=256, seed=7, base_color=[0.4, 0.4, 0.38],
              maps=["base_color", "roughness", "metallic", "normal", "height"], metallic=0.25)
    r = run("material.texture_generate", material="ConcTex", **kw)
    expect = {"base_color": "sRGB", "roughness": "Non-Color", "metallic": "Non-Color", "normal": "Non-Color",
              "height": "Non-Color"}
    data = {}
    for kind, cs in expect.items():
        t = r["textures"][kind]
        assert os.path.isfile(t["path"]) and _png_size(t["path"]) == (256, 256), kind
        img = bpy.data.images[t["image"]]
        assert img.colorspace_settings.name == cs == t["colorspace"] and tuple(img.size) == (256, 256), kind
        data[kind] = R.read_image(t["path"])[..., :3]
    for kind in ("base_color", "roughness", "normal", "height"):
        assert data[kind].std() > 0.01, f"{kind} must not be constant"
    approx(float(data["metallic"].mean()), 0.25, 0.01)
    assert data["metallic"].std() < 1e-6
    # base colour is stored sRGB-encoded: linear 0.4 -> ~0.665
    assert 0.55 < data["base_color"][..., 0].mean() < 0.75, data["base_color"][..., 0].mean()
    n = data["normal"] * 2.0 - 1.0
    assert abs(np.linalg.norm(n, axis=2).mean() - 1.0) < 0.02, "normal map must hold unit vectors"
    assert n[..., 2].min() > 0.0 and abs(n[..., 0].mean()) < 0.02 and abs(n[..., 1].mean()) < 0.02
    # normal map agrees with the height gradient (+X slope up -> normal leans -X)
    h = data["height"][..., 0]
    dx = np.roll(h, -1, 1) - np.roll(h, 1, 1)
    dy = np.roll(h, 1, 0) - np.roll(h, -1, 0)
    assert np.corrcoef(dx.ravel(), n[..., 0].ravel())[0, 1] < -0.8
    assert np.corrcoef(dy.ravel(), n[..., 1].ravel())[0, 1] < -0.8
    # tileable: the wrap-around seam is as smooth as any interior column
    seam = np.abs(h[:, 0] - h[:, -1]).mean()
    inner = np.abs(np.diff(h, axis=1)).mean()
    assert seam < 3 * inner + 1e-3, (seam, inner)
    # material is wired from image textures directly (export friendly)
    mat = bpy.data.materials["ConcTex"]
    bsdf = M.principled(mat)
    assert r["gltf_friendly"] is True
    for sock in ("Base Color", "Roughness", "Metallic"):
        assert bsdf.inputs[sock].links[0].from_node.type == "TEX_IMAGE", sock
    nm = bsdf.inputs["Normal"].links[0].from_node
    assert nm.type == "NORMAL_MAP" and nm.inputs["Color"].links[0].from_node.image.colorspace_settings.name == "Non-Color"
    assert bsdf.inputs["Base Color"].links[0].from_node.image.colorspace_settings.name == "sRGB"
    # deterministic for the same seed, different for another
    first = {k: open(r["textures"][k]["path"], "rb").read() for k in expect}
    r2 = run("material.texture_generate", **kw)
    assert all(open(r2["textures"][k]["path"], "rb").read() == first[k] for k in expect)
    r3 = run("material.texture_generate", **{**kw, "seed": 8})
    assert open(r3["textures"]["height"]["path"], "rb").read() != first["height"]
    for pattern in M.PATTERNS:
        rp = run("material.texture_generate", name=f"t_{pattern}", pattern=pattern, resolution=256, color2=[0.1, 0.05, 0.02])
        assert set(rp["textures"]) == {"base_color", "roughness", "normal"}
        assert rp["metrics"]["normal"]["std"] > 0.005 and rp["metrics"]["base_color"]["std"] > 0.005, (pattern, rp["metrics"])
    n_img = len(bpy.data.images)
    assert run_fail("material.texture_generate", name="bad", resolution=300)["status"] == "invalid"
    assert run_fail("material.texture_generate", name="bad", resolution=0)["status"] == "invalid"
    assert run_fail("material.texture_generate", name="../bad")["status"] == "invalid"
    assert run_fail("material.texture_generate", name="bad", asset_dir="C:/Windows/Temp/mf")["error"]["code"] == "path_not_allowed"
    assert len(bpy.data.images) == n_img


def test_hazard_decal_with_one_colour_still_shows_stripes():
    """Backlog #19: a hazard decal given only a dark `color` used to render solid (default color2 was also black)."""
    same = lambda a, b: all(abs(x - y) < 1e-6 for x, y in zip(a, b))     # noqa: E731
    assert M.hazard_colors() == (M.HAZARD_YELLOW, M.HAZARD_BLACK)
    assert M.hazard_colors([0.9, 0.9, 0.9]) == ((0.9, 0.9, 0.9), M.HAZARD_BLACK)
    assert M.hazard_colors([0.01, 0.01, 0.01]) == ((0.01, 0.01, 0.01), M.HAZARD_YELLOW)
    assert M.hazard_colors(None, [0.8, 0.1, 0.1]) == (M.HAZARD_BLACK, (0.8, 0.1, 0.1))
    assert M.hazard_colors([0, 0, 0], [0, 0, 1]) == ((0, 0, 0), (0, 0, 1))     # explicit pair is never changed
    _cube("Part", 1.0)
    run("material.create", name="HazBase", preset="plastic_matte", base_color=[0.02, 0.3, 0.02], detail=False)
    r = run("material.add_layer", material="HazBase",
            layer={"type": "decal", "pattern": "hazard", "color": [0.01, 0.01, 0.01], "scale": 4.0, "roughness": 0.6})
    c1, c2 = r["layer"]["colors"]
    assert same(c1, [0.01, 0.01, 0.01]) and same(c2, M.HAZARD_YELLOW), r["layer"]
    run("material.assign", object="Part", material="HazBase")
    px, mask = _render(["Part"], view="front", res=200)
    yellow = ((px[..., 0] > 0.6) & (px[..., 1] > 0.5) & (px[..., 2] < 0.35))[mask].mean()
    black = (px.max(axis=2) < 0.3)[mask].mean()
    assert yellow > 0.25 and black > 0.25, f"expected two-colour stripes, got yellow={yellow:.2f} black={black:.2f}"


# ------------------------------------------------------------------ backlog #61 (B08)
def _mirror_face_stats(preset, engine, **over):
    """Render a cube whose front face mirrors the review KEY light straight into the camera (worst case for a
    flat glossy face) and return (blown fraction of object pixels, sRGB mean of the centre of that face)."""
    from mathutils import Vector
    o = bpy.data.objects.get("MirrorBox") or _cube("MirrorBox", 1.0)
    fwd, up, right = Vector((0, 1, 0)), Vector((0, 0, 1)), Vector((1, 0, 0))     # 'front' view camera frame
    to_light = -(fwd * 0.75 - up * 0.65 + right * 0.55).normalized()             # key light of render._Stage
    half = (to_light - fwd).normalized()
    o.rotation_mode = "QUATERNION"
    o.rotation_quaternion = Vector((0, -1, 0)).rotation_difference(half)
    bpy.context.view_layer.update()
    run("material.create", name="MirrorMat", preset=preset, replace=True, **over)
    run("material.assign", object=o.name, material="MirrorMat")
    px, mask = _render([o.name], engine, view="front", res=200, )
    obj = px[mask]
    return float((obj.min(axis=1) > 0.97).mean()), float(px[90:110, 90:110].mean())


def test_bare_metal_flat_face_facing_the_key_light_is_not_blown_out():
    from meshforge.ops import render as RR
    import inspect
    assert "fwd * 0.75 - up * 0.65 + right * 0.55" in inspect.getsource(RR), "key light changed: update the test"
    p = M.PRESETS["bare_metal"]
    assert p["Metallic"] == 1.0 and 0.55 <= p["Roughness"] <= 0.75 and max(p["Base Color"]) <= 0.56
    for engine in ("eevee", "cycles"):
        blown, face = _mirror_face_stats("bare_metal", engine)
        assert blown < 0.02, (engine, blown)                 # B08: ~60 % of the object pixels were pure white
        assert 0.6 < face < 0.96, (engine, face)             # still a bright metallic highlight, with headroom
        # the test really hits the specular peak: the old preset values clip the whole face
        old_blown, old_face = _mirror_face_stats("bare_metal", engine, roughness=0.32, base_color=[0.56, 0.57, 0.58])
        assert old_blown > 0.4 and old_face > 0.99, (engine, old_blown, old_face)
    # away from the highlight it still reads as mid-grey metal, not as white or black
    o = bpy.data.objects["MirrorBox"]
    o.rotation_quaternion = (1, 0, 0, 0)
    bpy.context.view_layer.update()
    run("material.create", name="MirrorMat", preset="bare_metal", replace=True)
    px, mask = _render([o.name], "eevee", view="three_quarter", res=160)
    obj = px[mask]
    assert 0.2 < float(obj.mean()) < 0.6 and float((obj.min(axis=1) > 0.97).mean()) < 0.01, float(obj.mean())
    bsdf = M.principled(bpy.data.materials["MirrorMat"])
    assert bsdf.inputs["Metallic"].default_value == 1.0 and bsdf.inputs["Roughness"].is_linked   # detail noise kept
