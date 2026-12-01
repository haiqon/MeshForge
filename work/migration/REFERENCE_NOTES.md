# REFERENCE_NOTES — behaviour spec of three third-party Blender add-ons

Source: `plugins_for_fork/` (read-only static reading; nothing was imported, run or unpacked).
Purpose: clean-room reimplementation in MeshForge. This file describes behaviour only; it contains
no code excerpts and no assets. Identifiers are quoted only where they define a wire contract.

## 0. Licences and provenance

| Add-on | id / version | Licence (blender_manifest.toml) | Min Blender | Notes |
|---|---|---|---|---|
| `mcp-1.0.3/` | `mcp` 1.0.3, maintainer "Blender Lab" | `SPDX:GPL-3.0-or-later` | 5.1.0 | Permission: network ("local TCP socket server") |
| `higgsfield_blender-1.5.63/` | `higgsfield_blender` 1.5.63, Higgsfield Inc. | `SPDX:GPL-3.0-or-later` | 5.1.0 | Permissions: network + files. ~90 bundled wheels (skia, mcp, httpx, websockets, aiortc, pywin32, amplitude analytics, ...) |
| `meshy-blender-plugin/` | `meshy` 0.6.4, Meshy | `SPDX:GPL-3.0-or-later`, copyright "2025 MeshyAI" | 4.2.0 | Permissions: network + files |

- All three are GPL-3.0-or-later. A clean-room spec is still the safest route if MeshForge is not
  GPL-3.0-or-later itself; if any text is copied, MeshForge must be GPL-compatible and keep SPDX
  headers/copyright.
- Higgsfield `mcp_bridge/` is a vendored, modified copy of Blender Lab's `blender_mcp` add-on
  (THIRD_PARTY_NOTICES.md pins the upstream revision; SPDX headers "2026 Blender Authors" retained).
- `resources/motion/cskel27.npz` is an NVIDIA asset (Apache-2.0, from the `nv-tlabs/ardy` repo per
  its NOTICE.md). Model weights are under a separate NVIDIA licence and are not bundled. Do not copy
  the asset into MeshForge without carrying its NOTICE.
- Meshy `analyze.py` / `cleanup.py` / `edit.py` / `export.py` / `lib.py` / `report.py` are, by
  structure and naming, a rebranded fork of Blender's stock "3D Print Toolbox" add-on (GPL) with a
  "small pieces" feature added. Reimplementing from Blender API docs is straightforward.
- Both A and B target Blender 5.1+. MeshForge targets 4.5 LTS: the weak sandbox relies on a private
  `bpy.ops` hook (see A.5) that must be verified on 4.5 before relying on it.

---

## A. `mcp-1.0.3/` — Blender Lab MCP bridge add-on

### A.1 Purpose and architecture
- The add-on is NOT an MCP server. It is a Blender-side "bridge": a TCP listener inside Blender that
  accepts a Python source string, executes it, and returns a JSON result.
- The real MCP server (stdio MCP process, package `blmcp`, distributed separately) connects to this
  socket as a client. Every MCP tool is implemented server-side as a Python snippet ("toolcode") that
  is shipped to Blender through the single `execute` request. So Blender exposes exactly one
  primitive: remote arbitrary code execution.
- No tools, schemas or MCP protocol live in the add-on files listed in the task.

### A.2 Transport
- Plain TCP, IPv4 (`AF_INET`, `SOCK_STREAM`), `SO_REUSEADDR`, listen backlog 5.
- Defaults: host `localhost`, port `9876`. Both are user preferences (port range 1024–65535). Host
  is a free-text preference, so a user can bind `0.0.0.0`.
- **No authentication, no TLS, no origin/peer check** in 1.0.3. Any local process (or any remote
  host, if bound non-loopback) that can connect gets code execution in Blender.
- Only gate: Blender's "online access" preference must be enabled (`bpy.app.online_access`),
  otherwise start fails with "Online access must be enabled in the system preferences" (the source
  comments admit localhost is a grey area).
- Framing: one request per connection. Request = UTF-8 JSON terminated by a single NUL byte.
  Response = UTF-8 JSON + NUL, then the server closes the connection. No keep-alive, no ids, no
  pipelining (bytes after the first NUL are ignored).
- Request size cap: 10 MiB (buffered bytes before the NUL); over the cap -> error response and close.
  Receive chunk 4096 bytes.
- Request schema: `{"type": "execute", "code": <str>, "strict_json": <bool>}`.
  - `type` other than `execute` -> error "Unknown request type".
  - `strict_json` missing/non-bool -> "Internal error ... required 'strict_json' boolean key".
  - Non-JSON body -> generic traceback error.

### A.3 Lifecycle, operators, CLI (`__init__.py`, `cli.py`)
- Preferences: `host`, `port`, `use_autostart` (default True), `autostart_delay` (default 1.0 s,
  0–30), `timer_interval_active` (default 0.25 s, 0.05–5), `timer_interval_idle` (default 1.0 s,
  0.1–10), `timer_interval_idle_delay` (default 5.0 s, 1–60), `use_log` (default False).
- Operators: start server / stop server; preferences panel shows running state and last start error.
- Autostart: on register (GUI only) a one-shot timer fires after `autostart_delay`, then starts the
  server unless already running. Start errors are stored and shown in preferences, never raised.
- `unregister` stops the server, closes all clients/deferred connections, removes timers.
- Background mode: timers do not fire, so a CLI command is registered:
  `blender --background file.blend --command blender_mcp [--host H] [--port P]`. It binds, then
  blocks in a `select`-based loop (1 s poll) until Ctrl+C; returns exit code 1 on bind failure or
  when online access is off.
- Starting twice raises "Server is already running".

### A.4 Main-thread execution (`execute_interactive.py`, `execute_blocking.py`)
- Interactive: a persistent `bpy.app.timers` callback polls the sockets. All sockets are
  non-blocking; the code runs inline inside the timer callback, i.e. on Blender's main thread, so
  `bpy` is safe. There is no worker thread and no queue: one request executes at a time and Blender's
  UI is frozen for the duration of the executed code.
- Poll order per tick: flush queued partial writes -> accept all pending connections -> for each
  client read/execute -> poll deferred jobs.
