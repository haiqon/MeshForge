# B05 — Stylized humanoid (run through the MCP server, 2026-11-30)

Asset `B05_stylized_humanoid`, profile `stylized_character`, budget 12 000 tris, target Godot GLB. Blender 4.5.17 LTS, MCP driven only through
`work/bench/mf.py`. Drivers: `work/bench/b05_lib.py`, `b05_blk.py`, `b05_blk2.py`, `b05_build.py`, `b05_pass1.py`, `b05_pass2.py`, `b05_pass3.py`,
`b05_rig.py`, `b05_pose.py`, `b05_final.py` (+ `b05_desc.py`, `b05_caps.json`). Every mutating op with its params is in `op_log.jsonl` (63 calls). No src/ or tests/ changes. Run time about 35 min.

Verdict up front: technically valid, single closed all-quad skinned mesh that exports and round-trips. Visually it is a **blockout-plus mannequin with
colour blocks, not an artist-level character** (4 of 8 criteria REVISE, 1 UNCERTAIN). **Deformation FAILS** the tool's own test in all three poses
(shoulder creases, edge stretch up to 3.3x, collapsed edges in the lunge). The GLB was exported as benchmark evidence, not as a finished asset.

## Brief (brief.json) and assumptions
Original stylized game character, 1.75 m, about 7 heads, shoulders wider than hips, jacket + trousers + boots + simple cap, **mitten hands with a thumb block (no fingers)**,
head with eye-socket / nose / mouth loops, 17-bone deform skeleton with limits, bone-heat weights via `rig.bind_auto`, 3 test poses, GLB for Godot.
Assumptions: front = -Y, up = +Z, metres; no reference images; clothing modelled as extruded regions of ONE connected body mesh (bind_auto needs a connected mesh), not cloth shells;
flat Principled colours, no baked textures; rest pose is a **T-pose** (the blockouts were A-pose) so that clothing regions can be selected with axis-aligned boxes; no facial rig, no clips, no LOD/collision.

## Blockout choice
`blockout_A_sheet.png` (7.0 heads, shoulder 0.46 m, hip 0.33 m, limb 1.1, stylization 0.45) vs `blockout_B_sheet.png` (6.5 heads, shoulder 0.40, hip 0.36, limb 1.35, stylization 0.9).
Picked A: clear V-taper, the wider shoulder line gives the "slightly heroic" read; B has a near-rectangular torso and reads as a neutral doll.
Both are plainly the same mannequin generator with different numbers - the variants differ less than a real blockout exploration would. Carried from A's critique: arms and legs too thin, hands/feet small.

## What was built
`organic.humanoid_base` (T-pose, 10 112 tris, all quads) -> `organic.deform` dabs (inflate arms, deltoids, hands, thighs, calves, feet, chest, back; grab jaw, cheeks, brow, nose, eye sockets, shoulders, cap brim) ->
`geometry.extrude` of face regions along normals: jacket incl. sleeves (1 504 faces, 14 mm), boots (1 148 faces, 12 mm), cap (224 faces, 12 mm), collar ring (200 faces, 10 mm) -> grounded with `scene.transform` + `geometry.apply_transform`.
Final: 1.902 x 0.430 x 1.782 m, **10 608 tris**, 5 304 quads, 1 mesh object, 7 materials (`material.create` flat presets, `material.assign` by world bbox: skin, jacket, trousers, boots, cap, gloves, eye patches).
Height is 1.782 m, not 1.75: the boot and cap extrusions added 32 mm and were not compensated.

## Passes (cameras from `pass1_cams.json`; BEFORE cells in the pass2/pass3 sheets)
| pass | images | change | seen |
|---|---|---|---|
| 0 | `pass0.png` | base mesh | bare mannequin, thin arms, tiny hands/feet, tube torso, face = shallow dents |
| 1 | `pass1.png`, `pass1_head.png`, `pass1_front.png` | volumes inflated, jacket/boots/cap steps, brim, jaw/brow/nose grabs | outfit readable in silhouette; 54 self-intersecting face pairs at both insteps from the boot extrusion; hands still small; nose weak |
| 2 | `pass2.png`, `pass2_hero.png`, `pass2_head.png` | bigger mittens, squarer shoulders, nose, brim, materials | colour blocks separate the outfit; jacket reads as a sweater; eye patches are jagged quads; 46 intersecting pairs remain |
| 3 | `pass3.png`, `pass3_boot.png`, `final.png` | smooth + grab on the instep crease, collar ring | 0 intersections, boot crease clean; collar barely visible |

Stopped after 3 passes (default limit). `final.png` is the pass-3 geometry without BEFORE cells; I reviewed the pass-3 sheet, the head/boot/hero crops and pose renders, `final.png` itself was not opened separately.
Of the 16 pose renders I opened 5 (relaxed clay, lunge clay, reach_twist wire + rear, elbow_knee_extreme clay); the rest were not looked at.

