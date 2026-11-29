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
14. [DONE: cause was a normal-filtered region also catching small same-facing recess/vent/groove walls; region islands too small for the margin are now skipped with a warning (metrics.region_islands / islands_skipped), failure only when no island survives] hard.armor_plate fails "margin too large" on a plain loft face even at margin 0.01.
15. [DONE: tolerance max(1e-6 m, 1e-3 x hull bbox diagonal), measure includes face non-planarity, reported per part (tolerance, planar_simplified); falls back to the unsimplified triangle hull if planar merging breaks convexity] optimization.collision convex_hull rejects its own hull on some parts (max_outside 2e-5..9e-4 m) — tolerance should be relative to part size.
16. [DONE: uv.auto overwrites its own uv_checker.png; explicit render.view paths stay protected] uv.auto fails with file_exists on its own earlier uv_checker.png — needs overwrite / unique name.
17. uv.auto margin_px 4 yields 3 px measured padding (fails gate); too many islands (1585 / 27k tris) — see #11.
18. [DONE: limit (256 expanded steps, 64 values per repeat) stated in meshforge_execute_recipe / meshforge_validate_recipe descriptions, USER_GUIDE_RU and the error message] MeshDSL 256-step limit undocumented (document in tool description + USER_GUIDE).
19. [DONE: missing color2/color defaults to the contrasting one of hazard yellow / near-black; chosen pair returned in layer.colors] Hazard decal with only `color` renders solid — default color2.
20. Edge wear / dirt strength not scale-aware (0.45 invisible at mech scale, 0.85 harsh).
21. [DONE: mf_role = lod | collision; render.view / contact_sheet / compare_reference and quality.validate leave them out of the default object list (excluded_auxiliary reported; include_auxiliary=true or explicit objects to include). Default export.asset list unchanged] LOD and collision objects join the active asset and pollute default renders — exclude by default (tag mf_role).
22. Pistons/cables cannot track two bones (no two-bone constraint helper, e.g. damped-track pair).
23. [DONE: render.contact_sheet result has sheet = path = images[0]; render.view / compare_reference have path] meshforge_render returns no sheet path field.
24. [DONE: child SOCKET_* empties (mf_socket) are deleted with the object and reported as deleted_sockets; other children keep their world transform] scene.delete on a socket mesh leaves its SOCKET_* empty.

## From B03 reactor (2026-11-29)
25. baking.bake_maps: flat normal map (std 0.002) for procedural material.create materials, no warning.
26. Dirt/edge-wear masks use AO → Cycles bake much dirtier than EEVEE preview (approved look ≠ baked look).
27. topology.repair merge_duplicates welds coincident verts of separate closed shells → non-manifold edges, still returns ok.
28. QA duplicate_vertices critical even for coincident verts of intentionally overlapping shells (inconsistent with declared intersections).
29. hard.recess after hard.vent on another face of same loft fails "margin too large" (order-dependent).
30. hard.vent error doesn't state default slot direction; fails until direction given.
31. uv.auto unwraps buried/hidden faces at full density — no occlusion weighting / hidden-face culling.
32. API: contact sheet lacks single-view/>1024px; scene.delete only `objects`.
33. meshforge_restore_checkpoint {"checkpoint": id} returns list and restores nothing (only system.checkpoint_restore action=restore works).
34. baking.make_baked_material emission_strength double-applies; undocumented.
35. uv.auto: no per-island texel priority (thin tubes blur).
36. cad.revolve_profile rings with different segment counts on shared radius produce coincident verts silently.