- Adaptive tick rate: "active" interval while there was work (or pending deferred jobs / unsent
  bytes); after `idle_delay` seconds without work switches to the idle interval. Countdown is
  measured in ticks (`ceil(idle_delay / active)`).
- Any exception escaping the poll is caught, printed to stderr, and the timer keeps running
  (otherwise Blender would silently unregister it). Timer returns `None` once the server is stopped.
- Blocking/background: accept one connection, read with a 10 s socket timeout, execute, `sendall`,
  close. Deferred responses are rejected with an explicit "only supported by the interactive addon
  server" error (captured stdout/stderr still included).

### A.5 Code execution contract
- Code is run with `exec` in a fresh namespace pre-seeded with `result = {}`. No restricted
  builtins, no import filtering, full `bpy`, filesystem, network and subprocess access.
- Return value: the script assigns the `result` variable; it must be a `dict`.
  - not a dict -> error telling the model to wrap the value in a dict.
  - `strict_json=True` (tool code the server authors control): `result` must be JSON-serialisable or
    an error "not JSON-serializable: ..." is returned.
  - `strict_json=False` (free-form LLM code): non-serialisable values are replaced by their `repr`.
- Response envelope:
  - success: `{"status": "ok", "result": {...}}`
  - failure: `{"status": "error", "message": <full Python traceback or message string>}`
  - optional `"stdout"` / `"stderr"` string keys, present only when non-empty, in both cases.
- Only `Exception` subclasses are caught around the exec; `SystemExit`/`KeyboardInterrupt` raised by
  user code would propagate (hence `sys.exit` is patched, A.6).
- **No execution timeout.** An infinite loop in submitted code hangs Blender permanently.
- With `use_log` on, the full request code and full response JSON are printed to stderr (may leak
  scene data/paths into the terminal log).

### A.6 stdout/stderr capture (`capture_output.py`)
- Context manager that swaps `sys.stdout` and `sys.stderr` for tee objects: every write goes to the
  original stream AND to an in-memory text buffer; streams are restored on exit.
- Captures Python-level writes only (not C-level prints from Blender, not output of operators
  written by native code). Process-global, so correct only because execution is single-threaded.
- Captured text is unbounded in size (limited only indirectly by response handling).

### A.7 "Weak sandbox" (`weak_sandbox.py`) — what it restricts and its stated limits
- Self-described as "not really a sandbox", "more guidance that some things should not be done",
  "a slap on the wrist"; "if the LLM (or its user) is motivated these can be worked around".
  Rationale given: prompt instructions are unreliable, so a few fatal actions are blocked in code.
- Applied only for the duration of one exec, then restored. Two mechanisms:
  1. Attribute override: `sys.exit` is replaced by a function raising
     "sys.exit() is not allowed in LLM-generated code".
  2. Operator blocklist: a private `bpy.ops` factory hook (`_op_create_function`) is wrapped; a
     blocked operator resolves to a stub that raises a `RuntimeError` naming the operator, its call
     arguments and the reason/alternative.
- Blocked operators (complete list): `wm.quit_blender`, `wm.read_factory_settings`,
  `wm.read_factory_userpref`, `wm.read_userpref`. Inclusion rule: "guaranteed to cause problems
  and/or failure" (kills the process or disables the add-on). Error text for quit even points the
  model at `bpy.app.quit()` as the escape hatch.
- Not restricted at all: file deletion/overwrite, `os`/`subprocess`/`socket`/`ctypes`,
  `wm.open_mainfile`, `wm.read_homefile`, saving over the user's file, installing add-ons, network
  access, reading secrets from disk, undoing the patch itself.
- Bypass is trivial by design (cached operator references, `os._exit`, direct RNA calls).
  **It must never be presented as a security boundary** (matches MeshForge rule: do not pass a
  worker off as a security sandbox).
- Portability risk: the hook is private API; verify it exists on Blender 4.5 before reuse, or
  intercept differently (e.g. a wrapper around the `bpy.ops` module access, or an AST pre-scan).

### A.8 Deferred tool mechanism (`deferred_tool.py`)
- Use case: jobs that finish later on the main loop (e.g. a render started with `INVOKE_DEFAULT`).
- Protocol: if, after exec, the namespace contains a callable named `check_is_finished`, the request
  becomes deferred: `result` is ignored, the client socket stays open and is moved to a deferred
  list together with the stdout/stderr captured during the initial exec and the `strict_json` flag.
- Each timer tick, per deferred client, in this order:
  1. peer disconnected (1-byte `MSG_PEEK` returns empty / OSError) -> drop silently, close.
  2. deadline exceeded -> error "Deferred operation timed out after 3600 seconds". The Blender job
     itself keeps running; only the response is abandoned.
  3. call the checker (no sandbox / no output capture around it): exception -> error with traceback;
     `None` -> still pending; non-dict -> error "must return None or dict"; dict -> success envelope
     (JSON-validated when strict) with the originally captured stdout/stderr.
- Deferred timeout: 60 min wall-clock, fixed. While any deferred client exists the timer stays at
  the active rate. Checkers are expected to be cheap (flag or file-exists test).
- Stopping the server closes deferred sockets without a response.

### A.9 Timeouts and limits (summary)
| Item | Value |
|---|---|
| Incomplete request eviction | ~10 s (counted in poll ticks, min 2 ticks) -> "Client timed out" |
| Request size | 10 MiB |
| Response send | non-blocking partial writes queued across ticks; abandoned 30 s after queuing |
| Deferred job | 3600 s |
| Code execution | unlimited |
| Blocking-mode client socket | 10 s |
- 1.0.3 specifically avoids `sendall` on non-blocking sockets (a ~1 MB base64 screenshot overflowed
  the kernel buffer on macOS and produced truncated JSON); it keeps a pending-write queue instead.
- Note the client-eviction counter is tick-based, so in idle mode (1 s ticks) the real eviction
  time is longer than 10 s.

