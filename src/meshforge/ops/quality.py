# SPDX-License-Identifier: GPL-3.0-or-later
"""quality.validate - runs the QUALITY_STANDARD technical gates and writes qa.json.

A technical PASS is necessary but is not artistic approval: every visual criterion stays
"UNCERTAIN / requires render review" until the caller supplies its own finding."""
from __future__ import annotations

import json
import os
import pathlib
import re
import time

import bpy
import numpy as np

from ..core import ids, paths
from ..core import schema as S
from ..core.registry import operation, OperationError
from ..core.schema import NAME, OBJ_REF, VEC3
from . import topology as T
from . import uv as U

# Embedded copy of quality/qa_report.schema.json (the repo file is not shipped inside the extension;
# tests/blender/test_quality.py asserts both stay identical).
# Same shapes as rig.deformation_test (ops/rigging.py); repeated here so that quality loads without rigging.
_DEFORM_POSES = {"type": "array", "minItems": 1, "maxItems": 64, "items": {
    "type": "object", "additionalProperties": False, "required": ["bones"],
    "properties": {"name": NAME, "bones": {"type": "array", "minItems": 1, "items": {
        "type": "object", "additionalProperties": False, "required": ["bone"],
        "properties": {"bone": NAME, "rotation_euler": {**VEC3, "description": "Local XYZ euler, radians."},
                       "rotation_quaternion": {"type": "array", "items": {"type": "number"}, "minItems": 4,
                                               "maxItems": 4, "description": "Quaternion (w, x, y, z)."},
                       "location": {**VEC3, "description": "Local pose translation, metres."}}}}}}}
_DEFORM_THRESHOLDS = {
    "max_stretch": {"type": "number", "exclusiveMinimum": 0, "description": "Default 0.5 (|L/L0 - 1|)."},
    "collapse_ratio": {"type": "number", "exclusiveMinimum": 0, "description": "Default 0.1."},
    "tear_ratio": {"type": "number", "exclusiveMinimum": 1, "description": "Default 3.0."},
    "max_volume_change": {"type": "number", "exclusiveMinimum": 0, "description": "Default 0.2."},
    "max_self_intersections": {"type": "integer", "minimum": 0,
                               "description": "Default 0 new intersecting face pairs per pose."},
}

QA_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["asset", "profile", "checks", "visual_review"],
    "properties": {
        "asset": {"type": "string"},
        "profile": {"type": "string"},
        "checks": {"type": "array", "items": {
            "type": "object", "required": ["name", "status", "evidence"],
            "properties": {"name": {"type": "string"},
                           "status": {"enum": ["PASS", "FAIL", "NOT_RUN", "NOT_APPLICABLE"]},
                           "observed": {}, "threshold": {}, "evidence": {"type": "string"}}}},
        "visual_review": {"type": "array", "items": {
            "type": "object", "required": ["criterion", "status", "finding"],
            "properties": {"criterion": {"type": "string"},
                           "status": {"enum": ["PASS", "REVISE", "UNCERTAIN"]},
                           "finding": {"type": "string"}}}},
    },
}

# Triangle budgets: upper bounds of QUALITY_STANDARD ranges. environment_module and ps1 are not given by
# the standard - they are project assumptions and are reported as such in the check evidence.
PROFILES = {
    "small_prop": {"triangle_budget": 5000, "texture_size": 1024, "source": "QUALITY_STANDARD"},
    "large_prop": {"triangle_budget": 20000, "texture_size": 2048, "source": "QUALITY_STANDARD"},
    "hero_mech": {"triangle_budget": 60000, "texture_size": 4096, "source": "QUALITY_STANDARD"},
    "stylized_character": {"triangle_budget": 35000, "texture_size": 2048, "source": "QUALITY_STANDARD"},
    "environment_module": {"triangle_budget": 20000, "texture_size": 2048, "source": "assumption (not in standard)"},
    "ps1": {"triangle_budget": 1500, "texture_size": 256, "source": "assumption (not in standard)"},
    "custom": {"triangle_budget": None, "texture_size": 2048, "source": "caller"},
}

# Canonical visual criteria = the quality/ART_DIRECTION.md rubric, in rubric order.
VISUAL_CRITERIA = ["silhouette", "proportion", "shape_hierarchy", "functional_plausibility", "surface_shading",
                   "detail_distribution", "material_contrast", "reference_fit"]
# Accepted aliases (older names / common spellings) -> canonical rubric name.
VISUAL_ALIASES = {
    "proportions": "proportion", "shape": "shape_hierarchy", "hierarchy": "shape_hierarchy",
    "function": "functional_plausibility", "plausibility": "functional_plausibility",
    "shading": "surface_shading", "surface": "surface_shading", "surface_and_shading": "surface_shading",
    "wireframe_topology": "surface_shading", "bevel_consistency": "surface_shading",
    "uv_checker": "surface_shading",
    "detail": "detail_distribution", "details": "detail_distribution",
    "materials": "material_contrast", "material": "material_contrast",
    "reference": "reference_fit", "references": "reference_fit",
}
PENDING_FINDING = "requires render review"
_SEVERITY = {"PASS": 0, "UNCERTAIN": 1, "REVISE": 2}
EXPORT_RECORD = "export_last.json"


