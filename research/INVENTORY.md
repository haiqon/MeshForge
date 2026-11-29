# Original source inventory
Original archive SHA-256: 10ee99b285486bc1cbf63079094f098347293b65311523d3f9da64873d3d3ada

README states 1.0.6 release candidate, Blender 5.0–5.3, Windows x64 and Apple Silicon; Blender 4.5 compatibility not established. Root LICENSE is GPL v3. Source paths observed in archive listing (contents need detailed audit before reuse):

- `InfHeartOS/src/studio/agent/mcp/builtin_server.py`
- `InfHeartOS/src/studio/agent/mcp/builtin_tools.py`
- `InfHeartOS/src/studio/agent/tools/blender_scene/inspect_tools.py`
- `InfHeartOS/src/studio/agent/tools/blender_scene/mesh_tools.py`
- `InfHeartOS/src/studio/agent/tools/blender_scene/node_tools.py`
- `InfHeartOS/src/studio/agent/tools/blender_scene/refinement_tools.py`
- `InfHeartOS/src/studio/agent/tools/blender_scene/render_tools.py`
- `InfHeartOS/src/studio/agent/tools/blender_scene/verification_tools.py`
- `InfHeartOS/src/studio/agent/tools/main_thread.py`
- `InfHeartOS/src/studio/providers/builders/tripo_v3_model_builder.py`

Extract safely: reject absolute paths, traversal, symlinks; audit providers and native modules before running. Preserve original archive. Remove external AI providers from target architecture. Do not assume all tools are suitable or safe.
