# B08 — Brutalist sci-fi interior (run through the MCP server, 2026-11-29)

Asset `B08_control_room`, profile `environment_module`, target Godot GLB (one scene). Blender 4.5 LTS, running MCP server driven only from Python
(`work/bench/mf.py` -> `tools/mcp_client.py`). Drivers: `work/bench/b08_lib.py`, `b08_caps.py` / `b08_desc.py` (capabilities, schemas), `b08_blk.py` (brief + blockout),
`b08_build.py` (pass 1), `b08_pass2.py` (pass 2), `b08_r0.py` (pass sheets + interior heroes), `b08_post.py` / `b08_post2.py` (navigation, measurements, collision, stair fix),
`b08_repair.py` (wall mesh repair), `b08_final.py` (final renders, QA, export), `b08_vr.json` (visual review text).
No src/ or tests/ changes, no git, server not restarted. Wall time about 45 minutes (budget was ~30).

Verdict up front: a complete, navigable, collision-covered control room at 19 272 visual tris (budget 60 000) that passes all technical gates and the GLB round trip,
but it is a clean box-built blockout-plus level of finish, NOT artist-level work: 3 of 8 rubric criteria are REVISE, 1 UNCERTAIN.
The first QA run had 3 critical FAILs caused by the kit wall meshes (problem 1); export was correctly blocked, the walls were repaired, nothing was overridden.

## Brief (brief.json) and assumptions
Brutalist sci-fi control room ~10 x 8 m, 4 m ceiling, heavy board-formed concrete walls, one entrance door (clear >= 1.0 x 2.1 m), raised operator platform with steps and railing,
central console cluster, wall pipes/ducts, ceiling beams with light strips, window/screen wall, floor drainage grates; ~60k tris; instances for repeated props; collision for walls/floor/platform/console; one Godot GLB.
Assumptions: metres, +Z up; room on the 2 m kit grid = 5 x 4 cells (outer 10 x 8 m, walls 0.3 m, clear 9.4 x 7.4 m), origin at the SW outer corner;
mission-control arrangement: 3 consoles in the room centre face the north screen wall, the supervisor platform (SE corner, 4.5 x 3.1 x 0.54 m) stands behind them and overlooks both;
door off-centre in the south wall (cell x = 1); platform = 3 risers x 0.18 m, treads 0.30 m, railing ~1.1 m; agent r = 0.3 m, h = 1.8 m; no reference images, original design;
"window/screen wall" = 3 kit window openings (1.7 x 2.0 m, sill 1.0 m) filled with dark glass + emissive display panels; no baked textures (procedural materials, flat glTF factors); no LOD, no rig, no door animation.

## What was built
Shell: `env.layout` "CRoom" (map 5 x 4, corners = posts, ceiling, 1 door S, 3 windows N; kit height 4.0, thickness 0.3, chamfer 0.03, board_form 0.4 m with 20 x 10 mm grooves): 62 modules, 8 unique meshes.
Props: `geometry.primitive` boxes/cylinders/torus (+ `geometry.bevel` on beams, corbels, platform, sill, cabinet, door leaf), console body from `cad.sketch_extrude` (8-point side profile, 1.4 m),
parts joined with `geometry.join`, repeats placed with `scene.instance` (linked mesh data), `uv.cube_project tiling=true` on every prop.

| element | how | visual tris |
|---|---|---|
| shell: 20 floor + 20 ceiling + 18 wall + 4 corner posts | env.layout, linked duplicates of 8 meshes | 14 876 after repair (19 252 before) |
| platform base + steel deck, 2 steps, 3 hazard nosings, toe boards, amber under-deck strip | boxes | 176 |
| railing: 8 posts (instances), top/mid/low rails on 3 runs | boxes | 204 |
| console x4 (3 in the arc + 1 supervisor on the platform) | sketch_extrude + screen, keyboard, button strip, plinth, cheeks, cap, rear vent; 1 mesh, 4 users | 4 x 200 |
| screen wall: 3 bays (glass + 4 display panels + mullion; 1 mesh, 3 users), concrete sill | boxes | 260 |
| 4 beams + 8 corbels + 4 light strips (housing + emissive) | 3 meshes, 16 users | 624 |
| west wall pipes: 3 horizontal runs, 2 drops, valve wheel + body, 4 flanges, 5 brackets | cylinders, torus, boxes | 852 |
| east wall duct, 5 flanges, 2 vent panels; cable tray on the north wall | boxes | 120 |
| 8 floor grates (plate + 9 bars + 2 frames; 1 mesh, 8 users), walkway inlay, stair mark | boxes | 8 x 144 + 36 |
| door frame (2 jambs + header), hazard header, sign, leaf parked outside; wall cabinet | boxes | 172 |

