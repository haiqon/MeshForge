# MIGRATION_REPORT — reference add-ons → MeshForge

Date: 2026-12-01. Test platform: **Blender 5.2.5 LTS**. Steam auto-updated Blender, and the user chose 5.2 as the primary test version. **Blender 4.5: NOT RUN.** 5.x differences are feature-detected; the 4.5 code paths are kept but unverified.

## Section template (every branch uses it)

```
### Branch <N> — <name>
Implemented commands (name — signature — one line):
- `<module>.<verb>` — `{param: type = default, …}` — what it does
MCP tools added/changed: …
Behaviour differences vs reference: …
Known limitations: …
Tests (Blender 5.2.5): <file> passed=X failed=Y
```

## 0. Ground rules

### Clean-room
- **References:** `plugins_for_fork/` contains higgsfield_blender 1.5.63, Blender Lab mcp 1.0.3 and meshy 0.6.4, all GPL-3.0-or-later. `cskel27.npz` is an NVIDIA Apache-2.0 asset.
- **How they were read:** statically, into the behaviour spec `work/migration/REFERENCE_NOTES.md`. Nothing from the references was imported, executed or copied, including code, `fnf_sdk`, `cskel27.npz`, icons and fonts.
- **Git:** `plugins_for_fork/` is git-ignored and not redistributed.
- **Not touched:** `hfui/`, `overlays/`, `sidebar/`, `phonecam/`, `wheels/`, `resources/`. `fnf/` was read only as a pattern.
- **Mapping table** (reference module → what it does → ported? → where): `work/migration/MAPPING.md`.

### Single command registry
- **Command format and registration point:** `src/meshforge/core/registry.py`, via the `@operation(...)` decorator. Its docstring states the command format is stable; branches only add operations to it.
- **Command shape:** name `<module>.<verb>`, params as a JSON-schema subset, required, side_effects, units, limitations, examples, mutates.
- **In-process entry point:** `meshforge.command(name, args)` in `src/meshforge/command.py`, plus `meshforge.commands()` and `meshforge.describe(name)`.
- **One path for all callers:** MCP tools, recipes, the N-panel and `meshforge.command` all go through `executor.run_steps`. Validation, transactions, revisions and the audit log are therefore identical for every caller.

### MCP server security (all verified by tests in `tests/blender/test_command_audit.py` and `test_security.py`)
1. **Loopback only.**
   - The server binds `127.0.0.1` only (`server.py` uses `("127.0.0.1", port)`; there is no host setting). Test: `server_address[0] == "127.0.0.1"`.
   - Host and Origin headers are checked as a DNS-rebinding defence.
2. **New token on every Blender start.**
   - The MCP token is a uuid4 generated per Blender process (`config.new_session_token`) and valid until Blender exits.
   - A token left on disk by an earlier run is never reused (tested), and a running server rejects any other token with 401.
   - The token is shown in **Preferences → Add-ons → MESH FORGE**, with a copy button.
   - It is still written to `%LOCALAPPDATA%\MeshForge\mcp_token.secret` and `mcp_config.json`, so local clients can pick up the current value.
   - Entropy is 122 bits (uuid4). Before this change it was 256 bits (`token_urlsafe(32)`); the user asked for uuid4.
3. **Append-only audit log `meshforge_exec.log`.**
   - **Location:** next to the open .blend; for an unsaved file, in `%TEMP%`. `MESHFORGE_EXEC_LOG` overrides the path.
   - **Contents:** one JSON line per executed command (single op or recipe) with timestamp, pid, job, status, error code, elapsed time, scene revision and the steps with parameters (truncated at 2 KB).
   - **Python commands:** for `system.execute_python` the record holds the code SHA-256, its length and the code text up to 4 KB.
   - **Append-only:** the file is only opened with `"a"`. The add-on never truncates, rotates or deletes it; the test checks that old bytes stay unchanged.
   - **Redaction:** the MCP token is replaced with `<REDACTED>` in every record (tested).