### A.10 Tool list (from the MCP server package, not from the add-on)
The add-on has no tool list. Module names inside the `blender_mcp` wheel bundled with Higgsfield
(file listing only; contents were not unpacked or read, so params/returns are NOT VERIFIED):
`execute_blender_code`, `get_blendfile_summary_datablocks`, `get_blendfile_summary_missing_files`,
`get_blendfile_summary_of_linked_libraries`, `get_blendfile_summary_path_info`,
`get_blendfile_summary_usage_guess`, `get_object_detail_summary`, `get_objects_summary`,
`get_python_api_docs`, `get_screenshot_of_area_as_image`, `get_screenshot_of_window_as_image`,
`get_screenshot_of_window_as_json`, `jump_to_tab_by_name`, `jump_to_tab_by_space_type`,
`jump_to_view3d_object_by_name`, `jump_to_view3d_object_data_by_name`, `render_thumbnail_to_path`,
`render_viewport_to_path`, `search_api_docs`, `search_manual_docs`. Most have a paired `*_toolcode`
module (the snippet sent to Blender), plus helper templates for "backup attrs and restore",
"deferred check for file output" and "downscale image to size limit". Docs tools work offline from
bundled RST copies of the API reference and manual.

### A.11 Security summary for A
- Unauthenticated localhost RCE: any local process (any user on a shared machine) that can open the port
  can run Python as the Blender user. Mitigation in MeshForge: loopback-only
  bind enforced in code (not a free-text host), per-session secret, structured tools first.
- Weak sandbox = footgun guard only. No timeout, no resource limits, no path confinement, no undo
  checkpoint, no confirmation for destructive actions.
- Error responses carry full tracebacks (absolute paths, user names) to the model.

---

## B. Higgsfield `mcp_bridge/`, `mcp_service.py`, `bridge_runner.py`, `safety.py`

### B.1 `mcp_bridge/` vs `mcp-1.0.3` (differences only)
- Files present: `capture_output`, `deferred_tool`, `execute_interactive`, `mcp_to_blender_server`,
  `weak_sandbox`, `__init__`. No `execute_blocking`, no `cli` (no background mode), no preferences
  UI or operators of its own. `capture_output`, `execute_interactive`, `weak_sandbox` are
  behaviourally identical (formatting only); same four blocked operators and `sys.exit` patch.
- **Shared-secret authentication added.** `start(host, port, secret)` requires a string of at least
  32 characters. Every request must carry `"secret"`; comparison is constant-time
  (`hmac.compare_digest` on UTF-8 bytes). Failure -> `{"status":"error","message":"Authentication
  failed"}`. The check happens before the request type is examined; the secret is cleared on stop.
  A non-object JSON body -> "Request must be a JSON object".
- Response sending is older/simpler: the socket is switched to blocking with a 10 s timeout and
  `sendall` is used (comment argues responses are bounded and loopback). No pending-write queue.
  Consequence: a slow reader can stall Blender's main thread for up to 10 s per response.
- Package `start()` is idempotent (returns if already running) and registers the poll timer itself;
  `stop()` unregisters it.
- Timer defaults are the module defaults (active 0.05 s, idle 1.0 s, idle delay 5 s) since there are
  no preferences to override them.

### B.2 `mcp_service.py` — lifecycle of local bridge + outbound worker
- Opt-in: preference "Enable MCP control", default **False**, described as allowing AI clients to
  execute Python in the session. Service runs only when enabled AND signed in, never in background
  mode. Toggling the preference starts/stops immediately and marks preferences dirty.
- Start sequence (under a lock): tear down any previous session first (listener and worker share one
  credential generation; an old worker must not outlive its secret) -> generate secret with
  `secrets.token_urlsafe(32)` -> bind `127.0.0.1` (hard-coded, not user-editable) on port 9876,
  falling back to 9877..9879 on `OSError` -> write a session file `{port, secret}` atomically
  (temp file + fsync + replace, chmod 0600; note chmod is effectively a no-op on Windows) under the
  add-on state dir (`mcp/bridge-<port>.json`) -> spawn the worker subprocess.
- Worker: `sys.executable bridge_runner.py --url <ws url>`, stdin closed, stdout+stderr appended to
  a private `mcp.log`, `close_fds=True`. Environment passes host, port, **the secret**
  (`BLENDER_MCP_SECRET`), Blender binary path, service URLs, and a `PYTHONPATH` pointing at the
  extension's shared site-packages (plus pywin32 sub-dirs on Windows).
- Stop: terminate worker (3 s grace, then kill, 3 s), close log, stop listener, delete session file.
- Status model: `running` / `stopped` / `error` with a detail string; worker exit code is surfaced
  as an error pointing at the log path. A "Restart MCP" operator and copy-URL operators exist.
- UI tells the user to add a hosted connector URL in Claude/Codex and sign in via OAuth.

### B.3 `bridge_runner.py` — remote control path (important trust-model difference)
- Blender is driven from the vendor's cloud: the worker opens an **outbound WebSocket** to a hosted
  MCP worker (`.../plugin/ws`), authenticating with the user's OAuth access/id token read from
  the on-disk auth file. **The token is placed in the URL query string** (`token=...&host=blr`);
  the log line deliberately omits it. `max_size=None` (no inbound message size limit).
- Wire protocol: receive `{"type":"command","id","tool","input"}`, reply
  `{"type":"result","id","ok","data"?,"error"?}`. Non-command or unparsable frames are ignored.
  Each command runs in a thread (`asyncio.to_thread`) and commands are processed sequentially per
  connection.
- Reconnect policy: exponential backoff `min(1 s * 2^attempt, 30 s)`, attempt counter reset after a
  clean close; no token yet -> retry every 5 s; close codes 4000 (replaced by newer connection),
  4001 (missing token), 4003 (invalid token) are fatal and stop the loop. Token is re-read from
  disk on every reconnect. No jitter.
- Local hop: for each execution it opens a TCP connection to the bridge, sends the authenticated
  `execute` request, reads until NUL. Timeout 300 s for the whole exchange (so a deferred job longer
  than 5 min is lost client-side even though Blender allows 60 min). Errors -> `ConnectionError`
  with a short message ("Could not communicate with Blender at host:port", "Empty/Invalid response").
