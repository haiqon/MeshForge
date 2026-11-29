"""uv.* : seams, unwrap, pack, analysis, lightmap, checker. All run headless (blender -b)."""
import math

import bmesh
import bpy

from helpers import run, run_fail, approx
from meshforge.core import executor, ids


def _obj(name, build, managed=True):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    build(bm)
    bm.to_mesh(me)
    bm.free()
    if managed:
        return ids.new_object(name, me)
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    return o


def _cube(name="Cube", size=1.0, managed=True):
    return _obj(name, lambda bm: bmesh.ops.create_cube(bm, size=size), managed)


def _two_quads(name, uv_a, uv_b, size_b=1.0):
    """Two separate 1 m quads (the second can be scaled) with explicit UV rectangles (u0, v0, u1, v1).
    A rectangle with u0 > u1 is mirrored."""
    def build(bm):
        uv = bm.loops.layers.uv.new("UVMap")
        for ox, s, (u0, v0, u1, v1) in ((0.0, 1.0, uv_a), (3.0, size_b, uv_b)):
            vs = [bm.verts.new((ox + x * s, y * s, 0.0)) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
            f = bm.faces.new(vs)
            for l, c in zip(f.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                l[uv].uv = c
    return _obj(name, build)


def _uvs(o, layer=None):
    lay = o.data.uv_layers[layer] if layer else o.data.uv_layers.active
    return [tuple(round(c, 5) for c in d.uv) for d in lay.data]


def _verdicts(r):
    return {v["gate"]: v for v in r["verdicts"]}


# ------------------------------------------------------------------ seams
def test_mark_seams_by_angle_boundary_and_list():
    _cube()
    r = run("uv.mark_seams", object="Cube", sharp_angle_deg=60)
    assert r["metrics"] == {"seams_before": 0, "seams": 12, "edges": 12}
    assert sum(e.use_seam for e in bpy.data.objects["Cube"].data.edges) == 12
    r = run("uv.mark_seams", object="Cube", sharp_angle_deg=120)         # 90 degree edges are below 120
    assert r["metrics"]["seams_before"] == 12 and r["metrics"]["seams"] == 0
    r = run("uv.mark_seams", object="Cube", edges=[0, 3, 7])
    assert [e.index for e in bpy.data.objects["Cube"].data.edges if e.use_seam] == [0, 3, 7]
    r = run("uv.mark_seams", object="Cube", edges=[1], clear_existing=False)
    assert r["metrics"]["seams"] == 4
    assert run("uv.mark_seams", object="Cube")["metrics"]["seams"] == 0  # clear only
    _obj("Plane", lambda bm: bmesh.ops.create_grid(bm, x_segments=3, y_segments=3, size=1.0))
    assert run("uv.mark_seams", object="Plane", boundary=True)["metrics"]["seams"] == 12
    # invalid: index out of range -> failed, nothing changed
    r = run_fail("uv.mark_seams", object="Cube", edges=[99])
    assert r["error"]["code"] == "bad_index"
    assert sum(e.use_seam for e in bpy.data.objects["Cube"].data.edges) == 0


# ------------------------------------------------------------------ unwrap + pack
def test_unwrap_cube_then_pack_no_overlap_in_bounds_uniform_density():
    _cube(size=2.0)
    r = run("uv.unwrap", object="Cube", seams_sharp_angle_deg=60)
    assert r["metrics"]["islands"] == 6 and r["metrics"]["uv_layer"] == "UVMap"
    assert bpy.data.objects["Cube"].mode == "OBJECT"
    r = run("uv.pack", object="Cube", texture_size=1024, margin_px=8, rotate=False)
    pm = r["metrics"]
    assert pm["islands"] == 6 and pm["in_bounds"] and pm["overlap_fraction"] == 0.0
    a = run("uv.analyze", object="Cube", texture_size=1024)
    m = a["metrics"]
    assert m["islands"] == 6 and m["in_bounds"] and m["loops_out_of_bounds"] == 0
    assert 0.0 <= min(m["uv_min"]) and max(m["uv_max"]) <= 1.0
    assert m["overlap_pixels"] == 0 and m["overlap_fraction"] == 0.0 and m["overlap_pairs"] == []
    assert m["mirrored_islands"] == 0
    # requested 8 px gap; raster estimate is accurate to about +/-1 px
    assert m["padding_px_min"] is not None and 6.0 <= m["padding_px_min"] <= 10.0, m["padding_px_min"]
    approx(m["border_padding_px"], 4.0, 1.0)                    # half the gap towards the tile border
    d = m["texel_density"]
    assert d["faces_measured"] == 6
    assert (d["max"] - d["min"]) / d["mean"] < 0.05, d          # uniform cube: equal density within 5%
    assert d["fraction_faces_within"] == 1.0 and d["fraction_area_within"] == 1.0
    # density is consistent with the UV area actually used: sum(uv area)*tex^2 = density^2 * 24 m2
    approx(d["mean"], math.sqrt(m["uv_area_used"] / 24.0) * 1024, d["mean"] * 0.01)
    assert m["angle_distortion"]["max_deg"] < 0.5 and m["area_stretch"]["max_abs_log2"] < 0.05
    v = _verdicts(a)
    assert all(v[g]["status"] == "PASS" for g in ("uv_bounds_0_1", "uv_overlap", "uv_padding_px", "texel_density")), v
    assert a["passed"]


def test_unwrap_methods_and_named_layer():
    _obj("S", lambda bm: bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=8, radius=1.0))
    run("uv.mark_seams", object="S", edges=[e.index for e in bpy.data.objects["S"].data.edges
                                             if abs(bpy.data.objects["S"].data.vertices[e.vertices[0]].co.y) < 1e-6
                                             and abs(bpy.data.objects["S"].data.vertices[e.vertices[1]].co.y) < 1e-6
                                             and bpy.data.objects["S"].data.vertices[e.vertices[0]].co.x > -1e-6
                                             and bpy.data.objects["S"].data.vertices[e.vertices[1]].co.x > -1e-6])
    for method in ("ANGLE_BASED", "CONFORMAL", "MINIMUM_STRETCH"):
        r = run("uv.unwrap", object="S", method=method, uv_layer="UV_" + method)
        m = r["metrics"]
        assert m["uv_layer"] == "UV_" + method and m["in_bounds"] and m["uv_area_used"] > 0.05, (method, m)
        assert m["islands"] == 1, (method, m["islands"])
    assert [l.name for l in bpy.data.objects["S"].data.uv_layers] == ["UV_ANGLE_BASED", "UV_CONFORMAL",
                                                                      "UV_MINIMUM_STRETCH"]


def test_smart_project_sphere_no_overlap():
    _obj("S", lambda bm: bmesh.ops.create_icosphere(bm, subdivisions=3, radius=1.0))
    r = run("uv.smart_project", object="S", island_margin=0.01)
    assert r["metrics"]["islands"] >= 2 and r["metrics"]["in_bounds"]
    a = run("uv.analyze", object="S", texture_size=512)
    assert a["metrics"]["overlap_pixels"] == 0 and a["metrics"]["faces"] == 320
    assert _verdicts(a)["uv_overlap"]["status"] == "PASS"


def test_cube_project_overlap_is_detected_and_smart_project_fixes_it():
    _cube()
    r = run("uv.cube_project", object="Cube", cube_size=2.0)
    a = run("uv.analyze", object="Cube", texture_size=512)
    m = a["metrics"]
    assert m["overlap_fraction"] > 0.9, m["overlap_fraction"]   # opposite sides project onto each other
    assert len(m["overlap_pairs"]) >= 1
    assert _verdicts(a)["uv_overlap"]["status"] == "FAIL" and not a["passed"]
    assert r["metrics"]["overlap_fraction"] > 0.9
    # unique UVs need a real unwrap; smart project gives 6 separate, non-overlapping islands
    run("uv.smart_project", object="Cube", island_margin=0.02)
    a = run("uv.analyze", object="Cube", texture_size=512)
    assert a["metrics"]["overlap_pixels"] == 0 and a["metrics"]["in_bounds"] and a["metrics"]["islands"] == 6


# ------------------------------------------------------------------ analyze on hand-made UVs
def test_identical_uvs_overlap_fully_and_pair_is_reported():
    _two_quads("Q", (0.1, 0.1, 0.5, 0.5), (0.1, 0.1, 0.5, 0.5))
    a = run("uv.analyze", object="Q", texture_size=256)
    m = a["metrics"]
    assert m["islands"] == 2 and m["overlap_fraction"] == 1.0
    assert m["overlap_pairs"][0]["islands"] == [0, 1] and not m["overlap_pairs"][0]["mirrored_pair"]
    approx(m["overlap_pixels"], (0.4 * 256) ** 2, 0.03 * (0.4 * 256) ** 2)
    assert _verdicts(a)["uv_overlap"]["status"] == "FAIL"
    # declaring mirrored overlap must NOT excuse a non-mirrored overlap
    a2 = run("uv.analyze", object="Q", texture_size=256, mirrored_overlap_declared=True)
    assert _verdicts(a2)["uv_overlap"]["status"] == "FAIL"


def test_partial_overlap_area_fraction():
    # A covers u 0.1..0.5, B covers u 0.3..0.7 (same v): intersection 0.2 of union 0.6 -> 1/3
    _two_quads("Q", (0.1, 0.1, 0.5, 0.5), (0.3, 0.1, 0.7, 0.5))
    m = run("uv.analyze", object="Q", texture_size=512)["metrics"]
    approx(m["overlap_fraction"], 1.0 / 3.0, 0.01)
    assert m["padding_px_min"] == 0.0


def test_mirrored_overlap_flagged_only_when_declared():
    _two_quads("Q", (0.1, 0.1, 0.5, 0.5), (0.5, 0.1, 0.1, 0.5))          # second island flipped in u
    a = run("uv.analyze", object="Q", texture_size=256)
    m = a["metrics"]
    assert m["mirrored_islands"] == 1 and m["overlap_fraction"] == 1.0
    assert m["overlap_pairs"][0]["mirrored_pair"] and not m["overlap_pairs"][0]["declared"]
    assert _verdicts(a)["uv_overlap"]["status"] == "FAIL"                # undeclared -> still a failure
    a = run("uv.analyze", object="Q", texture_size=256, mirrored_overlap_declared=True)
    m = a["metrics"]
    assert m["overlap_fraction"] == 1.0 and m["undeclared_overlap_fraction"] == 0.0
    assert m["overlap_pairs"][0]["declared"]
    assert _verdicts(a)["uv_overlap"]["status"] == "PASS"
    assert _verdicts(a)["uv_padding_px"]["status"] != "FAIL"


def test_padding_bounds_and_density_measurements():
    # gap of 0.0125 UV between islands = 6.4 px at 512; both islands 0.3 UV wide for a 1 m quad
    _two_quads("Q", (0.1, 0.1, 0.4, 0.4), (0.4125, 0.1, 0.7125, 0.4))
    a = run("uv.analyze", object="Q", texture_size=512)
    m = a["metrics"]
    assert m["padding_px_min"] is not None and abs(m["padding_px_min"] - 6.4) <= 1.5, m["padding_px_min"]
    assert m["padding_px_min"] <= 6.4 + 0.6                              # estimate is conservative
    approx(m["texel_density"]["mean"], 0.3 * 512, 0.01)                  # 153.6 px/m exactly
    approx(m["texel_density"]["std"], 0.0, 0.01)
    approx(m["border_padding_px"], 0.1 * 512, 0.01)
    v = _verdicts(a)
    assert v["uv_padding_px"]["status"] == "PASS" and v["uv_padding_px"]["threshold"] == 1.0   # 4 px at 2K -> 1 px at 512
    assert run("uv.analyze", object="Q", texture_size=512, min_padding_px=12)["verdicts"][2]["status"] == "FAIL"
    # wide gap: reported as "at least", not invented
    _two_quads("W", (0.05, 0.1, 0.35, 0.4), (0.65, 0.1, 0.95, 0.4))
    m = run("uv.analyze", object="W", texture_size=512)["metrics"]
    assert m["padding_px_min"] is None and m["padding_at_least_px"] >= 16.0
    # second quad is 2 m wide but has the same UV size -> half the density, outside +/-20 %
    _two_quads("D", (0.1, 0.1, 0.4, 0.4), (0.5, 0.1, 0.8, 0.4), size_b=2.0)
    a = run("uv.analyze", object="D", texture_size=512)
    d = a["metrics"]["texel_density"]
    approx(d["max"], 153.6, 0.01)
    approx(d["min"], 76.8, 0.01)
    assert d["fraction_faces_within"] < 1.0 and _verdicts(a)["texel_density"]["status"] == "FAIL"
    approx(a["metrics"]["area_stretch"]["max_abs_log2"], math.log2(2.5), 0.01)   # area share 0.5 vs 0.2
    # out of the 0-1 tile
    _two_quads("O", (0.1, 0.1, 0.4, 0.4), (0.9, 0.1, 1.2, 0.4))
    a = run("uv.analyze", object="O", texture_size=256)
    assert not a["metrics"]["in_bounds"] and a["metrics"]["loops_out_of_bounds"] == 2
    assert _verdicts(a)["uv_bounds_0_1"]["status"] == "FAIL"


def test_stretch_detects_sheared_uv():
    def build(bm):
        uv = bm.loops.layers.uv.new("UVMap")
        vs = [bm.verts.new(c) for c in ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))]
        f = bm.faces.new(vs)
        for l, c in zip(f.loops, ((0.1, 0.1), (0.5, 0.1), (0.9, 0.5), (0.5, 0.5))):     # 45 degree shear
            l[uv].uv = c
    _obj("Sh", build)
    m = run("uv.analyze", object="Sh", texture_size=256)["metrics"]
    assert m["angle_distortion"]["max_deg"] > 40.0 and m["islands"] == 1
    assert m["padding_px_min"] is None and m["padding_at_least_px"] is None       # single island