4. **NOT A SANDBOX.**
   - `system.execute_python` / `meshforge_execute_python` runs arbitrary Python with full access to the scene, files, network and the whole Blender session.
   - **Exec can touch the entire scene, user objects included.**
   - Rollback is guaranteed **only for the MESHFORGE collection**; changes outside it are not undone.
   - The tool is off by default and is enabled only by "Allow Python execution (unsafe)" in preferences or `MESHFORGE_ALLOW_PYTHON=1`.
   - The quit/factory-reset guard and the timeout only protect against accidents. They are not security boundaries.

---

### Branch 1 — MCP→Blender bridge, Python execution, scene CRUD
Implemented commands:
- `system.execute_python` — `{code: str ≤100k, timeout_s: num = 30 (≤300), capture_output: bool = true}`.
  - Runs a script with `bpy`, `mathutils`, `bmesh` and a `result` dict.
  - Returns result, stdout and stderr (64 KB per stream, then truncated).
  - Errors: `script_error` / `script_timeout` with the traceback limited to the user's code; `python_disabled` when the tool is not enabled.
- `scene.rename` — `{object, name}`. Fails if the name is taken; no `.001` suffix.
- `scene.duplicate` — `{objects, linked: bool, …}`. Copies into the active asset. `linked=false` copies the object data only; materials and actions stay shared.
- `scene.set_visibility` — `{objects, viewport, render}`.
- `scene.set_parent` — `{objects, parent, keep_transform}`. Rejects self-parenting and cycles.
- Already present: `scene.inspect` / `meshforge_inspect_scene` (scene info), `scene.adopt` / `delete` / `transform` / `instance`, `geometry.primitive`, and `render.view` (preview).

MCP tools:
- New `meshforge_execute_python`. Its description says: unsafe, opt-in, not a sandbox.
- New preference "Allow Python execution (unsafe)" with a warning.

Behaviour differences vs reference:
- The reference mcp-1.0.3 has no authentication and no timeout; ours has the token, a cooperative timeout and transaction rollback.
- The guard uses a `bpy.ops` proxy. It does not use the private hook the reference uses.
- The deferred `check_is_finished` mechanism is **not ported**; MeshForge jobs and `wait_seconds` cover asynchronous results. TODO(assumption).

Known limitations:
- The timeout cannot interrupt long C calls.
- A script that catches `BaseException` can swallow the timeout once.
- Rollback covers only MESHFORGE.
- The preference checkbox was tested through RNA but never clicked in a GUI session.

Tests (5.2.5):
- test_scripting passed=21 failed=0
- test_core passed=21 failed=0
- test_security passed=30 failed=0

### Branch 2 — local mesh operators (meshy style) + export
Implemented commands:
- `analyze.mesh` — `{objects, checks?, degenerate_threshold = 1e-4 m, nonplanar_angle_deg = 5, thickness_min = 1e-3 m, sharp_angle_deg = 160, overhang_angle_deg = 45, ignore_base = true, support_direction?, small-piece limits, max_samples, max_triangles = 200k}`.
  - Read-only. Returns statistics (volume, area, verts/edges/faces/tris, bbox, closed).
  - Nine checks, each with a status and world-space sample locations: non_manifold, non_contiguous, self_intersection, degenerate, non_planar, thickness, sharp, overhang, small_pieces.
- `cleanup.make_manifold` — `{object, merge_distance = 1e-4, fill_holes = true, max_hole_sides?, delete_interior = true}`. Runs: delete loose → delete interior → merge → fill holes → recalculate normals. Returns counts before and after.
- `cleanup.degenerate` — `{object, threshold = 1e-4}`.
- `cleanup.distorted` — `{object, angle_deg = 5}`.
- `edit.hollow` — `{object, offset, direction inside|outside, voxel_size?, output hollow|shell, keep_original, method}`.
- `edit.align_xy` — `{object, faces?, use_face_area}`.
- `edit.scale_to_volume` — `{objects, volume, pivot}`.
- `edit.scale_to_bounds` — `{objects, length, axis?, pivot}`.
- `export.asset` — new formats `usd` and `usdz`, verified by re-import. Already present: glb, gltf, fbx, obj, stl, ply.