- Tools handled by the worker:
  | Tool | Input | Behaviour / return |
  |---|---|---|
  | `execute_python` / `execute` | `code` | arbitrary code, `strict_json=False`; returns `{result, stdout, stderr}`, `ok` mirrors status, `error` = traceback |
  | `execute_script` | `script` | arbitrary code generated server-side; returns a JSON *string* envelope `{success, data\|error}` with transport `ok=true` |
  | `search_api_docs`, `search_manual_docs` | `query`, `max_results` (20), `context` (0), `index` | offline RST search, no Blender hop |
  | `get_python_api_docs` | `identifier` | returns kind `namespace` / `exact` / `definition` / `partial` / `missing`; `*` and `x.*` list submodules; files over 32 KiB return a list of definitions instead of content; path resolution is confined to the docs dir via realpath prefix check |
  | `bl_install_py_addon` | `source` | **writes a remotely supplied single-file add-on into the user's addons dir and enables it persistently** (base64-wrapped, 5 MiB cap, `bl_info` parsed via AST, register hooks validated, hot reload). No local confirmation dialog |
  | `fnf_list_models`, `fnf_job_status`, `fnf_generate_3d`, `fnf_generate_image`, `fnf_image_to_3d` | job params | call the vendor generation API with the user's token; submit returns `{job_id, status, credits, job_type}` fast, polling is a separate tool. **Spends user credits with no in-Blender confirmation** |
  | `fnf_import_motion` | `job_id` or `result_url` | downloads the `.npz` inside Blender and imports it (deliberately import-only so credits are not spent headlessly) |
- Parameter building for generation: fetch the model's JSON Schema, start from schema defaults,
  overlay only user keys the schema declares, drop unknown keys (avoids 422).
- Agent-supplied `image_url` fetch: 30 s timeout, 64 MiB cap, streamed to a temp file that is
  deleted afterwards. **No scheme or host allow-list** (`urlopen` on an arbitrary URL: SSRF to
  local/intranet addresses and `file:` URLs are possible). `image_path` lets the remote side upload
  **any local file readable by the user** to the vendor as an "image" (local file exfiltration).
- Unknown tool -> `ok=false`, "Unknown tool: ...". All handler exceptions are flattened to
  `str(error)`.

### B.4 `safety.py` — main-thread circuit breakers (UI robustness, not security)
- Protects draw handlers, timers and modals from freezing Blender. A `Breaker` trips (once, calls
  `on_trip`, logs one error) when any of:
  - a single call (not the first) takes >= 2.0 s ("stall");
  - 5 consecutive calls raise;
  - duty cycle > 75 % of wall time, measured over a 3.0 s window (needs >= 4 samples spanning at
    least half the window), sustained continuously for a further 3.0 s.
- The first call is always exempt (cold caches). A 0.05 s per-call "budget" constant exists but only
  informs diagnostics. `reset()` re-arms.
- `call(breaker, fn)` returns the exception instead of logging it (per-frame tracebacks were
  themselves a freeze cause). `timer(fn, label, floor=1/120)` wraps a timer callback: unregisters on
  exception or trip, clamps the returned interval to the floor (no busy loops), and always runs an
  `on_stop` cleanup so an "already running" flag cannot get stuck.
- Worth adopting for MeshForge's own timer pump and any viewport overlay.

### B.5 Security summary for B
- Better than A locally: loopback-only bind, 256-bit per-session secret, constant-time compare,
  explicit opt-in defaulting to off, secret rotated on every start.
- Weaker globally: code execution authority is delegated to a third-party cloud relay; whoever
  controls that relay or the user's token controls Blender (code exec, add-on install, file read via
  upload, credit spend). Secret is exposed in the child's environment and in a plain JSON file;
  bearer token travels in a URL.
- For MeshForge (local-only, one agent): keep the secret + loopback + opt-in pattern; do not adopt
  the outbound relay, remote add-on install, URL fetch without allow-list, or path-based uploads.

---

## C. Higgsfield `skui/` — declarative UI core on Skia (not MCP tools)

Finding: `skui` is a small UI toolkit for the viewport overlay: no `bpy`, no state, no interaction
logic, no network. Its "tools" are library functions (describe -> solve -> paint -> hit-test).

- **`nodes.py` (vocabulary).** Nodes: `View` (container; `Row`/`Column`/`Stack` preset the
  direction), `Text`, `Image`; each may carry a string `id`. Layout keywords: `direction`, `gap`,
  `pad`, `align` (cross axis: start/center/end/stretch), `justify` (main axis:
  start/center/end/between), `wrap`, `width`, `height`, `min_width`, `max_width`, `grow`, `dx`, `dy`.
  `Style` value object: `fill` (colour or gradient), `radius`, `border`, `tail` (callout arrow),
  `shadows`, `opacity`, `clip`, plus `hover`/`pressed` overrides that use an UNSET sentinel.
  `Text`: value, font (family "Inter", size 12, weight 400, tracking, line height), colour, max
  `lines` (1), `ellipsis` (True). `Image`: source (path/bytes/decoded), `fit` contain/cover/fill,
  `tint`. Helpers for colours, edges and immutable `replace`.
- **`measure.py`.** `Measure.text(value, font, limit, max_lines, truncate) -> (lines, width,
  height)` and `Measure.image(source) -> (w, h)` (0,0 if unloadable) are the only outside knowledge
  the solver needs. Skia imported lazily (`available()`). Font lookup: bundled file by
  family+weight name -> bundled variable font (weight/optical-size axes pinned) -> system family ->
  fixed fallback list -> empty face; per-character fallback for missing glyphs, ASCII fast path.
  Width cache of 4096 strings cleared wholesale. Greedy linear-time word wrap, zero-width-space
  break opportunities, overlong words split in 512-char windows, last line ellipsised, half-pixel
  slack. Text over 30 000 chars is truncated for layout only. Image cache: decode once, downscale
  anything over 2048 px, keep power-of-two resample buckets (min 64); "deferred" mode returns `None`
  for a cold raster and records it so a warm-up timer decodes outside the draw handler.
- **`image_limits.py` (untrusted image policy).** Encoded size <= 16 MiB (checked by `fstat` before
  reading), SVG <= 256 KiB, edge <= 8192 px, pixels <= 4096 x 4096. Format decided by magic bytes
  (PNG/JPEG/WEBP/GIF/BMP only), never by filename; header dimensions validated before any pixel
  decode; rejects are cached as "no image".
