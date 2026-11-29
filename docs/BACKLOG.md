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
25. [DONE: maps.normal.flat / flat_reason + warning when max channel std < 0.01; the reason names the cause (no Bump/Normal Map on the Principled Normal, bump too weak for 8-bit with its strength x distance, or a source that adds no relief). material.create detail bumps are sub-millimetre, so a self-bake stays near-flat by design] baking.bake_maps: flat normal map (std 0.002) for procedural material.create materials, no warning.
26. [DONE as a clear warning, not as matching looks: bake_maps warns and returns ao_mask_materials when base_color/roughness/metallic are baked from materials with AO-node masks (Cycles ray-traces AO, EEVEE is screen-space); material.create / layer info / bake limitations say so. The masks themselves are unchanged - an engine-independent mask (baked AO/curvature attribute) is still open] Dirt/edge-wear masks use AO → Cycles bake much dirtier than EEVEE preview (approved look ≠ baked look).
27. [DONE: two different closed shells are never welded to each other (open patches / face soup still weld, also onto a closed shell); changes.coincident_verts_kept_between_shells + warning; merge_across_shells=true forces the old weld and then reports changes.non_manifold_edges_created_by_weld, introduced_non_manifold and a warning] topology.repair merge_duplicates welds coincident verts of separate closed shells → non-manifold edges, still returns ok.
28. [DONE: topology.inspect counts duplicate_verts_between_shells (clusters whose members each sit in a different closed shell); with allow_self_intersections=true quality.validate duplicate_vertices and the inspect verdict ignore them, other duplicates stay critical; without the declaration the evidence says to declare instead of weld] QA duplicate_vertices critical even for coincident verts of intentionally overlapping shells (inconsistent with declared intersections).
29. [DONE: cause was the same as #14 - the normal region also caught the vent's slot walls (and, in the other order, the recess wall). hard.recess skips islands too small for margin + wall_chamfer; hard.vent uses one island (nearest to center, else largest); both warn and report region_islands / islands_skipped] hard.recess after hard.vent on another face of same loft fails "margin too large" (order-dependent).
30. [DONE: every vent size error states the slot direction used, whether it was the default (longest boundary edge) and the region extent along/across it, with a hint to pass 'direction' (also in error.details); success returns metrics.slot_direction / direction_source] hard.vent error doesn't state default slot direction; fails until direction given.
31. uv.auto unwraps buried/hidden faces at full density — no occlusion weighting / hidden-face culling.
32. API: contact sheet lacks single-view/>1024px; scene.delete only `objects`.
33. [DONE: system.checkpoint_restore has no action default - 'checkpoint' given means restore, none means list; action=list + checkpoint is rejected; result carries action; MCP-level test through Provider.call] meshforge_restore_checkpoint {"checkpoint": id} returns list and restores nothing (only system.checkpoint_restore action=restore works).
34. [DONE: the emission bake now stores colour only (Emission Strength normalised so the strongest material = 1, restored afterwards), the strength is returned/recorded as emission_strength and make_baked_material applies it once by default (explicit emission_strength overrides); documented in both operations] baking.make_baked_material emission_strength double-applies; undocumented.
35. uv.auto: no per-island texel priority (thin tubes blur).
36. [DONE: revolves record their rings; a new revolve whose ring is the same world-space circle as a ring of another revolved object with a different angular step gets a warning + metrics.ring_segment_mismatch; new match_segments=<object> param (or equal 'segments') makes the shared ring vertex-identical. No automatic weld/snap of existing objects] cad.revolve_profile rings with different segment counts on shared radius produce coincident verts silently.

## From B07 modular corridor (2026-11-29)
37. [DONE: env.layout corners='posts' (default): map walls are shortened by one thickness at every corner / T-junction (trimmed mesh variants, new kit params trim_left/trim_right) and a corner_outer post takes the joint, so no two modules interpenetrate (corner_joints 0); legacy corners='overlap' and explicit cells are reported honestly: corner_overlaps list with real extent/volume/coplanar faces, z_fighting_corners + corner_overlap_volume metrics, a z-fighting warning, validate_grid strict_corners=true fails them] Room-corner walls overlap 0.2x0.2x3 m with coplanar exterior/top faces; validate_grid reports corner_joints, overlaps 0 — need mitred/shortened variant or z-fight warning.
38. [DONE: env.layout places corner_outer posts at wall corners/T-junctions (joint) and fills the 0.2 m notch at outer (reflex) corners (fill); metrics.corner_posts {joint, fill}, posts tagged mf_env_corner_post] env.layout from map never uses corner_inner/corner_outer/pillar; outer corners leave a 0.2 m notch.
39. [DONE: new scene.instance: linked-data instances (shared mesh data, own transform) of any managed object, kit metadata + SNAP empties carried over, new UUIDs, managed collection, names checked before any change, rolled back by the operation transaction on failure] No duplicate/instance op for a customised module (linked-data instances).
40. env.kit_module styling only applies to walls; no ceiling-light / floor-pattern options.
41. [DONE: tiling UVs can be declared: mesh custom prop mf_uv_tiling (uv.cube_project tiling=true; set on env.kit_module / env.layout meshes; cleared by unwrap/smart_project/pack/pack_pro/auto) or quality.validate uv_tiling_declared=true -> uv_overlap/uv_bounds/uv_padding NOT_APPLICABLE for those objects (measurements kept in details), texel density gated per object and left out of the combined gate. No trim-sheet op (still open)] Tiling world-space UVs (uv.cube_project) fail critical uv_overlap; need "tiling/trim UV declared" option + trim-sheet op.
42. [DONE: uv.auto target_px_per_m is applied (packer scale capped at the target density; target_reached / target_density_ratio, warning when the tile is too small), so per-module atlases made with the same target + texture_size pass the combined texel_density gate] texel_density gate fails for per-module atlases; uv.auto lacks target px/m.
43. [DONE: env.validate_grid / env.navigation_check without 'collection' use the single layout of the active asset (or of MESHFORGE), fail with ambiguous_collection when there are several, and fall back to loose kit modules only when there is no layout; collection='MESHFORGE' = everything; navigation ignores kit modules outside the scope as collision; result carries 'scope'] env.navigation_check / validate_grid without collection include every kit module in scene.
44. [DONE: env.layout / place_props / lighting sub-collections are created inside the active asset collection, so asset.objects (now also count, direct_objects, sub_collections), scene.inspect scope=asset, QA, render and export defaults include them] asset.objects omits objects in env.layout sub-collection.
45. Category "environment" but ops named env.* (document/alias).
46. [DONE: hard.* region schema: 'angle' documented as RADIANS with degree equivalents, 'normal' as object space; selector schema: region mode/space enums + descriptions, DEGREES stated for max_angle_deg/min_angle_deg (a bad mode is rejected by the schema with the allowed values)] hard.recess region angle units missing in schema; geometry.query region mode enum only in error.
47. [DONE: snap empties are named SNAP_<module>_<snap> (kit_module, layout, scene.instance): no .001 suffixes, stable per module] snap_empties global names (SNAP_left.001) — not stable per module.
48. Contact sheet for grid-spread kits: tiny cells; need per-module sheet / interior camera preset.
49. uv.auto ~2.9 s per small module (slow for kits).
50. One qa.json per asset; multi-GLB kits have no per-file export record.

## From B08 control room (2026-11-29)
51. env.kit_module board_form + chamfer produces degenerate geometry (zero-length edges, dup verts, zero-area faces) → kit output fails QA critically.
52. env.navigation_check single-level: cannot reach raised platform via steps; no way to declare steps/platform walkable.
53. scene.delete leaves empty layout sub-collection → env.layout same name fails already_exists; no collection removal op.
54. render.contact_sheet has no interior/cutaway mode.
55. quality.validate on 161 objects ~2 min per run.
56. scene.inspect truncates at 200 objects, no paging; meshforge_inspect_scene rejects include_auxiliary.
57. Collision naming inconsistent (-convcolonly vs -colonly for boxes); no box-from-bounds op.
58. env.collision_proxies can't close window openings or merge coplanar floor/ceiling boxes.
59. Kit windows one grid module only; no glazing/mullion option.
60. Board-form grooves ~600 tris/wall, barely visible under concrete preset noise.
61. bare_metal preset on plain box → blown-out white face.
62. Emissives don't light review renders; indoor lighting flat (env.lighting_setup untried).
63. Hand-made collision meshes not tagged auxiliary (mf_role) — needs a tagging op/param.
