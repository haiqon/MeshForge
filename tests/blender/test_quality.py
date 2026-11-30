"""quality.validate : QUALITY_STANDARD gates -> qa.json (schema-valid, honest statuses)."""
import json
import pathlib
import sys

import bmesh
import bpy

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from fixtures import damaged  # noqa: E402

from helpers import run, run_fail  # noqa: E402
from meshforge.core import executor, ids, paths  # noqa: E402
from meshforge.core import schema as S  # noqa: E402
from meshforge.ops import quality as Q  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHECK_STATUS = {"PASS", "FAIL", "NOT_RUN", "NOT_APPLICABLE"}
VISUAL_STATUS = {"PASS", "REVISE", "UNCERTAIN"}
ALL_CHECKS = ["nan_inf", "zero_area_faces", "zero_length_edges", "duplicate_vertices", "duplicate_faces",
              "loose_geometry", "closed_manifold", "self_intersection", "normals", "triangle_count",
              "uv_present", "uv_overlap", "uv_bounds", "uv_padding", "texel_density", "transforms_applied",
              "texture_references", "deformation", "export"]


def _cube(name="Crate", size=1.0, uv=True):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    bm.to_mesh(me)
    bm.free()
    o = ids.new_object(name, me)
    if uv:
        run("uv.unwrap", object=name, seams_sharp_angle_deg=60)
        run("uv.pack", object=name, texture_size=1024, margin_px=8, shape_method="AABB")
    return bpy.data.objects[name]


def _load_and_check_schema(path):
    """Validate the written file against the repository schema file (not the embedded copy)."""
    schema = json.loads((ROOT / "quality" / "qa_report.schema.json").read_text(encoding="utf-8"))
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    errs = S.validate(data, schema)
    assert not errs, errs
    for k in ("asset", "profile", "checks", "visual_review"):
        assert k in data
    for c in data["checks"]:
        assert c["status"] in CHECK_STATUS and isinstance(c["name"], str) and isinstance(c["evidence"], str)
        assert c["evidence"], c
        assert "observed" in c and "threshold" in c
    for v in data["visual_review"]:
        assert v["status"] in VISUAL_STATUS and v["criterion"] and v["finding"]
    return data


def _by_name(report):
    return {c["name"]: c for c in report["checks"]}


def test_embedded_schema_equals_repo_schema_file():
    repo = json.loads((ROOT / "quality" / "qa_report.schema.json").read_text(encoding="utf-8"))
    assert Q.QA_SCHEMA == repo
    # the validator really rejects wrong enums / missing keys (guards against a vacuous schema check)
    bad = {"asset": "a", "profile": "p", "checks": [{"name": "x", "status": "OK", "evidence": "e"}],
           "visual_review": [{"criterion": "c", "status": "PASS"}]}
    errs = S.validate(bad, repo)
    assert any("status" in e for e in errs) and any("finding" in e for e in errs), errs


def test_clean_cube_passes_and_writes_schema_valid_qa_json():
    _cube()
    env = executor.execute("quality.validate", {"object": "Crate", "profile": "small_prop", "texture_size": 1024})
    assert env["status"] == "ok", env
    r = env["result"]
    path = pathlib.Path(r["qa_path"])
    assert path.is_file() and path.name == "qa.json" and str(path) in env["artifacts"]
    assert paths.outputs() in path.parents and path.parent.name == "Crate"
    data = _load_and_check_schema(path)
    assert data["asset"] == "Crate" and data["profile"] == "small_prop"
    checks = _by_name(data)
    assert list(checks) == ALL_CHECKS
    for n in ALL_CHECKS[:17]:
        assert checks[n]["status"] == "PASS", (n, checks[n])
    assert checks["triangle_count"]["observed"] == 12 and checks["triangle_count"]["threshold"] == 5000
    assert checks["deformation"]["status"] == "NOT_APPLICABLE"
    assert checks["export"]["status"] == "NOT_RUN"              # never PASS for something not run
    assert data["blocked_export"] is False and r["blocked_export"] is False
    assert data["summary"]["technical_pass"] is True and data["summary"]["not_run"] == ["export"]
    # no caller critique -> every visual criterion is pending, never auto-approved
    assert len(data["visual_review"]) == len(Q.VISUAL_CRITERIA)
    assert all(v["status"] == "UNCERTAIN" and v["finding"] == "requires render review" for v in data["visual_review"])
    assert data["summary"]["visual_review_pending"] == Q.VISUAL_CRITERIA
    # details hold the real measurements
    d = data["details"]["Crate"]
    assert d["topology"]["faces"] == 6 and d["uv"]["islands"] == 6 and d["uv"]["overlap_pixels"] == 0
    assert "details" not in r["report"]