Totals: **161 visual mesh objects, 19 272 tris** (QA `triangle_count`), 89 collision objects (1 228 tris), 20 500 tris in the GLB. GLB: 250 nodes, **90 unique meshes**, 14 materials, 0 images, 398 kB.
Instancing: layout 62 objects / 8 meshes; props: 12 instanced meshes with 58 users (console 4, grate 8, corbel 8, post 8, beam 4, light 4, bracket 5, duct flange 5, pipe flange 4, screen bay 3, nosing 3, duct vent 2).
Op logs (ordered, executed one by one through `meshforge_execute_operation`, NOT a single atomic MeshDSL recipe, not replayed): `oplog_blockout.json`, `oplog_pass1.json`, `oplog_pass2.json`, `oplog_post2.json`.

## Passes
| pass | images (all opened unless noted) | seen | change |
|---|---|---|---|
| blockout | `blockout_sheet.png`, `blockout_hero_door.png`, `blockout_hero_platform.png` | from the door the console row + windows read as the focal point, platform at the right; windows (1.6 x 1.6) too small for a "screen wall"; consoles a rigid row of 1.1 m blocks | windows 1.7 x 2.0, sill 1.0; consoles in an arc (+/-20 deg), moved 0.3 m north; one composition only (no alternative variants rendered) |
| 1 | `pass1_sheet.png`, `pass1_hero_door.png`, `pass1_hero_platform.png` | all brief elements present; screens blown-out cyan; deck same value as floor; no toe board; beams just touch the walls; walls bare | - |
| 2 | `pass2_sheet.png` (not opened, same as final sheet), `pass2_hero_door.png`, `pass2_hero_platform.png` | - | calmer screen emission, lighter deck, console cheeks/cap/rear vent, toe boards, amber strip, 8 corbels, walkway inlay, wall cabinet, cable tray |
| final | `final_sheet.png`, `hero_door.png`, `hero_platform.png`, `hero_console.png`, `hero_back.png`, `hero_door_wire.png`, `plan_top.png`, `collision_view.png` (rendered without the ceiling proxies), `hero_door_clay.png` (not opened) | see review | stair shifted 0.05 m (tread fix), walls repaired; `hero_door.png` / `hero_platform.png` re-rendered after the repair are byte-identical in size to the pre-repair renders |
Interior heroes are `render.view` with an explicit camera matrix at eye height 1.7 m (1.7 m above the deck for the platform view), lens 18-20 mm. Two refinement passes used; REVISE items below are not fixed.

## Measurements (`measurements.json`)
* Navigation (`env.navigation_check`, collection CRoom, agent r 0.3 m, h 1.8 m, lattice 0.1 m, 164 collision objects):
  door (inside, 0.5 m from the threshold) -> operator position at the central console: **reachable, 4.53 m**; door -> stair foot: **reachable, 1.77 m**.
  door -> platform top: **NOT reachable by the tool** ("no free walkable node", blocked by PLAT_base / PLAT_deck), also with max_step 0.19: the check is single-level 2.5D and treats the 0.54 m platform as an obstacle; hand-built steps are not traversed (problem 2).
  Platform access is therefore shown by geometry only, not by a path search: 3 risers 0.18 / 0.18 / 0.18 m, goings 0.30 / 0.30 m, stair width 1.4 m, railing gap at the stair 1.45 m, platform top z = 0.54 m, free deck 4.5 x 3.1 m with the supervisor console occupying 1.46 x 0.83 m, headroom 2.91 m under the light strips and 2.33 m under the duct flanges.
