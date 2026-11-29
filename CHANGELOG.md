# Changelog

Versions follow `src/meshforge/blender_manifest.toml`. Stage status and test evidence:
[PROJECT_STATUS.md](PROJECT_STATUS.md) (authoritative when it disagrees with this file).

## 0.1.0 — 2026-11-29 (development build, not a finished release)

First packaged version. Stages P00–P03 are accepted (PASS); operation modules (P04–P18) are in progress;
P19–P23 acceptance has not been run.

### Extension and UI (P01 — PASS)
* Blender extension `meshforge` (manifest schema 1.0.0, GPL-3.0-or-later), built and validated with
  `blender --command extension build/validate`; clean-profile install/enable/uninstall test.
* N-panel "MESH FORGE": Start / Stop / Restart, Configure Claude Code, Copy configuration,
  Write project .mcp.json, Diagnostics, Validate active, Export active (GLB), job list with cancel.
* Preferences: port (default 55470), autostart, Claude project folder, user data path.

### MCP server (P02 — PASS; standalone `claude -p` NOT RUN)
* Loopback-only Streamable HTTP server on the Python standard library; bearer token, Host/Origin checks,
  2 MB request limit, sessions; protocol versions 2025-11-25, 2025-06-18, 2025-03-26.
* 23 `meshforge_*` tools; images returned as MCP image content.
* Claude Code registration via CLI (user scope) or merged project `.mcp.json` with backup.

### Core (P03 — PASS; MeshDSL core done)
* Typed operation registry with a dependency-free JSON-Schema-subset validator.
* Main-thread dispatcher (queue + `bpy.app.timers`), jobs with idempotency keys, progress, cooperative cancel.
* Transactions: snapshot/rollback of the managed `MESHFORGE` collection, persistent checkpoints, undo push.
* Stable object UUIDs and revisions; user objects outside the managed collection are protected.
* MeshDSL v1 recipes: variables, step references, bounded repeat, dry run, atomic execution; no eval/exec.
* Output path allowlist (user data dir plus `MESHFORGE_ALLOWED_PATHS`).

### Operation modules (P04–P18 — IN PROGRESS; 146 operations in 22 categories, see docs/OPERATIONS.md)
* `scene` (5), `system` (3), `workflow` (4): inspect, adopt, delete, transform, checkpoints, asset workspace,
  active asset, text artifacts.
* `geometry` (24), `surfaces` (8), `hard_surface` (13), `cad` (7), `kitbash` (4), `procedural` (11).
* `organic` (7) and `environment` (8): recently added, not yet accepted.
* `topology` (4): inspect, repair, remesh (voxel / QuadriFlow / decimate), surface deviation.
* `uv` (15): seams, unwrap, projections, pack (Blender packer), analyze, checker, lightmap; the `uv_pro` part
  (own raster packer `uv.pack_pro`, `uv.auto`, straighten / orient / texel normalize, layout image) is in progress.
* `materials` (6), `baking` (2), `render` (3): contact sheet, single view, reference comparison.
* `rigging` (9), `animation` (4), `optimization` (3): triangle budget, LOD, collision.
* `quality` (1): technical QA gates -> `qa.json`; `export` (3): GLB/glTF/FBX/OBJ/STL/PLY with round-trip
  verification, Godot smoke test (NOT_RUN without Godot); `assets` (2): local library.

### Documentation and licensing (P23 — partial)
* README.md, docs/USER_GUIDE_RU.md, generated docs/OPERATIONS.md (`tools/gen_operations_doc.py`),
  docs/SBOM.md, LICENSE (GPL-3.0), THIRD_PARTY_NOTICES.md.

### Known limitations
* No background worker process and no stdio transport: all work runs live on the Blender main thread and
  cannot be pre-empted.
* Transactions cover only the `MESHFORGE` collection.
* Tested only on Blender 4.5.17 LTS, Windows 11 x64. Engine behaviour in Unreal/Unity is not tested.
* P19 autonomous workflow, P20 skills fresh-session test, P21 benchmarks B01–B10, P22 negative/stability
  tests and P23 release acceptance: NOT RUN.