def canonical_criterion(name: str) -> str:
    """Map a caller criterion name (case / space / slash insensitive, aliases allowed) to the rubric name."""
    key = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    key = VISUAL_ALIASES.get(key, key)
    if key not in VISUAL_CRITERIA:
        raise OperationError(
            f"unknown visual_review criterion '{name}'. Allowed: {', '.join(VISUAL_CRITERIA)} "
            f"(aliases: {', '.join(f'{a}->{c}' for a, c in sorted(VISUAL_ALIASES.items()))})",
            "invalid_params", {"allowed": VISUAL_CRITERIA, "aliases": VISUAL_ALIASES})
    return key


def _export_check(report: dict | None, tris_now: int | None = None, names_now: list | None = None) -> dict:
    """qa 'export' check row from an export.asset result (or a stored export record)."""
    row = {"name": "export", "threshold": "round-trip without transform/scale change", "critical": False}
    ver = (report or {}).get("verify") or {}
    path = (report or {}).get("path")
    if not report or not path:
        return {**row, "status": "NOT_RUN", "observed": None,
                "evidence": "no export recorded: run export.asset (verify=true) or pass export_report"}
    if not os.path.isfile(path):
        return {**row, "status": "NOT_RUN", "observed": None, "evidence": f"recorded export file is missing: {path}"}
    src = report.get("source") or {}
    exported = sorted(n for n in (src.get("triangles_per_object") or {}))
    if names_now is not None and exported and not set(names_now) <= set(exported):
        return {**row, "status": "NOT_RUN", "observed": None,
                "evidence": f"recorded export {path} does not contain all validated objects "
                            f"(exported meshes {exported}); re-export"}
    if tris_now is not None and names_now is not None and src.get("triangles_per_object"):
        was = sum(src["triangles_per_object"].get(n, 0) for n in names_now)
        if was != tris_now:
            return {**row, "status": "NOT_RUN", "observed": None,
                    "evidence": f"recorded export {path} is stale: {was} triangles exported for the validated objects, "
                                f"{tris_now} now; re-export"}
    st = ver.get("status")
    if st not in ("PASS", "FAIL"):
        return {**row, "status": "NOT_RUN", "observed": None,
                "evidence": f"exported to {path} but round-trip verify was not run ({ver.get('reason', 'verify=false')})"}
    obs = {c["check"]: c["status"] for c in ver.get("checks", [])}
    return {**row, "status": st, "observed": {"failed": ver.get("failed", []), "checks": obs},
            "evidence": f"export.asset re-import verification of {path} ({report.get('format')}, profile "
                        f"{report.get('profile')}); record {EXPORT_RECORD}"}


def _resummarize(report: dict):
    checks = report["checks"]
    crit = [c["name"] for c in checks if c["status"] == "FAIL" and c.get("critical")]
    other = [c["name"] for c in checks if c["status"] == "FAIL" and not c.get("critical")]
    report["blocked_export"] = bool(crit)
    report.setdefault("summary", {}).update({
        "critical_fails": crit, "non_critical_fails": other,
        "not_run": [c["name"] for c in checks if c["status"] == "NOT_RUN"],
        "technical_pass": not crit and not other})


def record_export(asset_dir, report: dict) -> dict:
    """Called by export.asset: store the export result as <asset_dir>/export_last.json and, when
    <asset_dir>/qa.json exists, set its 'export' check to PASS / FAIL (NOT_RUN when verify was off).
    Returns {"record": path, "qa_path": path|None, "qa_export_status": status|None}."""
    d = pathlib.Path(asset_dir)
    slim = {k: report.get(k) for k in ("path", "format", "profile", "file_size", "exported_objects", "source", "verify")}
    slim["recorded"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    rec = d / EXPORT_RECORD
    rec.write_text(json.dumps(slim, indent=1, default=str), encoding="utf-8")
    out = {"record": str(rec), "qa_path": None, "qa_export_status": None}
    qa = d / "qa.json"
    if qa.is_file():
        data = json.loads(qa.read_text(encoding="utf-8"))
        names = data.get("objects")
        tri = next((c.get("observed") for c in data.get("checks", []) if c["name"] == "triangle_count"), None)
        row = _export_check(slim, tri if isinstance(tri, int) else None, names)
        data["checks"] = [c for c in data.get("checks", []) if c["name"] != "export"] + [row]
        _resummarize(data)
        qa.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
        out.update(qa_path=str(qa), qa_export_status=row["status"])
    return out


def face_texel_density(obj, texture_size: int):
    """Per-polygon (world area m^2, texel density px/m) of the active UV layer; faces with ~zero area dropped."""
    me = obj.data
    layer = me.uv_layers.active
    me.calc_loop_triangles()
    nt = len(me.loop_triangles)
    if layer is None or not nt:
        return np.zeros(0), np.zeros(0)
    loops = np.empty(nt * 3, np.int32)
    me.loop_triangles.foreach_get("loops", loops)
    verts = np.empty(nt * 3, np.int32)
    me.loop_triangles.foreach_get("vertices", verts)
    poly = np.empty(nt, np.int32)
    me.loop_triangles.foreach_get("polygon_index", poly)
    co = np.empty(len(me.vertices) * 3, np.float64)
    me.vertices.foreach_get("co", co)
    m = np.array(obj.matrix_world, np.float64)
    co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
    uv = np.empty(len(me.loops) * 2, np.float64)
    layer.data.foreach_get("uv", uv)
    t3 = co[verts].reshape(nt, 3, 3)
    tu = uv.reshape(-1, 2)[loops].reshape(nt, 3, 2)
    a3 = 0.5 * np.linalg.norm(np.cross(t3[:, 1] - t3[:, 0], t3[:, 2] - t3[:, 0]), axis=1)
    e1, e2 = tu[:, 1] - tu[:, 0], tu[:, 2] - tu[:, 0]
    au = 0.5 * np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])
    p3, pu = np.zeros(len(me.polygons)), np.zeros(len(me.polygons))
    np.add.at(p3, poly, a3)
    np.add.at(pu, poly, au)
    ok = p3 > 1e-14
    return p3[ok], np.sqrt(pu[ok] / p3[ok]) * texture_size


