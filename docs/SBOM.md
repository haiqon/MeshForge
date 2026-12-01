# MESH FORGE — SBOM (software bill of materials)

Inventory produced from the source tree on 2026-11-29 (line counts and SPDX headers read from the files).
Sources were still changing at that time: regenerate before release. Human-readable, not CycloneDX/SPDX.

## Product

| Field | Value |
|---|---|
| Name | MESH FORGE (`meshforge`) |
| Version | 0.1.0 (`blender_manifest.toml`; `mcp/server.py` SERVER_INFO) |
| Type | Blender extension (add-on), manifest schema 1.0.0 |
| License | GPL-3.0-or-later |
| Copyright | 2026 MESH FORGE contributors |
| Host | manifest minimum Blender 4.2.0; tested only on Blender 4.5.17 LTS, Windows 11 x64 |
| Permissions | network (local loopback MCP server), files (user data folder) |
| Distribution | `dist/MESH_FORGE.zip` built by `scripts/build.ps1` |

## First-party components (bundled in the ZIP)

All files are original MESH FORGE code, version 0.1.0, GPL-3.0-or-later. SPDX = file has an
`SPDX-License-Identifier: GPL-3.0-or-later` header.

### `meshforge` — Entry point, manifest, runtime glue, licence files

| File | Lines | SPDX | Notes |
|---|---|---|---|
| `__init__.py` | 31 | yes | MESH FORGE — Blender extension: typed modeling operations exposed to Claude Code over local MCP |
| `blender_manifest.toml` | 22 | n/a | Extension manifest; license SPDX:GPL-3.0-or-later |
| `LICENSE` | 674 | n/a | GPL-3.0 text (FSF, verbatim); SHA-256 3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986 |
| `runtime.py` | 73 | yes | Runtime glue: operation loading, main-thread pump timer, server lifecycle |
| `THIRD_PARTY_NOTICES.md` | 44 | n/a | Copy of the repo-root file |

### `meshforge/core` — Registry, schema validator, dispatcher, jobs, executor, transactions, IDs, paths, MeshDSL, capability probes

| File | Lines | SPDX | Notes |
|---|---|---|---|
| `core/__init__.py` | 1 | yes |  |
| `core/capabilities.py` | 31 | yes | Capability probes: what this Blender/runtime can actually do (main thread) |
| `core/dispatch.py` | 101 | yes | Main-thread dispatcher (bpy-free; the add-on registers ``pump`` with bpy.app.timers) |
| `core/executor.py` | 100 | yes | Execute registered operations on the main thread with transactions and a standard envelope |
| `core/ids.py` | 144 | yes | Stable object identity, managed collection and revisions (main thread only) |
| `core/jobs.py` | 93 | yes | Job records: ids, idempotency keys, progress, cancel, history (bpy-free) |
| `core/meshdsl.py` | 237 | yes | MeshDSL v1: declarative JSON recipes over registered operations. No eval/exec |
| `core/paths.py` | 68 | yes | User data locations (outside the extension directory). bpy-free when MESHFORGE_HOME is set |
| `core/registry.py` | 153 | yes | Operation registry |
| `core/schema.py` | 132 | yes | Minimal, dependency-free JSON-Schema subset validator |
| `core/transactions.py` | 146 | yes | Checkpoints and rollback for the managed MESHFORGE collection (main thread only) |

### `meshforge/mcp` — Loopback MCP server (Streamable HTTP), tool provider, token and Claude Code configuration

| File | Lines | SPDX | Notes |
|---|---|---|---|
| `mcp/__init__.py` | 1 | yes |  |
| `mcp/config.py` | 97 | yes | Token persistence and Claude Code configuration helpers (bpy-free) |
| `mcp/server.py` | 286 | yes | Loopback-only MCP server, Streamable HTTP transport (JSON responses), stdlib only |
| `mcp/tools.py` | 232 | yes | MCP tool provider: compact meshforge_* tools backed by the operation registry |

### `meshforge/ops` — Operation modules

