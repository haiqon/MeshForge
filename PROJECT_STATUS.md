# MESH FORGE — Project status

Last update: 2026-11-30 (backlog #64-66: deformation QA gate, weight-editing ops, deformation failure locations). Next task: remaining backlog (docs/BACKLOG.md) and benchmarks B05, B06, B09.

| Stage | Status | Evidence / tests | Notes |
|---|---|---|---|
| P00 Audit | **PASS** | reports/P00_AUDIT.md, reports/P00_infheartos_audit.json | No InfHeartOS code reused; patterns reimplemented |
| P01 Extension | **PASS** | `scripts/build.ps1` (build + validate OK); `scripts/clean_profile_test.ps1` → "CLEAN PROFILE INSTALL/UNINSTALL: PASS" | |
| P02 MCP | **PASS** | test_core MCP protocol tests; real Claude Code desktop session → MCP → Blender (reports/P02/E2E.md) | standalone `claude -p` NOT RUN (CLI not logged in) |
| P03 Registry / transactions / MeshDSL | **PASS** | test_core | |
| P04–P18 modeling modules | **PASS (unit)** | tests/blender/test_*.py — full suite 368 passed / 0 failed (Blender 4.5.17) | 149 operations, 23 MCP tools (docs/OPERATIONS.md) |
| P22 Security / stability | **PASS** | test_security, test_stability; reports/P22_STABILITY.md | |
| P23 Docs / packaging | **PASS** | README, USER_GUIDE_RU, SBOM, THIRD_PARTY_NOTICES; dist/MESH_FORGE.zip; dist/MeshForge_for_friends.zip | |

## Benchmarks (run through a real MCP client against Blender)
| ID | Status | Evidence |
|---|---|---|
| B01 device housing | PASS (technical) | reports/B01 |
| B02 robot arm | PASS (technical) | reports/B02 |
| B03 reactor (baked PBR) | PASS (technical); visual REVISE: functional_plausibility, detail_distribution | reports/B03 |
| B04 heavy mech | PASS (technical); visual REVISE: proportion, functional_plausibility, detail_distribution | reports/B04 |
| B07 modular corridor kit | PASS (technical); visual REVISE: shape_hierarchy, detail_distribution | reports/B07 |
| B08 brutalist control room | PASS (technical); visual REVISE: shape_hierarchy, surface_shading, detail_distribution | reports/B08 |
| B10 damaged mesh repair | PASS | reports/B10 |
| B05 stylized humanoid | **FAIL** (deformation fails all 3 poses: shoulders, elbow/knee self-intersection); blockout-plus visual. Not re-run after backlog #64-66 (deformation QA gate, weight ops, failure locations) | reports/B05 |
| B06 organic creature, B09 reference-driven | NOT RUN | |
| Godot import smoke (all) | NOT RUN | Godot not installed on this machine |

Visual verdicts are honest critiques: results are clean mid-detail assets, not artist-level.

## How to run
* Tests: `scripts/run_tests.ps1` (or `blender -b --factory-startup --python tools/run_blender_tests.py -- [file]`)
* Build: `scripts/build.ps1` → `dist/MESH_FORGE.zip`
* Headless server: `blender -b --factory-startup --python tools/serve_headless.py -- --port 55470 --config-out work/e2e/mcp_config.json`

## Known limitations
* Transactions snapshot only the MESHFORGE collection; outside objects must be adopted first.
* Cancellation is cooperative (between steps / inside long ops).
* Worker/background-process mode from ARCHITECTURE.md is not implemented; all work runs live on Blender's main thread.
* Review renders have no tone mapping: glossy metal presets can clip on mirror-aligned flat faces.
* Organic results are quality blockouts, not finished characters.