def combined_texel_density(objs, texture_size: int, tolerance: float = 0.2) -> dict:
    """Texel density over ALL faces of *objs* together (they are assumed to share one texture size)."""
    per, areas, dens = {}, [], []
    for o in objs:
        a, d = face_texel_density(o, texture_size)
        if len(a):
            per[o.name] = round(float((d * a).sum() / a.sum()), 3)
            areas.append(a)
            dens.append(d)
    if not areas:
        return {"fraction_area_within": None, "mean": None, "per_object_mean": per, "tolerance": tolerance,
                "objects_outside": []}
    a, d = np.concatenate(areas), np.concatenate(dens)
    mean = float((d * a).sum() / a.sum())
    within = np.abs(d - mean) <= tolerance * mean
    vals = list(per.values())
    return {"fraction_area_within": float(a[within].sum() / a.sum()), "mean": round(mean, 3),
            "objects_outside": sorted(n for n, v in per.items() if abs(v - mean) > tolerance * mean),
            "per_object_mean": per, "min": float(d.min()), "max": float(d.max()), "tolerance": tolerance,
            "object_mean_ratio": round(max(vals) / min(vals), 4) if min(vals) > 0 else None,
            "texture_size": texture_size, "unit": "px/m"}

CRITICAL = {"nan_inf", "zero_area_faces", "zero_length_edges", "duplicate_vertices", "duplicate_faces",
            "closed_manifold", "normals", "self_intersection", "triangle_count", "uv_overlap",
            "texture_references", "deformation"}
DEFORMATION_THRESHOLD = "weights normalized 1e-4, no unweighted vertices; no collapse / tearing / stretch / " \
                        "volume / new self-intersection flags in the test poses"


def evaluated_triangle_count(obj) -> int:
    """Triangles of the mesh with modifiers applied, after triangulation."""
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        me.calc_loop_triangles()
        return len(me.loop_triangles)
    finally:
        ev.to_mesh_clear()


def _material_issues(obj) -> tuple[list[str], int]:
    """Missing image references in the object's materials. Returns (issues, image nodes checked)."""
    issues, checked = [], 0
    for slot in obj.material_slots:
        mat = slot.material
        if mat is None:
            issues.append(f"{obj.name}: empty material slot '{slot.name or slot.slot_index}'")
            continue
        if not mat.use_nodes or mat.node_tree is None:
            continue
        for node in mat.node_tree.nodes:
            if node.type != "TEX_IMAGE":
                continue
            checked += 1
            img = node.image
            if img is None:
                issues.append(f"{obj.name}/{mat.name}/{node.name}: image texture node without image")
            elif img.source == "FILE" and img.packed_file is None:
                fp = bpy.path.abspath(img.filepath, library=img.library) if img.filepath else ""
                if not fp or not os.path.isfile(fp):
                    issues.append(f"{obj.name}/{mat.name}/{node.name}: image file missing '{img.filepath}'")
    return issues, checked