def test_damaged_mesh_blocks_export_with_observed_counts():
    me, expected, _ = damaged.build_damaged_mesh()
    ids.new_object("B10", me)
    r = run("quality.validate", object="B10", profile="small_prop")
    data = _load_and_check_schema(r["qa_path"])
    c = _by_name(data)
    assert data["blocked_export"] is True
    assert c["zero_area_faces"]["observed"] == expected["zero_area_faces"] and c["zero_area_faces"]["status"] == "FAIL"
    assert c["duplicate_vertices"]["observed"] == 4 and c["duplicate_faces"]["observed"] == 1
    assert c["loose_geometry"]["observed"] == 3
    assert c["closed_manifold"]["observed"] == 19 and c["closed_manifold"]["status"] == "FAIL"
    assert c["self_intersection"]["observed"] == 4 and c["self_intersection"]["status"] == "FAIL"
    assert c["normals"]["observed"] == 5 and c["normals"]["status"] == "FAIL"        # 4 edges + 1 inverted shell
    assert c["nan_inf"]["status"] == "PASS" and c["zero_length_edges"]["status"] == "PASS"
    assert c["uv_present"]["status"] == "FAIL" and c["uv_overlap"]["status"] == "NOT_RUN"
    assert c["triangle_count"]["observed"] == 24 * 2 + 1 + 12 and c["triangle_count"]["status"] == "PASS"
    crit = set(data["summary"]["critical_fails"])
    assert {"zero_area_faces", "duplicate_vertices", "duplicate_faces", "closed_manifold", "normals",
            "self_intersection"} <= crit
    assert "loose_geometry" in data["summary"]["non_critical_fails"]
    # declarations change the affected verdicts only
    r2 = run("quality.validate", object="B10", allow_open_boundaries=True, allow_self_intersections=True,
             require_uv=False, asset="b10_declared")
    c2 = _by_name(_load_and_check_schema(r2["qa_path"]))
    assert c2["self_intersection"]["status"] == "PASS" and c2["self_intersection"]["observed"] == 4
    assert c2["closed_manifold"]["observed"] == 4 and c2["closed_manifold"]["status"] == "FAIL"   # 3-face edges
    assert all(c2[n]["status"] == "NOT_APPLICABLE" for n in ("uv_present", "uv_overlap", "uv_bounds",
                                                             "uv_padding", "texel_density"))
    assert r2["blocked_export"] is True
    assert pathlib.Path(r2["qa_path"]).parent.name == "b10_declared"


def test_triangle_budget_uses_evaluated_mesh_and_override():
    o = _cube("Sub")
    o.modifiers.new("s", "SUBSURF").levels = 2                  # 6 * 16 quads = 192 triangles evaluated
    r = run("quality.validate", object="Sub", profile="custom", triangle_budget=100, texture_size=1024)
    c = _by_name(r["report"])
    assert c["triangle_count"]["observed"] == 192 and c["triangle_count"]["threshold"] == 100
    assert c["triangle_count"]["status"] == "FAIL" and r["blocked_export"] is True
    r = run("quality.validate", object="Sub", profile="ps1", texture_size=1024)
    c = _by_name(r["report"])
    assert c["triangle_count"]["threshold"] == 1500 and c["triangle_count"]["status"] == "PASS"
    assert "assumption" in c["triangle_count"]["evidence"]      # budget not from the standard is labelled
    for prof, budget in (("small_prop", 5000), ("large_prop", 20000), ("hero_mech", 60000),
                         ("stylized_character", 35000), ("environment_module", 20000)):
        rr = run("quality.validate", object="Sub", profile=prof, texture_size=1024)
        assert _by_name(rr["report"])["triangle_count"]["threshold"] == budget


