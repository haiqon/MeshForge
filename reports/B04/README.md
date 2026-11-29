# B04 — Heavy mech for Godot (run through the MCP server, 2026-11-29)

Asset `B04_heavy_mech`, profile `hero_mech`, budget 40 000 tris, target Godot GLB. Blender 4.5 LTS headless, MCP at 127.0.0.1:55470,
client `tools/mcp_client.py`. Drivers in `work/bench/`: `b04_lib.py` (helpers), `b04_blk.py` (brief + blockouts), `b04_build.py`
(MeshDSL recipes), `b04_post.py` (join per bone, topology), `b04_uv.py`, `b04_rig.py` (rig, limits, poses), `b04_opt.py` / `b04_col2.py` /
`b04_relod.py` (LOD, collision), `b04_final.py` (QA, export, Godot smoke). No src/ or tests/ changes.

Verdict up front: technically valid, rigged, exportable asset with a readable original silhouette. Visually it is a clean
mid-detail blockout-plus, NOT a finished hero-quality art asset (3 of 8 rubric criteria REVISE, 2 UNCERTAIN, see below).

## Brief (brief.json)
Original bipedal heavy mech, brutalist sci-fi, ~3.5 m, digitigrade legs with hydraulic rams and pinned joints, wide toed feet, waist
turret ring, asymmetric shoulders, modular weapon sockets with pods attached by `kitbash.attach`, vents/exhaust, torso-arm cables,
rigid ~12-bone rig, LOD 1/0.5/0.25, convex collision, GLB for Godot. Assumptions: front = -Y, up = +Z, metres, no reference images,
procedural materials (not baked), pose tests only (no animation clips).

## Blockout choice
`blockout_A_sheet.png` (wide low bunker torso, Z-shaped reverse-knee legs, cannon over one shoulder) vs `blockout_B_sheet.png`
(upright humanoid brute). Picked A: non-humanoid outline, open negative space in the legs in side view, asymmetry already readable
in front/top views; B reads as a generic humanoid robot. Carried forward from A's critique: thicker legs, bigger feet.

## What was built
3.35 x 3.05 x 3.82 m (hull top 3.2 m, exhaust stacks 3.45 m, 3.82 m with the top cannon - taller than the ~3.5 m brief),
27 300 triangles, 20 mesh objects after joining per bone, 7 materials, 8 socket empties, armature `B04_Rig` (13 bones).
`recipe.json` holds TWO MeshDSL recipes (142 + 144 steps; the server limits a recipe to 256 steps), both validated then executed atomically (2.2 s + 0.3 s).
* `surface.loft` (chamfered-rect and circle sections): torso bunker, cockpit prow, pelvis, thighs, shins, metatarsals, soles, toes, heels,
  shoulder blocks, arms, armour plates, hubs/pins, turret rings, stacks, barrels. Used instead of `cad.*` because the running server's cad ops are flat shaded (see problems).
* `hard.recess`: torso front/left/right/top panels, cockpit nose, exhaust stack bores. `hard.vent`: backpack (7 slots), both shoulder blocks (4 slots). `hard.panel_lines`: hatch seam around the cockpit.
* `hard.piston` x6: knee and ankle rams per leg (bore 0.17 / 0.16 m), elbow rams (0.075 m), each between two lug blocks.
* `hard.hinge` x4: toe hinges (240 mm, 45 mm pin). `hard.fastener`: 71 hex bolts (hip hubs, knee caps, turret ring, cockpit frame posts and brow beam, thigh plates, pauldrons).
* `hard.socket` x8: `shoulder_L/R` (square, on the torso flanks), `weapon_L/R` (forearm ends), `hardpoint_top` (pedestal over the left shoulder), plus the three pod flanges.
* `kitbash.attach` x3: twin autocannon pod -> `weapon_R`, heavy short-barrel pod -> `weapon_L`, long cannon -> `hardpoint_top` (asymmetry: heavy left side).
* `hard.cable` x4 from the backpack to shoulder blocks / upper arms.
* Materials: `B04_Hull` and `B04_Plate` (painted_metal + edge_wear + dirt layers), `B04_Frame` (dark bare metal), `B04_Steel`, `B04_Hazard` (hazard decal), `B04_Glow` (emissive visor, sensor, shoulder lights), `B04_Rubber`.

