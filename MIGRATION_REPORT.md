# MIGRATION_REPORT — reference add-ons → MeshForge

Date: 2026-12-01. Test platform: **Blender 5.2.5 LTS** (Steam auto-updated; the user chose 5.2 as the primary test version). **Blender 4.5: NOT RUN.** 5.x changes are feature-detected, so the 4.5 code paths are kept but not verified.

## Method (clean-room)
- References: `plugins_for_fork/` (higgsfield_blender 1.5.63, Blender Lab mcp 1.0.3, meshy 0.6.4). All three are GPL-3.0-or-later. Higgsfield `features/retarget.py` uses `cskel27.npz`, an NVIDIA Apache-2.0 asset.
- Their code was read statically into a behaviour spec, `work/migration/REFERENCE_NOTES.md`. Nothing from them was imported, run or unpacked.
- Implementation agents worked from that spec and the Blender docs. **No code or assets were copied**, including `fnf_sdk`, `cskel27.npz`, icons and fonts.
- `plugins_for_fork/` is git-ignored and not redistributed.
- Not touched: `hfui/`, `overlays/`, `sidebar/`, `phonecam/`, `fnf/` (read only as a pattern), `wheels/`, `resources/`.

## Mapping table
See `work/migration/MAPPING.md` (reference module → what it does → ported? → where in MeshForge).

## What was implemented

| # | Area | New in MeshForge | Tests (5.2.5) |
|---|---|---|---|
| 1 | MCP → Blender bridge | MeshForge already had an authenticated MCP server (bearer token, Host/Origin checks, main-thread dispatcher) | test_scripting 21/0, test_security 30/0 |
| | | New `system.execute_python` + MCP tool `meshforge_execute_python`: **off by default** (preference "Allow Python execution (unsafe)" or `MESHFORGE_ALLOW_PYTHON=1`) | |
| | | Script interface: `result` dict, stdout/stderr capture, cooperative timeout, transaction rollback of MESHFORGE | |
| | | Guard against quit/factory-reset operators and `sys.exit`; the MCP token is redacted from all output | |
| | | Scene CRUD: `scene.rename`, `scene.duplicate`, `scene.set_visibility`, `scene.set_parent`. Already present: `meshforge_inspect_scene`, `scene.*`, `geometry.primitive`, `render.view` | test_core 21/0 |
| 2 | Mesh ops (meshy-style) | `analyze.mesh`: statistics plus 9 checks with sample locations — non_manifold, non_contiguous, self_intersection, degenerate, non_planar, thickness, sharp, overhang, small_pieces | test_printcheck 13/0 |
| | | `cleanup.make_manifold`, `cleanup.degenerate`, `cleanup.distorted` | |
| | | `edit.hollow` (OpenVDB, with modifier fallback), `edit.align_xy`, `edit.scale_to_volume`, `edit.scale_to_bounds` | |
| | Export | `usd` and `usdz` formats with re-import verification; GLB/glTF/FBX/OBJ/STL/PLY already existed | test_export 12/0 |
| 3 | Scene tools | `scene.measure` (distance, bbox, area/volume, angle); `render.snapshot` (whole scene, read-only, fails with `scene_modified` if anything changes); nodes → existing `proc.nodes_inspect` | test_jobs_measure_retarget 14/0, test_render 14/0 |
| 4 | Job runner | Retry policy for transient failures only; MCP argument `retry {max_attempts, backoff_base, start_timeout}`; `attempts` / `last_error` / `next_retry_at` in status; cancellation stops retries | (in test_jobs_measure_retarget) |
| | | `system.estimate`: expected time from past runs. Queue, statuses, progress, cancellation and idempotency already existed | |
| 5 | Retargeting | `anim.retarget`: own humanoid slot definition and naming rules plus `bone_map`; world rotation deltas from rest pose; yaw-only facing alignment; hips root motion scaled by leg length; per-slot error report | (in test_jobs_measure_retarget) |

**Port to Blender 5.2:**
- **EEVEE engine id:** detected at runtime (`BLENDER_EEVEE` on 5.x, `BLENDER_EEVEE_NEXT` on 4.5).
- **Geometry Nodes inputs:** the new 5.x modifier API is used where available.
- **STL/PLY:** exported at viewport modifier levels.
- **Flat-normal-map detection:** recalibrated.
- **Full suite:** **447 passed / 0 failed** across 26 files.

