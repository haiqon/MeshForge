# B10 — Damaged mesh (run through the MCP server, 2026-11-29)

Asset `B10_damaged`, object `B10_Damaged`. Blender 4.5.17 LTS headless, MCP at 127.0.0.1, client `tools/mcp_client.py`.
Drivers: `work/bench/b10_a.py` (build, inspect, render before), `b10_b.py` (repair, remesh, inspect, render after), `b10_c.py` (validate, export).
Run: `"<Blender>/4.5/python/bin/python.exe" -I work/bench/b10_a.py` etc.

## What was built
A 0.4 x 0.3 x 0.25 m block (4x4 quads per side) with a closed slab piercing its top, made with `geometry.mesh_from_data`
(+ one `geometry.transform_elements`), see `recipe_build.json`. Intentional defects:

| defect | how it was injected | detected before (topology.inspect) |
|---|---|---|
| duplicate vertices | +X side built from 16 unwelded quads + one coincident face copy | duplicate_verts 59 (29 groups), boundary_edges 90, 18 open shells |
| flipped faces | 5 top quads with reversed winding | inconsistent_normal_edges 18 |
| hole | one front quad omitted | boundary loop of 4 edges |
| loose vertices | 3 extra verts (`allow_loose_vertices`) | loose_verts 3 |
| zero-area face | sliver triangle, apex moved onto its base edge with transform_elements | zero_area_faces 1, multi_face_edges 1 |
| duplicate face | unwelded copy of a -X quad | duplicate_faces 1 |
| self-intersection | closed slab through the top face | self_intersecting_face_pairs 10 |
| loose edges | NOT RUN — no registered operation can create a wire edge | loose_edges 0 |

## Pipeline
`meshforge_inspect_mesh` -> `meshforge_render` (before) -> `meshforge_repair_asset` (fill_holes, any size) -> inspect ->
`topology.remesh` voxel 0.01 m (self-intersections remained after repair) -> inspect -> `meshforge_render` (after, `cameras` from the
before sheet) -> `meshforge_validate_asset` -> `meshforge_export_asset` GLB godot, verify.

Repair `changes`: verts_merged 59, degenerate_faces_removed 1, loose_verts_deleted 3, holes_filled_faces 1, faces_flipped 5,
duplicate_faces_removed 0 (the duplicate face disappeared as a side effect of the weld).

## Metrics
See `metrics_table.md` (before | after repair | after voxel remesh). Key: duplicate_verts 59 -> 0, zero_area 1 -> 0, duplicate_faces 1 -> 0,
loose_verts 3 -> 0, boundary_edges 90 -> 0, inconsistent_normal_edges 18 -> 0, shells 19 -> 2 -> 1,
self-intersecting pairs 10 -> 10 -> 0, triangles 205 -> 206 -> 13500, closed volume 0.03250 -> 0.03128 m3 (-3.7 %, the slab part inside
the block is no longer counted twice). Remesh deviation: new->old max 5.9 mm (edge rounding), old->new max 95.5 mm (removed interior faces).

## QA
`qa.json`, `qa_table.md`: all geometry gates PASS, UV gates NOT_APPLICABLE (require_uv=false), export round trip PASS
(1 object, 13500 tris, bounds unchanged). GLB 268 812 bytes.

## Visual critique (before_sheet.png vs after_sheet.png, same cameras)
* silhouette PASS — block + slab outline unchanged in all ortho views; the front hole is closed.
* proportion PASS — 0.400 x 0.300 x 0.330 m.
* surface_shading REVISE — a one-voxel fillet/step ring where the slab meets the top and faint banding on the slab faces; outer edges softened.
* detail_distribution UNCERTAIN — uniform 10 mm quad grid, 13.5k tris for two boxes; no decimation pass was done.
* shape_hierarchy / functional_plausibility / material_contrast UNCERTAIN — test body, no materials.
* reference_fit PASS — only differences to the before sheet are the closed hole, the fused junction and the dense wireframe.
* The 5 flipped faces and the 3 loose vertices are NOT visible in the before sheet (clay shading is two-sided); they are evidenced by metrics only.

## Problems found in MESH FORGE
1. No operation can create loose edges; `geometry.mesh_from_data` also rejects zero-area and duplicate faces, so a damaged test mesh needs workarounds.
2. `topology.repair` reports `duplicate_faces_removed: 0` while `delta.duplicate_faces` goes 1 -> 0.
3. Removing the collapsed sliver left its apex vertex on the shared edge: 2 quads became 5-gons (ngon_faces 0 -> 2).
4. The contact sheet has no normals/backface cell, so flipped faces cannot be reviewed visually.
5. `topology.remesh` deviation `hausdorff` (0.0955 m, 16 % of the bbox) is dominated by interior faces that the remesh is supposed to remove.
