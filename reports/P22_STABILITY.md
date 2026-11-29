# P22 — stability / security test report

Date: 2026-11-29. Blender 4.5 LTS, `-b --factory-startup`, Windows 11. In-process MCP server on a free loopback port,
client threads over real HTTP, main thread pumps `DISPATCHER`. `src/` was not modified.

Files: `tests/blender/test_security.py` (29 tests), `tests/blender/test_stability.py` (13 tests), `tools/fuzz_mcp.py`
(raw HTTP/MCP client helpers used by both + standalone fuzzer CLI).

Run:
`"C:\Steam\steamapps\common\Blender\blender.exe" -b --factory-startup --python tools/run_blender_tests.py -- tests/blender/test_security.py`
(same for `test_stability.py`). Both files together: ~23 s wall clock.

## SUMMARY
- test_security.py: passed=17 failed=12 — every failure is a `DEFECT:` assertion (listed below).
- test_stability.py: passed=10 failed=3 — every failure is a `DEFECT:` assertion.
- No server crash, no deadlock, no malformed tool response, no scene mutation from garbage arguments, no token in
  stderr log / responses / status in any run.

## What passed (actually executed)
- Auth: missing/wrong/short/prefix/longer/empty/Basic/lower-case/non-ASCII token, token in cookie, X-Api-Key, query
  string (4 names) and body -> 401; GET/DELETE without auth -> 401; compare goes through `hmac.compare_digest`.
- Host: 16 non-loopback/forged forms (evil host, LAN IP, `localhost.evil.com`, `127.0.0.1.evil.com`, userinfo trick,
  IPv6 non-loopback, empty, absent, malformed) -> 403; loopback forms incl. `[::1]` -> 200.
- Origin: `null`, `file://`, `http://127.0.0.1.evil.com`, extension/data/foreign origins -> 403; loopback -> 200.
- Bind: socket address is 127.0.0.1; connect through the machine's LAN address refused.
- Protocol: invalid JSON, non-object, batch, wrong jsonrpc, unknown method, wrong/absent content-type, wrong path,
  GET/PUT, huge / negative / absent / non-numeric Content-Length, chunked, >2 MB body, binary garbage request line,
  unicode garbage, 300-level nested recipe vars -> clean 4xx / JSON-RPC errors, server alive.
- Sessions: notification / request without or with unknown session -> 400/404; reuse after DELETE -> 404; 150
  `initialize` calls keep the table <= 66 and do not evict the active session.
- Tool fuzz: all 23 listed tools x {extra key, wrong types, NaN, Infinity, negative/huge} (79 calls): all responses
  well-formed, managed collection and datablock counts unchanged, ping answers afterwards.
