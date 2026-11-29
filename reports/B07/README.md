# B07 — Modular architecture (run through the MCP server, 2026-11-29)

Asset `B07_corridor_kit`, profile `environment_module`, target Godot GLB. Blender 4.5 LTS, running MCP server driven only from Python
(`work/bench/mf.py` -> `tools/mcp_client.py`). Drivers: `work/bench/b07_lib.py`, `b07_caps.py` / `b07_desc.py` (capabilities, schemas), `b07_blk.py` (brief + blockout),
`b07_try.py` (kit styling + `env.layout` probe), `b07_build.py` (module builder, pass 0 = arg 1, pass 1 = arg 2), `b07_post.py` (measurements, collision),
`b07_render.py` / `b07_views.py`, `b07_uv.py`, `b07_final.py` (QA, export), `b07_fix.py` (wall re-export, final sheets).
No src/ or tests/ changes, no git, server not restarted. Wall time about 35 minutes (budget was ~25).

Verdict up front: the kit is metrically exact (0.000 mm grid error, exact seams, door 1.08 x 2.19 m clear, navigation PASS, 8/8 GLB round trips PASS),
but visually it is a plain low-detail kit (500-980 tris on the two wall modules, 56-152 on the rest), NOT artist-level work:
2 of 8 rubric criteria REVISE, 1 UNCERTAIN. No trim-sheet texture was made (shared flat material set only). One QA gate (texel_density) FAILS, non-critical.

## Brief (brief.json) and assumptions
Modular sci-fi corridor kit on a 2 m grid for Godot: wall 2x3 m, wall with door (clear >= 1.0 x 2.1 m), floor 2x2 m, ceiling 2x2 m with light strip,
inner corner, outer corner, pillar; assembled L-shaped demo (5 corridor cells + 1 door). Pivot on grid corner, <= 2k tris per module, collision per module, one GLB per module + layout GLB.
Assumptions: metres, +Z up; conventions of `env.kit_module` (pivot = grid corner, wall interior face = +Y, wall thickness 0.2 m inside the cell, floor slab z -0.2..0, ceiling slab z 3.0..3.2);
all added detail must stay inside the kit envelope so grid bounds stay exact; agent for clearance r = 0.3 m, h = 1.8 m; no reference images, original design;
"shared trim sheet / material set" delivered as a shared set of 10 procedural materials (no painted trim texture, no bake); no LOD, no rig.

## What was built
Each module = `env.kit_module` (chamfer 0.02, panel_inset 0.14, panel_depth 0.04, 1 rib on the wall) + `hard.recess` (floor plate, ceiling coffer, 4 pillar faces)
+ per-face `material.assign` (bbox selector) + small detail boxes (`geometry.primitive`) joined in with `geometry.join`. The same builder function is called for the 7 master modules
(`KIT_*`, laid out at y = -8 / -12) and for each of the 25 layout placements (`L00..L24`), so layout pieces are geometrically identical copies of the masters (not instances, see problem 3).

| module | size (m) | tris visual | collision boxes | additions over the raw kit piece |
|---|---|---|---|---|
| KIT_wall | 2.0 x 0.2 x 3.0 | 500 | 1 | recess colour, 2 skirt panels, 2 rails, 2 cyan light lines |
| KIT_wall_door | 2.0 x 0.2 x 3.0 | 980 | 3 | kit opening 1.2 x 2.25, frame (2 jambs + hazard header), exit light, side skirts/rails |
| KIT_floor | 2.0 x 2.0 x 0.2 | 76 | 1 | 15 mm inset deck plate (recess) + 4 tread bars flush below z = 0 |
| KIT_ceiling | 2.0 x 2.0 x 0.2 | 76 | 1 | 60 mm coffer (recess), light housing + emissive strip, 2 side rails, all inside z 3.0..3.2 |
| KIT_corner_inner | 2.0 x 2.0 x 3.0 | 152 | 2 | corner post + cyan strip, skirt + rail on both legs |
| KIT_corner_outer | 0.2 x 0.2 x 3.0 | 56 | 1 | hazard band |
| KIT_pillar | 0.4 x 0.4 x 3.0 | 120 | 1 | 4 recessed faces, hazard band |
Layout (`B07_layout`): 6 floors (5 corridor cells + 1 landing outside the door), 5 ceilings, 1 corner_inner, 9 walls, 1 wall_door, 1 corner_outer, 2 pillars flanking the door outside;
8.0 x 6.0 x 3.4 m, 6 764 visual tris with ceilings (7 100 with 28 collision boxes in the GLB).
Recipes: `recipe_pass1.json` (pass 0) and `recipe_pass2.json` (pass 1 = final geometry) are ordered op logs executed one by one through `meshforge_execute_operation`
(NOT a single atomic MeshDSL recipe; they were not replayed). UV (`uv.auto`), collision and export steps are in the drivers, not in the logs.

