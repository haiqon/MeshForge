"""baking.*: real Cycles CPU bakes (low samples), emission-pass trick, node restoration, glTF-friendly result."""
import json
import math
import os
import struct

import bmesh
import bpy
import numpy as np

from helpers import approx, run, run_fail
from meshforge.core import ids
from meshforge.ops import materials as M
from meshforge.ops import render as R


def _atlas_uv(bm):
    """Non-overlapping UVs: every face gets its own cell of a square grid (planar projection in the face plane)."""
    uv = bm.loops.layers.uv.verify()
    n = math.ceil(math.sqrt(len(bm.faces)))
    for i, f in enumerate(bm.faces):
        nrm = f.normal
        t = (f.loops[1].vert.co - f.loops[0].vert.co).normalized()
        b = nrm.cross(t)
        pts = [((l.vert.co - f.loops[0].vert.co).dot(t), (l.vert.co - f.loops[0].vert.co).dot(b)) for l in f.loops]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        w, h = max(max(xs) - min(xs), 1e-9), max(max(ys) - min(ys), 1e-9)
        s = 0.8 / max(w, h)
        for l, (x, y) in zip(f.loops, pts):
            l[uv].uv = (((i % n) + 0.1 + (x - min(xs)) * s) / n, ((i // n) + 0.1 + (y - min(ys)) * s) / n)


def _part(name="Part", pillar=True, smooth=True, uv=True, cuts=0):
    """Bevelled 1 m cube (optionally with a pillar standing on it: gives contact AO)."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.bevel(bm, geom=bm.edges[:] + bm.verts[:], offset=0.08, segments=3, affect="EDGES", profile=0.5)
    if cuts:
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=cuts, use_grid_fill=True)
    if pillar:
        r = bmesh.ops.create_cube(bm, size=0.3)
        bmesh.ops.translate(bm, verts=r["verts"], vec=(0, 0, 0.65))
    if uv:
        _atlas_uv(bm)
    for f in bm.faces:
        f.smooth = smooth
    bm.to_mesh(me)
    bm.free()
    return ids.new_object(name, me)


def _png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", head[16:24])


def _tree_signature(mat):
    nt = mat.node_tree
    return (sorted((n.name, n.bl_idname) for n in nt.nodes),
            sorted((l.from_node.name, l.from_socket.identifier, l.to_node.name, l.to_socket.identifier) for l in nt.links),
            nt.nodes.active.name if nt.nodes.active else None)


def test_bake_normal_ao_roughness_on_bevelled_cube():
    o = _part()
    # self-bake of a tangent normal map is only non-flat when the material perturbs the normal: concrete has bump
    run("material.create", name="Paint", preset="concrete", bump_strength=2.0,
        layers=[{"type": "edge_wear", "amount": 0.7, "width": 0.06, "roughness": 0.15}])
    run("material.assign", object="Part", material="Paint")
    o = bpy.data.objects["Part"]
    sig = _tree_signature(bpy.data.materials["Paint"])
    sc = bpy.context.scene
    state = (sc.render.engine, len(bpy.data.scenes), sorted(c.name for c in o.users_collection))
    r = run("baking.bake_maps", object="Part", maps=["normal", "ao", "roughness"], resolution=128, margin=2, samples=8)
    o = bpy.data.objects["Part"]
    assert r["device"]["device"] == "CPU" and r["samples"] == 8 and r["uv_layer"] == o.data.uv_layers.active.name
    data = {}
    for kind in ("normal", "ao", "roughness"):
        m = r["maps"][kind]
        assert os.path.isfile(m["path"]) and _png_size(m["path"]) == (128, 128), kind
        img = bpy.data.images[m["image"]]
        assert img.colorspace_settings.name == "Non-Color" == m["colorspace"] and tuple(img.size) == (128, 128)
        data[kind] = R.read_image(m["path"])[..., :3]
        assert m["std"] > 0.01, f"{kind} is constant"
    baked = data["roughness"][..., 0] > 0.05                       # texels covered by islands (+margin)
    assert 0.3 < baked.mean() < 0.95, baked.mean()
    n = data["normal"][baked] * 2 - 1
    assert n[:, 2].mean() > 0.7 and abs(np.linalg.norm(n, axis=1).mean() - 1) < 0.05, "tangent-space normals"
    assert n[:, :2].std() > 0.01, "procedural bump must be baked into the tangent normals"
    ao = data["ao"][baked][:, 0]
    assert (ao > 0.9).mean() > 0.2 and (ao < 0.7).mean() > 0.01, "AO: open faces bright, pillar contact dark"
    rough = data["roughness"][baked][:, 0]
    assert 0.1 < rough.min() < 0.25 and 0.75 < rough.max() <= 1.0, (rough.min(), rough.max())   # wear 0.15 .. concrete ~0.88
    # nothing temporary left behind
    assert _tree_signature(bpy.data.materials["Paint"]) == sig, "material node tree must be restored"
    assert (sc.render.engine, len(bpy.data.scenes), sorted(c.name for c in o.users_collection)) == state
    assert not [m.name for m in bpy.data.materials if m.name.startswith("MF_tmp")]
    assert json.loads(o["mf_baked_maps"])["maps"].keys() == {"normal", "ao", "roughness"}


def test_emit_trick_values_and_colorspaces():
    _part(pillar=False)
    run("material.create", name="Metal", preset="bare_metal", base_color=[0.5, 0.2, 0.05], roughness=0.3, detail=False)
    run("material.create", name="Glow", preset="emissive", emission_color=[0.0, 1.0, 0.0], emission_strength=1.0)
    run("material.assign", object="Part", material="Metal")
    run("material.assign", object="Part", material="Glow", selector={"mode": "normal", "normal": [0, 0, 1], "angle": 0.1})
    sigs = {n: _tree_signature(bpy.data.materials[n]) for n in ("Metal", "Glow")}
    r = run("baking.bake_maps", object="Part", maps=["base_color", "roughness", "metallic", "emission"],
            resolution=64, margin=1, samples=2, prefix="emit")
    cs = {k: v["colorspace"] for k, v in r["maps"].items()}
    assert cs == {"base_color": "sRGB", "roughness": "Non-Color", "metallic": "Non-Color", "emission": "sRGB"}, cs
    px = {k: R.read_image(v["path"])[..., :3].reshape(-1, 3) for k, v in r["maps"].items()}
    assert os.path.basename(r["maps"]["metallic"]["path"]) == "emit_metallic.png"
    # metallic surface: a plain DIFFUSE bake would be black; the emission route keeps the real base colour (sRGB file)
    srgb = lambda v: 1.055 * v ** (1 / 2.4) - 0.055  # noqa: E731
    metal = px["metallic"][:, 0] > 0.9
    assert 0.3 < metal.mean() < 0.95
    approx([float(v) for v in np.median(px["base_color"][metal], axis=0)], [srgb(0.5), srgb(0.2), srgb(0.05)], 0.02)
    approx(float(np.median(px["roughness"][metal][:, 0])), 0.3, 0.01)
    glow = (px["emission"][:, 1] > 0.9) & (px["emission"][:, 0] < 0.1)
    assert 0.01 < glow.mean() < 0.3, "top face emits green"
    assert px["metallic"][glow][:, 0].max() < 0.05, "emissive preset is non-metallic"
    assert px["emission"][metal].max() < 0.02
    assert {n: _tree_signature(bpy.data.materials[n]) for n in ("Metal", "Glow")} == sigs
    for n in ("Metal", "Glow"):
        mat = bpy.data.materials[n]
        out = next(x for x in mat.node_tree.nodes if x.type == "OUTPUT_MATERIAL")
        assert out.inputs["Surface"].links[0].from_node.type == "BSDF_PRINCIPLED", "surface link must be restored"


def test_baked_material_is_export_friendly_glb():
    _part()
    run("material.create", name="Paint", preset="painted_metal", layers=[{"type": "edge_wear"}, {"type": "dirt"}])
    run("material.assign", object="Part", material="Paint")
    assert run("material.describe", material="Paint")["gltf_friendly"] is False
    b = run("baking.bake_maps", object="Part", maps=["base_color", "roughness", "metallic", "normal", "ao"],
            resolution=64, samples=2)
    r = run("baking.make_baked_material", object="Part")
    o = bpy.data.objects["Part"]
    assert r["gltf_friendly"] is True and r["gltf_issues"] == [] and r["assigned"]
    assert [m.name for m in o.data.materials] == ["Part_baked"] and {p.material_index for p in o.data.polygons} == {0}
    mat = bpy.data.materials["Part_baked"]
    bsdf = M.principled(mat)
    for sock, kind, cs in (("Base Color", "base_color", "sRGB"), ("Roughness", "roughness", "Non-Color"),
                           ("Metallic", "metallic", "Non-Color")):
        node = bsdf.inputs[sock].links[0].from_node
        assert node.type == "TEX_IMAGE" and node.image.colorspace_settings.name == cs, sock
        assert os.path.normcase(bpy.path.abspath(node.image.filepath)) == os.path.normcase(b["maps"][kind]["path"])
    nm = bsdf.inputs["Normal"].links[0].from_node
    assert nm.type == "NORMAL_MAP" and nm.inputs["Color"].links[0].from_node.type == "TEX_IMAGE"
    occ = [n for n in mat.node_tree.nodes if n.type == "GROUP" and n.node_tree.name == "glTF Material Output"]
    assert occ and occ[0].inputs["Occlusion"].links[0].from_node.image.name.endswith("_ao")
    assert run("material.describe", material="Part_baked")["gltf_friendly"] is True
    # real export: the GLB must reference the textures
    glb = os.path.join(os.path.dirname(b["maps"]["normal"]["path"]), "part.glb")
    for ob in bpy.context.scene.objects:
        ob.select_set(ob == o)
    res = bpy.ops.export_scene.gltf(filepath=glb, export_format="GLB", use_selection=True)
    assert "FINISHED" in res and os.path.getsize(glb) > 2000
    with open(glb, "rb") as f:
        magic, _ver, _total = struct.unpack("<4sII", f.read(12))
        clen, ctype = struct.unpack("<I4s", f.read(8))
        doc = json.loads(f.read(clen))
    assert magic == b"glTF" and ctype == b"JSON"
    gm = doc["materials"][0]
    pbr = gm["pbrMetallicRoughness"]
    assert "baseColorTexture" in pbr and "metallicRoughnessTexture" in pbr, pbr
    assert "normalTexture" in gm and "occlusionTexture" in gm, gm.keys()
    assert len(doc["images"]) >= 3 and len(doc["textures"]) >= 3
    # explicit maps + no assignment
    r2 = run("baking.make_baked_material", object="Part", name="OnlyColor", assign=False,
             maps={"base_color": b["maps"]["base_color"]["path"]})
    assert r2["material"]["name"] == "OnlyColor" and [m.name for m in bpy.data.objects["Part"].data.materials] == ["Part_baked"]


def test_selected_to_active_high_to_low():
    low = _part("Low", pillar=False, smooth=False)
    high = _part("High", pillar=False, smooth=True, uv=False, cuts=2)
    for v in high.data.vertices:                       # bumps that exist only on the high-poly source
        v.co += v.normal * 0.015 * math.sin(v.co.x * 40) * math.cos(v.co.z * 40)
    run("material.create", name="HiMat", preset="bare_metal", base_color=[0.1, 0.6, 0.9], roughness=0.77, detail=False)
    run("material.assign", object="High", material="HiMat")
    flat = run("baking.bake_maps", object="Low", maps=["normal"], resolution=96, samples=2, prefix="flat")
    assert flat["selected_to_active"] is False
    r = run("baking.bake_maps", object="Low", source=["High"], maps=["normal", "roughness", "base_color"],
            resolution=96, samples=2, cage_extrusion=0.05, prefix="s2a")
    assert r["selected_to_active"] is True
    a = R.read_image(flat["maps"]["normal"]["path"])[..., :3]
    b = R.read_image(r["maps"]["normal"]["path"])[..., :3]
    cover = b.sum(axis=2) > 0.05
    assert cover.mean() > 0.3
    inner_flat = a[cover][:, :2].std()
    inner_s2a = b[cover][:, :2].std()
    assert inner_s2a > inner_flat + 0.02, f"high-poly detail must appear in the normal map ({inner_flat} -> {inner_s2a})"
    rough = R.read_image(r["maps"]["roughness"]["path"])[..., 0][cover]
    approx(float(np.median(rough)), 0.77, 0.01)          # roughness comes from the SOURCE material
    col = R.read_image(r["maps"]["base_color"]["path"])[..., :3][cover]
    assert np.median(col, axis=0)[2] > np.median(col, axis=0)[0] + 0.3
    assert [m for m in bpy.data.objects["Low"].data.materials] == [], "temporary bake material must be removed"
    assert not [m.name for m in bpy.data.materials if m.name.startswith("MF_tmp")]
    assert len(bpy.data.scenes) == 1


def test_invalid_inputs_fail_without_change():
    _part("NoUV", uv=False)
    _part("Ok", pillar=False)
    snap = lambda: (sorted(i.name for i in bpy.data.images), sorted(m.name for m in bpy.data.materials),  # noqa: E731
                    len(bpy.data.scenes), bpy.context.scene.render.engine,
                    {o.name: [m.name if m else None for m in o.data.materials] for o in bpy.data.objects})
    before = snap()
    assert run_fail("baking.bake_maps", object="NoUV", resolution=64)["error"]["code"] == "no_uv"
    assert run_fail("baking.bake_maps", object="Ok", resolution=0)["status"] == "invalid"
    assert run_fail("baking.bake_maps", object="Ok", maps=["specular"])["status"] == "invalid"
    assert run_fail("baking.bake_maps", object="Ok", maps=[])["status"] == "invalid"
    assert run_fail("baking.bake_maps", object="Ok", uv_layer="Nope")["error"]["code"] == "not_found"
    assert run_fail("baking.bake_maps", object="Ok", source=["Ok"])["error"]["code"] == "invalid_params"
    assert run_fail("baking.bake_maps", object="Ok", asset_dir="C:/Windows/Temp/mf")["error"]["code"] == "path_not_allowed"
    assert run_fail("baking.bake_maps", object="Missing")["error"]["code"] == "not_found"
    assert run_fail("baking.make_baked_material", object="Ok")["error"]["code"] == "no_maps"
    assert run_fail("baking.make_baked_material", object="Ok",
                    maps={"base_color": "C:/Windows/win.ini"})["error"]["code"] == "path_not_allowed"
    assert run_fail("baking.make_baked_material", object="Ok", maps={"base_color": "nope.png"})["error"]["code"] == "not_found"
    user = bpy.data.objects.new("UserObj", bpy.data.objects["Ok"].data.copy())
    bpy.context.scene.collection.objects.link(user)
    before = snap()
    assert run_fail("baking.bake_maps", object="UserObj", resolution=64)["error"]["code"] == "not_managed"
    assert snap() == before
    dev = run("baking.bake_maps", object="Ok", maps=["ao"], resolution=32, samples=1, device="auto")["device"]
    assert dev["device"] == "CPU" and "reason" in dev, "factory settings have no GPU enabled -> honest CPU fallback"



def _bake(**kw):
    from meshforge.core import executor
    r = executor.execute("baking.bake_maps", kw)
    assert r["status"] == "ok", r
    return r["result"], r["warnings"]


def test_flat_normal_map_is_flagged_with_reason_and_ao_masks_are_warned():
    """Backlog #25 (silent flat normal map) and #26 (AO-based masks bake stronger than the EEVEE preview)."""
    _part(pillar=False)
    # 1) no bump at all: a self-bake cannot contain relief
    run("material.create", name="Plain", preset="painted_metal", detail=False)
    run("material.assign", object="Part", material="Plain")
    r, w = _bake(object="Part", maps=["normal", "base_color"], resolution=64, samples=2, prefix="n1")
    n = r["maps"]["normal"]
    assert n["flat"] is True and n["relief_std"] < 0.01, n       # raw "std" is not ~0 on Blender 5.x
    assert "near-flat" in n["flat_reason"] and "no material on the object drives" in n["flat_reason"], n["flat_reason"]
    assert n["flat_reason"] in w
    assert r["ao_mask_materials"] == [] and not any("AO-based" in x for x in w), w
    assert "flat" not in r["maps"]["base_color"]
    # 2) bump present but far too weak for an 8-bit map: named as the reason
    run("material.create", name="Weak", preset="concrete", bump_strength=0.01)
    run("material.assign", object="Part", material="Weak")
    r, w = _bake(object="Part", maps=["normal"], resolution=64, samples=2, prefix="n2")
    n = r["maps"]["normal"]
    assert n["flat"] is True and "too weak" in n["flat_reason"] and "strength x distance" in n["flat_reason"], n
    assert any("near-flat" in x for x in w)
    # 3) real relief: not flagged; the dirt layer (AO node) triggers the preview-vs-bake warning
    run("material.create", name="Rough", preset="concrete", bump_strength=2.0, layers=[{"type": "dirt", "amount": 0.6}])
    run("material.assign", object="Part", material="Rough")
    r, w = _bake(object="Part", maps=["normal", "base_color"], resolution=64, samples=2, prefix="n3")
    n = r["maps"]["normal"]
    assert n["flat"] is False and "flat_reason" not in n and n["std"] >= 0.01, n
    assert not any("near-flat" in x for x in w), w
    assert r["ao_mask_materials"] == ["Rough"]
    assert any("AO-based masks" in x and "EEVEE" in x and "Rough" in x for x in w), w
    # normal / ao only: the masks are not evaluated, so no preview warning
    r, w = _bake(object="Part", maps=["ao"], resolution=64, samples=2, prefix="n4")
    assert r["ao_mask_materials"] == [] and not any("AO-based" in x for x in w)


def test_emission_strength_is_applied_exactly_once():
    """Backlog #34: the emission bake contained colour x strength and make_baked_material applied strength again."""
    _part(pillar=False)
    run("material.create", name="Body", preset="bare_metal", detail=False)
    run("material.create", name="Glow", preset="emissive", emission_color=[0.0, 1.0, 0.0], emission_strength=8.0)
    run("material.create", name="Dim", preset="emissive", emission_color=[1.0, 0.0, 0.0], emission_strength=2.0)
    run("material.assign", object="Part", material="Body")
    run("material.assign", object="Part", material="Glow", selector={"mode": "normal", "normal": [0, 0, 1], "angle": 0.1})
    run("material.assign", object="Part", material="Dim", selector={"mode": "normal", "normal": [0, 0, -1], "angle": 0.1})
    sigs = {n: _tree_signature(bpy.data.materials[n]) for n in ("Body", "Glow", "Dim")}
    r, _w = _bake(object="Part", maps=["emission", "base_color"], resolution=64, margin=1, samples=2, prefix="em")
    e = r["maps"]["emission"]
    assert e["emission_strength"] == 8.0 and e["strength_normalized"] is True, e
    px = R.read_image(e["path"])[..., :3].reshape(-1, 3)
    green = px[(px[:, 1] > 0.5) & (px[:, 0] < 0.1)]
    red = px[(px[:, 0] > 0.2) & (px[:, 1] < 0.1)]
    assert len(green) > 20 and len(red) > 20
    approx(float(np.median(green[:, 1])), 1.0, 0.01)                       # strongest emitter = exactly 1 (no clipping)
    srgb = lambda v: 1.055 * v ** (1 / 2.4) - 0.055  # noqa: E731
    approx(float(np.median(red[:, 0])), srgb(2.0 / 8.0), 0.02)             # weaker emitter keeps its ratio
    # the source materials are untouched
    assert {n: _tree_signature(bpy.data.materials[n]) for n in ("Body", "Glow", "Dim")} == sigs
    approx(M.principled(bpy.data.materials["Glow"]).inputs["Emission Strength"].default_value, 8.0, 1e-6)
    approx(M.principled(bpy.data.materials["Dim"]).inputs["Emission Strength"].default_value, 2.0, 1e-6)
    assert json.loads(bpy.data.objects["Part"]["mf_baked_maps"])["emission_strength"] == 8.0
    # default: recorded strength restored once -> map (colour at 1) x 8 == original radiance
    m = run("baking.make_baked_material", object="Part", assign=False, name="B1")
    assert m["material"]["emission_strength"] == 8.0 and "recorded" in m["material"]["emission_strength_source"]
    approx(M.principled(bpy.data.materials["B1"]).inputs["Emission Strength"].default_value, 8.0, 1e-6)
    # explicit value wins and is not multiplied by anything
    m = run("baking.make_baked_material", object="Part", assign=False, name="B2", emission_strength=3.0)
    assert m["material"]["emission_strength"] == 3.0 and m["material"]["emission_strength_source"] == "parameter"
    approx(M.principled(bpy.data.materials["B2"]).inputs["Emission Strength"].default_value, 3.0, 1e-6)
    # explicit foreign maps carry no record -> neutral 1.0, stated as such
    m = run("baking.make_baked_material", object="Part", assign=False, name="B3", maps={"emission": e["path"]})
    assert m["material"]["emission_strength"] == 1.0 and "no bake record" in m["material"]["emission_strength_source"]
    # nothing emissive: reported as not normalised
    run("material.assign", object="Part", material="Body")
    r, _w = _bake(object="Part", maps=["emission"], resolution=32, samples=1, prefix="em0")
    assert r["maps"]["emission"]["strength_normalized"] is False and r["maps"]["emission"]["emission_strength"] == 1.0