def test_visual_review_comes_only_from_the_caller():
    _cube()
    review = [{"criterion": "silhouette", "status": "REVISE", "finding": "reads as a plain box in the 3/4 view"},
              {"criterion": "Proportions", "status": "PASS", "finding": "1:1:1 as briefed"},
              {"criterion": "shading", "status": "PASS", "finding": "flat faces shade flat"},
              {"criterion": "wireframe_topology", "status": "REVISE", "finding": "long thin fans on top"},
              {"criterion": "Shape hierarchy", "status": "PASS", "finding": "primary form only, as intended"}]
    r = run("quality.validate", object="Crate", texture_size=1024, visual_review=review)
    data = _load_and_check_schema(r["qa_path"])
    assert [v["criterion"] for v in data["visual_review"]] == Q.VISUAL_CRITERIA == [
        "silhouette", "proportion", "shape_hierarchy", "functional_plausibility", "surface_shading",
        "detail_distribution", "material_contrast", "reference_fit"]
    vr = {v["criterion"]: v for v in data["visual_review"]}
    assert vr["silhouette"] == review[0]
    assert vr["proportion"]["status"] == "PASS" and "1:1:1" in vr["proportion"]["finding"]
    assert vr["shape_hierarchy"]["status"] == "PASS"
    ss = vr["surface_shading"]                                  # two aliases merged: worst status, both findings
    assert ss["status"] == "REVISE" and "flat faces shade flat" in ss["finding"] and "long thin fans" in ss["finding"]
    for c in ("functional_plausibility", "detail_distribution", "material_contrast", "reference_fit"):
        assert vr[c]["status"] == "UNCERTAIN" and vr[c]["finding"] == "requires render review"
    assert data["summary"]["visual_review_revise"] == ["silhouette", "surface_shading"]
    assert data["blocked_export"] is False                      # only critical technical fails block
    bad = executor.execute("quality.validate", {"object": "Crate", "visual_review": [
        {"criterion": "silhouette", "status": "GREAT", "finding": "x"}]})
    assert bad["status"] == "invalid"
    # unknown criterion: explicit error listing the allowed names, never a silent extra row
    stamp = pathlib.Path(r["qa_path"]).read_text(encoding="utf-8")
    e = run_fail("quality.validate", object="Crate", texture_size=1024, visual_review=[
        {"criterion": "bevel_highlights", "status": "PASS", "finding": "edges catch light"}])
    assert e["error"]["code"] == "invalid_params", e
    for c in Q.VISUAL_CRITERIA:
        assert c in e["error"]["message"], (c, e)
    assert pathlib.Path(r["qa_path"]).read_text(encoding="utf-8") == stamp


def test_export_check_from_record_and_report():
    run("asset.create", asset="qa_exp", brief={"what": "cube"})
    _cube()
    r = run("quality.validate", profile="small_prop", texture_size=1024)       # defaults: active asset objects + dir
    qa = pathlib.Path(r["qa_path"])
    assert qa == paths.outputs() / "qa_exp" / "qa.json" and r["report"]["objects"] == ["Crate"]
    assert _by_name(r["report"])["export"]["status"] == "NOT_RUN"
    ex = run("export.asset", path="qa_exp/exports/crate.glb")
    assert ex["verify"]["status"] == "PASS" and ex["qa"]["qa_export_status"] == "PASS"
    data = _load_and_check_schema(qa)                           # export.asset updated the existing qa.json
    c = _by_name(data)["export"]
    assert c["status"] == "PASS" and "crate.glb" in c["evidence"] and c["observed"]["failed"] == []
    assert data["summary"]["not_run"] == [] and data["summary"]["technical_pass"] is True
    r = run("quality.validate", texture_size=1024)              # re-validation picks the recorded export up
    assert _by_name(r["report"])["export"]["status"] == "PASS" and r["report"]["summary"]["not_run"] == []
    # explicit report in another asset dir (no record there)
    r = run("quality.validate", object="Crate", texture_size=1024, asset_dir="qa_exp_other")
    assert _by_name(r["report"])["export"]["status"] == "NOT_RUN"
    r = run("quality.validate", object="Crate", texture_size=1024, asset_dir="qa_exp_other", export_report=ex)
    assert _by_name(r["report"])["export"]["status"] == "PASS"
    failed = {**ex, "verify": {"status": "FAIL", "failed": ["bounds"], "checks": [{"check": "bounds", "status": "FAIL"}]}}
    r = run("quality.validate", object="Crate", texture_size=1024, asset_dir="qa_exp_other", export_report=failed)
    c = _by_name(r["report"])["export"]
    assert c["status"] == "FAIL" and c["observed"]["failed"] == ["bounds"]
    assert r["report"]["summary"]["non_critical_fails"] == ["export"] and r["report"]["summary"]["technical_pass"] is False
    assert run_fail("quality.validate", object="Crate", export_report={"path": "x"})["error"]["code"] == "invalid_params"
    # geometry changed after the export -> the record is stale, never PASS
    me = bpy.data.objects["Crate"].data
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=1, use_grid_fill=True)
    bm.to_mesh(me)
    bm.free()
    r = run("quality.validate", texture_size=1024, require_uv=False)
    c = _by_name(r["report"])["export"]
    assert c["status"] == "NOT_RUN" and "stale" in c["evidence"], c