## Visual review (criteria names as in qa.json)
| criterion | status | visible evidence |
|---|---|---|
| silhouette | PASS | cap, jacket hem, tall boots, mittens readable at thumbnail size; generic, not distinctive |
| proportion | REVISE | 6.89 heads measured; head and hands small against the inflated torso/arms; legs are straight tubes, thin neck |
| shape_hierarchy | REVISE | primary masses + clothing steps only; no folds, pockets, belt, jacket opening, sole/heel; face = soft dents |
| functional_plausibility | REVISE | jacket has no closure (reads as sweater), boots have no sole/heel, clothing is the body surface; shoulders crease when posed |
| surface_shading | PASS (rest pose only) | smooth quad shading, no artifacts in clay views; pose renders show creases (see deformation) |
| detail_distribution | REVISE | detail only in the face and four clothing borders; torso, back, legs empty |
| material_contrast | PASS | skin / blue / khaki / dark boots / red cap / brown mittens separate cleanly; flat colours, no textures |
| reference_fit | UNCERTAIN | no reference |

## Topology (`topology_inspect.json`, `proportion_check.json`)
5 304 quads, 0 tris, 0 n-gons (quad ratio 100 %); closed manifold, 1 shell, 0 self-intersections at rest; poles: 56 three-edge, 42 five-plus (of 5 306 verts); face aspect max 9.4, mean 1.54.
Edge loops reported by `organic.proportion_check` (`joint_loops`): shoulder 3, elbow 5, wrist 4, hip 3, knee 5, ankle 2, neck 3, eye 3 (each), mouth 3. X-symmetry deviation 1.2e-7 m.
The loops are concentric rings from the generator; there is no clavicle/deltoid or gluteal flow, and the eye/mouth rings sit on a smooth head (no lids, no mouth cavity). Head count 6.89, shoulder/height 0.259, leg/height 0.524.

## UV (`uv_auto.json`, `uv_uv_layout.png`, `uv_uv_checker.png`)
`uv.auto` 2K, margin 8 px: 63 islands, fill 0.711, overlap 0, measured padding 7 px, mean 1 101 px/m, density CV 0.125, mean angle distortion 5.5 deg. Checker render viewed: squares even on torso and arms,
leg islands are rotated differently, seams are placed by the solver and not along clothing borders. The layout PNG was not opened. QA `texel_density` **FAIL**: 92.1 % of area within +/-20 % (threshold 95 %), non-critical.

## Rig and weights (`rig_inspect.json`, `rig_limits.json`, `weights_check.json`)
`rig.armature_create`, 17 bones from the generator landmarks: pelvis, spine, chest, neck, head, upper_arm/forearm/hand L/R, thigh/shin/foot L/R. No clavicles, twist bones, toes or fingers.
`rig.limits` on 16 bones (e.g. forearm Z -2.4..0, shin X 0..2.4, thigh X -2.0..0.6, upper arm X -1.5..1.6). `rig.bind_auto` (bone heat, max 4 influences): 5 306 verts, 185 influences removed;
`rig.weights_check` PASS - normalization error 4.5e-8, 0 unweighted, 0 over the influence limit, no empty groups. Over-limit request: forearm_L Z +1.0 -> 0, shin_L X -1.0 -> 0, thigh_R X -3.0 -> -2.0 (`clamped: true`).
Weights were not edited: MESH FORGE has no weight paint / smooth / transfer op, only auto bind + normalize. No weight-map render exists, so weights were judged only through the numbers and the posed shape.

## Deformation per pose (`deformation_test.json`, `pose_log.json`, `pose_<name>_{clay,wire,front,rear}.png`)
`rig.deformation_test` thresholds: stretch 0.5, collapse 0.1, tear 3.0, volume 0.2. Self-intersections measured with `topology.inspect evaluated=true` while posed.
| pose | max edge stretch | min / max edge ratio | collapsed / torn | volume | self-int. pairs | tool status | seen in renders |
|---|---|---|---|---|---|---|---|
| relaxed (arms down 69 deg from T, slight elbow bend, head turn) | 0.99 | 0.50 / 1.99 | 0 / 0 | -1.4 % | 0 | FAIL (stretch) | diagonal ridge from collar to each shoulder tip, shoulder tip pokes out; elbows and hips look fine |
| lunge (thigh_L -1.4, shin_L 1.5, rear leg back, spine lean, elbows 57 deg, pelvis -0.27 m) | 2.26 | 0.07 / 3.26 | 7 / 3 | -4.3 % | 29 (faces in the knee and elbow zones) | FAIL (collapse, tearing, stretch) | front hip pinches into the jacket hem, same shoulder ridges; knee keeps its outer shape |
| reach_twist (left arm overhead 83 deg, spine + chest twist 0.7 rad, head 0.4) | 1.76 | 0.33 / 2.76 | 0 / 0 | -1.4 % | 0 | FAIL (stretch) | raised shoulder collapses into a pinched fold at armpit/trapezius, ridge across the back to the other shoulder; torso twist itself is smooth, no candy-wrapper at the waist |
| extra: elbow_knee_extreme (elbows 126 deg, knee 126 deg, hip 92 deg) | 1.61 | 0.08 / 2.61 | 1 / 0 | -3.5 % | 121 | FAIL | forearm against upper arm and calf against thigh interpenetrate on the inside of the joint |