Behaviour differences vs reference:
- Thresholds are in meters.
- Overhang ignores faces resting on the build plate.
- A single-piece mesh is never a "small piece".
- Interior faces are those where every edge has 3+ faces.
- Cleanup runs inside a transaction; the reference has no checkpoint.
- `hollow` by default returns a closed solid; the reference behaviour is `output="shell"`.
- The default voxel size is derived from the object.
- The scale operations take an explicit pivot.
- The reference has no USDZ at all; ours uses Blender's USD exporter.

Known limitations:
- Above 200k triangles, self-intersection and thickness are checked on a sample.
- Without OpenVDB, the outward offset of `hollow` has mitred convex corners.
- USD export rejects `scale ≠ 1` and `apply_modifiers=false`.

Tests (5.2.5):
- test_printcheck passed=13 failed=0
- test_export passed=12 failed=0

### Branch 3 — scene tools, job runner, retargeting
Implemented commands:
- `scene.measure` — `{mode distance|bbox|mesh|angle, a, b, c, objects, method origin|bbox|surface}`. Read-only, works on any object.
- `render.snapshot` — `{camera?, resolution ≤ 2048, path?}`.
  - Preview of the whole scene, user objects included.
  - Uses temporary light and world, removed afterwards.
  - Fails with `scene_modified` if the scene changed.
- `system.estimate` — `{operation, params}`. Validates the params and returns `expected_seconds` from past runs. TODO(assumption): time only, no credits.
- `anim.retarget` — `{source, target, bone_map?, frame_start/end, root_motion = true, root_scale?}`.
  - Own humanoid slot definition and naming rules.
  - Transfers world-space rotation deltas from rest pose and aligns facing by yaw only.
  - Hips root motion is scaled by the leg-length ratio.
  - Returns mapped and unmapped bones and the per-slot error.
- Nodes → existing `proc.nodes_inspect`.

MCP tools:
- New common optional argument `retry {max_attempts 1–5, backoff_base 0–60 s, start_timeout}` on job-backed tools.
- Job status gains `attempts`, `max_attempts`, `last_error` and `next_retry_at`.

Behaviour differences vs reference:
- `skui/` is a UI toolkit, so it is not ported. "solve" (UI layout solving) has no modelling equivalent.
- Retry is exponential with a 60 s cap and up to 5 attempts, and only for "main thread busy"-type failures. The reference is linear (1.5 s × n, 3 attempts) and retries on network errors.
- Retargeting processes bones in target hierarchy order. Thumb is not a slot; `upper_chest` is added.
- Retarget keys are written as LINEAR directly into F-Curves, so the user's interpolation preference is not changed (the reference changes it).

Known limitations:
- Snapshot does not use the user's lights; collection instances, particles and volumes are listed as `not_rendered`.
- Mesh-to-mesh surface distance in `scene.measure` is exact for vertex-face cases and an upper bound otherwise.
- `docs/OPERATIONS.md` does not show the MCP `retry` argument.

Tests (5.2.5):
- test_jobs_measure_retarget passed=14 failed=0
- test_render passed=14 failed=0
- test_animation passed=6 failed=0

### Porting to Blender 5.2 (made during the branches)
- The EEVEE engine id is detected at runtime: `BLENDER_EEVEE` on 5.x, `BLENDER_EEVEE_NEXT` on 4.5.
- Geometry Nodes modifier inputs use the 5.x API (`modifier.properties.inputs`) where it exists.
- STL/PLY are exported at viewport modifier levels.
- Flat normal-map detection was recalibrated with a `relief_std` measure.

---

## Final section — integration (run after all branches finished)

