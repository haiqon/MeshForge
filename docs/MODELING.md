# Operation registry — обязательное покрытие
Geometry: mesh from vertices/faces, selection by region/normal/angle/attribute, extrude/inset/bridge/bevel, split/dissolve/weld, grid fill, loop cut, bisect, mirror, subdivision, modifier lifecycle, stable object IDs, selection revision.
Surfaces: loft with matched rings, sweep with parallel transport frames, revolve, profiles, thickness, curve/NURBS, project, patch. Validate winding and seams.
Hard surface: boolean, shell, recess, panel, support loops, mechanical joints, fasteners, cable routing, housings, armor plates, vents, gears, actuators, modular sockets. Use real cross sections, silhouette and functional geometry; avoid random greebles.
CAD: sketches, constraints, extrusion, revolution, fillet, chamfer, holes, patterns, tessellation tolerance; use local backend if compatible.
Procedural: Geometry Nodes create/connect/inspect, seeds, noise, distributions, instances, tessellation, SDF, terrain, mathematical surfaces.
Organic: template meshes, anatomical proportions, symmetry, volume/SDF, voxel remesh, local sculpt, projection, deformation loops; body/face/creature profiles.
Topology: inspect connectivity, manifold, duplicates, degenerate faces, loose geometry, normals, self-intersection, poles, density, aspect ratios, boundaries, surface deviation. Repair selectively; preserve features. QuadriFlow/Instant Meshes/other validated adapters. Compare before/after.
UV: seams, unwrap, pack, padding, density, overlap, stretch, checker, lightmap UV. Intentional mirrored overlaps explicitly flagged.
Materials: Principled BSDF, metals, plastic, rubber, glass, concrete, fabric, skin, wood, emissive, procedural scratches/dirt/edge wear/decals; bake base color, roughness, metallic, normal, AO, emission; correct color space; export compatibility.
Rigging: armature, rigid mechanical binding, humanoid weights, IK/FK, limits, weight normalization, shape keys, deformation tests, animations.
Environment: modular walls/floors/doors/stairs, terrain/rocks/trees, snap points, placement rules, collision, navigation clearance, landmarks, lighting. Kitbash library with license, preview, parameters, sockets, version.
Optimization/export: triangle budget, silhouette-aware LOD, collision, instances, texture atlas, GLB/glTF/FBX/OBJ/STL/PLY where supported, Godot/Unreal/Unity profiles. Preserve editable .blend. Round-trip inspect geometry/materials/transforms/animation; real engine smoke test when installed.
