# B03 — Reactor (run through the MCP server, 2026-11-29)

Asset `B03_reactor`, profile `large_prop`, budget 30 000 tris, target Godot GLB. Blender 4.5 LTS, running MCP server driven only from Python
(`work/bench/mf.py` -> `tools/mcp_client.py`). Drivers: `work/bench/b03_lib.py` (helpers), `b03_blk.py` (brief + 2 blockouts), `b03_build.py` (pass 0 recipe),
`b03_pass1.py` + `b03_pass2_delta.py` (passes 1-2, full recipe rebuilt each pass), `b03_post.py` (join, inspect, UV), `b03_bake.py`, `b03_final.py` (baked material, renders, QA, export),
`b03_vr.json` (visual review). No src/ or tests/ changes, no git, server not restarted. Wall time about 20 minutes, of which 5.3 min is the bake.

Verdict up front: technically valid static prop with a real baked 2K PBR atlas embedded in the GLB. Visually it is a clean mid-detail game prop,
NOT artist-level work: 2 of 8 rubric criteria REVISE, 1 UNCERTAIN; the baked normal map is flat and texel density is low (256 px/m).

## Brief (brief.json) and assumptions
Sci-fi industrial fusion reactor core unit, ~2.5 m tall, ~1.8 m footprint: cylindrical containment vessel with layered banded rings, coolant pipes looping to the base,
maintenance hatch, access ladder/railing, bolted flanges, cable bundles, warning panels, glowing core window. 30k tris, Godot GLB.
Assumptions: front = -Y, up = +Z, metres; no reference images, original design; service side asymmetric (pipes + pump on +X, ladder on -X, cables front-left);
one joined mesh, one 2K atlas, baked base_color / roughness / metallic / normal / ao / emission; no LOD, collision or rig (not in the brief).

## Blockout choice
`blockout_A_sheet.png` (tall tiered vessel on an octagonal plinth, pipe riser and pump on one side, ladder on the other) vs `blockout_B_sheet.png`
(squat wide vessel with a belt and 4 symmetric pillars). Picked A: tiered outline with flange steps reads as a pressure vessel and has an asymmetric service side;
B reads as a plain barrel in every ortho view. Carried from A's critique: footprint was 1.9 m -> plinth reduced to 1.8 m.

## What was built (recipe.json = final pass-2 MeshDSL recipe, 238 steps, validated then executed atomically in ~1 s)
1.805 x 1.815 x 2.500 m, 21 100 triangles (budget 30 000), 113 parts joined into one mesh `B03_Body` (196 closed shells), 9 procedural materials baked to 1 material.
* `cad.revolve_profile`: vessel body (one 21-point profile, 48 segments), then layered ring solids over it: skirt, 2 steel bands, 2 flange pairs each with a gasket ring,
  top collar, cap, hazard collar, pipe flanges, hatch collar + domed door, 3 instrument ports, cable glands; partial-angle revolves for the window frame and glass.
* `surface.loft` (chamfered rect sections): octagonal 2-tier plinth, 7 neck ribs, pump block, junction box, clamps, saddles, straps, stiffeners, warning panels, LEDs.
* `surface.sweep`: 3 coolant risers with modelled bends, loop pipe around the back down to a floor flange, ladder rails with top hoop, guard rail.
* `hard.fastener`: 90 hex bolts/nuts (2 flange pairs bolted from both sides, collar, hatch ring, plinth anchors). `hard.cable` x3 (bundle junction box -> upper shell, clamped at both flanges).
* `hard.recess` (pump service panel, junction box door), `hard.vent` (pump, 5 slots). `geometry.primitive`: torus ring header, hatch hand wheel, ladder rungs.
* Materials: painted vessel (edge wear + dirt + scratches), painted base, dark bare metal, brushed steel, copper, hazard decal, cyan emissive, rubber, yellow paint.

## Passes (same cameras, BEFORE cells = pass 0)
| pass | sheet | seen | change |
|---|---|---|---|
| 0 | `pass0.png` (18 120 tris) | core window not glowing (glass solid was buried inside the frame solid - my modelling error); dome and upper shell bare; pump/junction box plain boxes; paint nearly white | - |
| 1 | `pass1.png` (20 572) | window visible but emission clipped to white | glass made proud of frame; ring header + 6 saddles on the dome; 12 upper-shell straps; 5 lower stiffeners; 3 instrument ports; pump recess + vent; junction box recess; darker paint |
| 2 | `pass2.png` (21 100) | window reads cyan; cap gets an accent | emission 8 -> 3; cable glands; hazard collar on cap |
| final | `final.png`, `final_hero_mat.png`, `final_front_mat.png`, `final_rear_mat.png`, `final_hero_clay.png` | baked material assigned; see review | bake only |
Stopped after 2 geometry passes (time budget); REVISE items below were not fixed.

