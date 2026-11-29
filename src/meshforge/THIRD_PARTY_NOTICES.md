# MESH FORGE — third-party notices

MESH FORGE 0.1.0 is licensed under GPL-3.0-or-later (see `LICENSE`). Copyright 2026 MESH FORGE contributors.

## Bundled third-party code

**None.** The extension ZIP (`MESH_FORGE.zip`) contains only MESH FORGE's own Python sources,
`blender_manifest.toml`, `LICENSE` and this file. It bundles no wheels, no native libraries and no vendored
third-party source. The MCP transport is implemented on the Python standard library (`http.server`).

## Runtime dependencies provided by the host (not redistributed)

| Component | License | How it is used |
|---|---|---|
| Blender 4.5 LTS (`bpy`, `bmesh`, `mathutils`) | GPL-2.0-or-later / GPL-3.0-or-later | Host application and its Python API |
| CPython 3.11 bundled with Blender | PSF-2.0 | Interpreter and standard library |
| NumPy bundled with Blender (1.26.4 in Blender 4.5.17) | BSD-3-Clause | Numerical routines |

These are supplied by the user's Blender installation. MESH FORGE does not ship, modify or redistribute them.

## Studied but not included

* **InfHeartOS** (GPL-3.0). The archive `research/InfHeartOS.zip` was audited (see `reports/P00_AUDIT.md` and
  `reports/P00_infheartos_audit.json`). Architectural patterns were studied (loopback Streamable HTTP server with
  bearer token and Host/Origin checks; queue plus main-thread timer dispatch) and reimplemented independently.
  **No InfHeartOS code was copied** and the archive is not part of the extension ZIP. The GPL-3.0 licence text
  in `LICENSE` is the standard FSF text, taken verbatim from that archive's `LICENSE` file.
* **UVPackmaster** is **not bundled and not used**: its engine is proprietary and its EULA forbids
  redistribution. The `uv.pack` operation calls Blender's own built-in island packer
  (`bpy.ops.uv.pack_islands`). MESH FORGE's own packer module (`uv_pro`) is in progress; whether it is present
  in a given build is shown in the module table of `docs/OPERATIONS.md`.
* **Integration candidates** listed in `docs/INTEGRATIONS.md` (Blender MCP, MCP Python SDK, Mesh Workbench,
  Sverchok, Tissue, CAD Sketcher, build123d, CadQuery, Manifold, CurioMesh, EdgeFlow, Instant Meshes, Trimesh,
  xatlas, Blender extensions, SciPy/OpenCV/Pillow) are research candidates only. None of them is included,
  downloaded or required.

## External programs invoked when present (not bundled)

* **Claude Code CLI** — invoked only by the "Configure Claude Code" button / `scripts/configure_claude.ps1`
  after user confirmation, to register the local MCP server.
* **Godot 4** — invoked only by the `export.godot_smoke` operation if an executable is found; otherwise the
  operation reports `NOT_RUN`.

No external AI generation services or third-party LLM APIs are used by the extension.