## Passes and critique (same cameras: `pass0_cams.json`, BEFORE cells in each later sheet)
| pass | sheet | seen | change |
|---|---|---|---|
| 0 | `pass0.png` (25 604 tris) | legs and rams too slender under a 1.7 m wide torso; feet small; no tertiary detail on frames/plates | - |
| 1 | `pass1.png` (26 992) | thighs 0.44->0.52 m, shins 0.36->0.42 m, wider soles/toes, ram bores 0.115/0.10 -> 0.15/0.13, bolts on frame posts, brow, thigh plates | legs now carry the hull in front view; side view still top heavy |
| 2 | `pass2.png`, `pass2_hero_mat.png`, `pass2_rear_clay.png` (27 300) | shoulder vents, hazard strips on knee guards/groin. Seen at 1100 px: hazard strips rendered solid black, edge wear/dirt invisible, ankle rams thin | - |
| 3 | `pass3_left_mat.png`, `final.png` | edge_wear 0.45->0.85, hazard decal given `color` + `color2`, ram bores 0.17/0.16 | stripes and worn edges now visible (`pose_*.png`); edge wear is now rather strong/white on plate edges |
Stopped after 3 passes (default limit).

## Visual review of the final state (final.png, pass2/pass3 1100 px renders, three pose renders were looked at)
* silhouette PASS - reverse-knee walker with open Z legs, bunker torso, offset top cannon, heavier left shoulder; readable at thumbnail size and in all three poses.
* proportion REVISE - torso + arms span 3.35 m over a 2.2 m stance; forearms make a long horizontal band at pelvis height; metatarsals/ankle rams still light under the hull.
* shape_hierarchy UNCERTAIN - primary/secondary/tertiary levels exist, but large planes (torso flanks and slopes, shoulder blocks, forearms) have no secondary breakup.
* functional_plausibility REVISE - pins, hubs, lugs, bolted ring and flange sockets are real geometry; rams and cables do not track in poses, cables end on bare surfaces, hips/shoulders have no visible actuator.
* surface_shading PASS - crisp flat chamfers of one scale, smooth cylinders, no shading artifacts seen.
* detail_distribution REVISE - detail clusters at leg joints, cockpit frame, shoulder fronts; torso sides/top, forearms, cannon body are bare.
* material_contrast PASS - hull / plates / black frame / steel separate clearly, hazard and emissive accents restrained. Caveat: procedural, not baked.
* reference_fit UNCERTAIN - no reference used.

## Topology / UV
`topology_inspect.json`: all 20 meshes pass every gate (closed manifold shells, no duplicates/degenerates, consistent normals); overlapping shells declared as intended
(3 710 intersecting face pairs between assembled parts). No repair was needed, `topology.repair` was not run.
`uv.auto` on all 20 objects as one 2K atlas (58 s): 1 585 islands, fill 0.657, overlap 0, min padding 7 px, 99.8 % of area within +/-20 % texel density (`uv_layout.png`).
The first run with `margin_px` 4 measured 3 px padding and failed the QA gate; rerun with 8.

## Rig and poses (`rig_limits.json`, `pose_log.json`)
13 bones: root, hips, torso, thigh/shin/foot L/R, shoulder/forearm L/R. `rig.bind_rigid` bone_parent, 17 parts (3 weapon pods follow their socket flange).
Limits (local euler, rad): torso yaw Y +/-1.2; thigh X +/-0.7; shin X +/-0.8; foot X +/-0.5; shoulder X -1.6..0.6; forearm X +/-1.0; hips rotation locked; other axes locked.
| pose | render | result |
|---|---|---|
| crouch | `pose_crouch.png` | thigh -0.35, shin +0.65, foot -0.30, hips translated (0.052, -0.491) m from FK math: both soles stay at z = 0.000 and the same y as rest (measured with `meshforge_query_geometry`) |
| stride | `pose_stride.png` | stance foot z = 0.000, swing foot lifted 0.068 m and 0.44 m forward, torso yaw 0.2, arms counter-swing |
| aim | `pose_aim.png` | torso yaw 0.6, right arm raised 0.3 rad, feet unchanged |
| over-limit | `pose_overlimit.png` | torso 2.5 -> 1.2, thigh_L (1.5, 0.4, 0) -> (0.7, 0, 0), forearm_R -2.0 -> -1.0: clamped, not wrapped |
Visible in the pose renders: rams and cables stay with a single bone, so ram rod ends leave their lower lugs and cables stretch/penetrate when joints move. No IK, no animation clips. Limits are Blender constraints and are not carried by glTF.