Summary: volume loss is small (max 4.3 %). Forearm candy-wrapper: NOT RUN (no forearm roll pose was tested). Shoulders are the worst area in every pose
(T-pose rest + no clavicle bone + raw bone heat). Elbows/knees keep their outside shape (5 joint loops) but self-intersect on the inside in the lunge and the extreme pose. None of this was corrected.

## QA (`qa.json`) and export (`export_report.json`)
| check | status |
|---|---|
| nan / zero-area / duplicates / loose, closed_manifold, self_intersection (rest), normals | PASS |
| triangle_count | PASS 10 608 / 12 000 |
| uv_overlap 0, uv_bounds, uv_padding 7 px | PASS |
| texel_density | **FAIL** 0.921 < 0.95 (non-critical) |
| weights (`rig.weights_check`) | PASS |
| deformation | qa.json says NOT_RUN; `rig.deformation_test` result is **FAIL** in all poses |
| GLB export + round trip | PASS: 1 mesh, 10 608 tris, 7 materials, 1 armature, 17 bones, bounds error 6e-8 m; 415 KB |
| skin weights after re-import | NOT RUN (verify counts bones only) |
| Godot import (`godot_smoke.json`) | **NOT_RUN** - no Godot executable on this machine |
| baked textures, animation clips, LOD, collision | NOT RUN (not authored) |
| repeat / changed-seed run | NOT RUN |

Export was not blocked (`blocked_export: false`) because quality.validate does not see the deformation failure. Rotation limits are Blender constraints and are not carried by glTF.

## Problems found in MESH FORGE
1. `quality.validate` reports `deformation: NOT_RUN` even after `rig.deformation_test` returned FAIL for the same object; the result cannot be passed in (unlike `export_report`). A skinned asset with failing deformation exports unblocked.
2. No weight editing ops: nothing to smooth, paint, mirror, transfer or bias weights; `rig.bind_auto` + normalize is all. Shoulder/hip problems cannot be fixed through the tool.
3. `rig.deformation_test` gives only global numbers: it does not say which bone/region holds the stretched or collapsed edges and does not test self-intersection. Needed `rig.pose` + `topology.inspect evaluated=true` + `geometry.query` on top.
4. `geometry.query` with face indices from an evaluated (posed) inspect returns rest-space bounds; posed positions of faces cannot be queried.
5. `render.view` / contact sheet have no weight-map or bone overlay shading; weights cannot be reviewed visually and the armature is not drawn in pose renders.
6. `organic.humanoid_base`: no clavicle bones in the returned `rig_bones`, shoulders are 3 plain rings; with a T-pose rest every lowered arm creases. Selectors are axis-aligned boxes only (no selection by landmark segment, ring range or bone distance), which forced the T-pose rest for clothing regions.
7. `organic.humanoid_base` `heads` minimum is 6.5: stronger stylization (5-6 heads) is rejected, so blockout variants can only differ slightly.
8. `geometry.extrude` along normals over a concave crease (instep) produced 54 self-intersecting face pairs with no warning in its metrics.
9. `scene.delete` of a humanoid mesh leaves its 27 landmark empties (`<name>.pelvis` ...) in the asset; they had to be deleted by name.
10. No "re-fit to height" after edits (result 1.782 m vs 1.75 brief); stored landmarks / `rig_bones` are not updated after `scene.transform` + `geometry.apply_transform` (the 20 mm offset was added by hand when building bones).
11. `render.view` `path` is rejected outside the outputs root (`path_not_allowed`); the describe text says "inside allowed roots" without naming them.
12. `material.assign` has no selector by the generator's own eye/mouth rings or `joint_loops`; bbox selection gives jagged eye patches.
13. `uv.auto` on this organic mesh fails the QA texel gate with its own output (92 % within +/-20 %) and has no option to seam along material borders.
14. `export.asset` verify for skinned meshes checks armature and bone counts only - no vertex-group / weight comparison and no posed-shape check.
15. `meshforge_validate_asset` returns the checks under `result.report`, not `result` (B04-style parsing found no checks at first).

## Not done
Weight correction, clavicle/twist bones, A-pose rest, forearm twist test, face refinement (lids, lips, ears), jacket opening / pockets / belt / boot soles, 5-finger hands, baked textures, animation clips, LOD, collision, Godot import, repeat-seed run, a fourth pass for the REVISE items.