def test_texel_density_is_combined_across_objects():
    _cube("Big", 1.0)
    _cube("Small", 0.1)                                         # both fill their own 0-1: 10x density mismatch
    one = run("quality.validate", object="Small", texture_size=1024)
    assert _by_name(one["report"])["texel_density"]["status"] == "PASS"
    r = run("quality.validate", objects=["Big", "Small"], texture_size=1024, asset="pair_td")
    c = _by_name(r["report"])["texel_density"]
    td = r["report"]["texel_density_combined"]
    assert c["status"] == "FAIL" and c["threshold"] == 0.95, c
    assert abs(td["object_mean_ratio"] - 10.0) < 0.05, td
    assert abs(c["observed"] - 6.0 / 6.06) < 2e-3               # area fraction alone would pass (0.99) ...
    assert td["objects_outside"] == ["Small"] and "Small" in c["evidence"]   # ... the per-object mean gate fails it
    assert td["per_object_mean"]["Small"] > td["per_object_mean"]["Big"] * 9.9
    r = run("quality.validate", objects=["Big", "Small"], texture_size=1024, asset="pair_td",
            texel_density_scope="per_object")
    assert _by_name(r["report"])["texel_density"]["status"] == "PASS"
    _cube("Big2", 1.0)
    r = run("quality.validate", objects=["Big", "Big2"], texture_size=1024, asset="pair_td")
    assert _by_name(r["report"])["texel_density"]["status"] == "PASS"
    assert abs(r["report"]["texel_density_combined"]["object_mean_ratio"] - 1.0) < 1e-3


