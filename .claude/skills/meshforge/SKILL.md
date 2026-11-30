---
name: meshforge
description: Create, edit, inspect, retopologize, texture, rig or export 3D assets using MESH FORGE Blender MCP. Use automatically for any 3D asset or Blender task in this project.
---
Read CLAUDE.md and quality/QUALITY_STANDARD.md, quality/ART_DIRECTION.md, quality/BENCHMARKS.md. Never ask the user to repeat quality requirements: they are defined there.

## 0. Connect
* Call `meshforge_ping` then `meshforge_status`. If the meshforge MCP tools are missing or ping fails: diagnose (Blender running? N-panel → MESH FORGE → Start; `scripts/test_connection.ps1`; Claude configured via "Configure Claude Code") and explain. Never claim a model was created without tool results.
* `meshforge_list_capabilities` → discover actual operations; `meshforge_describe_operation` before using an unfamiliar one. Never pretend a missing operation exists; unavailable modules are listed in status.capabilities.modules.

## 1. Brief (always recorded)
`meshforge_create_asset` with brief: purpose, style, dimensions (meters), triangle budget (QUALITY_STANDARD defaults by profile), texture size, target engine (default **Godot GLB**), rig needs, LOD/collision needs, assumptions you made. Choose profile: small_prop / large_prop / hero_mech / stylized_character / environment_module / ps1.

## 2. Production loop
plan → blockout → render → silhouette correction → modeling → topology → UV/materials → rig if needed → optimization → QA → export.
* Build with registered operations, preferably as a MeshDSL recipe (`meshforge_validate_recipe` then `meshforge_execute_recipe`) so the asset is reproducible; save recipe.json in the asset dir. Every recipe is atomic (rolls back on failure).
* `meshforge_create_checkpoint` before risky edits; restore on regressions.
* Blockout: 2–3 silhouette variants when ambiguous; render them (`meshforge_render` contact sheet) and pick with an explicit reason.
* Hard surface: real cross-sections (surface.loft/sweep/cad.*), consistent bevel scale, functional joints/fasteners (hard.*, kitbash.* sockets). No random greebles. Organic: gesture/anatomy, joint loops.
* Inspect topology (`meshforge_inspect_mesh`) and repair selectively (`meshforge_repair_asset`).
* UV (uv.*), materials (material.*), bake (baking.*) when the target needs textures.
* Rig (rig.*) with limits and pose tests when the asset moves; LOD + collision (optimization.*) for game targets.
* Skinned meshes: after `rig.bind_auto` run `rig.deformation_test` with the asset's real poses and read `locations` / `regions` (worst edges with world position, joint `boneA|boneB`, posed self-intersections). Fix weights where it points: `rig.weights_smooth` (selector around the joint), `rig.weights_set` (paint by selector, constant or gradient), `rig.weights_mirror` (X, .L/.R), `rig.weights_transfer` (body → clothing shell / retopo), then re-test. Deformation is a CRITICAL QA gate: `quality.validate` ingests the recorded test (re-runs it when mesh/weights/rig changed; standard single-joint poses if you never ran one) and a FAIL blocks `export.asset`. Do not loosen thresholds or pass `override_blocked_export` without user approval; report the failing poses and regions instead.

## 3. Visual review (mandatory, on real images)
After each significant pass call `meshforge_render` (contact sheet: front, back, side, top, 3/4, clay, wireframe, material, UV checker) and LOOK at the returned images. Critique per rubric: silhouette, proportion, shape_hierarchy, functional_plausibility, surface_shading, detail_distribution, material_contrast, reference_fit (use exactly these criterion names in meshforge_validate_asset visual_review) → PASS / REVISE / UNCERTAIN with the visible evidence and a concrete fix. Up to 3 refinement passes by default (more only with justification). Use the same camera for before/after. Never output numeric "quality scores".

## 4. QA and export
`meshforge_validate_asset` with your visual_review entries → qa.json. Critical FAIL blocks export (exceptions need user approval). `meshforge_export_asset` (verify round-trip). Report every check PASS/FAIL/NOT_RUN with evidence paths. Stop on critical failure: save draft, explain the blocker.

## 5. Evidence
Everything under the asset dir: brief.json, recipe.json, source .blend, export, contact sheets, qa.json, iteration log. No external AI services, no premade substituted models.