- **`solve.py`.** `solve(tree, measure, width=None, height=None, x=0, y=0) -> Frame`; omitted size
  means size-to-content. Two passes: bottom-up natural size memoised per (node, offered width), then
  top-down placement. Fixed sizes win, min/max clamp, images keep aspect ratio, rows wrap when the
  next child plus gap overflows, `grow` shares positive slack by weight and shrinks proportionally
  to natural size on overflow, `stretch` fills the cross axis, `Stack` children share one box.
  `Frame` = width, height, root, paint-ordered `items`, `index` by id; `rect(id)`; `hit(x, y)` scans
  back-to-front and honours ancestor clipping (scrolled-away items are not clickable).
- **`paint.py` (brief).** `paint(canvas, frame, measure, interact=None)`: pure translation to Skia
  calls in tree order, logical pixels, top-left origin, HiDPI via caller's canvas scale; `interact`
  maps node id -> "hover"/"pressed" to pick style overrides.
- **`snapshot.py`.** `render(tree, path, width, height, scale=2.0, background, measure, interact)
  -> Frame`: offscreen solve + paint to a PNG without Blender (fast golden-image UI tests).
- **Relevance.** Reusable ideas: bpy-free testable UI core and the bounded image policy. Needs the
  large per-platform `skia-python` wheel; stock Blender UI is the cheaper choice for MeshForge.

---

## D. Meshy `operators/` — analyze, cleanup, edit, export (+ `report.py`, `lib.py`, `preferences.py`)

### D.1 Common mechanics
- All checks act on the **active object only** (warning if several are selected) and assume a mesh.
- Each check builds a temporary BMesh copy (edit-mode aware; optional world transform with the
  translation zeroed to reduce float error far from the origin; optional triangulation; optional
  evaluated-modifier mesh).
- `report.py` is a module-level list of `(text, payload)` rows with `update(*rows)`, `info()`,
  `clear()`. Payload is `None` or `(element_type, index_array)`. A "select" operator (by row index)
  reveals hidden geometry, deselects all, switches select mode to vert/edge/face and selects the
  stored indices; stale indices produce "Report is out of date, re-run check". A clear operator
  empties the report. No severity levels, no pass/fail verdict, no persistence — counts only.

### D.2 Statistics
| Operator | Output | Details |
|---|---|---|
| Volume | "Volume: N unit³" | evaluated mesh (modifiers applied), `calc_volume`; converted with scene `scale_length`^3 and the scene length unit; 4 decimals (8 when unit system is NONE) |
| Area | "Area: N unit²" | sum of face areas, same unit handling with ^2 |
- Unit table: metric km/m/cm/mm/µm; imperial mi/ft/in/thou; fallback cm (metric) or inches.

### D.3 Checks — exact list, thresholds, defaults
| # | Check | Report rows | Rule | Setting (default, range) |
|---|---|---|---|---|
| 1 | Solid | "Non-manifold Edges", "Bad Contiguous Edges" | edge not manifold; edge manifold but not contiguous (flipped neighbour normals) | none |
| 2 | Intersections | "Intersect Face" | BVH tree of the mesh overlapped with itself, epsilon 1e-5; every face in any overlapping pair is flagged (empty mesh -> 0) | none |
| 3 | Degenerate | "Zero Faces", "Zero Edges" | face area <= t²; edge length <= t, with t = setting in cm x 0.01 | `threshold_zero` 0.01 cm (0–20) |
| 4 | Non-planar | "Non-flat Faces" | for any face corner, 2 x angle(corner normal, face normal) > limit (corner normal flipped if opposing) | `angle_nonplanar` 5° (0–180) |
| 5 | Thickness | "Thin Faces" | 6 seeded pseudo-random points per triangle (5 % margin, seed = face index); ray cast inward from 1e-4 below the surface for the minimum thickness; a hit flags both the source face and the hit face (mapped back to original polygons). Builds and removes a temporary object in the scene | `thickness_min` 0.001 (0–10) |
| 6 | Sharp | "Sharp Edge" | manifold edge whose signed face angle > limit | `angle_sharp` 160° (0–180) |
| 7 | Overhang | "Overhang Face" | angle(face normal, -Z) < 90° - limit, world space | `angle_overhang` 45° (0–90) |
| 8 | Small pieces | "Small Pieces: n (threshold ...)", "Total Pieces: n" | connected components by vertex/edge BFS; piece size < threshold | `small_piece_threshold` 1.0 (0–1000); `small_piece_mode` VOLUME (default) / AREA / DIAGONAL |
- "Check All" runs 1–7 in that order into one report (small pieces is not included).
- Small-piece size metrics: VOLUME = bounding-box volume in cm³ (not true volume); AREA = sum of
  areas of faces wholly inside the piece, cm²; DIAGONAL = bounding-box diagonal, cm.
- Quirks to avoid when reimplementing: checks 1–3 run in local space (object scale ignored) while
  4–8 run in world space; unit handling is inconsistent (cm in some, Blender units in others, the
  threshold property is declared as a volume unit even in area/diagonal mode); BFS uses a list as a
  queue (quadratic on large meshes); the thickness check mutates the scene temporarily; the overhang
  early-exit condition can never be true;
  no check for UVs, normals, n-gons, poles, tri/quad ratio, loose
  verts, duplicate verts or texel density (MeshForge QA already covers more).

### D.4 Cleanup (`cleanup.py`)
- **Make Manifold** (params: `threshold` merge distance default 0.0001; `sides` hole size to fill,
  default 0 = all holes). Fixed order, all via edit-mode operators on the whole mesh:
  1. enter Edit mode, vertex select mode, reveal hidden;
  2. delete loose verts/edges/faces;
  3. select interior faces and delete them;
  4. merge by distance (`threshold`);
  5. if any non-manifold verts exist (wire + boundary + verts): loop { fill holes (`sides`); delete
     newly non-manifold verts (wire + verts) } until the (verts, edges, faces) count triple repeats
     a previously seen state;
  6. recalculate normals consistently outward;
  7. restore Object mode if that was the original mode; report signed deltas of verts/edges/faces.
  Destructive and heuristic: step 5 can delete large regions; it is undoable but there is no
  preview, no checkpoint, and custom normals/UV seams may be damaged.
