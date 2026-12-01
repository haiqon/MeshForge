# Reference → MeshForge mapping (clean-room, behaviour only)

Spec of the references: work/migration/REFERENCE_NOTES.md (static reading, nothing executed).
All three references are GPL-3.0-or-later, but no code or assets are copied (user requirement).

| Reference module | What it does | Port? | Where in MeshForge |
|---|---|---|---|
| mcp-1.0.3 `mcp_to_blender_server.py` | TCP bridge in Blender: NUL-framed JSON, one `execute` request, no auth | Behaviour only — MeshForge already has an authenticated Streamable-HTTP MCP server | existing `mcp/server.py` (bearer token, Host/Origin checks, sessions); no unauthenticated socket added |
| mcp-1.0.3 `execute_interactive.py` / `execute_blocking.py` | run code on main thread via timer poll | Yes (pattern already present) | existing `core/dispatch.py`; new `system.execute_python` uses it |
| mcp-1.0.3 `capture_output.py` | tee stdout/stderr | Yes, own code | new `ops/scripting.py` |
| mcp-1.0.3 `weak_sandbox.py` | blocks quit/factory-reset ops, patches sys.exit; explicitly not a sandbox | Yes, documented as NOT a sandbox | `ops/scripting.py` guard |
| mcp-1.0.3 `deferred_tool.py` | `check_is_finished` polled result | Partly: MeshForge jobs + `wait_seconds` already give async results | existing `core/jobs.py`; deferred callback NOT ported (TODO(assumption)) |
| higgsfield `mcp_bridge/` | same bridge + per-session secret, 127.0.0.1, opt-in | Behaviour: opt-in + secret already in MeshForge | existing token + new opt-in flag for python execution |
| higgsfield `bridge_runner.py` (cloud relay, remote add-on install) | remote code execution via vendor cloud | **No** (security, CLAUDE.md: no external services) | — |
| higgsfield `safety.py` | main-thread stall circuit breaker | Not now (MeshForge has ping-while-busy + handler timeout) | — |
| MCP tools: get_scene_info / objects CRUD / render preview | scene info, create/modify/delete, preview | Mostly present | `meshforge_inspect_scene`, `scene.*`, `geometry.primitive`, `render.view`; gaps added: `scene.rename`, `scene.duplicate`, `scene.set_visibility`, `scene.set_parent` |
| meshy `operators/analyze.py` | 3D-print checks: manifold, contiguous, intersect, degenerate, non-planar, thickness, sharp, overhang, small pieces; volume/area | Yes, own code | new `ops/printcheck.py` → `analyze.mesh` |
| meshy `operators/cleanup.py` | "make manifold" chain, degenerate dissolve, distorted triangulate | Yes, with checkpoint (reference has none) | `ops/printcheck.py` → `cleanup.make_manifold`, `cleanup.degenerate`, `cleanup.distorted` (complements `topology.repair`) |
| meshy `operators/edit.py` | hollow (OpenVDB), align XY, scale to volume, scale to bounds | Yes | `ops/printcheck.py` → `edit.hollow`, `edit.align_xy`, `edit.scale_to_volume`, `edit.scale_to_bounds` |
| meshy `operators/export.py` | STL/PLY/OBJ | Already present (GLB/glTF/FBX/OBJ/STL/PLY); **USDZ has no reference** — added from Blender USD exporter | `ops/export.py` + `usd`, `usdz` |
| higgsfield `skui/` (measure, snapshot, nodes, solve, paint) | Skia UI layout toolkit, not modelling tools | **No** (UI-only; `hfui/` etc. excluded). Requested behaviours mapped to MeshForge equivalents | measure → `cad.measure` + new `scene.measure`; snapshot → `render.view` + new `render.snapshot` (whole scene incl. user objects, read-only); nodes → `proc.nodes_inspect`; solve → n/a |
| higgsfield `fnf/jobs.py`, `estimate.py` | thread-per-job, main-thread pump, idempotency, transport retries, cost estimate | Pattern present (queue, states, progress, cancel, idempotency); add retry + estimate | `core/jobs.py`: retry policy for transient codes; `meshforge_get_job_status` already; estimate → `system.estimate` (TODO(assumption): cost = expected seconds, no credits) |
| higgsfield `features/motion.py`, `retarget.py` | humanoid slot mapping, world-rotation deltas, yaw align, hips root motion | Yes (optional), own skeleton definition, no `cskel27.npz` | `ops/animation.py` → `anim.retarget` |
| hfui/, overlays/, sidebar/, phonecam/, wheels/, resources/ | UI, vendor wheels, assets | **Not touched** (user instruction) | — |