* Step rise/run: first version had the second going at 0.25 m (deck overhang) - below the 0.28 m comfort limit; found by measurement, steps moved, now 0.30 m.
* Railing: top rail 1.12 m above the deck, mid rail at 0.58 m, low rail 0.10 m, toe board 0.12 m; posts every 1.08 m on the north edge. Open on the wall sides (east, south) and at the 1.45 m stair gap.
* Door: kit opening 1.3 x 2.25 m, clear inside the steel frame **1.14 x 2.17 m** (own bounds query and `navigation_check` doors[] agree: 1.1402 x 2.17). No threshold.
* Grid: `env.validate_grid` (CRoom) passed: 62 modules, off-grid 0, overlaps 0, gaps 0, corner joints 0, z-fighting corners 0 (corner posts work).
* Collision (89 objects in the GLB, Godot `-colonly` / `-convcolonly`): 73 kit proxies (20 floor, 20 ceiling, 14 wall, 3 for the door wall, 12 for the window walls, 4 posts; openings stay open), platform base + deck, 2 steps, 4 console convex hulls, 3 railing blocker boxes, cabinet, sill, duct, 2 pipe drops.
  Not covered: horizontal pipes, brackets, valve (the valve wheel protrudes 0.15 m from the wall at 1.2 m height), beams/corbels/lights/tray (z >= 3.1 m), screens (behind the wall plane), door frame and leaf, grates and walkway (<= 14 mm high). Window openings have no collision: the glass panes do not stop a body in engine.
  Console hulls fill the knee space under the desk (convex). Collision behaviour in Godot was not tested.

## Visual review of the final state (same entries in qa.json; the qa.json text says 12 materials, the correct number is 14)
| criterion | status | visible evidence |
|---|---|---|
| silhouette | PASS | interior readability: beams + corbels, platform with railing, 3-desk arc and 3-bay screen wall read as separate masses in `hero_door.png` / `hero_back.png`. Exterior (`final_sheet.png`) is a plain slab box; consoles are one extruded profile with flat backs |
| proportion | PASS | 9.4 x 7.4 m clear, 4.0 m ceiling, 0.4 x 0.5 m beams at 2 m centres, door 1.14 x 2.17, platform 0.54 m, railing 1.12 m, desks 0.75 m. Screen bays are modest for a "large" screen wall (limited to one 2 m module each) |
| shape_hierarchy | REVISE | primary and secondary forms exist; tertiary detail is thin (flanges, brackets, grates, toe boards). No fasteners or panel seams; board-form grooves are nearly invisible at eye distance; most props are unbevelled boxes |
| functional_plausibility | PASS | measured paths, stair, railing, headroom; platform overlooks consoles and screens (`hero_platform.png`). Pipes simply end at walls, duct has no hangers, door leaf is a slab parked outside, no chairs |
| surface_shading | REVISE | flat faces clean, backface 0.0; but one galvanised cable-tray segment renders pure white next to grey ones in `hero_console.png` (specular hot spot), concrete noise is large blotches, lighting is flat (no shadows from the strips) |
| detail_distribution | REVISE | detail sits on the north wall, console arc and platform; east wall under the duct, south wall beside the door, console backs and the ceiling between beams are bare (`hero_back.png`); identical screen bays/consoles repeat visibly |
| material_contrast | PASS | 14 materials in 6 families separate clearly: light concrete, near-black floor, mid-grey ceiling, dark painted steel, galvanised metal, copper-red pipe, black rubber, hazard yellow, teal/amber/warm-white emissives. Flat colours, no wear; teal still saturated |
| reference_fit | UNCERTAIN | no reference; every brief element exists; the "brutalist" character is carried only by shell, beams and corbels |

## Topology / UV / QA (`qa.json`, `qa_table.md`) and export (`export_report.json`)
| check | status |
|---|---|
| first QA run: zero_area_faces 1 156, zero_length_edges 2 188, duplicate_vertices 2 188 | **critical FAIL x3, export blocked** - all in the 18 kit wall objects (problem 1); checkpoint `b08_before_wall_repair`, `topology.repair` on the walls (`wall_repair.json`), 0 / 0 / 0 after, walls 836 -> 628 tris |
| nan/inf, zero faces/edges, duplicates, loose, closed_manifold, normals, transforms, texture refs (after repair) | PASS |
| self_intersection | PASS only as declared intended overlaps (1 660 reported: props rest on / pass into the shell) |
| triangle_count | PASS 19 272 <= 60 000 |
| uv_present | PASS; uv_overlap / uv_bounds / uv_padding NOT_APPLICABLE (tiling UVs declared, 1 UV unit per metre) |
| texel_density | PASS 0.987 within +/-20 % (gate 0.95) |
| GLB round trip (`meshforge_export_asset`, profile godot, verify) | PASS: 250 objects, 20 500 tris, bounds error 2.7e-7 m, 14 materials |
| Godot import (`godot_smoke.json`) | **NOT_RUN** - no Godot executable; `-colonly` / `-convcolonly` import, instancing and emissive look in Godot unverified |
| lighting in a real-time renderer, z-fighting of 4-6 mm floor inlays | NOT_RUN |
| recipe replay / repeat run / changed seed | NOT_RUN |
GLB carries flat material factors only (procedural concrete/metal detail is not exported, no textures baked). `B08_control_room.blend` = whole scene.

