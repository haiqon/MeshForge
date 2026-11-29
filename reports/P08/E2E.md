# P08 acceptance — Claude reads rendered images via MCP (2026-11-29)
* Client: Claude Code desktop-app session (project .mcp.json) → MeshForge headless Blender 4.5.17.
* Calls (server_calls.log): describe_operation ×2, execute_operation geometry.primitive (box 0.4×0.3×0.2 m), geometry.bevel (0.01 m, 3 segments), meshforge_render → `images=1` (inline MCP image content).
* The client described each cell correctly (bevel strips, real wireframe bands on bevelled edges only, labels, header "B01_BOX 188 TRIS 0.400 X 0.300 X 0.200 M EEVEE_NEXT"), and flagged the UV-checker cell as uninformative because the mesh had no UVs (the tool warned).
* Evidence image: B01_Box_sheet.png (984×1070).
* Findings to fix: ortho views are framed per-view (different scale between front and side) — QUALITY_STANDARD asks for consistent scale; contact sheet should auto-unwrap a temporary UV copy or mark the UV cell "no UVs".