## Visual review of the final state (all images above were opened and looked at; same text is in qa.json)
| criterion | status | visible evidence |
|---|---|---|
| silhouette | PASS | tiered vessel (plinth, skirt, 2 wide flange pairs, neck, dome, cap) reads at thumbnail size; pipe riser, ladder hoop and pump break symmetry. Still a compact barrel outline; plan view is almost a plain octagon |
| proportion | PASS | 2.5 m on a 1.8 m plinth; 0.68 m flanges over 0.47-0.56 m shell; ladder and hatch plausible vs human scale. Pump and junction box slightly small |
| shape_hierarchy | PASS | three levels visible (tiers / flanges, ribs, pipes, hatch, window / bolts, straps, saddles, vent). Dome crown and plinth faces plain |
| functional_plausibility | REVISE | flanges bolted both sides, pipes flanged, loop pipe supported, cables clamped. But no real hatch hinge/latch, instrument ports read as stuck-on tilted discs, ladder leads to a dome with no platform, guard rail on a 0.15 m ledge, pipes enter the shell without nozzles |
| surface_shading | PASS | smooth revolved shells with crisp steps, flat chamfers, backface_fraction 0.0; ring header (40 segments) visibly faceted at 1100 px |
| detail_distribution | REVISE | detail clusters front-left and on the pipe side; back lower shell, plinth sides and dome crown sparse; no baked micro detail (normal map flat) |
| material_contrast | PASS | shell / black flanges / steel / copper / yellow / hazard / cyan glow separate clearly in the baked render. Baked dirt is far heavier than the EEVEE preview (brown grime bands under flanges, on the skirt); small yellow sign baked grey; thin rungs blurred |
| reference_fit | UNCERTAIN | no reference; every brief feature is present as geometry |

## Topology / UV
`topology_inspect.json` (after join): closed manifold, 196 closed shells, 0 non-manifold, normals consistent, 7 022 intersecting face pairs declared as intended assembled overlaps;
**16 duplicate vertices -> critical FAIL**, first export attempt was correctly blocked by QA. Cause: hazard collar ring (32 segments) and body rim (48 segments) share r = 0.20, z = 2.40, so 16 vertices coincide.
`topology.repair` (merge_duplicates) welded them and turned the defect into 16 non-manifold edges (`repair_report.json`, `topology_inspect_after_repair.json`) -> restored checkpoint `b03_before_repair`,
then moved the collar shell (192 verts) up 1 mm with `geometry.transform_elements` -> all gates PASS (`topology_inspect_final.json`). UVs and bake are unaffected (rigid 1 mm shift).
Note: this 1 mm fix is NOT in recipe.json; replaying the recipe reproduces the 16 duplicates (fix in recipe would be collar r0 = 0.201).
`uv.auto` one 2K atlas, 25.7 s: 812 islands, fill 0.72, overlap 3.5e-5, min padding 7 px, texel density 256 px/m (CV 0.03), mean angle distortion 4.3 deg (`uv_auto.json`, `uv_layout.png`, `uv_checker.png`).
256 px/m is low for a 2.5 m prop: 46 m2 of surface is unwrapped, much of it hidden (plinth underside, shell under flanges/rings, buried ends).

## Bake (`bake_report.json`, `textures/`)
`baking.bake_maps` Cycles CPU, 2048 px, 16 samples, margin 8, 6 maps, 320.7 s. `baking.make_baked_material` -> `B03_Baked` (reported gltf_friendly, no issues).
| map | file | mean / std | note |
|---|---|---|---|
| base_color | B03_base_color.png 1.32 MB | 0.39 / 0.250 | paint, copper, hazard stripes, edge wear, heavy dirt - looked at |
| roughness | B03_roughness.png 2.95 MB | 0.57 / 0.257 | not looked at |
| metallic | B03_metallic.png 0.62 MB | 0.50 / 0.490 | not looked at |
| normal | B03_normal.png 0.09 MB | (0.5, 0.5, 1.0) / 0.002 | effectively FLAT: no procedural bump and no high-poly source was baked |
| ao | B03_ao.png 1.90 MB | - | not looked at |
| emission | B03_emission.png 0.06 MB | - | window + LEDs |
Only base_color was opened as an image; the other maps were judged through the final renders and statistics only.

