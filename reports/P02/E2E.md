# P02 acceptance — real Claude Code → MCP → Blender (2026-11-29)
* Server: headless Blender 4.5.17 LTS, `tools/serve_headless.py`, Streamable HTTP at 127.0.0.1:55470/mcp, bearer token.
* Client: a fresh Claude Code session in the Claude desktop app, project folder `C:\Programs_By_Vibecode\MeshForge`, server configured via project `.mcp.json` (git-ignored; contains the token).
* Calls (server log `server_calls.log`, session `oDd0FO`): meshforge_ping, meshforge_status, meshforge_list_capabilities — all status=ok, isError=False.
* Values reported by the client session: main_thread_responsive=true; Blender 4.5.17 LTS; operations=86; categories: animation, workflow, assets, baking, export, geometry, materials, optimization, quality, render, rigging, scene, surfaces, system, topology, uv.
* Note: 86 operations included modules still under development by parallel agents at that time (loaded at server start); module verification is tracked per stage.
* Standalone `claude.exe -p` path: NOT RUN (CLI not logged in); the app session was used instead with the user's agreement.
* Image delivery to Claude (P08 acceptance) is a separate test, pending render module completion.
