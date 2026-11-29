# MESH FORGE — Project status

Last update: 2026-11-29. Next task ID: see "Next".

| Stage | Status | Evidence / tests | Notes |
|---|---|---|---|
| P00 Audit | **PASS** | reports/P00_AUDIT.md, reports/P00_infheartos_audit.json (`python -I tools/audit_archive.py research/InfHeartOS.zip`) | No InfHeartOS code reused; patterns reimplemented |
| P01 Extension | **PASS** | `scripts/build.ps1` (extension build + validate OK); `scripts/clean_profile_test.ps1` → "CLEAN PROFILE INSTALL/UNINSTALL: PASS" (isolated BLENDER_USER_RESOURCES; enable, panel, MCP start, 401 without token, stop, disable, remove, no leftovers) | Harmless "WinError 3 …blender_org" printed by `extension remove` (repo dir absent) |
| P02 MCP | **PARTIAL** | tests/blender/test_core.py::test_mcp_http_protocol_auth_and_tool_call PASS; `tools/mcp_client.py` against headless server PASS | Claude Code E2E **BLOCKED**: bundled claude.exe 2.1.331 not logged in (user to run `/login`) |
| P03 Registry | **PASS** | test_core: rollback (new object + datablocks, edited geometry after crash, UUID preserved), cancellation of running job with rollback, queued job never runs, idempotency, revision conflict, checkpoints, user-object protection, MeshDSL dry-run/refs/repeat/rollback — 10/10 PASS on Blender 4.5.17 | |
| P04–P18 | IN PROGRESS | wave-1 parallel agents: geometry+cad, surfaces+hard_surface+kitbash, topology+uv+quality+optimization, render+materials+baking, export+rigging+animation+assets | |
| P09 MeshDSL | core done (in P03 tests) | | schema/expansion/executor in core/meshdsl.py |
| P19–P23 | NOT STARTED | | |

## How to run
* Tests: `scripts/run_tests.ps1` (or `blender -b --factory-startup --python tools/run_blender_tests.py -- [file]`)
* Build: `scripts/build.ps1` → `dist/MESH_FORGE.zip`
* Headless server: `blender -b --factory-startup --python tools/serve_headless.py -- --port 55470 --config-out work/e2e/mcp_config.json`

## Known limitations
* Transactions snapshot only the MESHFORGE collection; objects outside it are never modified by operations (must be adopted first).
* Running main-thread work cannot be pre-empted; cancellation is cooperative (checked between steps / inside long ops).
* The worker/background-process mode from ARCHITECTURE.md is not implemented yet; all work is live-mode on the main thread.