# ------------------------------------------------------------------ lightmap / checker
def test_lightmap_adds_second_non_overlapping_layer():
    _cube()
    run("uv.cube_project", object="Cube", cube_size=2.0)        # layer 1 overlaps by design
    o = bpy.data.objects["Cube"]
    uv_before = _uvs(o, "UVMap")
    r = run("uv.lightmap", object="Cube", texture_size=256, margin_px=4)
    o = bpy.data.objects["Cube"]
    assert r["uv_layers"] == ["UVMap", "UVMap_Lightmap"] and r["active_uv"] == "UVMap"
    assert o.data.uv_layers.active.name == "UVMap" and o.data.uv_layers["UVMap"].active_render
    assert _uvs(o, "UVMap") == uv_before                        # first layer untouched
    m = run("uv.analyze", object="Cube", uv_layer="UVMap_Lightmap", texture_size=256)["metrics"]
    assert m["overlap_pixels"] == 0 and m["in_bounds"] and m["islands"] == 6
    assert m["padding_px_min"] is None or m["padding_px_min"] >= 3.0
    assert run("uv.analyze", object="Cube", uv_layer="UVMap", texture_size=256)["metrics"]["overlap_fraction"] > 0.9
    # mesh without any UVs: gets an empty UVMap first so the lightmap is the second layer
    _cube("Bare")
    r = run("uv.lightmap", object="Bare", texture_size=256)
    assert r["uv_layers"] == ["UVMap", "UVMap_Lightmap"] and r["metrics"]["overlap_fraction"] == 0.0