## LOD (`lod_report.json`) and collision (`collision_report.json`)
`optimization.lod` per mesh, ratios 1 / 0.5 / 0.25: 27 300 / 13 650 / 6 814 triangles. Worst Hausdorff distance to LOD0 over all parts: 8.3 mm (LOD1), 28.7 mm (LOD2);
limit 3 % of each part's bbox diagonal (88 mm for the pelvis), all levels within limit. This is geometric deviation per part; no silhouette-image comparison of the whole mech was made and the LOD renders were not looked at.
LOD1/LOD2 exported as separate static GLBs (no rig), round trip PASS.
`optimization.collision`, Godot naming `<name>-convcolonly`, parented to the source part: 15 shapes, 1 834 triangles. 10 are convex hulls
(torso, thigh_R, soles, shoulder blocks, forearms, 2 pods); 5 fell back to axis-aligned boxes (pelvis, thigh_L, shin_L, shin_R, top cannon) because the hull op rejected its own result - boxes around the tilted thigh/shin are loose.

## QA (`qa.json`, `qa_table.md`) and export
All technical gates PASS: 27 300 / 40 000 tris, closed manifold, normals, uv_overlap 0, uv_padding 7 px, texel_density 0.998; self_intersection PASS only as "declared intended overlaps"; `deformation` NOT_APPLICABLE (rigid rig - no gate covers it).
`meshforge_export_asset` GLB profile godot, verify PASS: 35 mesh objects (20 + 15 collision), 29 134 triangles, 7 materials, 1 armature, 13 bones, bounds error 7e-7 m. `B04_heavy_mech.glb` 1.47 MB, `.blend` saved.
`export.godot_smoke`: **NOT_RUN** - no Godot executable on this machine. The GLB has never been opened in Godot.
| check | status |
|---|---|
| geometry / UV gates | PASS |
| GLB round trip in Blender | PASS |
| LOD1 / LOD2 GLB round trip | PASS |
| Godot import | NOT_RUN |
| baked textures | NOT_RUN (GLB carries flat material factors only; edge wear, dirt, hazard stripes are Blender-procedural and are lost in Godot) |
| animation clips | NOT_RUN (none authored) |
| repeat / changed-seed run | NOT_RUN |

## Problems found in MESH FORGE
1. The running server does not expose the BACKLOG "DONE" fixes: `cad.sketch_extrude` / `cad.revolve_profile` have no `smooth_angle_deg`, `rig.pose` returns no requested/applied/clamped fields (clamping itself works). Server was not restarted after the fixes.
2. `hard.armor_plate` fails with "margin ... too large for the region" on a plain 0.73 x 0.9 m loft side face (`region {normal:[1,0,0]}`) for margin 0.06 and 0.01 (object had recess/vent/panel line on other faces). Plates were built as lofts instead.
3. `optimization.collision` convex_hull rejects its own hull ("convex: false, max_outside 2e-5..9e-4 m") on 6 of 15 parts; `simplify_planar=false` rescued only the torso. Mirrored thigh_R passes while thigh_L fails. Tolerance looks too tight / not scale aware.
4. `uv.auto` ran 56 s and then failed with `file_exists` on `uv/uv_checker.png` from the earlier run - no overwrite option, the check happens after the work. Workaround: different `asset_dir`.
5. `uv.auto` with `margin_px` 4 produced 3 px measured padding and fails the 4 px gate; 1 585 islands for 27k tris (backlog 11 still applies).
6. Recipe limit of 256 steps is undocumented in the tool description; the error only appears at validation. Recipe failures still name only `steps[N]`.
7. Material `decal` layer with pattern `hazard` and only `color` set renders solid `color` (strip looked fully black); needs `color2`. Default should contrast with the base or the schema should say so.
8. `edge_wear` 0.45 / `dirt` 0.45 were invisible at asset scale in EEVEE; 0.85 is visible but harsh. Dirt stays barely visible. No guidance on scale.
9. LOD and collision objects join the active asset, so default `meshforge_render` / `render.view` then draws rest-pose LOD copies and hulls over the posed mesh (first pose renders were contaminated). Renders needed an explicit `objects` list.
10. `hard.piston` / `hard.cable` have no way to follow two bones (no stretch-to / second anchor), so every rigid-rig pose shows detached rams. `quality.validate` has no rigid-rig gate (backlog 10).
11. `meshforge_render` result has no single sheet path field; the sheet is `<output_dir>/<name>.png`.
12. `scene.delete` of a socket mesh leaves its `SOCKET_*` empty behind.
13. Bone local axes are still not reported (backlog 12); signs were confirmed by measuring sole bounds after a pose.

## Not done
Godot import, texture baking, animation clips, IK, ram/cable tracking, silhouette-image LOD comparison, review of LOD renders, hinge/toe articulation (toes are fixed to the foot bone), fourth refinement pass for the REVISE items.
