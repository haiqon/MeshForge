# B01 — Mechanical enclosure: iteration log

Date: 2026-11-29. Blender 4.5.17 LTS, headless MESH FORGE MCP server (127.0.0.1:55470), EEVEE Next renders.
Everything was built with registered operations through the `meshforge` MCP tools. No premade models, no scripts, and no edits to the repository source.

Asset dir: `work/home/outputs/B01_enclosure/` (paths below are relative to it unless absolute).
Recipe: `work/B01/recipe.json` (final, reproducible; re-executed from an empty asset and matched).

## Brief (asset.create → `brief.json`)
- Handheld industrial sensor/controller enclosure, 0.18 × 0.10 × 0.05 m, small_prop, ≤ 5,000 tris, 1K textures, Godot GLB, static (no rig, LOD or collision).
- Assumptions: X = length, Y = width, Z = height with the base at z = 0. The screen sits toward the +X end and the thumb zone at −X. The cable port is on the −X end face and the exhaust vent on the +X end face, away from the hand and the cable. Bevel scale is a 3 mm / 6 mm silhouette roll plus a 0.4 mm edge break on every cut edge.

## Blockout: 2 silhouette variants (`renders/blockout_variants.png`)
- **A, chamfer:** 4 loft sections with a 5 mm bottom chamfer and an 8 mm top chamfer. The sides are planar.
- **B, soft:** 4 sections with Catmull-Rom subdivisions = 2. This gives a softer, more ergonomic roll.
- **Pick: A, refined.** B's Catmull-Rom overshoot bulged the body to 0.182 × 0.102 m and made the side walls non-planar. `hard.vent` needs a planar region, and the brief asks for exact dimensions. A's chamfer read too hard for a handheld. The fix was to replace it with a 3-facet 6 mm "roll", which I built as explicit sections on a 30°/60° arc, plus a 2-facet 3 mm bottom roll. Auto-smoothing at 0.6 rad makes the roll read as a fillet without subdividing.

## Pass 1: full feature build (`pass1/renders/pass1_sheet.png`)
Steps: 7-section loft → `hard.vent` on the +X end (6 slots, frame raised 0.6 mm) → USB-C-size obround port (`cad.sketch_extrude` YZ + `geometry.boolean`) → screen recess (vertical-wall sketch_extrude cutter + boolean) → 4 × Ø6.5 × 3 mm counterbores and 2 × Ø11 button wells (`cad.hole`) → split-line V-groove at z = 14 mm (`hard.panel_lines`, plane mode) → glass insert → 4 × M3 socket caps (`hard.fastener`) → 2 buttons. Result: 2,100 tris.

Critique (rubric):
| Criterion | Status | Visible evidence | Fix |
|---|---|---|---|
| silhouette | PASS | front/side: the roll and split line read | – |
| proportion | PASS | matches the brief | – |
| shape hierarchy | REVISE | top.png / 3/4: the **screen recess is almost invisible in clay**. A vertical 2.5 mm wall leaves the top reading as an empty slab | chamfered 45° bezel |
| functional plausibility | UNCERTAIN | detail_port (3/4 rear crop) did not clearly show the port | re-crop from the `left` view |
| surface/shading | REVISE | every boolean/hole edge is razor-sharp against a soft body roll, so the bevel scale is inconsistent | 0.4 mm bevel modifier |
| detail distribution | PASS-ish | screws and buttons read as tertiary dots | – |
| material contrast | N/A | no materials yet | – |

## Pass 2: bezel + bevel (`pass2/renders/pass2_sheet.png`; checkpoint `B01_pass1` before it)
Changes: the screen cutter became a drafted `surface.loft` (floor 78 × 52 mm → 84 × 58 mm at the top, so a 45° bezel wall). Added `set_shading auto 40°` and a `geometry.bevel` modifier (0.4 mm, 2 segments, 40° limit, harden normals) on the body and buttons. The buttons became one joined object.
Same camera as pass 1 (the `cameras` param reused) with BEFORE cells.

| Criterion | Status | Evidence | Fix |
|---|---|---|---|
| shape hierarchy | PASS | BEFORE TOP vs TOP: the bezel now reads clearly; 3/4 shows the recess | – |
| functional plausibility | PASS | detail_port_left: a clean obround port, USB-C size | – |
| surface/shading | **REVISE** | top.png: **diagonal dark streaks** from the corners across the top face; detail_port_left: large diagonal gradients on the end face. Smooth normals are averaged into long boolean-fan triangles | Weighted Normal modifier (face area, keep sharp) |
| triangle budget | **REVISE** | 5,116 evaluated tris > 5,000 | bevel segments 2 → 1 |

