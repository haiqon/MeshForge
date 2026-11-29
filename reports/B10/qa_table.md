| check | status | threshold | observed | critical |
|---|---|---|---|---|
| nan_inf | PASS | 0 | 0 | critical |
| zero_area_faces | PASS | 0 | 0 | critical |
| zero_length_edges | PASS | 0 | 0 | critical |
| duplicate_vertices | PASS | 0 | 0 | critical |
| duplicate_faces | PASS | 0 | 0 | critical |
| loose_geometry | PASS | 0 | 0 |  |
| closed_manifold | PASS | 0 | 0 | critical |
| self_intersection | PASS | 0 | 0 | critical |
| normals | PASS | 0 | 0 | critical |
| triangle_count | PASS | 20000 | 13500 | critical |
| uv_present | NOT_APPLICABLE | None | None |  |
| uv_overlap | NOT_APPLICABLE | None | None | critical |
| uv_bounds | NOT_APPLICABLE | None | None |  |
| uv_padding | NOT_APPLICABLE | None | None |  |
| texel_density | NOT_APPLICABLE | None | None |  |
| transforms_applied | PASS | scale (1,1,1) +/-1e-4 | scale = 1 on all objects |  |
| texture_references | PASS | 0 | 0 | critical |
| deformation | NOT_APPLICABLE | None | None |  |
| export | PASS | round-trip without transform/scale chang | {'failed': [], 'checks': {'object_count': 'PASS', 'triangle_count': 'P |  |

| criterion | status | finding |
|---|---|---|
| silhouette | PASS | After sheet (same cameras as before): block + slab silhouette preserved in front/back/side/top; front hole is closed; bbox shrank from 0.61x0.45x0.40 to 0.40x0.30x0.33 only because 3 loose verts were deleted. |
| proportion | PASS | Dimensions 0.400x0.300x0.330 m match the intended block (0.4x0.3x0.25) plus slab to z=0.33. |
| shape_hierarchy | UNCERTAIN | Test body, two boxes only; not an art asset. |
| functional_plausibility | UNCERTAIN | Not applicable to a repair test body. |
| surface_shading | REVISE | Voxel remesh (10 mm) left a visible ~1-voxel fillet/step ring where the slab meets the top, and banding on the slab faces in back/top views; outer edges softened by up to 5.9 mm (measured b_to_a max). Flat faces are clean. |
| detail_distribution | UNCERTAIN | No details intended; uniform 10 mm quad grid (13.5k tris) is wasteful on flat faces - no decimation pass was done. |
| material_contrast | UNCERTAIN | No material assigned (repair benchmark). |
| reference_fit | PASS | Before/after sheets compared cell by cell: only differences are the closed hole, the fused slab junction and the dense wireframe. |
