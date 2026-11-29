# SPDX-License-Identifier: GPL-3.0-or-later
"""quality.validate - runs the QUALITY_STANDARD technical gates and writes qa.json.

A technical PASS is necessary but is not artistic approval: every visual criterion stays
"UNCERTAIN / requires render review" until the caller supplies its own finding."""
from __future__ import annotations

import json
import os
import time

import bpy

from ..core import ids, paths
from ..core import schema as S
from ..core.registry import operation, OperationError
from ..core.schema import OBJ_REF
from . import topology as T
from . import uv as U

# Embedded copy of quality/qa_report.schema.json (the repo file is not shipped inside the extension;
# tests/blender/test_quality.py asserts both stay identical).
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

VISUAL_CRITERIA = ["silhouette", "proportions", "shading", "wireframe_topology", "materials", "uv_checker"]
PENDING_FINDING = "requires render review"

CRITICAL = {"nan_inf", "zero_area_faces", "zero_length_edges", "duplicate_vertices", "duplicate_faces",
            "closed_manifold", "normals", "self_intersection", "triangle_count", "uv_overlap",
            "texture_references"}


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


@operation(name="quality.validate", category="quality",
           summary="Run QUALITY_STANDARD technical gates on meshes and write qa.json",
           params={
               "object": OBJ_REF,
               "objects": {"type": "array", "items": OBJ_REF, "maxItems": 256},
               "profile": {"enum": sorted(PROFILES), "default": "small_prop"},
               "asset": {"type": "string", "minLength": 1, "maxLength": 63, "pattern": r"[A-Za-z0-9_.\-]+",
                         "description": "Asset name for the report; default: first object's name."},
               "triangle_budget": {"type": "integer", "minimum": 1,
                                   "description": "Overrides the profile budget (required for profile custom)."},
               "texture_size": {"type": "integer", "minimum": 16, "maximum": 16384,
                                "description": "Texture size for texel density / padding; default by profile."},
               "asset_dir": {"type": "string", "minLength": 1,
                             "description": "Directory for qa.json (relative = under the MESH FORGE outputs "
                                            "dir). Default: qa/<asset>."},
               "allow_open_boundaries": {"type": "boolean", "default": False,
                                         "description": "Declare the asset an open sheet (boundaries permitted)."},
               "allow_self_intersections": {"type": "boolean", "default": False,
                                            "description": "Declare intersections as intended assembled overlaps."},
               "mirrored_uv_declared": {"type": "boolean", "default": False},
               "require_uv": {"type": "boolean", "default": True,
                              "description": "False: UV checks become NOT_APPLICABLE (e.g. vertex-colour assets)."},
               "visual_review": {"type": "array", "maxItems": 64, "items": {
                   "type": "object", "required": ["criterion", "status", "finding"], "additionalProperties": False,
                   "properties": {"criterion": {"type": "string", "minLength": 1},
                                  "status": {"enum": ["PASS", "REVISE", "UNCERTAIN"]},
                                  "finding": {"type": "string", "minLength": 1}}},
                   "description": "The caller's own critique of real renders. Criteria not supplied stay "
                                  "UNCERTAIN / 'requires render review'."},
           },
           side_effects="writes qa.json; does not modify the scene", units="meters, pixels",
           limitations="Technical gates only. Shading artifacts, silhouette and material quality are NOT "
                       "measured: visual_review entries are UNCERTAIN unless the caller supplies them. "
                       "Deformation and export gates are reported NOT_RUN/NOT_APPLICABLE here (run the "
                       "rigging / export checks). Triangle budgets for environment_module and ps1 are "
                       "project assumptions. Inherits the limits of topology.inspect and uv.analyze.",
           examples=[{"object": "Crate", "profile": "small_prop"},
                     {"objects": ["Mech_Body", "Mech_Arm"], "profile": "hero_mech", "asset": "mech",
                      "visual_review": [{"criterion": "silhouette", "status": "REVISE",
                                         "finding": "arm reads as a plain cylinder in the 3/4 view"}]}],
           mutates=False)
def validate(ctx, p):
    objs = T._object_list(ctx, p)
    prof = PROFILES[p["profile"]]
    budget = p.get("triangle_budget") or prof["triangle_budget"]
    if budget is None:
        raise OperationError("profile 'custom' needs triangle_budget", "invalid_params")
    tex = p.get("texture_size") or prof["texture_size"]
    asset = p.get("asset") or "".join(c if (c.isalnum() or c in "_.-") else "_" for c in objs[0].name)
    qa_path = paths.check_output_path(os.path.join(p.get("asset_dir") or os.path.join("qa", asset), "qa.json"))
    ev_file = str(qa_path)

    names = [o.name for o in objs]
    topo, uvm, details = {}, {}, {}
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
    zero_gate("duplicate_vertices", "duplicate_verts")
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
                add(check, st, observed_fn(per), threshold,
                    f"uv.analyze '{gate}' at {tex}px per object {per}; {ev_file}#details")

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
    rigged = [o.name for o in objs if any(m.type == "ARMATURE" for m in o.modifiers)]
    if rigged:
        add("deformation", "NOT_RUN", None, "no collapse in test poses; weights normalized 1e-4",
            f"armature-deformed objects {rigged}: run the rigging deformation tests")
    else:
        add("deformation", "NOT_APPLICABLE", None, None, "no armature modifiers on the validated objects")
    add("export", "NOT_RUN", None, "round-trip without transform/scale change",
        "export validation is a separate step (export module)")

    # ---- visual review: caller findings override the pending defaults
    given = {v["criterion"]: v for v in p.get("visual_review") or []}
    visual = []
    for c in VISUAL_CRITERIA:
        visual.append(dict(given.pop(c)) if c in given else
                      {"criterion": c, "status": "UNCERTAIN", "finding": PENDING_FINDING})
    visual += [dict(v) for v in given.values()]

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
        "details": details,
    }
    errs = S.validate(report, QA_SCHEMA)
    if errs:
        raise OperationError("internal: qa report does not match qa_report.schema.json", "qa_schema", errs[:10])
    qa_path.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    ctx.artifact(str(qa_path))
    slim = {k: v for k, v in report.items() if k != "details"}
    return {"qa_path": str(qa_path), "report": slim, "blocked_export": report["blocked_export"],
            "objects": [ids.describe(o) for o in objs]}