def test_transform_and_missing_texture_checks():
    o = _cube()
    o.scale = (2.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    r = run("quality.validate", object="Crate", texture_size=1024)
    c = _by_name(r["report"])
    assert c["transforms_applied"]["status"] == "FAIL" and "Crate" in c["transforms_applied"]["observed"][0]
    assert c["texel_density"]["status"] == "FAIL"               # world-space stretch from the unapplied scale
    assert "transforms_applied" in r["report"]["summary"]["non_critical_fails"]
    assert r["blocked_export"] is False
    o = bpy.data.objects["Crate"]
    o.scale = (1.0, 1.0, 1.0)
    mat = bpy.data.materials.new("M")
    mat.use_nodes = True
    mat.node_tree.nodes.new("ShaderNodeTexImage")               # image node without an image
    o.data.materials.append(mat)
    bpy.context.view_layer.update()
    r = run("quality.validate", object="Crate", texture_size=1024)
    c = _by_name(r["report"])
    assert c["texture_references"]["status"] == "FAIL" and len(c["texture_references"]["observed"]) == 1
    assert c["transforms_applied"]["status"] == "PASS" and r["blocked_export"] is True
    img = bpy.data.images.new("Gen", 8, 8)                      # generated image: a valid reference
    next(n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE").image = img
    r = run("quality.validate", object="Crate", texture_size=1024)
    assert _by_name(r["report"])["texture_references"]["status"] == "PASS"
    img.source = "FILE"
    img.filepath = "//does_not_exist_12345.png"
    r = run("quality.validate", object="Crate", texture_size=1024)
    assert _by_name(r["report"])["texture_references"]["status"] == "FAIL"


def test_multiple_objects_and_asset_dir():
    _cube("A")
    _cube("B")
    r = run("quality.validate", objects=["A", "B"], profile="large_prop", asset="pair",
            asset_dir="assets/pair_v1", texture_size=1024)
    p = pathlib.Path(r["qa_path"])
    assert p == paths.outputs() / "assets" / "pair_v1" / "qa.json" and p.is_file()
    data = _load_and_check_schema(p)
    assert data["objects"] == ["A", "B"] and _by_name(data)["triangle_count"]["observed"] == 24
    assert set(data["details"]) == {"A", "B"}


def test_invalid_inputs_write_nothing():
    _cube(uv=False)
    before = sorted(str(p) for p in paths.outputs().rglob("qa.json"))
    r = run_fail("quality.validate", object="Crate", profile="custom")
    assert r["error"]["code"] == "invalid_params"
    assert executor.execute("quality.validate", {"object": "Crate", "profile": "aaa"})["status"] == "invalid"
    assert run_fail("quality.validate", profile="small_prop")["error"]["code"] == "invalid_params"
    assert run_fail("quality.validate", object="Missing")["error"]["code"] == "not_found"
    r = run_fail("quality.validate", object="Crate", asset_dir="C:/Windows/Temp/mf_should_not_exist")
    assert r["error"]["code"] == "path_not_allowed"
    assert not pathlib.Path("C:/Windows/Temp/mf_should_not_exist").exists()
    assert sorted(str(p) for p in paths.outputs().rglob("qa.json")) == before



def test_duplicate_vertices_between_declared_overlapping_shells_do_not_block():
    """Backlog #28: coincident vertices of intentionally touching closed shells were a critical FAIL even with
    the overlap declared (inconsistent with the self_intersection gate)."""
    me = bpy.data.meshes.new("Pair")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    r = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.translate(bm, verts=r["verts"], vec=(1.0, 0.0, 0.0))
    bm.to_mesh(me)
    bm.free()
    ids.new_object("Pair", me)
    r = run("quality.validate", object="Pair", require_uv=False, asset="pair_plain")
    c = _by_name(_load_and_check_schema(r["qa_path"]))
    assert c["duplicate_vertices"]["status"] == "FAIL" and c["duplicate_vertices"]["observed"] == 4
    assert "allow_self_intersections" in c["duplicate_vertices"]["evidence"]
    assert r["blocked_export"] is True
    r = run("quality.validate", object="Pair", require_uv=False, allow_self_intersections=True, asset="pair_decl")
    data = _load_and_check_schema(r["qa_path"])
    c = _by_name(data)
    assert c["duplicate_vertices"]["status"] == "PASS" and c["duplicate_vertices"]["observed"] == 0
    assert "4 coincident vertices between separate closed shells" in c["duplicate_vertices"]["evidence"]
    assert "duplicate_vertices" not in data["summary"]["critical_fails"]
    assert data["details"]["Pair"]["topology"]["duplicate_verts_between_shells"] == 4
    # a real unwelded seam (duplicates inside one would-be surface) stays critical even with the declaration
    me2 = bpy.data.meshes.new("Seam")
    bm = bmesh.new()
    bm.faces.new([bm.verts.new(v) for v in ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))])
    bm.faces.new([bm.verts.new(v) for v in ((1, 0, 0), (2, 0, 0), (2, 1, 0), (1, 1, 0))])
    bm.to_mesh(me2)
    bm.free()
    ids.new_object("Seam", me2)
    r = run("quality.validate", objects=["Pair", "Seam"], require_uv=False, allow_self_intersections=True,
            allow_open_boundaries=True, asset="pair_seam")
    c = _by_name(_load_and_check_schema(r["qa_path"]))
    assert c["duplicate_vertices"]["status"] == "FAIL" and c["duplicate_vertices"]["observed"] == 2
    assert r["blocked_export"] is True


