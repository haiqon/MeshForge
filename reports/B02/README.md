# B02 — Robotic arm (run through the MCP server, 2026-11-29)

Asset `B02_robot_arm`, 22 mesh objects + armature `B02_Rig`. Blender 4.5.17 LTS headless, client `tools/mcp_client.py`.
Drivers: `work/bench/b02_a.py` (brief, validate + execute recipe), `b02_b.py` (bone axis probe), `b02_c.py` (limits, UV, poses, renders),
`final.py` (validate, export, packaging). Run with `"<Blender>/4.5/python/bin/python.exe" -I <script>`.

## What was built
Original 3-segment industrial arm, 1.02 x 0.40 x 0.98 m, 5258 triangles, rest pose = upper arm vertical, forearm horizontal.
* `cad.revolve_profile`: flanged pedestal, turntable, shoulder motor, shoulder/elbow/wrist pins, tool flange.
* `cad.sketch_extrude`: yoke cheeks, upper arm plate (pivot holes + lightening slot), elbow fork cheeks, wrist ears, wrist tongue, palm, 2 jaws.
* `surface.loft`: forearm (5 rounded-rect sections).
* `hard.fastener`: 6x M16 base bolts, 4x M6 motor screws, 2x M8 jaw pivots.
* `material.create`/`material.assign`: orange and dark painted metal, bare steel, rubber (flat, `detail=false`).
* `rig.armature_create` (7 bones) + `rig.bind_rigid` mode `bone_parent`.
`recipe.json` = the MeshDSL recipe that was validated (`meshforge_validate_recipe`, 50 expanded steps) and executed atomically (0.2 s).
Executed afterwards as single operations (parameters in `b02_c.py`): `rig.limits`, `uv.auto` (22 objects, one 2K atlas, 10 s), `rig.pose`.

## Rig
| bone | axis (local) | limit (rad) | meaning |
|---|---|---|---|
| base | all locked | 0 | fixed pedestal |
| turntable | Y | -2.967 .. 2.967 | yaw +/-170 deg |
| upper_arm | Z | -1.571 .. 0.785 | 90 deg forward, 45 deg back |
| forearm | X | -0.44 .. 2.2 | 25 deg down (body would hit the upper arm beyond), 126 deg up |
| wrist | X | -1.571 .. 1.571 | pitch +/-90 deg |
| finger_L / finger_R | Z | -0.05 .. 0.5 / -0.5 .. 0.05 | angular jaws |
No IK (pose tests are FK). No animation actions; GLB exported with animations off, armature included.

## Pose tests (`pose_log.json`, sheets `*_sheet.png`)
| pose | requested | effective (from rig.pose) | rigid deviation |
|---|---|---|---|
| rest | — | all 0 | 0 |
| pose1_reach | yaw 0.7, shoulder -0.9, elbow -0.3, wrist 0.6, jaws +/-0.45 | as requested | 0.0 m |
| pose2_stow | yaw -1.2, shoulder 0.6, elbow 1.6, wrist -1.2 | as requested | 0.0 m |
| pose3_overlimit | yaw 3.5, shoulder Z 2.0 (+X 0.5), elbow -1.2 (+Y 0.4), wrist 2.5, jaws +/-1.0 | yaw -2.783 (wrapped), shoulder 0.785, elbow -0.44, wrist 1.571, jaws +/-0.5; off-axis values 0 | 0.0 m |
"Rigid deviation" = change of the distance between a part's world centroid (`meshforge_query_geometry`, space world) and the head/tail of its
bone, for Palm, UpperArm, Forearm, FingerL, Turntable; 0.0 at 1e-5 m resolution in every pose while the centroids moved up to 1.14 m.

## QA
`qa.json`, `qa_table.md`: every geometry and UV gate PASS (5258 / 20000 tris, uv_overlap 0, padding 7 px >= 4, texel density 99.9 % within
+/-20 %), `deformation` NOT_APPLICABLE, export round trip PASS (22 objects, 5258 tris, 4 materials, 1 armature, 7 bones, bounds error 1.6e-7 m).
GLB 297 772 bytes. UV atlas: 469 islands, fill 0.71.

## Visual critique (rest_sheet.png + three 3/4 pose renders were looked at)
* silhouette PASS — clear L-shaped arm on a flanged pedestal; slot and gripper readable.
* proportion REVISE — slender plate links and 12 mm flat jaws against a heavy pedestal; toy-like.
* shape_hierarchy UNCERTAIN — primary and secondary forms present, tertiary level is only bolts and pins.
* functional_plausibility REVISE — real pins, holes, forks and clearances, but only the shoulder has a drive housing; no cables/actuators.
* surface_shading REVISE — flat shading (faceted revolves), no bevels on plate edges.
* detail_distribution REVISE — fasteners only on base and motor; link faces bare.
* material_contrast PASS — orange / dark / steel / black separate clearly; flat colours only.
* reference_fit UNCERTAIN — no reference used.
Verdict: technically valid rigged blockout-plus, NOT a finished art asset. Needs a bevel/shading pass, elbow and wrist drives, a heavier gripper.

## Not done / limits
* Only the 3/4 view of each pose was inspected by eye; the full pose sheets were rendered and saved but not all cells reviewed.
* Joint limits are Blender constraints and are not carried by glTF.
* Limits are per joint; nothing prevents arm-floor or arm-pedestal collisions in combined poses.
* No LOD, collision, baked textures, or repeated/changed-seed run.

## Problems found in MESH FORGE
1. `cad.sketch_extrude` failed with `solid_check_failed` (volume 6.797982e-05 vs expected 6.798e-05, relative error 2.7e-6) for a 12 mm
   deep XY sketch at `offset` 0.9455: the internal volume check is tighter than float32 precision away from the origin. Workaround: `offset` 0 + `location`.
2. `meshforge_validate_recipe` returns `status: "valid"` while every other tool returns `status: "ok"`.
3. A recipe failure names the step only as `steps[19]`; the op name and object name are not in the error.
4. `rig.pose` wraps an out-of-range euler (3.5 rad -> -2.783) instead of clamping to the limit (2.967); the result gives no "clamped" flag per bone.
5. `quality.validate` reports `deformation: NOT_APPLICABLE` for a bone-parented rig: rigid rigs, limits and pose tests are not covered by any gate.
6. `self_intersection` is evaluated per object; overlaps between parts of an assembly are not reported.
7. `uv.auto` produced 469 islands for 5.2k triangles (60 deg seam rule on hard-surface parts); I did not try raising sharp_angle_deg or lowering max_islands.
8. Bone local axes for limits/poses must be found by trial (`rig.pose` probing); I did not check whether `rig.armature_create` returns bone axes.