## Pass 3: shading + budget (`pass3/renders/pass3_sheet.png`)
Changes: bevel segments set to 1, and `WEIGHTED_NORMAL` added to all 4 objects. Same cameras as pass 2 with BEFORE cells.
- surface/shading: **PASS**. In BEFORE TOP vs TOP and BEFORE DETAIL PORT LEFT vs DETAIL PORT LEFT the streaks are gone and the flat faces shade flat.
- budget: 3,496 evaluated tris, which is **PASS**.

## Topology
`meshforge_inspect_mesh` (evaluated, all 4 objects): every gate PASS. That covers NaN, zero-area faces, zero-length edges, duplicates, loose geometry, non-manifold edges, inconsistent normals, inverted shells and self-intersections. Body: 1 closed shell; 8 three-poles; 168 faces with aspect > 20, all boolean fans on planar faces, which is shading-neutral as confirmed in renders. Repair was not needed, so I didn't run it; running it would have been a no-op with a pointless revision bump.

## UV + materials
- `uv.smart_project` (66°) + `uv.pack` (1024 px, 8 px margin) per object. No overlap, padding 7 px, UV in 0–1. Body texel density CV is 0.04 at about 2,810 px/m. Each object fills its own 0–1, so texel density differs between objects (screws ≈ 40k px/m). That is acceptable here because the materials are texture-less. `uv.auto` and `uv.pack_pro` do not exist (the `uv_pro` module reports "not implemented").
- Materials (`detail: false`, so the render matches what glTF exports): yellow matte ABS top shell; near-black matte bottom shell, assigned by bbox below the split line; dark glossy screen glass (transmission 0); black rubber buttons; bare-metal steel screws.
- Material review (`final/renders/final_sheet.png` + detail crops): PASS. Two-tone shells separate at the seam, the screen reads as glass, and the screws catch highlights.

## Reproducibility check
Checkpoint `B01_final_iterative` → deleted the 4 objects → executed `work/B01/recipe.json` (46 expanded steps, atomic, status ok). The rebuilt meshes match exactly: body 690 v / 541 f, 2,580 evaluated tris, same modifiers and materials. `final_repro/renders/final_repro_sheet.png` uses the same cameras with BEFORE cells and looks identical. qa.json and the GLB were regenerated from this reproduced build.

## QA (`qa.json`, profile small_prop, budget 5,000, 1K)
| Check | Status | Observed / threshold |
|---|---|---|
| nan_inf | PASS | 0 / 0 |
| zero_area_faces | PASS | 0 / 0 |
| zero_length_edges | PASS | 0 / 0 |
| duplicate_vertices | PASS | 0 / 0 |
| duplicate_faces | PASS | 0 / 0 |
| loose_geometry | PASS | 0 / 0 |
| closed_manifold | PASS | 0 non-manifold edges |
| self_intersection | PASS | 0 (per object only; inter-object contact not tested) |
| normals | PASS | 0 inconsistent |
| triangle_count | PASS | 3,496 / 5,000 (body 2,580, screws 464, buttons 376, screen 76) |
| uv_present | PASS | all objects |
| uv_overlap | PASS | 0.0 / 0.001 |
| uv_bounds | PASS | 0 outside |
| uv_padding | PASS | 7 px / 2 px (1K) |
| texel_density | PASS | 0.959 of area within ±20% (worst: screws) / 0.95 |
| transforms_applied | PASS | scale 1 |
| texture_references | PASS | 0 images |
| deformation | NOT_APPLICABLE | static |
| export (in qa.json) | NOT_RUN | qa.json never ingests the export result; see the export section |
| Godot smoke (`export.godot_smoke`) | NOT_RUN | no Godot executable installed |

Visual review (my own, from the renders): silhouette PASS, proportions PASS, shading PASS, wireframe_topology PASS, materials PASS, uv_checker PASS, shape_hierarchy PASS, functional_plausibility PASS, bevel_consistency PASS, **detail_distribution UNCERTAIN** (the long sides are plain apart from the split line; plausible as the grip, but sparse up close, with no decals or grip texture), reference_fit UNCERTAIN (no reference supplied).

## Export
`export/B01_enclosure.glb` (139,364 B, Godot profile, +Y up, modifiers applied, strict = true) plus `export/B01_enclosure.blend`.
Verify (re-import): **PASS**. Objects 4/4, tris 3,496/3,496, bounds error 0.0 m (tolerance 1e-4), materials 5/5, image refs 0 missing.