## Problems found in MESH FORGE
1. `env.kit_module` / `env.layout` wall meshes with `board_form` + `chamfer` (0.4 m boards, 20 x 10 mm grooves, chamfer 0.03) contain degenerate geometry: 104 zero-length edges / duplicate verts per plain wall, 180 on the door wall, 184 on the window wall, plus 100-182 zero-area faces reported only on some rotations (90/180 deg) of the same linked mesh. The kit's own output fails `quality.validate` with 3 critical FAILs and blocks export until `topology.repair` is run.
2. `env.navigation_check` cannot reach a raised platform: single-level 2.5D, any non-kit object higher than `max_step` is an obstacle, hand-built steps of 0.18 m each are not chained, and `max_step` 0.19 does not help. There is no way to declare a platform/steps as walkable, so "door -> platform top" can only be argued from measurements. `stairs[]` stays empty for non-kit stairs.
3. `scene.delete` of all layout objects leaves the empty layout sub-collection behind; `env.layout` with the same name then fails with `already_exists` (a stale empty `Room` collection is still listed in `asset.objects.sub_collections`); no op removes a collection.
4. `render.contact_sheet` has no interior / cutaway mode: for a room every ortho, 3/4, wireframe and UV cell shows the outside of the box, the top cell shows the beams; useful evidence needed hand-computed `render.view` camera matrices. No "eye-height camera at point looking at point" helper.
5. `quality.validate` + export of 161 objects took about 2 minutes per QA run (two runs + export ~5 min); it exceeded the 120 s shell wait in the first attempt. Where the time goes was not measured.
6. `scene.inspect` truncates at 200 objects (`truncated: true`) with no paging/filter parameter; `asset.objects` had to be used to list the 250 objects. `meshforge_inspect_scene` rejects `include_auxiliary` although `render.view` / `quality.validate` have it.
7. `optimization.collision method=box` names the result `<name>-convcolonly` (convex suffix for a box); `env.collision_proxies` uses `-colonly` for the same kind of shape. No op creates a collision box from explicit bounds (railing blockers were plain boxes named `*-colonly` by hand, and are rendered as visual meshes unless excluded manually).
8. `env.collision_proxies` leaves window openings open with no option to close them (glazed window = body can pass); no option to merge the 20 coplanar floor / ceiling boxes into one.
9. Kit windows cannot be wider than one grid module and there is no mullion/glazing option, so a large screen/window wall has to be faked with per-bay panes.
10. Board-form grooves at the documented default scale (12 x 6 mm; 20 x 10 mm used here) are barely visible at eye distance in EEVEE renders, while costing ~600 tris per wall; the `concrete` preset noise is metre-scale blotches that mask them.
11. `bare_metal` preset on a simple box (cable tray) gives a blown-out white face next to grey ones in the same view (hero_console.png); no roughness variation/default clamp.
12. Emissive materials do not light the scene in the review renders and `render.view` uses its own flat lighting indoors (ceiling present, no shadows), so light strips cannot be judged as lighting; `env.lighting_setup` was not tried.
13. Collision meshes created by hand (a box named `*-colonly`) are not tagged as auxiliary, so the default object sets of render/QA would include them; explicit object lists were needed everywhere.

## Not done
Godot import and in-engine collision test, path search onto the platform, baked textures / wear, real light rig, bevels and fasteners on props, chairs, pipe elbows and wall collars, duct hangers,
door leaf mechanism, detail on the east/south walls and console backs, second composition variant, recipe replay, LOD. Images not opened: `pass2_sheet.png`, `hero_door_clay.png`.
