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
              {"criterion": "bevel_highlights", "status": "PASS", "finding": "edges catch light in clay render"}]
    r = run("quality.validate", object="Crate", texture_size=1024, visual_review=review)
    data = _load_and_check_schema(r["qa_path"])
    vr = {v["criterion"]: v for v in data["visual_review"]}
    assert vr["silhouette"] == review[0] and vr["bevel_highlights"] == review[1]
    for c in Q.VISUAL_CRITERIA[1:]:
        assert vr[c]["status"] == "UNCERTAIN" and vr[c]["finding"] == "requires render review"
    assert data["summary"]["visual_review_revise"] == ["silhouette"]
    assert data["blocked_export"] is False                      # only critical technical fails block
    bad = executor.execute("quality.validate", {"object": "Crate", "visual_review": [
        {"criterion": "silhouette", "status": "GREAT", "finding": "x"}]})
    assert bad["status"] == "invalid"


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