**Registry:**
- One registry holds **170 commands** with no duplicate names (tested).
- Every branch command is present: `system.execute_python`, `scene.rename/duplicate/set_visibility/set_parent`, `analyze.mesh`, `cleanup.*`, `edit.*`, `scene.measure`, `render.snapshot`, `system.estimate`, `anim.retarget`, plus the USD/USDZ formats in `export.asset`.

**Full test suite, Blender 5.2.5:** 27 files, **435 passed / 0 failed** (per-file lines in `work/migration/full_suite.txt`).

### End-to-end A: MCP command → analyze → cleanup → GLB
Real Streamable HTTP MCP. Headless Blender 5.2.5 server started with a fresh session token. Script: `work/migration/mvp_chain.py`.

| Step | Status | Time, s |
|---|---|---|
| meshforge_status | ok (170 ops) | 0.01 |
| meshforge_create_asset MVP_crate | ok | 0.02 |
| geometry.mesh_from_data (crate with open top + duplicate vertex, allow_defects) | ok | 0.02 |
| analyze.mesh | ok → non_manifold **FAIL** (8 boundary edges), not closed | 0.04 |
| cleanup.make_manifold | ok → 1 vertex merged, 1 hole filled | 0.04 |
| analyze.mesh | ok → all 9 checks **PASS**, closed, volume 0.125 m³ | 0.01 |
| meshforge_render (contact sheet) | ok, 1 image | 4.10 |
| uv.auto | ok | 1.20 |
| meshforge_validate_asset | ok, export not blocked | 0.09 |
| meshforge_export_asset GLB (godot) | ok, verify **PASS** (12 tris, bounds error 0.0) | 0.28 |

- **Time:** sum of the calls 5.8 s; wall time of the whole script 7.4 s.
- **Audit log:** each of the 9 mutating/validating commands left one line in `meshforge_exec.log` (sample: `reports/MVP/meshforge_exec_sample.log`). The token does not appear in it.
- **Python tool:** `meshforge_execute_python` with the opt-in off is refused with `python_disabled` (`reports/MVP/execute_python_refused.txt`).
- **Preview:** I looked at the contact sheet (`reports/MVP/contact_sheet.png`): a closed cube with no flipped faces.

### End-to-end B: `meshforge.command` → analyze → cleanup → GLB + USDZ
In-process, headless Blender 5.2.5. Script: `work/migration/integration_inprocess.py`; result in `reports/MVP/integration_inprocess.json`.

- **Analyze before cleanup:** non_manifold FAIL; the other 8 checks pass.
- **Analyze after cleanup:** all 9 checks PASS.
- **Export:** GLB verify **PASS**, USDZ verify **PASS**.
- **Time:** total 3.8 s, of which `uv.auto` took 3.2 s.
- **Audit log:** 10 lines, one per command.

### Conflicts and mismatches found during integration
1. **Fixed.** `meshforge.command` rejected Python tuples (`expected array, got tuple`), while MCP clients always send JSON lists. The entry point now converts tuples to lists, with a test.
2. **Documented.** MCP tools add context defaults that direct calls do not. For example, `meshforge_validate_asset` uses the active asset's objects, while a direct `quality.validate` needs `objects`.
3. **Resolved during the branches.**
   - All three branches edited the `MODULES` list in `ops/__init__.py` at the same time; it was resolved by re-reading and retrying (final list: `scripting`, `printcheck`, `measure`, `estimate` added).
   - `docs/OPERATIONS.md` was regenerated by every branch; the final regeneration is the source of truth.
   - Branch 3 changed `core/executor.py` (recording durations for `system.estimate`) and branch 1 relies on the same executor. No functional conflict: all suites pass together.
4. **Security test adjusted.** A test required a token of at least 43 characters; it now checks the uuid4 format, per the new requirement.

**NOT RUN:**
- Blender 4.5.
- Godot import (Godot is not installed).
- The chain driven from a live Claude Code chat. It was driven through the same HTTP MCP endpoint by the project's own client, `tools/mcp_client.py`; Claude Code ↔ MeshForge MCP was proven earlier in P02.
- GUI Blender, including the preferences token display (registered through RNA, but not opened in a UI).