## What was skipped and why
- **Unauthenticated TCP bridge (mcp-1.0.3, port 9876):** not added. Our MCP is already local and authenticated; an open socket would run code for any local process.
- **Higgsfield cloud relay (`bridge_runner.py`):** not ported. It gives the vendor's cloud the ability to run code, install add-ons and upload files without confirmation, which is excluded by CLAUDE.md (no external services).
- **Deferred `check_is_finished` callbacks:** not ported (TODO(assumption)). MeshForge jobs and `wait_seconds` cover asynchronous results.
- **`skui/`:** not ported. It is a Skia UI layout toolkit, not modelling tools. The requested measure/snapshot/nodes behaviours were mapped to MeshForge ops. "solve" (UI layout solving) has no modelling equivalent.
- **`safety.py` main-thread circuit breaker:** not ported. MeshForge has ping-while-busy and a handler timeout.
- **Cost estimation in credits:** not ported. `system.estimate` returns time only.

## Behaviour mismatches vs the references
- **`execute_python` (vs mcp-1.0.3):**
  - Opt-in and token-authenticated; the reference has no authentication.
  - Cooperative timeout; the reference has none. The timeout cannot interrupt long C calls, and a script that catches `BaseException` can swallow it once.
  - Rollback covers only the MESHFORGE collection.
  - The guard is documented as **not a sandbox**, as in the reference.
- **`analyze.mesh` (vs meshy):**
  - Thresholds are in meters and degrees.
  - Overhang ignores faces resting on the build plate.
  - A single-piece mesh is never a "small piece".
  - Above 200k triangles, self-intersection and thickness are sampled.
  - small_pieces is part of the default run.
- **`cleanup.make_manifold` (vs meshy):**
  - Implemented in bmesh, not edit-mode operators.
  - Interior faces are those whose every edge has 3+ faces.
  - Runs inside a transaction; the reference has no checkpoint.
- **`edit.hollow` (vs meshy):**
  - Default `output="hollow"` gives a closed hollow solid; `"shell"` gives the reference behaviour.
  - Default voxel size is derived from the object; the reference uses an unusable 1 m.
  - Without OpenVDB, outside offsets have mitred convex corners.
- **Scale ops:** use an explicit pivot instead of the current transform pivot.
- **Retry (vs fnf):** exponential backoff capped at 60 s, up to 5 attempts; the reference uses linear 1.5 s × n with 3 attempts. Only for "main thread busy" style failures.
- **Retarget (vs higgsfield):**
  - Bones are processed in target hierarchy order.
  - Thumb is not a slot; `upper_chest` is added.
  - Keys are written as LINEAR directly into F-Curves, so the user's keyframe-interpolation preference is never changed (the reference changes it).
  - The previous target action is kept with a fake user.
- **Snapshot:** a neutral preview rig (temporary lights and world), not the user's lighting. Collection instances, particles and volumes are listed as `not_rendered`.
- **USDZ:** the references have no USDZ at all; implemented from Blender's USD exporter.

## MVP chain "AI makes a model" (run 2026-12-01, real MCP over HTTP, Blender 5.2.5 headless)
Script: `work/migration/mvp_chain.py`. Evidence is in `reports/MVP/`: `mvp_result.json`, `contact_sheet.png`, `MVP_crate.glb`, `execute_python_refused.txt`.

1. **Server check:** `meshforge_status` → Blender 5.2.5, 170 operations.
2. **Asset:** `meshforge_create_asset` → `MVP_crate`, profile small_prop.
3. **Model with defects:** `geometry.mesh_from_data` with `allow_defects` builds a 0.5 m crate with an open top and a duplicate vertex.
4. **Analyze:** `analyze.mesh` → non_manifold **FAIL** (8 boundary edges), closed=false, volume unreliable.
5. **Cleanup:** `cleanup.make_manifold` → 1 vertex merged, 1 hole filled.
6. **Re-analyze:** `analyze.mesh` → all checks **PASS**, closed=true, volume 0.125 m³ (exact for 0.5³).
7. **Preview:** `meshforge_render` contact sheet. I looked at it: closed cube, no flipped faces in the normals cell.
8. **UV:** `uv.auto`.
9. **QA:** `meshforge_validate_asset` → no critical failures, export not blocked.
10. **Export:** `meshforge_export_asset` GLB, Godot profile → verify **PASS** (object count, 12 tris, bounds error 0.0).
11. **Opt-in check:** `meshforge_execute_python` with the opt-in off → correctly refused with `python_disabled`.

The whole chain took about 5 s. **NOT RUN:**
- Godot import (no Godot installed).
- The chain driven by a live Claude Code chat session: this run used the project's own MCP client (`tools/mcp_client.py`) over the same HTTP MCP endpoint. The earlier P02 E2E already proved Claude Code ↔ MeshForge MCP.
- GUI Blender (headless server only).

## Known limitations / follow-ups
- Blender 4.5 compatibility is unverified (NOT RUN).
- The preferences UI checkbox for Python execution is registered and tested via RNA, but was not clicked in a GUI session.
- `docs/OPERATIONS.md` does not list the new MCP `retry` argument.