def test_checker_material_assign_and_restore():
    o = _cube()
    mat = bpy.data.materials.new("Paint")
    o.data.materials.append(mat)
    run("uv.smart_project", object="Cube")
    r = run("uv.checker_material", object="Cube", pattern="UV_GRID", size=256)
    o = bpy.data.objects["Cube"]
    img = bpy.data.images[r["image"]]
    assert img.source == "GENERATED" and img.generated_type == "UV_GRID" and tuple(img.size) == (256, 256)
    cm = o.data.materials[0]
    assert cm.name == r["material"] and len(o.data.materials) == 1
    tex = [n for n in cm.node_tree.nodes if n.type == "TEX_IMAGE"]
    assert len(tex) == 1 and tex[0].image == img
    bsdf = next(n for n in cm.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    assert bsdf.inputs["Base Color"].links[0].from_node == tex[0]
    px = list(img.pixels[:4])
    assert len(px) == 4                                          # generated pixels are readable
    r = run("uv.checker_material", object="Cube", pattern="COLOR_GRID", size=256)   # switching keeps the original
    assert bpy.data.images[r["image"]].generated_type == "COLOR_GRID"
    r = run("uv.checker_material", object="Cube", restore=True)
    assert r["restored"] == ["Paint"] and bpy.data.objects["Cube"].data.materials[0].name == "Paint"
    assert run_fail("uv.checker_material", object="Cube", restore=True)["error"]["code"] == "nothing_to_restore"


# ------------------------------------------------------------------ invalid input
def test_invalid_inputs_leave_scene_unchanged():
    o = _cube("NoUV")
    outside = _cube("Outside", managed=False)
    assert run_fail("uv.analyze", object="NoUV")["error"]["code"] == "no_uv"
    assert run_fail("uv.pack", object="NoUV")["error"]["code"] == "no_uv"
    assert run_fail("uv.checker_material", object="NoUV")["error"]["code"] == "no_uv"
    assert run_fail("uv.pack", object="NoUV", uv_layer="Nope")["error"]["code"] == "no_uv"
    assert len(bpy.data.objects["NoUV"].data.uv_layers) == 0 and len(bpy.data.materials) == 0
    for op in ("uv.unwrap", "uv.smart_project", "uv.cube_project", "uv.mark_seams", "uv.lightmap"):
        r = run_fail(op, object="Outside")
        assert r["error"]["code"] == "not_managed", (op, r["error"])
    assert len(bpy.data.objects["Outside"].data.uv_layers) == 0
    assert executor.execute("uv.unwrap", {"object": "NoUV", "method": "LSCM"})["status"] == "invalid"
    assert executor.execute("uv.pack", {"object": "NoUV", "texture_size": 4})["status"] == "invalid"
    assert executor.execute("uv.analyze", {})["status"] == "invalid"
    # hidden object: UV operators cannot run -> clean error, rollback, no UV layer left behind
    bpy.data.objects["NoUV"].hide_set(True)
    r = run_fail("uv.smart_project", object="NoUV")
    assert r["error"]["code"] == "object_hidden" and r["rolled_back"]
    assert len(bpy.data.objects["NoUV"].data.uv_layers) == 0
    assert bpy.data.objects["NoUV"].mode == "OBJECT"
    ids.new_object("EmptyMesh", bpy.data.meshes.new("E"))
    assert run_fail("uv.smart_project", object="EmptyMesh")["error"]["code"] == "empty_mesh"


# ------------------------------------------------------------------ backlog #41: declared tiling UVs
def test_cube_project_tiling_flag_is_set_and_cleared_by_unique_uv_ops():
    from meshforge.ops import uv as uvmod
    _cube()
    o = bpy.data.objects["Cube"]
    r = run("uv.cube_project", object="Cube", cube_size=2.0, tiling=True)
    assert r["tiling_declared"] is True and o.data["mf_uv_tiling"] and uvmod.is_tiling(o)
    # the declaration does not hide the measurement: uv.analyze still reports the real overlap
    a = run("uv.analyze", object="Cube", texture_size=512)
    assert a["metrics"]["overlap_fraction"] > 0.9 and _verdicts(a)["uv_overlap"]["status"] == "FAIL"
    r = run("uv.cube_project", object="Cube", cube_size=2.0)                    # default: not declared
    assert r["tiling_declared"] is False and "mf_uv_tiling" not in o.data and not uvmod.is_tiling(o)
    for op, kw in (("uv.smart_project", {"island_margin": 0.02}), ("uv.unwrap", {"seams_sharp_angle_deg": 60}),
                   ("uv.pack", {"texture_size": 512, "margin_px": 4})):
        run("uv.cube_project", object="Cube", cube_size=2.0, tiling=True)
        assert uvmod.is_tiling(o)
        run(op, object="Cube", **kw)
        assert not uvmod.is_tiling(o), op
    o["mf_uv_tiling"] = True                         # the object-level property is honoured too
    assert uvmod.is_tiling(o)
    uvmod.set_tiling(o, False)
    assert "mf_uv_tiling" not in o and not uvmod.is_tiling(o)
    assert run_fail("uv.cube_project", object="Cube", tiling="yes")["status"] == "invalid"