- **Delete Small Pieces** (in `analyze.py`): same component detection and threshold/mode as check 8;
  deletes all vertices of pieces under the threshold; no-op with an info message when the mesh has
  one piece or nothing is below threshold. Works in the mesh's local space (unlike check 8, which
  uses world space), so the two can disagree on scaled objects.

### D.5 Edit (`edit.py`)
| Operator | Params (defaults) | Behaviour |
|---|---|---|
| Hollow | `offset_direction` INSIDE/OUTSIDE (INSIDE); `offset` 1.0 (>= 0); `voxel_size` 1.0 (>= 0.0001); `make_hollow_duplicate` False | evaluated mesh, rotation/scale applied -> OpenVDB level set (half-width = max(3, ceil(offset/voxel)+2)) -> quad iso-surface at ±offset -> new object "<name> offset" with normals flipped; optional joined "hollow" duplicate. Error if inside offset yields nothing (mesh not closed or offset too large). Module name differs by Blender version (`openvdb` from 4.4, `pyopenvdb` before). Offset 0 is a no-op |
| Align XY | `use_face_area` True | for each selected object: average (optionally area-weighted) normal of selected faces -> rotate object so it points to -Z; location and scale preserved; objects without selected faces are skipped with a warning |
| Scale to Volume | `volume` (0–100000) | invoke computes signed volume (edit object, or sum over selected meshes, modifiers applied); zero volume -> cancel; applies uniform scale = cbrt(target/initial) via the transform operator |
| Scale to Bounds | `length` (0–100000) | invoke finds the largest bounding-box axis extent over the selection; applies uniform scale = target/initial and reports which axis was clamped |
- Quirks: defaults of 1.0 m for hollow offset/voxel are unusable for small assets; scale operators
  act on whatever the transform operator's current selection/pivot is.

### D.6 Export (`export.py`)
- Formats: **STL (default), PLY, OBJ only.** There is **no USDZ, USD, glTF/GLB or FBX export in this
  plug-in** (GLB appears only on the import side in `BridgePanel.py`). The USDZ item in the task has
  no counterpart here; MeshForge must design that itself.
- Scope: selected objects only, modifiers always applied.
- Options (scene properties): `export_path` (default `//`, i.e. next to the .blend), `export_format`,
  `use_ascii_format` (STL/PLY), `use_scene_scale` (multiply by scene `scale_length` when a unit
  system is set), `use_copy_textures`, `use_uv`, `use_normals`, `use_colors` (PLY: sRGB colours or
  none; OBJ: boolean). OBJ writes materials only when copy-textures is on (path mode COPY vs AUTO).
- File name: `<blend stem or "Untitled">-<object name with \ / : * ? " < > | removed>.<ext>`.
  Unsaved file with a relative export path -> file browser starting in the home directory.
  Parent directories are created; failure to create is printed and ignored.
- Texture copy for STL/PLY: finds the first material on the selection with a Principled base-colour
  image and copies that single file next to the export, renamed to the export stem. Errors printed.
- Result: info "Exported: <path>" or error "Export failed". No post-export validation.

### D.7 Security notes for D
- No code execution or networking in these four modules. Risks are data-loss ones: destructive
  cleanup without checkpoint, silent overwrite of existing export files and copied textures,
  swallowed exceptions (bare `except`).

---

## E. Higgsfield job pattern — `fnf/jobs.py`, `fnf/estimate.py` (+ `work.py`, `fnf/session.py`, `fnf/history.py`)

### E.1 Shape
- There is no local job queue object. The pattern is "one daemon thread per job + main-thread pump
  + server-side job record". Concurrency is unbounded: several generations can run at once, each
  with its own task entry.
- Entry points (image / video / pre-render / 3D) all follow: validate -> upload referenced media ->
  estimate cost -> submit with idempotency key -> register optimistic history row -> wait (poll) ->
  download with budget -> main-thread import -> update history/balance.

### E.2 Background/main-thread plumbing (`work.py`)
- `run_async(label, work, on_success, on_error, silent=False)`: runs `work(progress)` on a daemon
  thread; `progress(str)` sets a status message, `progress(float)` sets a fraction; all updates and
  both callbacks are marshalled to the main thread through a `queue.Queue`.
- Task registry: `id -> {id, label, message, progress (-1 = indeterminate), status, time}`; entries
  are removed on completion (no retained "done" state locally).
- Pump: a `bpy.app.timers` callback drains the queue, expires toasts, and returns an adaptive
  interval: 0.02 s after work, 0.1 s while tasks or toasts are live, 0.3 s idle. Each queued
  callable is wrapped so one failure cannot kill the pump; a separate watchdog timer (every 5 s)
  re-registers the pump if it ever gets unregistered.
- Toasts: de-duplicated by text (refreshes the timer), 4 s default, 8 s for errors.
- Failure path: full error report written to a file, user sees a short message plus optional
  request id and the report path. Exceptions in `on_success` are reported as "import failed".
- Documented pitfall: bind the caught exception to another name before closing over it in a lambda
  (Python clears the `except ... as` name).

### E.3 States
- Local task: `running` only (then removed). UI message strings: "starting", "uploading <file>",
  "estimating cost", "submitting · N credits", server status text, "downloading NN%".
- Server job statuses treated as pending: `waiting`, `queued`, `in_progress` and several
  pipeline-stage names; terminal: `completed`, `failed`, `canceled`, `nsfw`, `ip_detected`.
  "Ready to import" = `completed` AND a result URL present.
- Cost-estimate state machine per mode: `idle` -> `pending` (debounce armed) -> `estimating` ->
  `ready` | `error` | `incomplete` (inputs not yet valid / no workspace) | `unavailable` (model has
  no pricing).

### E.4 Retry / backoff policy
| Operation | Policy |
|---|---|
| Upload, estimate, submit (3D path) | up to 3 attempts, only for transport-level failures (walks the exception cause chain for transport/DNS/connection/timeout errors); linear backoff 1.5 s x attempt; API/validation errors never retried |
| Submit | carries a fresh UUID idempotency key, so a retried submit cannot double-charge |
| Wait for job | poll every 2 s; total budget 600 s; on HTTP 502/503/504 or transport error, resume polling the **same job id** (never resubmit) up to 3 more times with exponential delay 1, 2, 4 s, all charged to the original deadline; then `TimeoutError` |
| Download | 3 attempts, linear 1.5 s x attempt, transient errors only; one overall deadline covers connect, redirects, backoff and streaming |
| Results-list poll | every 3 s while any row is pending; self-unregisters when nothing is pending; a busy flag prevents overlap |
| Unsupported pricing (HTTP 422 with a specific error type) | remembered per job type; 3D submit proceeds without an estimate |