- `meshforge_edit_geometry` prefix restriction (11 bypass attempts) holds.
- Paths: traversal, absolute outside roots, sibling-prefix dir, UNC, `\\?\`, `\\.\`, other drive, junction
  (`mklink /J` inside outputs -> outside) rejected by `check_output_path`; 10 operations with path parameters write
  nothing outside the roots. `asset.save_file`: 24 filename and 8 asset-name attacks rejected, 1 MB cap, overwrite=false.
- MeshDSL: repeat 65, 5x64 expansion, 257 steps, unknown/self refs, `$`/`@` injection, bad ids, extra keys,
  `__import__`/`os.system`/`eval`-style op names, system.wait 31 s / NaN -> `invalid` before any mutation; unresolvable
  runtime refs (`@a.__class__...`) -> failed + full rollback; `$$`/`@@` literals are data.
- Concurrency: 8 threads x 50 mixed calls (2.1 s): 0 bad responses, 64/64 cubes created, queue empty, job store bounded.
  650-job flood keeps `JOBS` <= 500. Cancellation storm (30 queued jobs, 4 cancelling threads): all cancelled, none ran.
- Long op with wait_seconds=0.3 returns job_id in <1.2 s and completes later. Ping during a 3.5 s main-thread
  operation answers in <1 s with `main_thread_responsive: false`; status then returns a queued job.
- Recovery: OperationError / RuntimeError / SystemExit / KeyboardInterrupt mid-operation and a failing 3-step recipe
  leave object/mesh/material/image counts unchanged; 50 failed ops over MCP do not grow `tx/`; checkpoint restore
  after the managed collection was deleted by hand; missing checkpoint file -> `checkpoint_missing`.
- Secrets: token absent from stderr log, tool results, `runtime.status()`, `.mcp.json` (env placeholder), CLI command
  string, user-data text files (except the two by-design token files); token file ACL has no broad groups; short
  token file is regenerated.

## DEFECTS (failing test -> src location -> proposed fix)
High
1. `test_godot_path_cannot_run_arbitrary_program` — `ops/export.py:602` (`_GODOT_NAME`), `:653` `find_godot`, `:726`
   `godot_path`. Any client-supplied file named `godot*` (a `.cmd` outside the allowed roots in the test; UNC works
   the same way) is executed. Fix: remove `godot_path` from the network schema (take it from add-on preferences /
   env only), or require a local `.exe` path that the user approved.
2. `test_export_qa_gate_not_bypassable` — (a) `mcp/tools.py:218` `_execute`: the gate is skipped by
   `meshforge_execute_recipe` with an `export.asset` step (file was written). Fix: enforce the gate inside
   `export.asset` itself (or in `executor.run_steps`). (b) `ops/system.py:245` `asset_save_file`: client can
   overwrite `qa.json` with `blocked_export:false`. Fix: reserve `qa.json` and `brief.json`.
3. `test_error_result_must_not_mutate_scene` — `mcp/tools.py:150-167` `_run_job`: with `wait_seconds:"abc"` or
   `Infinity` the reply is isError but the job was already submitted and creates the object. Fix: parse and clamp
   `wait_seconds` / check `idempotency_key` before `JOBS.create`.
Medium
4. `test_tool_level_arguments_are_schema_validated` — `mcp/tools.py:97` `Provider.call`: arguments are never checked
   against the advertised inputSchema (extra keys, `params: []`, `dry_run:"no"`, `wait_seconds:-5`, 5000-char
   idempotency key, `category:12345` accepted). Fix: `schema.validate(args, tool.inputSchema)` first, return
   `invalid_params`.
5. `test_wait_seconds_is_clamped` — `mcp/tools.py:167`: `wait_seconds=1e7` is used as is. Fix: `min(max(w, 0), 600)`.
6. `test_idempotency_key_collision_across_sessions` — `core/jobs.py:52-62`: keys are global; another session with
   the same key and a different request silently gets the first job's result. Fix: key by (session, key) and store
   a hash of tool+arguments; mismatch -> `idempotency_conflict`.
7. `test_http_socket_timeout_configured` — `mcp/server.py:53` `_Handler`: no socket timeout; an idle or half-sent
   request (before auth) holds a thread forever. Fix: `timeout = 30` on the handler.
8. `test_paths_token_file_not_an_output_target` — `core/paths.py:49` `allowed_roots`: the whole home is allowed, so
   `mcp_token.secret`, `mcp_config.json`, `checkpoints/`, `library/`, `tx/` are valid path-parameter targets. Fix:
   allow only `outputs/` (+ explicit extra roots) and deny the secret files.
Low
9. `test_protocol_deeply_nested_json_gets_error_response` — `mcp/server.py:149`: `RecursionError` is not caught;
   connection dropped, traceback on stderr. Fix: catch `RecursionError` -> 400 Parse error.
10. `test_protocol_lone_surrogate_does_not_drop_connection` — `mcp/server.py:78` `_json`: a lone surrogate echoed in
    an error message raises `UnicodeEncodeError`; connection dropped. Fix: `.encode("utf-8", "backslashreplace")`
    (or `ensure_ascii=True`).
11. `test_paths_alternate_data_streams_rejected` — `core/paths.py:56`: `file.glb:stream`, `x.txt:evil.png` accepted.
    Fix: reject `:` in any part after the drive.
12. `test_paths_device_names_rejected` — `core/paths.py:56`: `CON`, `NUL`, `COM1`, `NUL.glb`... accepted as files
    under outputs. Fix: reject parts whose stem is a reserved name. `\\.\` forms are already rejected.
13. `test_asset_save_file_device_names_rejected` — `ops/system.py:184`, `:239`: `NUL.txt`, `CON.json`,
    `asset=CON` accepted. Fix: same reserved-name check.
14. `test_corrupted_checkpoint_blend_clean_error_and_scene_intact` — `core/transactions.py:76-89`: corrupted
    `.blend` gives `internal_error` with traceback; collection is purged before the file is validated (the scene is
    restored by the surrounding transaction). Fix: guard `libraries.load`, raise `checkpoint_corrupt`, load first.
15. `test_corrupted_checkpoint_json_does_not_break_other_checkpoints` — `core/transactions.py:128`, `:140`: one
    invalid `*.json` in `checkpoints/` makes every restore fail; a non-object JSON also breaks listing. Fix: skip
    unreadable / non-dict files in both functions.

## Observations (not asserted as defects)
- `runtime.start_server` writes `mcp_config.json` with the token into the user-data home (by design); it is a second
  on-disk copy of the secret.
- `internal_error` results include a traceback with absolute local paths.
- Zero-user datablocks created before a rolled-back operation are removed by the rollback.
- `meshforge_list_capabilities` accepts a 100k-char category (returns count 0).

## NOT RUN
- Standalone `python tools/fuzz_mcp.py` against a live GUI Blender session — only its helpers were exercised.
- Cancellation of jobs already running under storm load — all 30 storm jobs were cancelled while queued
  (single running-job cancel is covered by `test_core.py`, not re-run here).
- Token file ACL at the real location (`%LOCALAPPDATA%\MeshForge`) — checked only under the test `MESHFORGE_HOME`
  in `%TEMP%`.
- UNC `godot_path` execution — only a local `.cmd` outside the roots was executed.
- Real Claude Code client, GUI (non-background) Blender with `bpy.app.timers` pump, full test suite regression.

## Latency (200 sequential calls each, keep-alive connection, last run)
| call | p50 ms | p95 ms | max ms |
|---|---|---|---|
| meshforge_ping (network thread) | 3.10 | 4.79 | 6.07 |
| meshforge_inspect_scene (main-thread round trip) | 3.29 | 5.65 | 6.64 |

Earlier runs: ping p50 2.48-2.54 / p95 3.33-3.5; inspect_scene p50 2.87-4.03 / p95 4.39-5.73.

## Test side effects
Tests leave temp dirs `p22_*` and the per-run `meshforge_test_*` home in `%TEMP%` (including files/dirs named
`CON`, `NUL.txt` created by the device-name defect tests).