## Passes
| pass | sheets | seen | change |
|---|---|---|---|
| blockout | `blockout.png` | 7 raw kit pieces (132 tris); pieces 4 m apart in one row are tiny in every cell | regrouped masters in 2 rows |
| probe | `try_modules.png` (not opened) | kit styling params + `env.layout` conventions checked numerically | - |
| 0 | `pass0_modules.png`, `pass0_layout.png` | L corridor assembles; wall interiors get panels and light lines; corner_inner, corner_outer, wall_door sides bare | - |
| 1 | `pass1_modules.png`, `pass1_layout.png` (not opened; same geometry as final) | - | skirt + rail on corner_inner, side skirts/rails on wall_door, ceiling rails, hazard bands on pillar / corner_outer |
| final | `final_modules.png`, `final_layout.png`, `layout_hero.png`, `layout_door_side.png`, `mod_wall_interior.png`, `mod_ceiling_floor.png` (opened); `layout_closed.png`, `mod_floor_top.png` (not opened) | see review | UV only (`uv.auto`) |
Second refinement pass was not done (time). REVISE items below are not fixed.

## Measurements (`measurements.json`)
* Grid conformance: world bbox of all 32 modules (7 masters + 25 layout) vs expected pivot + grid size, via `geometry.query space=world`: **max error 0.000 mm** on every module (values equal to 6 printed decimals). All pivots on multiples of 2 m. Exported masters have bbox min at (0,0,z0) exactly (`export_report.json` bounds_at_export).
* `env.validate_grid`: passed, 32 modules, off_grid 0, overlaps 0, gaps 0, duplicates 0, corner_joints 5.
* Seams, own pairwise AABB test over the 25 layout modules: 95 pairs touch with exactly 0 gap (shared face/edge), **0 gaps**, 5 AABB overlaps:
  1 is a false positive (corner_outer post inside the concave AABB of the L-shaped corner_inner; the solids do not intersect), **4 are real volume overlaps of 0.2 x 0.2 x 3.0 m (0.12 m3)**
  where two wall ends cross at a room corner (L14/L16, L15/L16, L19/L21, L20/L21). `env.validate_grid` counts these as "corner_joints", not overlaps.
  Inside the corridor the crossing faces are perpendicular (no z-fighting seen in `layout_hero.png` / `layout_door_side.png`). On the exterior and on the wall tops the end face of one wall is coplanar and co-facing with the other wall's face
  over a 0.2 m strip: a real z-fighting candidate (tops are covered by the ceiling tiles, exterior strips are not covered). Not checked in a real-time renderer.
* Floor/ceiling vs walls: wall bottoms z = 0 on floor top z = 0, wall tops z = 3 under ceiling bottom z = 3: opposing faces, exact contact. Ceiling fixtures stay 0.3 m clear of any wall.
* Door clearance: kit opening 1.2 x 2.25 m; with the added frame the clear opening is **1.08 x 2.19 m** (frame inner vertices at x = 0.46 / 1.54, z = 2.19; 0 vertices inside the 1.078 x 2.188 clear box). `env.navigation_check` reports the same: clear_width 1.0802, clear_height 2.19, required 0.65 x 1.8 -> passed. Brief minimum 1.0 x 2.1 met with 80 / 90 mm margin. No threshold; floor inset is 15 mm (< 0.18 m max_step).
* Navigation (`env.navigation_check`, agent r 0.3 m, h 1.8 m, lattice 0.1 m): cell [0,2] (far end of the L) -> cell [3,0] (landing outside the door): reachable, path 9.41 m, through the door; to cell [2,0] 7.41 m. Clear corridor width 1.6 m.
* Modular repetition: 25 placements from 7 module types (wall x9 at 4 rotations, floor x6, ceiling x5, pillar x2 at 2 rotations); identical bboxes and tri counts per type. No mesh instancing (problem 3).