def _deformation_gate(ctx, objs, cfg: dict):
    """'deformation' check over the validated objects -> (status, observed, threshold, evidence, per-object detail)."""
    skinned = [o for o in objs if any(m.type == "ARMATURE" for m in o.modifiers)]
    if not skinned:
        return "NOT_APPLICABLE", None, None, "no armature modifiers on the validated objects", None
    try:
        from . import rigging as R
    except Exception as e:      # module isolation: a broken rigging module must not take quality.validate down
        return ("NOT_RUN", None, DEFORMATION_THRESHOLD,
                f"rigging module unavailable ({type(e).__name__}: {e}); objects {[o.name for o in skinned]}", None)
    explicit = "poses" in cfg or any(k in cfg for k in R.DEFORM_DEFAULTS)
    angle = float(cfg.get("auto_angle_deg", 45.0))
    per, notes, thr = {}, [], {}
    for o in skinned:
        ctx.check_cancel()
        mods = [m for m in o.modifiers if m.type == "ARMATURE"]
        arm = next((m.object for m in mods if m.object is not None), None)
        if arm is None:
            per[o.name] = {"status": "NOT_RUN", "reason": "Armature modifier has no armature object"}
            continue
        deform = R._deform_names(arm)
        if not deform:
            per[o.name] = {"status": "NOT_APPLICABLE", "reason": f"armature '{arm.name}' has no deform bones"}
            continue
        wrep = R._weights_report(o, deform, 16, 1e-4)
        weights = {k: wrep[k] for k in ("max_normalization_error", "vertices_not_normalized", "unweighted_vertices")}
        w_ok = wrep["max_normalization_error"] <= 1e-4 and wrep["unweighted_vertices"] == 0
        if w_ok and R.is_rigid_skin(o, deform):
            per[o.name] = {"status": "NOT_APPLICABLE", "armature": arm.name, "weights": weights,
                           "reason": "rigid skin: every vertex follows one bone with weight 1, no edge across bones"}
            continue
        rec, fresh, why = R.load_deformation_record(o, arm)
        if rec is not None and fresh and not explicit and not cfg.get("rerun"):
            result, path = rec["result"], rec["path"]
            source = f"ingested {rec.get('source', 'rig.deformation_test')} record of {rec.get('recorded')} ({why})"
        else:
            reusable = rec is not None and bool(rec["pose_specs"]) and all(
                isinstance(ps, dict) and all(s.get("bone") in arm.pose.bones for s in ps.get("bones", []))
                for ps in rec["pose_specs"])
            if "poses" in cfg:
                poses, source = cfg["poses"], "ran the poses given to quality.validate"
            elif reusable:
                poses = rec["pose_specs"]
                source = f"re-ran the {len(poses)} recorded poses ({'rerun requested' if fresh else why})"
            else:
                poses = R.standard_poses(o, arm, float(np.radians(angle)))
                source = (f"ran {len(poses)} standard single-bone poses at {angle:g} deg ({why}); they do not "
                          "replace rig.deformation_test with the asset's real poses")
            if not poses:
                per[o.name] = {"status": "NOT_RUN", "armature": arm.name, "weights": weights,
                               "reason": f"no testable pose: {why}; no weighted deform bone can rotate >= 0.1 rad "
                                         "within its limits - run rig.deformation_test with explicit poses"}
                continue
            th = {}
            if not explicit and rec is not None and reusable:
                th = dict(rec["result"].get("thresholds") or {})
            th.update({k: cfg[k] for k in R.DEFORM_DEFAULTS if k in cfg})
            result = R.run_deformation(o, arm, poses, th, check_cancel=ctx.check_cancel, warn=ctx.warn)
            path = R.store_deformation_record(o, arm, result, poses, "quality.validate")
            ctx.artifact(path)
        slim = R.slim_deformation(result)
        thr[o.name] = slim.pop("thresholds")
        status = "PASS" if (slim["status"] == "PASS" and w_ok) else "FAIL"
        per[o.name] = {**slim, "status": status, "deformation_test": slim["status"], "armature": arm.name,
                       "weights": weights, "weights_ok": w_ok, "source": source, "record": path}
        notes.append(f"{o.name}: {source}; full result with locations in {path}")
    sts = [v["status"] for v in per.values()]
    status = ("FAIL" if "FAIL" in sts else "NOT_RUN" if "NOT_RUN" in sts else "PASS" if "PASS" in sts
              else "NOT_APPLICABLE")
    for n, v in per.items():
        if v["status"] in ("NOT_RUN", "NOT_APPLICABLE"):
            notes.append(f"{n}: {v['status']} - {v['reason']}")
        elif v["status"] == "FAIL":
            bad = "; ".join(f"{k} {x['flags']} at {x['failing_regions'][:3]}"
                            for k, x in list(v["failed_poses"].items())[:4])
            notes.append(f"{n} FAIL: " + (bad or "skin weights not normalized / unweighted vertices")
                         + ("" if v["weights_ok"] else f"; weights {v['weights']}"))
    observed = {n: {k: v[k] for k in ("status", "deformation_test", "poses", "failed_poses", "worst", "weights",
                                      "reason") if k in v} for n, v in per.items()}
    return status, observed, {"gate": DEFORMATION_THRESHOLD, "per_object": thr}, " | ".join(notes), per