## Known limitations
- No internal structure: no bosses, PCB or screw shanks. The screws are heads only, seated in counterbores with no threaded holes.
- The screen is a flat dark glossy plate with no UI emissive or texture.
- Texture-less PBR (flat values); no baked AO or wear.
- The vent frame protrudes 0.6 mm, so the X extent is 0.1806 m.
- Inter-object contacts are coplanar seat faces: glass on the recess floor (0.1 mm gap), and buttons and screw heads on their well floors.

## MeshForge tool problems found (for the lead session)
1. **render: per-view PNGs overwrite between passes.** Views are saved as fixed names (`front.png`, `top.png` …) in `<asset_dir>/renders/`. A second render into the same asset_dir silently replaces the previous pass's views, so `before_views` pointing at them would show the *new* image. I had to use a separate asset_dir per pass (`pass1/`, `pass2/` …). Suggestion: prefix the view files with `name`, or write each sheet to its own subfolder.
2. **execute_recipe response is far too large.** Each step returns the full object summary, and the whole thing is duplicated again under `results`. 17 steps gave about 56 KB; the final 46-step recipe gave 95 KB and **exceeded the MCP output limit**, so the client spilled it to a file. Suggestion: a compact default (per step: id, op, status, key metrics) with `verbose: true` opt-in, and drop the `results` duplicate.
3. **validate_asset visual_review criterion keys are undocumented.** The validator has canonical keys (`silhouette`, `proportions`, `shading`, `wireframe_topology`, `materials`, `uv_checker`), but the schema accepts any string. My first call used `proportion`, `surface_shading` and `material_contrast`. Those were appended as extra rows while the canonical ones stayed "UNCERTAIN, requires render review", so I needed a second call. Suggestion: an enum or documented list, plus alias mapping or a warning for unknown criteria.
4. **qa.json `export` check is always NOT_RUN.** `export_asset` verify results are never written back into qa.json, so qa.json can never show a complete pass. Suggestion: export appends its verify block to `<asset_dir>/qa.json`, or validate accepts an export report.
5. **Stale dimensions after `geometry.join`.** Right after the recipe joined two buttons, `scene.inspect` reported `B01_Button` as 0.009 × 0.009 m, which is the first cylinder only. It became correct (0.041 in Y) after the next mutation. The bounding box needs an update or view-layer refresh after join.
6. **material.create returns an empty summary `{}`** inside recipe results. There is no confirmation of the name, whether it was created or replaced, or the final values.
7. **No way to persist recipe.json into the asset dir.** SKILL.md says to "save recipe.json in the asset dir", but no MCP tool writes it. execute_recipe could take `asset_dir` and save the recipe plus a compact result log there.
8. **Asset scoping.** A stale managed object `B01_Box` (0.4 × 0.3 × 0.2 m, from an earlier test) sits in the MESHFORGE collection. render, export and checkpoints default to "all of MESHFORGE", so I had to pass explicit `objects` lists on every call. Checkpoints still include B01_Box, and `save_blend: true` saves the whole file including it. Suggestion: asset.create makes a per-asset collection, and asset ops default to it.
9. **surface.loft `subdivisions` (Catmull-Rom) overshoots.** It bulged past the section bounds (0.182 vs 0.180 m) and bowed sides that should be flat. Suggestion: a clamped or monotone interpolation option, or document the overshoot.
10. **Bevel harden_normals alone did not fix shading on boolean-fan ngons.** I needed a separate `WEIGHTED_NORMAL` modifier via `geometry.modifier`. Suggestion: a `weighted_normals` option on `geometry.bevel` modifier mode or `geometry.set_shading`, since the bevel + boolean workflow will always hit this.
11. **UV: no shared multi-object atlas pack.** `uv.pack` works per object, so each object fills its own 0–1 and the texel density mismatch between objects (2.8k vs 40k px/m) is invisible to QA, which checks per object. `uv_pro` is "not implemented"; `uv.auto` and `uv.pack_pro` are not registered.
12. **hard.fastener object origin and bounds.** The origin is the first seat point, and the reported `bounds_min/max` are local to it. That's confusing next to the world-space seat list. Minor.
13. **Detail-crop framing:** I couldn't aim a crop at a face normal. The `three_quarter_rear` port crop in pass 1 didn't show the port; `view: left` worked.
14. **Positives:** `hard.vent`, `hard.panel_lines` (plane mode), `cad.hole` (blind), `cad.sketch_extrude` with bulge arcs, the exact booleans, `cameras` reuse with `before_views`, recipe atomicity and `@step` refs all worked first time and produced manifold results.