## Visual review of the final state (same text is in qa.json)
| criterion | status | visible evidence |
|---|---|---|
| silhouette | PASS | each module reads as its function; L corridor with a portal flanked by two pillars is readable in `layout_hero.png` / `layout_door_side.png`. Outlines are plain rectangles, exterior wall faces blank |
| proportion | PASS | 2 m bays x 3 m, 0.2 m walls, 1.6 m clear corridor, 1.08 x 2.19 m door, 0.4 m pillars exactly flank the opening. Coffer and floor inset shallow |
| shape_hierarchy | REVISE | `mod_wall_interior.png`: slab -> recessed panel, rib, door frame -> only thin strips. No fasteners, seams, vents, conduit; added parts are unbevelled boxes |
| functional_plausibility | PASS | measured door clearance and found path; light in a ceiling coffer, exit light over the door. No door leaf/track, rail without brackets, light lines without housings |
| surface_shading | PASS | flat faces shade evenly, kit chamfers crisp, backface_fraction 0.0. Steel rail renders as a speckled grey band; detail boxes have hard edges |
| detail_distribution | REVISE | detail only on interior faces of wall / wall_door; corner_inner slabs, wall exteriors, floor border, ceiling border, corner_outer nearly bare; exterior of the layout is one flat grey surface |
| material_contrast | PASS | light frame / dark blue-grey recess / black skirt and jambs / yellow header / cyan, green, white emissives / dark floor plate separate clearly. Flat colours only, no texture, no wear |
| reference_fit | UNCERTAIN | no reference; all 7 module types and the L layout with one door exist; "trim sheet" is only a shared material set |

## Topology / UV / collision
All 32 modules: 0 non-manifold edges, 0 boundary edges (`measurements.json`). Detail boxes are separate closed shells resting on the kit mesh (declared as intended overlaps in QA).
UV: first `uv.cube_project` (1 m world-space tiling, right for a tiling/trim workflow) -> QA `uv_overlap` 1.0 critical FAIL, `uv_bounds`, `uv_padding` FAIL, **export correctly blocked**; not overridden.
Re-unwrapped every module with `uv.auto` (unique 0-1 atlas per module, 92 s for 32 modules): overlap 0, padding 7 px, in bounds (`uv_auto.json`).
Texel density at 2K per master: wall 409, wall_door 356, floor 505, ceiling 482, corner_inner 325, corner_outer 645, pillar 365 px/m; fill 0.18-0.71. Modules therefore do NOT share texel density.
Collision: `env.collision_proxies` Godot `-colonly` boxes, parented: 10 on the 7 masters, 28 on the layout (wall_door = 3 boxes leaving the opening free, corner_inner = 2).

