# Benchmark suite
Every benchmark must be built with actual registered operations through the same workflow as a user. No premade substituted models. Save brief.json, recipe.json, source.blend, export.glb (where applicable), contact sheet, clay, wireframe, materials, UV, qa.json, iteration log, test commands. Measure time and failures. Test repeated seed and changed seed.

| ID | Asset | Required evidence |
|---|---|---|
| B01 | Mechanical enclosure | loft/profile, cutout, consistent bevel, clean shading, UV |
| B02 | Robotic arm | rigid joints, pivot limits, 3 test poses |
| B03 | Reactor | shape hierarchy, layered surfaces, baked PBR |
| B04 | Heavy mech | original silhouette, modular sockets, rigid rig, LOD, collision, Godot export |
| B05 | Stylized humanoid | joint/face loops, 3 poses, weight checks |
| B06 | Organic creature | volume to retopo, surface deviation, silhouette |
| B07 | Modular architecture | grid snapping, door clearance, modular repetition |
| B08 | Brutalist sci-fi interior | composition, navigation, collision, material variety |
| B09 | Reference-driven asset | reference provenance and overlay, revision evidence |
| B10 | Damaged mesh | intentional defects detected and repaired, before/after metrics |

B01 is first vertical slice; do not wait for all modules to test Claude MCP. B04 is primary user-specific target. Every failed test must remain visible. A quality standard is not an assertion that generated models meet it.