# ------------------------------------------------------------------ backlog #41: tiling UVs declared
def test_declared_tiling_uvs_do_not_fail_overlap_bounds_padding():
    _cube("Wall", 2.0, uv=False)
    run("uv.cube_project", object="Wall", cube_size=1.0)             # world-space box UVs: overlap + outside 0-1
    c = _by_name(run("quality.validate", object="Wall", texture_size=1024)["report"])
    assert c["uv_overlap"]["status"] == "FAIL" and c["uv_bounds"]["status"] == "FAIL", (c["uv_overlap"], c["uv_bounds"])
    # 1) declared on the mesh by the UV op
    run("uv.cube_project", object="Wall", cube_size=1.0, tiling=True)
    r = run("quality.validate", object="Wall", texture_size=1024)
    c = _by_name(r["report"])
    for n in ("uv_overlap", "uv_bounds", "uv_padding"):
        assert c[n]["status"] == "NOT_APPLICABLE" and "tiling UVs declared" in c[n]["evidence"], (n, c[n])
    assert c["uv_present"]["status"] == "PASS" and c["texel_density"]["status"] == "PASS"
    assert r["report"]["uv_tiling_declared"] == ["Wall"] and r["blocked_export"] is False
    data = _load_and_check_schema(r["qa_path"])
    assert data["details"]["Wall"]["uv"]["overlap_fraction"] > 0.4     # the measurement is still recorded
    # 2) declared by the caller for objects without the property
    run("uv.cube_project", object="Wall", cube_size=1.0)
    c = _by_name(run("quality.validate", object="Wall", texture_size=1024, uv_tiling_declared=True)["report"])
    assert c["uv_overlap"]["status"] == "NOT_APPLICABLE" and c["uv_bounds"]["status"] == "NOT_APPLICABLE"
    # 3) a mixed asset: the atlas object is still gated, the tiling one neither hides nor causes a failure
    run("uv.cube_project", object="Wall", cube_size=1.0, tiling=True)
    _cube("Crate", 0.1)
    r = run("quality.validate", objects=["Wall", "Crate"], texture_size=1024, asset="mixed_tiling")
    c = _by_name(r["report"])
    assert c["uv_overlap"]["status"] == "PASS" and c["uv_bounds"]["status"] == "PASS", c["uv_overlap"]
    assert "not gated (tiling UVs declared): Wall" in c["uv_overlap"]["evidence"]
    assert c["texel_density"]["status"] == "PASS"            # different texture sets: no combined mismatch
    assert "texel_density_combined" not in r["report"]
    crate = bpy.data.objects["Crate"]
    uvl = crate.data.uv_layers.active.data
    corners = [(0.3, 0.3), (0.7, 0.3), (0.7, 0.7), (0.3, 0.7)]
    for pl in crate.data.polygons:                           # stack all six faces: a real atlas defect
        for k, li in enumerate(pl.loop_indices):
            uvl[li].uv = corners[k]
    c = _by_name(run("quality.validate", objects=["Wall", "Crate"], texture_size=1024, asset="mixed_tiling")["report"])
    assert c["uv_overlap"]["status"] == "FAIL", c["uv_overlap"]
    # 4) kit modules are tiling by construction
    run("env.kit_module", piece="wall", name="KitWall", snap_empties=False)
    assert bpy.data.objects["KitWall"].data["mf_uv_tiling"]
    c = _by_name(run("quality.validate", object="KitWall", texture_size=1024, profile="environment_module")["report"])
    assert c["uv_overlap"]["status"] == "NOT_APPLICABLE" and c["uv_bounds"]["status"] == "NOT_APPLICABLE"
    assert c["texel_density"]["status"] == "PASS"