| File | Lines | SPDX | Notes |
|---|---|---|---|
| `ops/__init__.py` | 28 | yes | Operation modules. Each module registers operations on import. A module that fails to |
| `ops/_profiles.py` | 833 | yes | Private helpers shared by surfaces / hard_surface / kitbash (not an operation module) |
| `ops/animation.py` | 279 | yes | Animation operations: keyframes on objects / pose bones, actions, NLA, cyclic curves |
| `ops/assets.py` | 234 | yes | Local asset library: each asset is a folder under <user data>/library/<name>/ holding |
| `ops/baking.py` | 346 | yes | Cycles texture baking (CPU by default) and conversion to glTF-friendly image materials |
| `ops/cad.py` | 809 | yes | Mesh-based CAD operations: dimension-driven solids with explicit tessellation tolerance |
| `ops/environment.py` | 1471 | yes | Environment kit: grid-aligned modular architecture, layouts, snapping, grid validation, |
| `ops/export.py` | 790 | yes | Export operations: engine profiles, round-trip verification, Godot smoke test |
| `ops/geometry.py` | 1707 | yes | Geometry operations: primitives, selectors, bmesh editing, modifier lifecycle |
| `ops/hard_surface.py` | 1255 | yes | Hard-surface operations: functional, parametric detail placed on real surfaces |
| `ops/kitbash.py` | 387 | yes | Kitbash: library of generated parametric components with metadata, provenance and sockets |
| `ops/materials.py` | 998 | yes | Principled BSDF material library, procedural layers (edge wear, dirt, scratches, decals), |
| `ops/optimization.py` | 407 | yes | LOD chains, collision meshes and triangle budgets |
| `ops/organic.py` | 1617 | yes | Organic modeling: procedural humanoid / creature base meshes built from ring tubes with |
| `ops/printcheck.py` | 1143 | yes | 3D-print checks (`analyze.mesh`), print cleanup (`cleanup.*`) and edit helpers (`edit.hollow`, `edit.align_xy`, `edit.scale_to_*`); own code (bmesh/mathutils/numpy), clean-room from a behaviour spec |
| `ops/procedural.py` | 1443 | yes | Procedural operations: declarative Geometry Nodes graphs and deterministic generators |
| `ops/quality.py` | 531 | yes | quality.validate - runs the QUALITY_STANDARD technical gates and writes qa.json |
| `ops/render.py` | 1137 | yes | Non-destructive review renders: single views, labelled contact sheets, reference comparison |
| `ops/rigging.py` | 720 | yes | Rigging operations: armatures, rigid/automatic binding, IK, limits, poses, weight QA, |
| `ops/weights.py` | 499 | yes | Skin weight editing: set / paint by selector, smooth, mirror, transfer (own code, bpy/bmesh/mathutils/numpy) |
| `ops/surfaces.py` | 610 | yes | Surface operations: 2D profiles, loft, sweep (rotation-minimizing frames), revolve, |
| `ops/system.py` | 260 | yes | System/scene operations: inspection, adoption of user objects, checkpoints, test wait |
| `ops/topology.py` | 953 | yes | Topology inspection, selective repair, remeshing and surface deviation |
| `ops/uv.py` | 828 | yes | UV seams, unwrap, packing, analysis (overlap / stretch / texel density / padding), lightmap UVs |
| `ops/uv_pro.py` | 2128 | yes | IN PROGRESS. Professional automatic UV pipeline (own code, bmesh/bpy/numpy only - no third-party packer): |

### `meshforge/ui` — Preferences and N-panel

| File | Lines | SPDX | Notes |
|---|---|---|---|
| `ui/__init__.py` | 1 | yes |  |
| `ui/panel.py` | 211 | yes | Preferences and 3D Viewport N-panel. Every button is backed by a real implementation |

Total first-party Python: 21909 lines in 42 files.

## Third-party components bundled in the ZIP

**None** — no wheels, native binaries or vendored sources.

## Dependencies provided by host, not bundled

| Component | Version (tested) | License | Used by | Status |
|---|---|---|---|---|
| Blender (`bpy`, `bmesh`, `mathutils`, built-in exporters, render engines, QuadriFlow, UV packer) | 4.5.17 LTS | GPL-2.0-or-later / GPL-3.0-or-later | all modules | provided by host, not bundled |
| CPython + standard library | 3.11 (bundled with Blender) | PSF-2.0 | all modules; MCP server uses `http.server`, `hmac`, `secrets`, `json` | provided by host, not bundled |
| NumPy | 1.26.4 (bundled with Blender) | BSD-3-Clause | `ops/baking.py`, `ops/environment.py`, `ops/export.py`, `ops/materials.py`, `ops/optimization.py`, `ops/organic.py`, `ops/printcheck.py`, `ops/procedural.py`, `ops/quality.py`, `ops/render.py`, `ops/rigging.py`, `ops/topology.py`, `ops/uv.py`, `ops/uv_pro.py` | provided by host, not bundled |
| OpenVDB Python module (`openvdb`; `pyopenvdb` before Blender 4.4) | bundled with Blender (imported on Blender 5.2.5; 4.5 NOT RUN) | shipped inside Blender (not verified here: see the third-party licence list) | `ops/printcheck.py` (`edit.hollow`, optional: falls back to Blender modifiers when the import fails) | provided by host, not bundled |
| Blender USD exporter/importer (`wm.usd_export`, `wm.usd_import`; OpenUSD inside Blender) | bundled with Blender (tested on 5.2.5) | shipped inside Blender (not verified here: see the third-party licence list) | `ops/export.py` (formats `usd`, `usdz`) | provided by host, not bundled |

## Optional external programs (not bundled, not required)

| Program | Used by | When absent |
|---|---|---|
| Claude Code CLI | `mcp/config.py` (`configure_cli`), `scripts/configure_claude.ps1` | button reports an error; use "Copy configuration" |
| Godot 4.x | `ops/export.py` (`export.godot_smoke`) | result `NOT_RUN` |

## Development-only files (repository, not in the ZIP)

| Path | Purpose | License |
|---|---|---|
| `tools/*.py` | test runner, headless server, stdlib MCP client, archive audit, install verifier, operations-doc generator | GPL-3.0-or-later (project) |
| `scripts/*.ps1` | build, install, uninstall, tests, clean-profile test, Claude configuration, connection test | GPL-3.0-or-later (project) |
| `tests/` | in-Blender tests and fixtures | GPL-3.0-or-later (project) |
| `research/InfHeartOS.zip` | audited reference archive; not used at build or run time, no code copied | GPL-3.0 (upstream) |

## Verification notes

* ZIP content is determined by `blender --command extension build` with `paths_exclude_pattern`
  `__pycache__/`, `*.pyc`, `/tests/`, `.*`. After rebuilding, compare the ZIP listing with this file.
* The ZIP must be rebuilt after `LICENSE` and `THIRD_PARTY_NOTICES.md` were added to `src/meshforge/`;
  a ZIP built earlier does not contain them.