@operation(name="quality.validate", category="quality",
           summary="Run QUALITY_STANDARD technical gates on meshes and write qa.json",
           params={
               "object": OBJ_REF,
               "objects": {"type": "array", "items": OBJ_REF, "maxItems": 256,
                           "description": "Meshes to validate together as one asset. Default (no object/objects): "
                                          "all meshes of the ACTIVE ASSET, if one is active, without its LOD / "
                                          "collision helper objects (mf_role; see include_auxiliary)."},
               "include_auxiliary": {"type": "boolean", "default": False,
                                     "description": "Default object list only: also validate LOD and collision "
                                                    "objects created by optimization.lod / optimization.collision "
                                                    "(otherwise they are listed in excluded_auxiliary)."},
               "profile": {"enum": sorted(PROFILES), "default": "small_prop"},
               "asset": {"type": "string", "minLength": 1, "maxLength": 63, "pattern": r"[A-Za-z0-9_.\-]+",
                         "description": "Asset name for the report; default: the active asset, else the first "
                                        "object's name."},
               "triangle_budget": {"type": "integer", "minimum": 1,
                                   "description": "Overrides the profile budget (required for profile custom)."},
               "texture_size": {"type": "integer", "minimum": 16, "maximum": 16384,
                                "description": "Texture size for texel density / padding; default by profile."},
               "asset_dir": {"type": "string", "minLength": 1,
                             "description": "Directory for qa.json (relative = under the MESH FORGE outputs "
                                            "dir). Default: the asset workspace outputs/<asset>/ when it exists "
                                            "(asset.create), else qa/<asset>."},
               "export_report": {"type": "object",
                                 "description": "Result of export.asset (needs 'path' and 'verify'): fills the "
                                                "'export' check. Default: the last export recorded for this asset "
                                                "dir by export.asset (export_last.json); without either the check "
                                                "is NOT_RUN. A record whose triangle count / object set no longer "
                                                "matches is treated as stale (NOT_RUN)."},
               "texel_density_scope": {"enum": ["combined", "per_object"], "default": "combined",
                                       "description": "combined (default): with several objects the texel_density "
                                                      "gate is computed over ALL faces of all objects together "
                                                      "(one shared texture size assumed): >= 95% of the total world "
                                                      "area must lie within +/-20% of the combined area-weighted "
                                                      "mean density AND each object's own mean density must be "
                                                      "within +/-20% of that mean (so a tiny part with a wildly "
                                                      "different density still fails). per_object: each object only against its own "
                                                      "mean (separate texture sets)."},
               "allow_open_boundaries": {"type": "boolean", "default": False,
                                         "description": "Declare the asset an open sheet (boundaries permitted)."},
               "allow_self_intersections": {"type": "boolean", "default": False,
                                            "description": "Declare intersections as intended assembled overlaps. "
                                                           "Also permits coincident vertices between separate "
                                                           "closed shells (duplicate_vertices counts only the "
                                                           "others)."},
               "mirrored_uv_declared": {"type": "boolean", "default": False},
               "uv_tiling_declared": {"type": "boolean", "default": False,
                                      "description": "Declare ALL validated objects as tiling / trim-sheet UVs "
                                                     "(repeating texture): uv_overlap, uv_bounds and uv_padding "
                                                     "become NOT_APPLICABLE for them. Per mesh the same is "
                                                     "declared by custom property mf_uv_tiling (set by "
                                                     "uv.cube_project tiling=true and on env.kit_module / "
                                                     "env.layout meshes; cleared by unwrap/pack ops). Tiling "
                                                     "objects are gated on texel density per object and are "
                                                     "left out of the combined texel_density (separate "
                                                     "texture set). Declared objects are listed in the report "
                                                     "as uv_tiling_declared."},
               "deformation": {
                   "type": "object", "additionalProperties": False, "default": {},
                   "description": "Deformation gate for skinned meshes (Armature modifier with deforming, "
                                  "non-rigid weights). Default {}: ingest the object's recorded "
                                  "rig.deformation_test result while its fingerprint (mesh, weights, rig) is "
                                  "unchanged; re-run the recorded poses when it is stale; with no record run the "
                                  "standard poses (every weighted deform bone alone, rotated auto_angle_deg about "
                                  "its local X and Z within its limits). Giving poses or any threshold here "
                                  "always runs the test now with them. A FAIL is a critical QA failure.",
                   "properties": {
                       "poses": dict(_DEFORM_POSES, description="Test poses (same format as rig.deformation_test); "
                                                                "applied to every skinned object."),
                       **_DEFORM_THRESHOLDS,
                       "auto_angle_deg": {"type": "number", "minimum": 5, "maximum": 170,
                                          "description": "DEGREES: rotation of the standard poses. Default 45."},
                       "rerun": {"type": "boolean",
                                 "description": "true: ignore a fresh record and run again (recorded poses, else "
                                                "standard poses)."}}},
               "require_uv": {"type": "boolean", "default": True,
                              "description": "False: UV checks become NOT_APPLICABLE (e.g. vertex-colour assets)."},
               "visual_review": {"type": "array", "maxItems": 64, "items": {
                   "type": "object", "required": ["criterion", "status", "finding"], "additionalProperties": False,
                   "properties": {"criterion": {"type": "string", "minLength": 1,
                                                "description": "One of: " + ", ".join(VISUAL_CRITERIA) +
                                                               ". Aliases: " + ", ".join(
                                                                   f"{a}->{c}" for a, c in sorted(VISUAL_ALIASES.items()))},
                                  "status": {"enum": ["PASS", "REVISE", "UNCERTAIN"]},
                                  "finding": {"type": "string", "minLength": 1}}},
                   "description": "The caller's own critique of real renders, keyed by the ART_DIRECTION rubric: "
                                  + ", ".join(VISUAL_CRITERIA) + ". Names are case/space-insensitive; listed "
                                  "aliases are mapped; any other name is rejected (invalid_params, allowed names "
                                  "listed). Several entries for one criterion are merged (worst status, findings "
                                  "joined). Criteria not supplied stay UNCERTAIN / 'requires render review'."},
           },
           side_effects="writes qa.json (and a deformation record file when the deformation test runs here); "
                        "does not modify the scene (test poses are applied temporarily and restored)",
           units="meters, pixels",
           limitations="Technical gates only. Shading artifacts, silhouette and material quality are NOT "
                       "measured: visual_review entries are UNCERTAIN unless the caller supplies them. "
                       "Deformation (critical): skinned meshes are gated on skin weights (normalized, no "
                       "unweighted vertices) and on rig.deformation_test - a recorded result is ingested while "
                       "mesh / weights / rig are unchanged, otherwise the test runs here (recorded poses, the "
                       "given poses or standard single-bone poses; see 'deformation'); meshes without an "
                       "armature, bone-parented parts and rigid skins (every vertex on one bone, no edge "
                       "across bones) are NOT_APPLICABLE; NOT_RUN only with the stated reason (armature "
                       "modifier without object, rigging module unavailable, no testable pose). Standard poses "
                       "test single joints only, not combined poses: run rig.deformation_test with the asset's "
                       "real poses. The "
                       "export check is PASS/FAIL only from an export.asset verify result (export_report or "
                       "the asset's recorded last export), otherwise NOT_RUN. Triangle budgets for environment_module and ps1 are "
                       "project assumptions. Inherits the limits of topology.inspect and uv.analyze.",
           examples=[{"object": "Crate", "profile": "small_prop"},
                     {"objects": ["Mech_Body", "Mech_Arm"], "profile": "hero_mech", "asset": "mech",
                      "visual_review": [{"criterion": "silhouette", "status": "REVISE",
                                         "finding": "arm reads as a plain cylinder in the 3/4 view"}]}],
           mutates=False)