### E.5 Cancellation
- **No user-facing cancel** for a submitted job; `canceled` is only a server status that can be
  displayed. A thread cannot be interrupted once the SDK call is in flight.
- Substitute mechanism: **revision counters**. Each estimator and the history reader capture a
  revision at schedule time; a completion whose revision is stale (newer request, sign-out,
  workspace switch) is dropped on the main thread. Sign-out bumps every revision and clears caches
  (prices, upload-id memo).
- Downloads are cancellable by deadline; a partial temp file is always deleted on any failure.

### E.6 Persistence
- No local queue persistence. The server is the source of truth: on submit an optimistic pending row
  is added to the in-memory history; after restart the history is re-fetched from the server (paged,
  50 per API page, 12 per UI page) and pending rows resume polling via `jobs.get`.
- Paid results are saved to a durable user downloads folder *before* import, so a failed import does
  not strand a paid generation ("retry importing the saved file instead of generating again").
- Upload memo: (workspace, absolute path, mtime ns, size, media type) -> remote media id, in memory
  only, so the same reference attached to several fields uploads once.

### E.7 Cost estimation (`estimate.py`)
- Debounce 0.7 s via a one-shot timer; every schedule bumps the revision and sets `pending`.
- Never uploads: media parameters are replaced by a placeholder id for pricing.
- Deliberately does not request a redraw at schedule time (a synchronous redraw during a text
  field's focus-loss swallowed the click on the Generate button); redraw happens from the timer or
  worker callbacks instead.

### E.8 Validation and download limits worth copying
- Parameters are validated against the model's advertised JSON Schema (Draft 2020-12) with
  placeholder media **before** any upload or spend; first error is shown as "path: message".
- Media kind inferred from the field key (audio/video/image) and checked against the file type.
- Download budgets by kind: thumbnail 16 MiB / 60 s; motion 16 MiB; image 64 MiB; video 512 MiB;
  mesh 512 MiB; default 64 MiB; overall 600 s. Callers may tighten but never widen.
- Download hardening: identity encoding requested and enforced (no decompression bombs), redirects
  followed manually (max 10) without reading redirect bodies, `Content-Length` checked against the
  cap, running byte counter, temp file removed unless complete.

### E.9 Security notes for E
- Analytics events are sent on submit/success/failure (job type, surface, counts, error names).
- Viewport captures and reference files are uploaded to a third party; server-side moderation can
  reject them. Not applicable to MeshForge (no external generators), but the queue/pump/breaker
  pattern, revision gating, idempotency keys and bounded downloads are reusable for local workers.

---

## F. Higgsfield motion — `features/motion.py`, `motion_clip.py`, `retarget.py`

### F.1 Role of `cskel27.npz`
- The canonical skeleton definition the motion generator outputs to: 27 joints. It supplies joint
  names, parent/child connections, bind (rest) world matrices, and a bind-pose body mesh with
  linear-blend-skinning indices and weights ("clay body").
- Roles: (1) build the source armature in bind pose without trusting the result file; (2) provide a
  ready-skinned stand-in mesh to preview the clip; (3) act as the **weight donor** when binding a
  user's unrigged mesh. Loaded once with pickling disabled.
- MeshForge cannot reuse this asset without its Apache NOTICE; and since external generators are
  out of scope, only the import/retarget mathematics is relevant.

### F.2 Clip file validation (`motion_clip.py`) — bounded reader for untrusted data
- Input: `.npz` archive with exactly-named members for joint positions (frames x 27 x 3), global
  rotation matrices (frames x 27 x 3 x 3) and a scalar fps.
- Limits: archive <= 16 MiB; <= 32 members, no duplicate names; each member <= 8 MiB uncompressed,
  total <= 32 MiB; only stored/deflate compression; NPY header <= 4096 bytes and parsed manually
  before any allocation; header must have exactly the three standard keys; <= 4 dims; numeric
  non-object dtypes only (float 16/32/64 for transforms); declared shape x itemsize must equal the
  member size; frames 1–1024; fps 1–120; all values finite; |position| <= 10000, |rotation entry|
  <= 2. Arrays are then loaded from memory with pickling disabled.
- Any violation -> a single `ValueError("Invalid motion clip: ...")`. Output: positions, rotations
  (as float), integer fps.

### F.3 Import (`motion.py`)
- Coordinate conversion: source is Y-up; Blender is Z-up: (x, y, z) -> (x, -z, y), applied to points
  and as a similarity transform on matrices.
- Armature: one bone per joint, head at the joint's bind position, tail at the first child (leaf
  bones extend 6 cm along the parent direction so they are not zero-length), parented per hierarchy.
- Body: mesh from bind vertices/faces, smooth shaded, one vertex group per joint filled from the
  LBS table, armature modifier + parenting, neutral clay material.
- Animation: per frame, per joint in depth-first order (parents first), world delta =
  pose_world x inverse(bind_world), desired pose = delta x rest; the bone's basis is derived
  mathematically from the desired parent pose (no depsgraph update per bone, scene animation is not
  advanced). Keys: quaternion rotation on every bone, location on the root joint only. Frames start
  at 1; interpolation forced to linear during insertion and restored afterwards.
- Budgets: frame count 1–1024; 5 s wall-clock cap on keyframing (abort with an error).
- Side effects on the scene: sets scene fps to the clip's fps, frame range to 1..N, current frame 1;
  each import gets its own new collection; previous selection/active object restored.
- All-or-nothing: on failure the collection, objects, orphan data and action are removed.
- Deferred import: if Blender is not in Object mode or a transform modal is running, retry every
  0.4 s for up to 120 s, then give up loudly while keeping the downloaded file. Timer-driven
  auto-apply pushes an explicit undo step because timers do not create one.