# ----------------------------------------------------------------------------- deformation gate (#64)
def _hard_limb(name="Limb", rig="LimbRig"):
    """Closed 2 m tube with 16 edge rings, two bones, and a hard b1 -> b2 weight step at the joint (bad skin)."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=0.2, radius2=0.2, depth=2.0)
    bmesh.ops.translate(bm, verts=bm.verts, vec=(0, 0, 1.0))
    for i in range(1, 16):
        geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
        bmesh.ops.bisect_plane(bm, geom=geom, plane_co=(0, 0, 2.0 * i / 16), plane_no=(0, 0, 1))
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
    bm.to_mesh(me)
    bm.free()
    ids.new_object(name, me)
    run("rig.armature_create", name=rig, bones=[
        {"name": "b1", "head": [0, 0, 0], "tail": [0, 0, 1]},
        {"name": "b2", "head": [0, 0, 1], "tail": [0, 0, 2], "parent": "b1"}])
    run("rig.bind_rigid", armature=rig, parts=[{"object": name, "bone": "b1"}], mode="vertex_groups")
    return bpy.data.objects[name]


def _split_weights(name="Limb"):
    run("rig.weights_set", object=name, group="b2", weight=1.0,
        select={"region": {"min": [-1, -1, 1.01], "max": [1, 1, 3]}})


def _bend(deg):
    import math
    return {"name": f"bend{deg}", "bones": [{"bone": "b2", "rotation_euler": [math.radians(deg), 0, 0]}]}


def test_skinned_deformation_fail_blocks_export_until_weights_are_fixed():
    assert "deformation" in Q.CRITICAL
    run("asset.create", asset="limb", brief={"what": "skinned limb"})
    _hard_limb()
    adir = paths.outputs() / "limb"
    # still a rigid skin (every vertex on b1): nothing can deform -> NOT_APPLICABLE, no test, no record
    r = run("quality.validate", require_uv=False)
    c = _by_name(r["report"])["deformation"]
    assert c["status"] == "NOT_APPLICABLE" and "rigid skin" in c["evidence"], c
    assert not (adir / "deformation_Limb.json").exists() and r["blocked_export"] is False
    # bad skin, no rig.deformation_test run by the caller: the gate runs standard poses itself
    _split_weights()
    r = run("quality.validate", require_uv=False)
    data = _load_and_check_schema(r["qa_path"])
    c = _by_name(data)["deformation"]
    assert c["status"] == "FAIL" and c["critical"] is True, c
    assert "standard single-bone poses" in c["evidence"] and "no rig.deformation_test record" in c["evidence"]
    obs = c["observed"]["Limb"]
    assert obs["poses"] == 4 and set(obs["failed_poses"]) == {"b2_x+45", "b2_z+45"}, obs     # b1 poses move it rigidly
    assert obs["failed_poses"]["b2_x+45"]["flags"] == ["stretch"]
    assert obs["failed_poses"]["b2_x+45"]["failing_regions"] == ["b1|b2"]
    assert obs["worst"]["edge_stretch_max"] > 1.0 and obs["weights"]["unweighted_vertices"] == 0
    assert c["threshold"]["per_object"]["Limb"]["max_stretch"] == 0.5
    assert data["blocked_export"] is True and "deformation" in data["summary"]["critical_fails"]
    assert "deformation" not in data["summary"]["not_run"]
    rec_path = adir / "deformation_Limb.json"
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    assert rec["source"] == "quality.validate" and str(rec_path) in c["evidence"]
    assert rec["result"]["poses"][2]["locations"]["stretch"][0]["bone"] == "b1|b2"       # full detail on disk
    assert data["deformation"]["Limb"]["record"] == str(rec_path)
    approx_pose = bpy.data.objects["LimbRig"].pose.bones["b2"].rotation_euler
    assert max(abs(v) for v in approx_pose) < 1e-9                                       # scene not modified
    # ---- the export gate: blocked, explicit override only
    f = run_fail("export.asset", path="limb/exports/limb.glb")
    assert f["error"]["code"] == "export_blocked" and "deformation" in f["error"]["message"], f
    assert not (adir / "exports" / "limb.glb").exists()
    ex = run("export.asset", path="limb/exports/limb_override.glb", override_blocked_export=True)
    assert ex["verify"]["status"] == "PASS" and pathlib.Path(ex["path"]).is_file()
    # ---- a caller-run rig.deformation_test is ingested (not re-run, not NOT_RUN)
    d = run("rig.deformation_test", object="Limb", poses=[_bend(45)])
    assert d["status"] == "FAIL" and d["record"] == str(rec_path)
    r = run("quality.validate", require_uv=False)
    c = _by_name(r["report"])["deformation"]
    assert c["status"] == "FAIL" and "ingested rig.deformation_test record" in c["evidence"], c["evidence"]
    assert list(c["observed"]["Limb"]["failed_poses"]) == ["bend45"] and r["blocked_export"] is True
    # ---- fix the weights: the record is stale -> the recorded pose is re-run on the new skin
    run("rig.weights_smooth", object="Limb", iterations=8, select={"region": {"min": [-1, -1, 0.3], "max": [1, 1, 1.7]}})
    r = run("quality.validate", require_uv=False)
    data = _load_and_check_schema(r["qa_path"])
    c = _by_name(data)["deformation"]
    assert c["status"] == "PASS", c
    assert "re-ran the 1 recorded poses" in c["evidence"] and "stale" in c["evidence"], c["evidence"]
    assert c["observed"]["Limb"]["failed_poses"] == {} and 0 < c["observed"]["Limb"]["worst"]["edge_stretch_max"] < 0.5
    assert data["blocked_export"] is False and data["summary"]["critical_fails"] == [], data["summary"]
    ex = run("export.asset", path="limb/exports/limb.glb")                               # no override needed now
    assert ex["verify"]["status"] == "PASS" and ex["qa"]["qa_export_status"] == "PASS"
    r = run("quality.validate", require_uv=False)                                        # unchanged skin: ingested
    c = _by_name(r["report"])["deformation"]
    assert c["status"] == "PASS" and "ingested quality.validate record" in c["evidence"]
    assert r["report"]["summary"]["technical_pass"] is True and r["report"]["summary"]["not_run"] == []
    # ---- poses / thresholds given to quality.validate always run now
    r = run("quality.validate", require_uv=False, deformation={"poses": [_bend(90)]})
    c = _by_name(r["report"])["deformation"]
    assert c["status"] == "FAIL" and "poses given to quality.validate" in c["evidence"]
    assert c["observed"]["Limb"]["failed_poses"]["bend90"]["flags"] == ["stretch"] and r["blocked_export"] is True
    r = run("quality.validate", require_uv=False, deformation={"poses": [_bend(90)], "max_stretch": 1.5})
    c = _by_name(r["report"])["deformation"]
    assert c["status"] == "PASS" and c["threshold"]["per_object"]["Limb"]["max_stretch"] == 1.5
    r = run("quality.validate", require_uv=False, deformation={"rerun": True, "auto_angle_deg": 30})
    assert "re-ran the 1 recorded poses (rerun requested)" in _by_name(r["report"])["deformation"]["evidence"]
    assert run_fail("quality.validate", require_uv=False, deformation={"poses": [
        {"bones": [{"bone": "ghost", "rotation_euler": [1, 0, 0]}]}]})["error"]["code"] == "not_found"
    assert run_fail("quality.validate", require_uv=False, deformation={"bogus": 1})["status"] == "invalid"


def test_deformation_gate_weights_not_run_reasons_and_unskinned():
    limb = _hard_limb()
    _split_weights()
    run("rig.weights_smooth", object="Limb", iterations=8, select={"region": {"min": [-1, -1, 0.3], "max": [1, 1, 1.7]}})
    r = run("quality.validate", object="Limb", require_uv=False)
    assert _by_name(r["report"])["deformation"]["status"] == "PASS"
    # an unweighted vertex fails the gate even when the poses pass
    for g in limb.vertex_groups:
        g.remove([0])
    r = run("quality.validate", object="Limb", require_uv=False)
    c = _by_name(r["report"])["deformation"]
    assert c["status"] == "FAIL" and c["observed"]["Limb"]["weights"]["unweighted_vertices"] == 1, c
    assert "weights" in c["evidence"] and r["blocked_export"] is True
    # an Armature modifier that points nowhere: honestly NOT_RUN with the reason, never PASS
    cube = _cube("Loose", uv=False)
    cube.modifiers.new("Armature", "ARMATURE")
    r = run("quality.validate", object="Loose", require_uv=False)
    c = _by_name(r["report"])["deformation"]
    assert c["status"] == "NOT_RUN" and "no armature object" in c["evidence"], c
    assert "deformation" in r["report"]["summary"]["not_run"] and r["blocked_export"] is False
    # worst status wins across objects; unskinned meshes stay NOT_APPLICABLE
    r = run("quality.validate", objects=["Limb", "Loose"], require_uv=False, asset="mixed")
    c = _by_name(r["report"])["deformation"]
    assert c["status"] == "FAIL" and set(c["observed"]) == {"Limb", "Loose"}
    _cube("Plain", uv=False)
    c = _by_name(run("quality.validate", object="Plain", require_uv=False)["report"])["deformation"]
    assert c["status"] == "NOT_APPLICABLE" and "no armature modifiers" in c["evidence"]