def validate(ctx, p):
    active = bpy.context.scene.get(ids.ASSET_KEY)
    excluded_aux = []
    if not p.get("object") and not p.get("objects") and active:
        objs = [o for o in ids.active_asset_collection().all_objects if o.type == "MESH"]
        if not p["include_auxiliary"]:
            excluded_aux = [o.name for o in objs if ids.is_auxiliary(o)]
            objs = [o for o in objs if not ids.is_auxiliary(o)]
        if not objs:
            raise OperationError(f"active asset '{active}' has no mesh objects; give 'object' or 'objects'",
                                 "invalid_params")
    else:
        objs = T._object_list(ctx, p)
    given = {}
    for v in p.get("visual_review") or []:
        c = canonical_criterion(v["criterion"])
        finding = v["finding"] if c == re.sub(r"[^a-z0-9]+", "_", v["criterion"].strip().lower()).strip("_") \
            else f"[{v['criterion']}] {v['finding']}"
        if c in given:
            prev = given[c]
            given[c] = {"criterion": c, "finding": prev["finding"] + "; " + finding,
                        "status": max(prev["status"], v["status"], key=_SEVERITY.get)}
        else:
            given[c] = {"criterion": c, "status": v["status"], "finding": finding}
    prof = PROFILES[p["profile"]]
    budget = p.get("triangle_budget") or prof["triangle_budget"]
    if budget is None:
        raise OperationError("profile 'custom' needs triangle_budget", "invalid_params")
    tex = p.get("texture_size") or prof["texture_size"]
    asset = p.get("asset") or active or "".join(c if (c.isalnum() or c in "_.-") else "_" for c in objs[0].name)
    default_dir = asset if (paths.outputs() / asset / "brief.json").is_file() else os.path.join("qa", asset)
    qa_path = paths.check_output_path(os.path.join(p.get("asset_dir") or default_dir, "qa.json"))
    ev_file = str(qa_path)

    names = [o.name for o in objs]
    topo, uvm, details, extra, tiling = {}, {}, {}, {}, []
    tri_counts, scale_issues, transform_info = {}, [], {}
    for i, o in enumerate(objs):
        ctx.check_cancel()
        ctx.progress(i / len(objs), f"validate {o.name}")
        m, samples = T.inspect_object(o, evaluated=True, seed=ctx.seed, check_cancel=ctx.check_cancel)
        topo[o.name] = m
        details[o.name] = {"topology": m, "topology_samples": samples}
        tri_counts[o.name] = evaluated_triangle_count(o)
        if p["require_uv"] and o.data.uv_layers.active is not None and len(o.data.polygons):
            um, uverd = U.analyze_object(o, texture_size=tex, mirrored_overlap_declared=p["mirrored_uv_declared"],
                                         check_cancel=ctx.check_cancel)
            if p["uv_tiling_declared"] or U.is_tiling(o):
                tiling.append(o.name)
                for v in uverd:          # measured values stay as evidence; they are just not defects here
                    if v["gate"] in ("uv_overlap", "uv_bounds_0_1", "uv_padding_px"):
                        v["status"] = "NOT_APPLICABLE"
                        v["note"] = "tiling UVs declared (mf_uv_tiling / uv_tiling_declared)"
            uvm[o.name] = (um, {v["gate"]: v for v in uverd})
            details[o.name]["uv"] = um
        sc = [round(v, 6) for v in o.scale]
        transform_info[o.name] = {"scale": sc, "rotation_euler": [round(v, 6) for v in o.rotation_euler],
                                  "location": [round(v, 6) for v in o.location]}
        if any(abs(abs(v) - 1.0) > 1e-4 for v in sc) or any(v < 0 for v in sc):
            scale_issues.append(f"{o.name} scale {sc}")

    checks = []

    def add(name, status, observed=None, threshold=None, evidence=""):
        checks.append({"name": name, "status": status, "observed": observed, "threshold": threshold,
                       "evidence": evidence, "critical": name in CRITICAL})

    def where(key):
        bad = [f"{n}={topo[n][key]}" for n in names if topo[n][key]]
        return ("; ".join(bad) + " | " if bad else "") + f"topology.inspect '{key}' per object in {ev_file}#details"

    def total(*keys):
        return sum(topo[n][k] for n in names for k in keys)

    def zero_gate(name, *keys):
        obs = total(*keys)
        add(name, "PASS" if obs == 0 else "FAIL", obs, 0, where(keys[0]))

    zero_gate("nan_inf", "nan_verts")
    zero_gate("zero_area_faces", "zero_area_faces")
    zero_gate("zero_length_edges", "zero_length_edges")
    dup, between = total("duplicate_verts"), total("duplicate_verts_between_shells")
    if between and p["allow_self_intersections"]:
        # consistent with the self_intersection gate: touching/overlapping closed shells are a declared assembly
        add("duplicate_vertices", "PASS" if dup == between else "FAIL", dup - between, 0,
            f"{between} coincident vertices between separate closed shells permitted (overlaps declared intended "
            f"by the caller); " + where("duplicate_verts"))
    else:
        add("duplicate_vertices", "PASS" if dup == 0 else "FAIL", dup, 0,
            (f"{between} of {dup} only coincide between separate closed shells (touching solids): declare "
             f"allow_self_intersections=true instead of welding them; " if between else "") + where("duplicate_verts"))
    zero_gate("duplicate_faces", "duplicate_faces")
    zero_gate("loose_geometry", "loose_verts", "loose_edges")
    if p["allow_open_boundaries"]:
        obs = total("multi_face_edges", "non_manifold_verts")
        add("closed_manifold", "PASS" if obs == 0 else "FAIL", obs, 0,
            f"open boundaries declared ({total('boundary_edges')} boundary edges permitted); " + where("multi_face_edges"))
    else:
        obs = total("non_manifold_edges", "non_manifold_verts")
        add("closed_manifold", "PASS" if obs == 0 else "FAIL", obs, 0, where("non_manifold_edges"))
    si = total("self_intersecting_face_pairs")
    sampled = any(topo[n]["self_intersection_sampled"] for n in names)
    if p["allow_self_intersections"]:
        add("self_intersection", "PASS", si, "declared intended overlaps",
            "intersections declared as intended by the caller; " + where("self_intersecting_face_pairs"))
    else:
        add("self_intersection", "PASS" if si == 0 else "FAIL", si, 0,
            ("sampled subset of triangles; " if sampled else "") + "per object only (inter-object overlaps "
            "are not tested); " + where("self_intersecting_face_pairs"))
    nrm = total("inconsistent_normal_edges", "inverted_shells")
    add("normals", "PASS" if nrm == 0 else "FAIL", nrm, 0,
        "winding consistency + inverted closed shells only; shading artifacts need render review; "
        + where("inconsistent_normal_edges"))

    tris = sum(tri_counts.values())
    add("triangle_count", "PASS" if tris <= budget else "FAIL", tris, budget,
        f"evaluated + triangulated; budget source: {'override' if p.get('triangle_budget') else prof['source']}; "
        f"per object {tri_counts}")

    # ---- UV gates
    uv_names = ["uv_present", "uv_overlap", "uv_bounds", "uv_padding", "texel_density"]
    if not p["require_uv"]:
        for n in uv_names:
            add(n, "NOT_APPLICABLE", None, None, "require_uv=false declared by the caller")
    else:
        missing = [n for n in names if n not in uvm]
        add("uv_present", "PASS" if not missing else "FAIL", len(missing), 0,
            ("objects without UV layer: " + ", ".join(missing)) if missing else "all objects have an active UV layer")
        if not uvm:
            for n in uv_names[1:]:
                add(n, "NOT_RUN", None, None, "no UV layer to analyze")
        else:
            def uv_gate(check, gate, observed_fn, threshold):
                rows = {n: uvm[n][1][gate] for n in uvm}
                sts = [r["status"] for r in rows.values()]
                if "FAIL" in sts:
                    st = "FAIL"
                elif "NOT_RUN" in sts:
                    st = "NOT_RUN"
                elif all(s == "NOT_APPLICABLE" for s in sts):
                    st = "NOT_APPLICABLE"
                else:
                    st = "PASS"
                per = {n: r["observed"] for n, r in rows.items()}
                gated = {n: v for n, v in per.items() if rows[n]["status"] != "NOT_APPLICABLE"}
                na = sorted(n for n in rows if rows[n]["status"] == "NOT_APPLICABLE" and n in tiling)
                add(check, st, observed_fn(gated), threshold,
                    f"uv.analyze '{gate}' at {tex}px per object {per}; {ev_file}#details"
                    + (f"; not gated (tiling UVs declared): {', '.join(na)}" if na else ""))

            def worst_max(per):
                v = [x for x in per.values() if isinstance(x, (int, float))]
                return max(v) if v else None

            def worst_min(per):
                v = [x for x in per.values() if isinstance(x, (int, float))]
                return min(v) if v else None

            first = next(iter(uvm.values()))[0]
            uv_gate("uv_overlap", "uv_overlap", worst_max, 0.001)
            uv_gate("uv_bounds", "uv_bounds_0_1", worst_max, 0)
            uv_gate("uv_padding", "uv_padding_px", worst_min, first["padding_threshold_px"])
            atlas = [o for o in objs if o.name in uvm and o.name not in tiling]
            if tiling:
                extra["uv_tiling_declared"] = sorted(tiling)
            if len(atlas) > 1 and p["texel_density_scope"] == "combined":
                td = combined_texel_density(atlas, tex)
                fa = td["fraction_area_within"]
                extra["texel_density_combined"] = td
                bad = td["objects_outside"]
                # tiling objects use their own repeating texture: each is gated against itself only
                til_bad = sorted(n for n in tiling if uvm[n][1]["texel_density"]["status"] == "FAIL")
                add("texel_density", "NOT_RUN" if fa is None else
                    ("PASS" if fa >= 0.95 and not bad and not til_bad else "FAIL"),
                    None if fa is None else round(fa, 6), 0.95,
                    (f"tiling objects gated per object (failing: {til_bad or 'none'}); " if tiling else "") +
                    f"combined over {len(atlas)} objects sharing one {tex}px texture: fraction of total world area "
                    f"within +/-20% of the combined area-weighted mean {td['mean']} px/m must be >= 0.95 AND every "
                    f"object's own mean must be within +/-20% of it (objects outside: {bad or 'none'}); per-object "
                    f"mean px/m {td['per_object_mean']} (max/min ratio {td.get('object_mean_ratio')}); "
                    "texel_density_scope=per_object checks each object only against itself")
            else:
                uv_gate("texel_density", "texel_density", worst_min, 0.95)

    add("transforms_applied", "PASS" if not scale_issues else "FAIL", scale_issues or "scale = 1 on all objects",
        "scale (1,1,1) +/-1e-4", f"object transforms {transform_info}")
    tex_issues, tex_checked = [], 0
    for o in objs:
        iss, n = _material_issues(o)
        tex_issues += iss
        tex_checked += n
    add("texture_references", "PASS" if not tex_issues else "FAIL", tex_issues or 0, 0,
        f"{tex_checked} image texture nodes checked on {len(objs)} objects"
        + ("" if any(o.material_slots for o in objs) else " (no materials assigned)"))
    d_status, d_obs, d_thr, d_ev, d_detail = _deformation_gate(ctx, objs, p.get("deformation") or {})
    add("deformation", d_status, d_obs, d_thr, d_ev)
    if d_detail:
        extra["deformation"] = d_detail
    exp = p.get("export_report")
    if exp is None:
        rec = qa_path.parent / EXPORT_RECORD
        if rec.is_file():
            try:
                exp = json.loads(rec.read_text(encoding="utf-8"))
            except ValueError as e:
                raise OperationError(f"cannot read export record {rec}: {e}", "bad_export_record")
    elif not isinstance(exp.get("path"), str) or not isinstance(exp.get("verify"), dict):
        raise OperationError("export_report must be the result of export.asset (needs 'path' and 'verify')",
                             "invalid_params")
    checks.append(_export_check(exp, tris, names))

    # ---- visual review: caller findings override the pending defaults
    visual = [given[c] if c in given else {"criterion": c, "status": "UNCERTAIN", "finding": PENDING_FINDING}
              for c in VISUAL_CRITERIA]

    critical_fails = [c["name"] for c in checks if c["status"] == "FAIL" and c["critical"]]
    other_fails = [c["name"] for c in checks if c["status"] == "FAIL" and not c["critical"]]
    report = {
        "asset": asset, "profile": p["profile"], "checks": checks, "visual_review": visual,
        "blocked_export": bool(critical_fails),
        "summary": {
            "critical_fails": critical_fails, "non_critical_fails": other_fails,
            "not_run": [c["name"] for c in checks if c["status"] == "NOT_RUN"],
            "technical_pass": not critical_fails and not other_fails,
            "visual_review_pending": [v["criterion"] for v in visual if v["status"] == "UNCERTAIN"],
            "visual_review_revise": [v["criterion"] for v in visual if v["status"] == "REVISE"],
            "note": "Technical pass is necessary but is not artistic approval.",
        },
        "objects": names, "triangle_budget": budget, "texture_size": tex,
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S"), "blender": bpy.app.version_string,
        "declarations": {k: p[k] for k in ("allow_open_boundaries", "allow_self_intersections",
                                           "mirrored_uv_declared", "require_uv")},
        **extra, "details": details,
    }
    errs = S.validate(report, QA_SCHEMA)
    if errs:
        raise OperationError("internal: qa report does not match qa_report.schema.json", "qa_schema", errs[:10])
    qa_path.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    ctx.artifact(str(qa_path))
    slim = {k: v for k, v in report.items() if k != "details"}
    return {"qa_path": str(qa_path), "report": slim, "blocked_export": report["blocked_export"],
            "objects": [ids.describe(o) for o in objs], "excluded_auxiliary": excluded_aux}