## QA (`qa.json`, `qa_table.md`) and export (`export_report.json`)
All gates PASS on the second run: 21 100 / 30 000 tris, closed manifold, duplicates 0, normals, uv_overlap 3.5e-5 (< 0.001), uv_padding 7 px (>= 4), texel_density 0.996, texture_references 0 missing,
self_intersection PASS only as "declared intended overlaps", deformation NOT_APPLICABLE.
`meshforge_export_asset` GLB profile godot, verify PASS: 1 mesh, 21 100 triangles, bounds error 0.0, 1 material, 4 images after re-import, 0 missing. `B03_reactor.glb` 7.06 MB, `B03_reactor.blend` saved.
| check | status |
|---|---|
| geometry / UV gates | PASS (after the 1 mm collar fix) |
| baked PBR maps in GLB | PASS (4 embedded images after re-import; normal map carries no detail) |
| GLB round trip in Blender | PASS |
| Godot import (`godot_smoke.json`) | **NOT_RUN** - no Godot executable on this machine; the GLB has never been opened in Godot |
| LOD / collision | NOT_RUN (not in brief) |
| repeat / changed-seed run | NOT_RUN |
| look of the GLB in a real-time engine | NOT_RUN (final renders are Blender EEVEE with the baked material) |

## Problems found in MESH FORGE
1. `baking.bake_maps` normal map is flat (std 0.002) for materials built by `material.create` with procedural detail/bump: the baked asset loses all micro surface detail; nothing warns about it.
2. Dirt/edge-wear masks use the AO node: the Cycles bake gives far heavier dirt than the EEVEE preview used for the review passes (grime bands, a small yellow panel baked grey). What you approve in the contact sheet is not what gets baked.
3. `topology.repair merge_duplicates` welds coincident vertices of two different closed shells and turns "16 duplicate verts" into "16 non-manifold edges"; it reports this in `delta` but still returns ok. For assembled multi-shell meshes the duplicate-vertex gate (critical) cannot be cleared by the repair op; there is no "ignore duplicates across shells" option in QA or repair.
4. `quality.validate` duplicate_vertices is critical even for coincident vertices of separate intentionally overlapping shells, while 7 022 intersecting face pairs can be declared intended. Inconsistent.
5. `hard.recess` after `hard.vent` on another face of the same loft fails with "margin 0.035 is too large for the region" on a 0.52 x 0.50 m face (same as B04 #2); recess first, then vent works.
6. `hard.vent` width/height vs `direction`: default direction is not stated in the error; the first call failed with region_extent [0.5, 0.26] vs vent [0.18, 0.3] until `direction` was given explicitly.
7. `uv.auto` unwraps hidden/buried surfaces at full density (46 m2 -> 256 px/m at 2K); there is no occlusion-aware down-weighting or removal of hidden faces after join.
8. `meshforge_render` (contact sheet) has no single-view / >1024 px option; hero views need `render.view`. `meshforge_validate_recipe` returns status "valid" while other tools return "ok"; `scene.delete` takes `objects` only (no `object`), unlike most ops.
9. `meshforge_restore_checkpoint` called with `{"checkpoint": id}` returned status ok with a checkpoint list and restored nothing; only `system.checkpoint_restore` with `action: "restore"` restored. A silent no-op on a restore call is dangerous.
10. `baking.make_baked_material emission_strength`: the baked emission already contains the source strength, so passing the original strength (3) double-applies it (window clipped to white); the schema does not say so.
11. Thin tubes (14-20 mm rungs/rails) blur at atlas density; no per-object/per-island texel priority in `uv.auto`.
12. `cad.revolve_profile` rings with different segment counts on a shared radius silently produce coincident vertices that only surface as a critical QA failure after join.

## Not done
Godot import, LOD, collision, high-poly -> low-poly normal bake, hidden-face removal, fixing the REVISE items (hatch hinge/latch, nozzles, platform, back-side detail), third refinement pass, repeat/changed-seed run, inspection of roughness/metallic/ao/emission images.
