# P00 — Audit report (2026-11-29)

## Environment (commands actually run)
| Item | Evidence | Result |
|---|---|---|
| OS | session env | Windows 11 Pro 10.0.26300 x64 |
| Blender | `C:\Steam\steamapps\common\Blender\blender.exe --version` | **4.5.17 LTS** (build 2026-11-24), bundled Python 3.11 (`python311.dll`), numpy 1.26.4 bundled |
| Other Blender configs | `%APPDATA%\Blender Foundation\Blender` | 4.1, 4.2, 4.5, 5.0 config dirs (only 4.5 binary installed) |
| Claude Code CLI | process list / `claude.exe --version` | 2.1.331 bundled with desktop app at `%LOCALAPPDATA%\Claude-Data\...\claude.exe`; not on PATH; **not logged in** (`claude -p` → "Not logged in · Please run /login") |
| System Python | `python --version` | 3.12 (dev tooling only, not used inside Blender) |
| Git | `git --version` | present; `gh` CLI absent |
| Godot | not found in PATH/Program Files/Steam | engine smoke tests NOT RUN until installed |
| GPU | spec (AMD RX 6700 XT) | HIP availability to be probed by render/bake modules; CPU fallback mandatory |

## InfHeartOS.zip
* SHA-256 `10ee99b285486bc1cbf63079094f098347293b65311523d3f9da64873d3d3ada` — matches research/INVENTORY.md.
* 2333 entries, 81.7 MB uncompressed; `tools/audit_archive.py`: **0 unsafe entries** (no absolute paths, traversal, symlinks), no native .pyd/.dll/.so files, but 10 `.whl` wheels (vtracer, slimgui, pypinyin, fragfx — native, macOS/Windows, Blender 5.x ABI).
* License: GPL-3.0 (root LICENSE). README targets Blender 5.0–5.3; 4.5 compatibility not established.
* Network/provider code: 151 files reference Tripo, 55 OpenAI, many `requests`/`subprocess` — the generation/provider layer is out of scope (spec forbids external AI generators).
* Reuse decision: **no code copied**. MESH FORGE reimplements the patterns observed in
  `src/studio/agent/mcp/builtin_server.py` (loopback Streamable HTTP, bearer token with `hmac.compare_digest`, Host/Origin checks, request size limit, sessions) and
  `src/studio/agent/tools/main_thread.py` (queue + main-thread timer, abandon-if-not-started semantics). Our implementation is GPL-3.0-or-later, compatible with the source license if code is reused later.
  Differences: version negotiation over several MCP protocol revisions, job store with idempotency, transactional rollback, typed operation registry.
* Full machine-readable audit: `reports/P00_infheartos_audit.json`.

## Dependency decision
* Zero third-party wheels in the ZIP for now: MCP transport is stdlib (`http.server`), math via bundled numpy, geometry via bmesh/mathutils.
* MCP Python SDK: not installed (user declined dev install); protocol compatibility verified with own stdlib client and (pending login) real Claude Code.
* Candidates in docs/INTEGRATIONS.md remain unverified and not bundled.
