# Backlog (from benchmark runs, 2026-11-29)
Source: reports/B01/iteration_log.md, reports/B02/README.md, reports/B10/README.md

1. [DONE] cad.sketch_extrude: solid_check_failed on tiny relative volume error (2.7e-6) with non-zero offset — use relative tolerance ~1e-4.
2. [DONE: status stays "valid" (nothing executed), documented in tool descriptions/USER_GUIDE; every recipe result has booleans valid/executed] meshforge_validate_recipe returns status "valid" (others "ok") — document or unify.
3. [DONE: errors carry step/index/id/op and spell them in message; run-time failures add failed_step_id, failed_op, error.step.object] Recipe errors identify only steps[N] — include op name and step id.
4. [DONE: allow_defects keeps zero-area/duplicate faces, loose edges (new edges param) and loose verts; counted in metrics.defects + warning] geometry.mesh_from_data rejects zero-area/duplicate faces; no op creates loose edges — add allow_defects=true for fixtures.
5. [DONE] topology.repair reports duplicate_faces_removed 0 while delta shows 1→0 (removed by weld) — attribute correctly.
6. [DONE: topology.repair fix_new_ngons = quads (default) | triangulate | none; only n-gons created by remove_degenerate are touched] Repair can leave n-gons after dissolving degenerate slivers — optional triangulate/retopo of touched faces.
7. [DONE] Contact sheet lacks a normals/backface cell — flipped faces invisible in review.
8. topology.remesh Hausdorff dominated by intentionally removed interior faces — report outer-surface deviation separately.
9. [DONE] rig.pose wraps out-of-range eulers instead of clamping; no per-bone "clamped" flag.
10. quality.validate: no rigid-rig gate (limits, pose tests); self-intersection only per object (no inter-part overlap check for assemblies).
11. uv.auto fragments hard-surface parts (469 islands / 5.2k tris at 60°) — smarter seam merging for hard surface.
12. [DONE] Bone local axes not reported — rig.armature_create/inspect should report local axes for limits.
13. [DONE sharp-by-angle; weighted normals pending] Revolved CAD parts render faceted (flat shading) — auto smooth-by-angle + weighted normals for cad.revolve_profile output.