## QA (`qa.json`, `qa_table.md`; the 7 masters validated together, budget 14 000 = 7 x 2 000) and export (`export_report.json`)
| check | status |
|---|---|
| nan/inf, zero faces/edges, duplicates, loose, closed_manifold, normals, transforms | PASS |
| self_intersection | PASS only as declared intended overlaps |
| triangle_count | PASS (1 960 total; max module 980 <= 2 000) |
| uv_present / uv_overlap / uv_bounds / uv_padding | PASS after `uv.auto` (FAIL with cube projection) |
| texel_density | **FAIL** (non-critical): 0.639 of area within +/-20 % of the combined mean, gate 0.95 - per-module atlases of different-sized modules |
| export check inside qa.json | NOT_RUN (QA's last-export record does not match the 7-master object set) |
| GLB round trip, 7 module GLBs + layout GLB (`meshforge_export_asset` profile godot, verify) | PASS x8: object count, triangle count, bounds. First KIT_wall export FAILED verify (my driver matched KIT_wall_door proxies by name prefix); re-exported, PASS |
| layout QA (`quality.validate` on the 25 layout modules) | NOT_RUN |
| Godot import (`godot_smoke.json`) | **NOT_RUN** - no Godot executable; no GLB was opened in Godot, `-colonly` behaviour unverified |
| z-fighting in a real-time renderer | NOT_RUN |
| recipe replay / repeat run | NOT_RUN |
GLBs carry flat material factors only (no textures). `B07_layout.blend` = whole scene (masters + layout + proxies).

## Problems found in MESH FORGE
1. `env.layout` / `env.validate_grid`: two walls meeting at a room corner overlap by a full 0.2 x 0.2 x 3 m volume with coplanar co-facing exterior/top faces; this is reported as `corner_joints`, `overlaps: 0`, `passed: true`. No mitred/shortened wall variant and no warning about z-fighting; `width` must be a grid multiple so it cannot be fixed by hand.
2. `env.layout` built from `map` never uses `corner_inner` / `corner_outer` / `pillar`; outer corners are left as an open 0.2 x 0.2 m notch unless a `corner_outer` is placed manually.
3. No way to instance or duplicate a customised module (no duplicate/instance op; `env.layout` instancing works only for raw kit pieces), so a detailed kit must be rebuilt per placement and every layout module becomes a unique mesh (25 meshes instead of 7).
4. `env.kit_module` styling (`panel_inset`, `ribs`, `board_form`) applies only to wall-type pieces; `floor`, `ceiling`, `corner_inner`, `corner_outer`, `pillar` ignore it silently (only chamfer), so the corner piece does not match the wall next to it. No ceiling light / floor pattern options.
5. Tiling world-space UVs (`uv.cube_project`), the normal choice for modular kits and trim sheets, fail QA as critical `uv_overlap` and block export; there is no "tiling / trim-sheet UV declared" option (only `mirrored_uv_declared`). There is no trim-sheet operation at all.
6. `texel_density` gate (combined) fails for a kit of per-module atlases; `uv.auto` has no target px/m, so a shared texel density across modules cannot be requested.
7. `env.navigation_check` / `env.validate_grid` without `collection` silently include every kit module in the scene: with a leftover probe layout at another origin the cell [x, y] indices were mapped to that layout (goal "cell[3,0]" -> world (7, 13)) and the check failed with "no free walkable node"; master modules are also listed as doors of the layout. Which origin/collection was used is not stated.
8. `asset.objects` (and the default object set) does not list objects created by `env.layout` in its sub-collection, so cleaning the asset left 22 layout objects behind (found only through `scene.inspect`).
9. Category is listed as `environment` in `list_capabilities` but the operations are `env.*`; `environment.kit_module` is unknown (the error does suggest the right name).
10. `hard.recess` / region `angle` is in radians with no unit in the schema description (5 was rejected as > pi); `geometry.query` region `mode` enum (`all_verts` / `center`) is not in the schema, only in the error.
11. `env.kit_module snap_empties` creates globally named empties (`SNAP_left`, `SNAP_left.001`, ...), so snap names are not stable per module.
12. `render.view path` only accepts paths under the outputs root (fine), but `render.contact_sheet` cells for a kit spread on the grid are very small (2-13 % coverage); there is no per-module grid/turntable sheet for a set of separate modules, and no interior (inside-the-corridor) camera preset.
13. `uv.auto` took ~2.9 s per 56-980-tri module (92 s for 32 modules).
14. `meshforge_validate_asset` writes one qa.json per asset; the `export` check became NOT_RUN because the last export (layout) had a different object set - a kit with several GLBs has no per-file export record.

## Not done
Godot import, real-time z-fighting check, trim-sheet texture / bake, shared texel density, mesh instancing in the layout, second refinement pass (bevelled trims, fasteners, exterior detail, door leaf),
layout-level QA, recipe replay, LOD. Images not opened: `try_modules.png`, `pass1_modules.png`, `pass1_layout.png`, `layout_closed.png`, `mod_floor_top.png`.
