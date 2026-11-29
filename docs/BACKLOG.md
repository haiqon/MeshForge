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

## From B04 heavy mech (2026-11-29)
14. hard.armor_plate fails "margin too large" on a plain loft face even at margin 0.01.
15. optimization.collision convex_hull rejects its own hull on some parts (max_outside 2e-5..9e-4 m) — tolerance should be relative to part size.
16. uv.auto fails with file_exists on its own earlier uv_checker.png — needs overwrite / unique name.
17. uv.auto margin_px 4 yields 3 px measured padding (fails gate); too many islands (1585 / 27k tris) — see #11.
18. MeshDSL 256-step limit undocumented (document in tool description + USER_GUIDE).
19. Hazard decal with only `color` renders solid — default color2.
20. Edge wear / dirt strength not scale-aware (0.45 invisible at mech scale, 0.85 harsh).
21. LOD and collision objects join the active asset and pollute default renders — exclude by default (tag mf_role).
22. Pistons/cables cannot track two bones (no two-bone constraint helper, e.g. damped-track pair).
23. meshforge_render returns no sheet path field.
24. scene.delete on a socket mesh leaves its SOCKET_* empty.