### F.4 Retargeting (`retarget.py`)
- **Bone mapping by meaning, not by name equality.** Each bone name is normalised: lower-case; drop
  any namespace before the last colon; reject helper prefixes (`org-`, `mch-`, `vis-`, `wgt-`,
  `tgt-`, `ik-`, `ik_`); strip a `def-` prefix; detect side from a suffix (`.l`, `_r`, `-left`,
  optional numeric tail), else a prefix, else an embedded "left"/"right"; remove separators; look up
  the remainder in an alias table.
- Canonical slots: hips, spine, spine1, spine2, spine3, neck, head, shoulder, upper_arm, forearm,
  hand, thumb, up_leg, leg, foot, toe — each with side L / R / centre. Aliases cover Mixamo,
  Unreal-style, Rigify deform and common hand-named rigs (e.g. pelvis, chest, clavicle, bicep,
  elbow, wrist, thigh, calf/shin/knee, ankle, ball). Fingers other than the first thumb joint are
  not mapped.
- Slot assignment per armature: hierarchy walk from the roots, first claimant wins, except that an
  unconstrained bone replaces a constrained one. Mapping = slots present on both sides, emitted in
  **source hierarchy order** (parents before children — required because pose matrices resolve
  against the parent's current matrix).
- **Rotation transfer = world-space delta from rest, re-anchored on the target rest.** Per frame and
  mapped pair: delta = source pose rotation x inverse(source rest rotation), in world space ->
  conjugated by the source->target facing alignment -> multiplied onto the target rest rotation ->
  converted into the target armature's space. Bone roll and unmapped intermediate joints do not
  matter (the next mapped child's world delta already contains them).
- **Rest-pose alignment is yaw-only.** A ground-plane basis is inferred per rig from the horizontal
  left->right vector between the first available L/R pair among thigh, shoulder, upper arm; up is
  world Z, forward = up x across. Alignment = target basis x transpose(source basis). This fixes
  +Y-facing vs -Y-facing imports. If landmarks are missing, alignment is identity.
- Accepted limitation: no A-pose/T-pose correction — a target with a different rest *pose* keeps its
  offset through the clip. Rigify control rigs do not follow (constraints override keys).
- **Root motion:** only the hips slot receives location keys. Travel = source hips world position
  minus its rest position, rotated by the alignment, multiplied by the scale factor, added to the
  target hips rest position. All other bones keep their FK-propagated position (target proportions
  are preserved).
- **Scale:** ratio of leg lengths (thigh head -> shin head -> foot head, world space), first side
  that is measurable on both rigs; fallback 1.0. Chosen over hip height because it determines stride
  and is independent of object placement.
- Output: a new action named after the source on the target (existing actions are left in the file,
  not spliced); quaternion rotation keys on mapped bones for every frame of the source action range,
  linear interpolation. Returns the mapped bone count. Errors: source has no animation; no matching
  bones ("does not look like a humanoid rig").
- Cost/side effects: one `frame_set` per frame plus one view-layer update per mapped bone per frame
  (slow on heavy scenes); changes the user's global keyframe-interpolation preference to linear and
  **does not restore it** (the import path does restore it) — a bug to avoid.

### F.5 Binding an unrigged mesh
- Armature temporarily set to rest position (the clip may be mid-pose on the current frame).
- Fit: uniform scale = mesh height / skeleton height; align bounding-box floor centres (XY centre,
  min Z); composed onto the armature's object matrix so the animation rides along.
- Weights: preferred path transfers the bundled body's vertex groups to the target via a data
  transfer by nearest interpolated face (existing vertex groups on the target are **deleted** first),
  then adds an armature modifier and parents the mesh. Rationale: bone-heat fails on layered or
  multi-island generated characters. Fallback when the donor body is missing: automatic (heat)
  weights, then envelope weights if heat produced no groups.
- Dispatch (`apply_clip`): target armature -> retarget; mesh with an armature (modifier or parent)
  -> retarget onto that rig; bare mesh -> fit and bind. The stand-in body (and the source armature
  unless it now drives the mesh) is hidden in viewport and render, never deleted.
- Target selection: the active object if it is a mesh/armature not created by the feature; source =
  an explicitly selected generated armature with an action, else the newest generated one by name.
  Requires Object mode.

### F.6 Security / robustness notes for F
- Good practice to copy: strict pre-allocation validation of untrusted binary arrays, no pickle,
  finite-value and magnitude checks, time budgets, all-or-nothing import with cleanup.
- Destructive without checkpoint: vertex-group wipe on bind, scene fps/frame range overwrite,
  global preference change. MeshForge rule ("no destructive change without a checkpoint") requires
  an explicit checkpoint/undo step and restoring every touched preference.

---

## G. Reuse guidance for MeshForge (summary)

| Topic | Take | Avoid |
|---|---|---|
| Transport | NUL-delimited JSON over loopback TCP is simple and adequate; non-blocking partial-write queue (A) | free-text bind host; no auth (A); blocking `sendall` on the main thread (B) |
| Auth | per-session >= 32-char random secret, constant-time compare, rotated per start, explicit opt-in default off (B) | secret in env + world-readable file on Windows; bearer token in URL |
| Execution | timer pump on the main thread, adaptive interval, exception-proof pump + watchdog; `result` dict contract; stdout/stderr tee; deferred checker with deadline and disconnect detection | unlimited execution time; raw `exec` as the default tool; calling the blocklist a sandbox |
| Tools | structured read-only summaries + screenshots + offline docs first, code execution as last resort | remote add-on install, URL fetch without allow-list, path-based upload of arbitrary files |
| QA | check list and thresholds in D.3 as a baseline; clickable "select offending elements" report | mixed local/world space and units; destructive cleanup without checkpoint |
| Jobs | daemon thread + main-thread queue, progress as message-or-fraction, revision gating, idempotency keys, transient-only retries, bounded downloads, save-before-import | no cancel, unbounded concurrency |
| Rigging | semantic bone classification, hierarchy-ordered world-delta retarget, yaw-only facing alignment, leg-length root scale | leaving global preferences modified; per-bone view-layer updates per frame |

Verification status: static reading only. Nothing here was executed in Blender; all behaviour claims
are derived from source and are NOT RUN. Tool parameters for A.10 were not inspected.
