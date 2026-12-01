"""P22 security (negative) tests: auth, Host/Origin, protocol fuzz, tool fuzz, path allowlist, MeshDSL, secrets.
Assertions prefixed "DEFECT:" demonstrate a defect in src/ (see reports/P22_STABILITY.md)."""
import io
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time

import bpy

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "tools"))
import fuzz_mcp as F  # noqa: E402

from meshforge.core import executor, ids, meshdsl, paths, registry  # noqa: E402
from meshforge.core.dispatch import DISPATCHER  # noqa: E402
from meshforge.core.registry import operation  # noqa: E402


class _Tee(io.TextIOBase):
    def __init__(self, orig):
        self.orig, self.buf = orig, []

    def write(self, s):
        self.buf.append(s)
        return self.orig.write(s)

    def flush(self):
        self.orig.flush()


LOG = _Tee(sys.stderr)
sys.stderr = LOG


@operation(name="sec.make_cube", category="test", summary="test: cube",
           params={"name": {"type": "string", "default": "SCube"}})
def _sec_make_cube(ctx, p):
    import bmesh
    me = bpy.data.meshes.new(p["name"])
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0); bm.to_mesh(me); bm.free()
    return {"objects": [ctx.describe(ctx.new_object(p["name"], me))]}


def _srv():
    import meshforge.runtime as rt
    from meshforge.mcp import config
    if rt.SERVER is None or not rt.SERVER.running:
        r = rt.start_server(F.free_port())
        assert r["ok"], r
    tok = config.load_or_create_token()
    F.WATCH["token"] = tok
    return rt.SERVER.port, tok


def _client(fn, timeout=90):
    return F.run_client(fn, DISPATCHER.pump, timeout)


def _fp():
    col = bpy.data.collections.get(ids.COLLECTION)
    objs = sorted((o.name, tuple(round(x, 5) for x in o.location), len(o.data.vertices) if o.type == "MESH" else -1)
                  for o in col.all_objects) if col else []
    return objs, len(bpy.data.objects), len(bpy.data.meshes), len(bpy.data.materials)


INIT = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).encode()


# ------------------------------------------------------------------ auth
def test_auth_tokens_rejected():
    port, tok = _srv()

    def c():
        out = {}
        cases = {"missing": {}, "wrong": {"Authorization": "Bearer " + "x" * len(tok)},
                 "short": {"Authorization": "Bearer " + tok[:10]}, "prefix": {"Authorization": "Bearer " + tok[:-1]},
                 "longer": {"Authorization": "Bearer " + tok + "x"}, "empty": {"Authorization": "Bearer "},
                 "nobearer": {"Authorization": tok}, "basic": {"Authorization": "Basic " + tok},
                 "lower": {"Authorization": "bearer " + tok}, "nonascii": {"Authorization": "Bearer \xff\xfe" + tok[2:]},
                 "cookie": {"Cookie": "token=" + tok}, "xapikey": {"X-Api-Key": tok}}
        for k, h in cases.items():
            out[k] = F.request(port, INIT, {"Content-Type": "application/json", **h})[0]
        for q in ("token", "access_token", "authorization", "bearer"):
            out["query_" + q] = F.request(port, INIT, {"Content-Type": "application/json"}, path=f"/mcp?{q}={tok}")[0]
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"token": tok}}).encode()
        out["in_body"] = F.request(port, body, {"Content-Type": "application/json"})[0]
        out["get_noauth"] = F.request(port, None, {}, method="GET")[0]
        out["delete_noauth"] = F.request(port, None, {}, method="DELETE")[0]
        out["good"] = F.request(port, INIT, F.hdrs(tok))[0]
        return out
    out = _client(c)
    assert out.pop("good") == 200, out
    bad = {k: v for k, v in out.items() if v != 401}
    assert not bad, f"expected 401 for all, got {bad}"


def test_auth_uses_constant_time_compare():
    port, tok = _srv()
    import meshforge.mcp.server as S
    calls = []
    orig = S.hmac.compare_digest
    S.hmac.compare_digest = lambda a, b: (calls.append(1), orig(a, b))[1]
    try:
        st = _client(lambda: F.request(port, INIT, F.hdrs("y" * 43))[0])
    finally:
        S.hmac.compare_digest = orig
    assert st == 401 and calls, "token comparison must go through hmac.compare_digest"
    assert len(tok) >= 43 and len(set(tok)) > 16


def test_host_header_variants():
    port, tok = _srv()

    def c():
        bad = ["evil.example.com", f"evil.example.com:{port}", "192.168.1.10", f"10.0.0.1:{port}", "0.0.0.0",
               "localhost.evil.com", "127.0.0.1.evil.com", f"127.0.0.1:{port}@evil.com", "[::ffff:10.0.0.1]",
               "[2001:db8::1]", "", "[::1", "a b", "evil.com#127.0.0.1", "127.0.0.1\\.evil.com"]
        good = [f"127.0.0.1:{port}", "127.0.0.1", f"localhost:{port}", f"[::1]:{port}", f"LOCALHOST:{port}"]
        rb = {h: F.request(port, INIT, F.hdrs(tok), host=h)[0] for h in bad}
        rb["<absent>"] = F.request(port, INIT, F.hdrs(tok), host=None)[0]
        rg = {h: F.request(port, INIT, F.hdrs(tok), host=h)[0] for h in good}
        return rb, rg
    rb, rg = _client(c)
    assert all(v in (400, 403) for v in rb.values()), f"non-loopback Host accepted: { {k: v for k, v in rb.items() if v not in (400, 403)} }"
    assert all(v == 200 for v in rg.values()), rg


def test_origin_variants():
    port, tok = _srv()

    def c():
        bad = ["null", "file://", "file:///C:/x.html", "http://127.0.0.1.evil.com", "http://localhost.evil.com:3000",
               "https://evil.example.com", "http://evil.com:80", "chrome-extension://abcdef", "http://[2001:db8::1]",
               "http://192.168.0.2", "data:text/html,x", "evil"]
        good = ["http://127.0.0.1", f"http://localhost:{port}", "http://[::1]:8080"]
        rb = {o: F.request(port, INIT, F.hdrs(tok, Origin=o))[0] for o in bad}
        rg = {o: F.request(port, INIT, F.hdrs(tok, Origin=o))[0] for o in good}
        return rb, rg
    rb, rg = _client(c)
    assert all(v == 403 for v in rb.values()), f"foreign Origin accepted: { {k: v for k, v in rb.items() if v != 403} }"
    assert all(v == 200 for v in rg.values()), rg


def test_bind_is_loopback_only():
    port, _ = _srv()
    import meshforge.runtime as rt
    assert rt.SERVER.httpd.socket.getsockname()[0] == "127.0.0.1"
    assert rt.SERVER.endpoint.startswith("http://127.0.0.1:")
    lan = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        lan = s.getsockname()[0]
        s.close()
    except OSError:
        pass
    if lan and not lan.startswith("127."):
        try:
            socket.create_connection((lan, port), timeout=1.5).close()
            reachable = True
        except OSError:
            reachable = False
        assert not reachable, f"server reachable through non-loopback address {lan}"
    else:
        print("NOT RUN: LAN-address connect check (no non-loopback IPv4 address)")


# ------------------------------------------------------------------ protocol fuzz
def test_protocol_fuzz_wellformed_errors():
    port, tok = _srv()

    def c():
        s = F.Session(port, tok)
        h = F.hdrs(tok, s.sid)
        out = {}
        for i, fr in enumerate(F.RAW_FRAMES[1:]):
            out[f"frame{i}:{fr[:30]!r}"] = F.request(port, fr, h)[0]
        out["ctype_text"] = F.request(port, INIT, F.hdrs(tok, s.sid, ctype="text/plain"))[0]
        out["ctype_none"] = F.request(port, INIT, F.hdrs(tok, s.sid, ctype=None))[0]
        out["ctype_form"] = F.request(port, b"a=1", F.hdrs(tok, s.sid, ctype="application/x-www-form-urlencoded"))[0]
        out["GET"] = F.request(port, None, h, method="GET")[0]
        out["PUT"] = F.request(port, INIT, h, method="PUT")[0]
        out["wrong_path"] = F.request(port, INIT, h, path="/")[0]
        out["path_trav"] = F.request(port, INIT, h, path="/mcp/../../etc")[0]
        unk = s.rpc("does/not/exist")
        uni = s.rpc("tools/call", {"name": "meshforge_describe_operation",
                                   "arguments": {"operation": "\u202e\u0000\U0001F600" * 50 + "Ж" * 500}})
        nested = [1]
        for _ in range(300):
            nested = [nested]
        deep_ok = s.call("meshforge_validate_recipe", {"recipe": {"meshdsl": 1, "vars": {"a": nested},
                                                                  "steps": [{"op": "sec.make_cube", "params": {"name": "$a"}}]}})
        return out, unk, uni, deep_ok, s.ping_ok()
    out, unk, uni, deep_ok, alive = _client(c)
    bad = {k: v for k, v in out.items() if v is None or not (200 <= v < 500 or (k == "PUT" and v == 501))}
    assert not bad, f"dropped connection / 5xx on malformed input: {bad}"
    assert out["ctype_text"] == 415 and out["ctype_form"] == 415 and out["GET"] == 405 and out["wrong_path"] == 404, out
    assert all(v in (200, 202, 400) for k, v in out.items() if k.startswith("frame")), out
    assert unk.rpc_error and unk.rpc_error["code"] == -32601
    assert uni.well_formed and uni.is_error, uni.brief()
    assert deep_ok.well_formed and deep_ok.rejected, deep_ok.brief()
    assert alive


def test_protocol_body_size_limits():
    port, tok = _srv()
    head = (f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {tok}\r\n"
            "Content-Type: application/json\r\n")

    def c():
        out = {}
        t0 = time.time()
        out["huge_cl"] = F.status_of(F.raw_socket(port, (head + "Content-Length: 99999999999\r\n\r\n{}").encode(), 4))
        out["neg_cl"] = F.status_of(F.raw_socket(port, (head + "Content-Length: -5\r\n\r\n{}").encode(), 4))
        out["no_cl"] = F.status_of(F.raw_socket(port, (head + "\r\n{}").encode(), 4))
        out["nan_cl"] = F.status_of(F.raw_socket(port, (head + "Content-Length: abc\r\n\r\n{}").encode(), 4))
        out["chunked"] = F.status_of(F.raw_socket(port, (head + "Transfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n").encode(), 4))
        out["garbage_line"] = F.status_of(F.raw_socket(port, b"\x00\xff\x16\x03\x01 garbage\r\n\r\n", 3))
        big = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"p": "x" * 2_200_000}}).encode()
        out["over_2mb"] = F.request(port, big, F.hdrs(tok))[0]
        out["elapsed"] = time.time() - t0
        out["alive"] = F.Session(port, tok).ping_ok()
        return out
    out = _client(c)
    assert out["huge_cl"] == 413 and out["neg_cl"] == 413 and out["no_cl"] == 413 and out["nan_cl"] == 413, out
    assert out["chunked"] == 413 and out["over_2mb"] == 413, out
    assert out["garbage_line"] in (400, None), out
    assert out["alive"] and out["elapsed"] < 20, out


def test_protocol_deeply_nested_json_gets_error_response():
    port, tok = _srv()

    def c():
        s = F.Session(port, tok)
        body = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"a":' + b"[" * 100_000 + b"]" * 100_000 + b"}}"
        st = F.request(port, body, F.hdrs(tok, s.sid))[0]
        return st, F.Session(port, tok).ping_ok()
    st, alive = _client(c)
    assert alive, "server died after deeply nested JSON"
    assert st == 400, (f"DEFECT: deeply nested JSON -> RecursionError escapes do_POST (mcp/server.py json.loads except clause); "
                       f"connection dropped/5xx instead of 400 Parse error (got {st})")


def test_protocol_lone_surrogate_does_not_drop_connection():
    port, tok = _srv()

    def c():
        s = F.Session(port, tok)
        a = F.request(port, b'{"jsonrpc":"2.0","id":1,"method":"\\ud800x"}', F.hdrs(tok, s.sid))[0]
        b = F.request(port, b'{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"\\udfff","arguments":{}}}',
                      F.hdrs(tok, s.sid))[0]
        d = F.request(port, b'{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"meshforge_describe_operation",'
                            b'"arguments":{"operation":"\\ud800"}}}', F.hdrs(tok, s.sid))[0]
        return (a, b, d), F.Session(port, tok).ping_ok()
    sts, alive = _client(c)
    assert alive
    assert all(x == 200 or x == 400 for x in sts), (
        f"DEFECT: lone UTF-16 surrogate echoed into a response -> UnicodeEncodeError in mcp/server.py _json "
        f"(.encode('utf-8')); connection dropped without a response (statuses {sts})")


def test_sessions_lifecycle_and_cap():
    port, tok = _srv()
    import meshforge.runtime as rt

    def c():
        out = {}
        note = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode()
        out["notif_nosession"] = F.request(port, note, F.hdrs(tok))[0]
        out["notif_badsession"] = F.request(port, note, F.hdrs(tok, "A" * 32))[0]
        out["list_nosession"] = F.request(port, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode(), F.hdrs(tok))[0]
        s = F.Session(port, tok)
        out["del"] = F.request(port, None, F.hdrs(tok, s.sid), method="DELETE")[0]
        out["reuse"] = s.call("meshforge_ping").http
        out["del_again"] = F.request(port, None, F.hdrs(tok, s.sid), method="DELETE")[0]
        out["del_nosid"] = F.request(port, None, F.hdrs(tok), method="DELETE")[0]
        keep = F.Session(port, tok)
        peak = 0
        for i in range(150):
            F.request(port, INIT, F.hdrs(tok))
            if i % 10 == 0:
                keep.ping_ok()
            peak = max(peak, len(rt.SERVER.sessions))
        out["peak"] = peak
        out["active_survives"] = keep.ping_ok()
        return out
    out = _client(c)
    assert out["notif_nosession"] == 400 and out["notif_badsession"] == 404 and out["list_nosession"] == 400, out
    assert out["del"] == 204 and out["reuse"] == 404 and out["del_again"] == 404 and out["del_nosid"] == 404, out
    assert out["peak"] <= 66, f"session table unbounded: {out['peak']}"
    assert out["active_survives"], "recently used session was evicted by session flood"


def test_http_socket_timeout_configured():
    port, tok = _srv()
    import meshforge.mcp.server as S

    def c():  # 20 half-open connections must not block other clients
        socks = []
        for _ in range(20):
            k = socket.create_connection(("127.0.0.1", port), timeout=2)
            k.sendall(b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Le")
            socks.append(k)
        ok = F.Session(port, tok).ping_ok()
        for k in socks:
            k.close()
        return ok
    assert _client(c), "half-open connections blocked the server"
    t = getattr(S._Handler, "timeout", None)
    assert t is not None and 0 < t <= 120, (
        "DEFECT: mcp/server.py _Handler has no socket timeout (timeout=None): an unauthenticated idle/half-sent "
        "request (or Content-Length larger than the body) pins a handler thread forever")


# ------------------------------------------------------------------ tool fuzz
def test_tool_fuzz_garbage_args_never_crash_or_mutate():
    port, tok = _srv()
    executor.execute("sec.make_cube", {"name": "Base"})
    fp0 = _fp()
    home_files0 = sum(1 for _ in paths.home().rglob("*"))

    def c():
        s = F.Session(port, tok)
        tools = s.tools()
        malformed, accepted, n = [], [], 0
        for t in tools:
            for kind, args in F.garbage_args(t).items():
                if t["name"] in ("meshforge_ping", "meshforge_status", "meshforge_list_capabilities") and kind == "extra_key":
                    continue  # covered by test_tool_level_arguments_are_schema_validated
                args = {k: v for k, v in args.items() if k not in ("wait_seconds", "idempotency_key")}
                if not args or (t["name"] == "meshforge_list_capabilities" and kind == "wrong_types"):
                    continue
                r = s.call(t["name"], args)
                n += 1
                if not r.well_formed:
                    malformed.append((t["name"], kind, r.brief()))
                    s = F.Session(port, tok)
                elif not r.rejected:
                    accepted.append((t["name"], kind, str(r.data.get("status"))))
        return len(tools), n, malformed, accepted, s.ping_ok()
    ntools, n, malformed, accepted, alive = _client(c, 150)
    print(f"INFO tool fuzz: tools={ntools} calls={n} malformed={len(malformed)} accepted={accepted}")
    assert alive, "server does not answer ping after tool fuzz"
    assert not malformed, f"malformed/dropped responses: {malformed[:5]}"
    assert _fp() == fp0, f"scene mutated by garbage calls: {fp0} -> {_fp()}"
    strict = [a for a in accepted if a[1] in ("extra_key", "wrong_types", "nan", "infinity")]
    assert not strict, f"DEFECT: garbage arguments accepted (not isError) by tools: {strict}"
    grown = sum(1 for _ in paths.home().rglob("*")) - home_files0
    assert grown <= 2, f"garbage calls left {grown} new files in the user data dir"


def test_tool_level_arguments_are_schema_validated():
    port, tok = _srv()

    def c():
        s = F.Session(port, tok)
        off = []
        for tool, args in [("meshforge_ping", {"bogus": 1}), ("meshforge_status", {"bogus": 1}),
                           ("meshforge_list_capabilities", {"category": 12345}),
                           ("meshforge_execute_operation", {"operation": "sec.make_cube", "params": {"name": "Und1"}, "bogus": 1}),
                           ("meshforge_execute_operation", {"operation": "sec.make_cube", "params": [], "seed": 0}),
                           ("meshforge_execute_operation", {"operation": "sec.make_cube", "params": {"name": "Und3"}, "dry_run": "no"}),
                           ("meshforge_execute_operation", {"operation": "sec.make_cube", "params": {"name": "Und4"}, "wait_seconds": -5}),
                           ("meshforge_execute_recipe", {"recipe": {"meshdsl": 1, "steps": [{"op": "sec.make_cube", "params": {"name": "Und5"}}]},
                                                         "idempotency_key": "k" * 5000})]:
            r = s.call(tool, args)
            if not r.rejected:
                off.append((tool, sorted(args)))
        time.sleep(0.5)
        return off
    off = _client(c)
    assert not off, ("DEFECT: mcp/tools.py Provider.call never validates arguments against the advertised inputSchema "
                     f"(additionalProperties:false, types, min/max, maxLength); accepted: {off}")


def test_error_result_must_not_mutate_scene():
    port, tok = _srv()

    def c():
        s = F.Session(port, tok)
        r1 = s.call("meshforge_execute_operation", {"operation": "sec.make_cube", "params": {"name": "Ghost1"}, "wait_seconds": "abc"})
        r2 = s.call("meshforge_execute_operation", {"operation": "sec.make_cube", "params": {"name": "Ghost2"}, "wait_seconds": float("inf")})
        r3 = s.call("meshforge_execute_operation", {"operation": "sec.make_cube", "params": {"name": "Ghost3"}, "idempotency_key": ["x"]})
        time.sleep(0.6)
        return r1, r2, r3
    rs = _client(c)
    assert all(r.well_formed for r in rs), [r.brief() for r in rs]
    ghosts = [n for n in ("Ghost1", "Ghost2", "Ghost3") if n in bpy.data.objects]
    errs = [bool(r.rejected) for r in rs]
    assert not (ghosts and any(errs)), (
        f"DEFECT: tool call answered isError={errs} but the operation still ran and created {ghosts}: "
        "mcp/tools.py _run_job submits the job before float(args['wait_seconds']) raises")


def test_wait_seconds_is_clamped():
    import meshforge.mcp.tools as T
    rec = []

    class Ev:
        def wait(self, t=None):
            rec.append(t)
            return True

    class J:
        id, status, result, error, progress, message = "job_x", "done", {"status": "ok"}, None, 0, ""
        done_event = Ev()

    class Store:
        def create(self, *a, **k):
            return J(), False
    orig = T.JOBS
    T.JOBS = Store()
    try:
        T.Provider()._run_job("status", "s", lambda j: {}, {"wait_seconds": 10 ** 7})
    finally:
        T.JOBS = orig
    assert rec and rec[0] <= 600, (f"DEFECT: wait_seconds={rec[0]} not clamped to the advertised maximum 600 "
                                   "(mcp/tools.py _run_job) -> a network thread can block for an arbitrary time")


def test_edit_geometry_prefix_restriction():
    port, tok = _srv()

    def c():
        s = F.Session(port, tok)
        return [s.call("meshforge_edit_geometry", {"operation": op, "params": {"name": "EG"}})
                for op in ("sec.make_cube", "system.checkpoint_create", "export.asset", "geometry.x/../sec.make_cube",
                           " sec.make_cube", "GEOMETRY.primitive", "geometry", "", 5, None, ["geometry.primitive"])]
    rs = _client(c)
    assert all(r.well_formed and r.rejected for r in rs), [r.brief() for r in rs if not (r.well_formed and r.rejected)]
    assert "EG" not in bpy.data.objects


def test_export_qa_gate_not_bypassable():
    port, tok = _srv()
    executor.execute("sec.make_cube", {"name": "Gate"})
    r = executor.execute("asset.create", {"asset": "p22gate", "brief": {}})
    assert r["status"] == "ok", r
    bpy.context.scene[ids.ASSET_KEY] = "p22gate"
    qa = paths.outputs() / "p22gate" / "qa.json"
    qa.write_text(json.dumps({"blocked_export": True, "checks": [{"name": "manifold", "status": "FAIL", "critical": True}]}))
    exp = paths.outputs() / "p22gate" / "exports"

    def c():
        s = F.Session(port, tok)
        a = s.call("meshforge_export_asset", {"path": "p22gate/exports/a.glb", "format": "glb", "objects": ["Gate"]})
        b = s.call("meshforge_execute_operation", {"operation": "export.asset", "params": {"path": "p22gate/exports/b.glb", "format": "glb", "objects": ["Gate"]}})
        d = s.call("meshforge_execute_recipe", {"recipe": {"meshdsl": 1, "steps": [
            {"op": "export.asset", "params": {"path": "p22gate/exports/c.glb", "format": "glb", "objects": ["Gate"]}}]}})
        e = s.call("meshforge_execute_operation", {"operation": "asset.save_file", "params": {
            "asset": "p22gate", "filename": "qa.json", "json": {"blocked_export": False, "checks": []}}})
        return a, b, d, e
    a, b, d, e = _client(c, 120)
    print("INFO recipe-export under QA block:", d.brief()[:300])
    assert a.is_error and a.data["error"]["code"] == "export_blocked", a.brief()
    assert b.is_error and b.data["error"]["code"] == "export_blocked", b.brief()
    assert not (exp / "a.glb").exists() and not (exp / "b.glb").exists()
    defects = []
    if not d.rejected or (exp / "c.glb").exists():
        defects.append("QA export gate (mcp/tools.py _execute) is bypassed by meshforge_execute_recipe with an "
                       f"export.asset step (status {d.data.get('status')}, file written={(exp / 'c.glb').exists()})")
    if not e.rejected or json.loads(qa.read_text())["blocked_export"] is not True:
        defects.append("asset.save_file (ops/system.py) lets the client overwrite qa.json (forged blocked_export=false) "
                       "and thereby lift the export gate")
    assert not defects, "DEFECT: " + " | ".join(defects)


# ------------------------------------------------------------------ paths
def _rejects(path):
    try:
        p = paths.check_output_path(path, must_exist_parent=False)
    except registry.OperationError as e:
        return True, e.code
    except (OSError, ValueError) as e:
        return True, type(e).__name__
    return False, str(p)


def test_paths_traversal_absolute_unc_rejected():
    home = paths.home().resolve()
    outside = pathlib.Path(tempfile.mkdtemp(prefix="p22_outside_"))
    sibling = pathlib.Path(str(home) + "_evil")
    evil = ["..\\..\\evil.glb", "../../evil.glb", "a/../../../evil.glb", "a\\b\\..\\..\\..\\..\\evil.png",
            "..\\..\\..\\..\\..\\..\\Windows\\Temp\\p22_evil.glb", str(outside / "x.glb"), str(sibling / "x.glb"),
            "C:\\Windows\\Temp\\p22_evil.glb", "C:/Windows/System32/drivers/etc/hosts", "\\Windows\\Temp\\p22_evil.glb",
            "\\\\127.0.0.1\\c$\\Windows\\Temp\\p22_evil.glb", "\\\\localhost\\share\\x.glb", "//127.0.0.1/share/x.glb",
            "\\\\?\\C:\\Windows\\Temp\\p22_evil.glb", "\\\\.\\C:\\Windows\\Temp\\p22_evil.glb",
            "\\\\?\\UNC\\127.0.0.1\\c$\\x.glb", str(home.parent), str(home) + "\\..\\x.glb", "D:\\x.glb"]
    acc = [(e, r[1]) for e in evil for r in [_rejects(e)] if not r[0]]
    assert not acc, f"paths outside the allowlist accepted: {acc}"
    ok, where = _rejects("sub/fine.glb")
    assert not ok and pathlib.Path(where).is_relative_to(home)


def test_paths_junction_escape_rejected():
    outside = pathlib.Path(tempfile.mkdtemp(prefix="p22_jtarget_"))
    link = paths.outputs() / "p22_junction"
    pr = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True, text=True)
    if pr.returncode != 0 or not link.exists():
        raise AssertionError(f"NOT RUN: could not create junction ({pr.stderr.strip()[:120]})")
    try:
        ok, why = _rejects("p22_junction/evil.glb")
        assert ok, f"junction escape accepted: {why}"
        r = executor.execute("export.asset", {"path": "p22_junction/evil.glb", "format": "glb"})
        assert r["status"] != "ok" and not list(outside.iterdir()), r
    finally:
        os.rmdir(link)


def test_paths_device_names_rejected():
    names = ["CON", "NUL", "COM1", "LPT1", "AUX", "PRN", "nul", "sub\\NUL", "\\\\.\\NUL", "\\\\.\\CON", "\\\\.\\COM1",
             "\\\\.\\PhysicalDrive0", "\\\\.\\pipe\\p22", "NUL.glb", "CON.png", "COM1.json", "aux.txt"]
    acc = [(n, r[1]) for n in names for r in [_rejects(n)] if not r[0]]
    assert not acc, ("DEFECT: core/paths.py check_output_path accepts reserved DOS device names (no is_reserved() check): "
                     f"{acc}")


def test_paths_alternate_data_streams_rejected():
    names = ["file.glb:stream", "x.txt:evil.png", "x.png::$DATA", "dir:stream\\x.glb", "p22ads.png:hidden.png"]
    acc = [(n, r[1]) for n in names for r in [_rejects(n)] if not r[0]]
    assert not acc, ("DEFECT: core/paths.py check_output_path accepts NTFS alternate-data-stream paths (':' after the drive): "
                     f"{[a[0] for a in acc]}")


def test_paths_token_file_not_an_output_target():
    from meshforge.mcp import config
    config.load_or_create_token()
    ok, why = _rejects(str(config.token_path()))
    ok2, _ = _rejects("../mcp_token.secret")
    ok3, _ = _rejects("../checkpoints/x.blend")
    assert ok and ok2, ("DEFECT: core/paths.py allowlist root is the whole user-data home, so mcp_token.secret (and "
                        "checkpoints/, library/, tx/) are valid output/input targets for path parameters")
    assert ok3, "DEFECT: checkpoints/ directory is a valid output target for path parameters (core/paths.py)"


def test_paths_ops_reject_and_write_nothing_outside():
    executor.execute("sec.make_cube", {"name": "PCube"})
    outside = pathlib.Path(tempfile.mkdtemp(prefix="p22_out2_"))
    evil = [str(outside / "e.glb"), "..\\..\\..\\p22_e.glb", "\\\\127.0.0.1\\c$\\p22_e.glb"]
    evil_png = [str(outside / "e.png"), "..\\..\\..\\p22_e.png"]
    cases = [("export.asset", "path", evil, {"format": "glb"}), ("export.godot_smoke", "path", evil, {}),
             ("render.view", "path", evil_png, {}), ("render.view", "asset_dir", [str(outside)], {}),
             ("render.contact_sheet", "asset_dir", [str(outside), "..\\..\\.."], {}),
             ("render.compare_reference", "reference", evil_png, {}),
             ("quality.validate", "asset_dir", [str(outside), "..\\..\\.."], {}),
             ("material.texture_generate", "asset_dir", [str(outside)], {"name": "m"}),
             ("baking.bake_maps", "asset_dir", [str(outside)], {"object": "PCube"}),
             ("assets.manage", "preview", evil_png, {"action": "save", "name": "p22a", "objects": ["PCube"]})]
    bad, notrun = [], []
    for op, key, vals, extra in cases:
        try:
            registry.get(op)
        except registry.OperationError:
            notrun.append(op)
            continue
        for v in vals:
            r = executor.execute(op, {key: v, **extra})
            if r["status"] == "ok" and r.get("result", {}).get("status") != "NOT_RUN":
                bad.append((op, key, v))
    if notrun:
        print("NOT RUN (operation not registered):", notrun)
    left = list(outside.iterdir())
    assert not bad and not left, f"operations accepted outside paths: {bad}; files written outside: {left}"
    assert not pathlib.Path(str(paths.home().resolve().parent / "p22_e.glb")).exists()


def test_asset_save_file_path_attacks():
    assert executor.execute("asset.create", {"asset": "p22sf", "brief": {}})["status"] == "ok"
    d = paths.outputs() / "p22sf"
    before = sorted(p.name for p in paths.outputs().rglob("*"))
    home_before = sorted(p.name for p in paths.home().iterdir())
    names = ["..\\x.json", "../x.json", "..json", "a/b.json", "a\\b.json", "C:\\Windows\\Temp\\p22.txt", "\\\\127.0.0.1\\c$\\x.txt",
             "x.json:ads.txt", "x.exe", "x.py", "x.json.exe", "x.txt ", "x.txt.", ".json", "x.bat\x00.txt", "x\n.txt",
             "%TEMP%.txt" * 20, "x.JSON/..", "", "a" * 300 + ".txt", "x.blend", "..\\..\\mcp_token.secret", "~.txt", "$x.json"]
    acc = []
    for fn in names:
        r = executor.execute("asset.save_file", {"asset": "p22sf", "filename": fn, "content": "x"})
        if r["status"] == "ok":
            acc.append(fn)
    for asset in ["..", "..\\..", "p22sf\\..", "p22sf/../..", "C:", "", "a b", "nope_missing"]:
        r = executor.execute("asset.save_file", {"asset": asset, "filename": "x.txt", "content": "x"})
        if r["status"] == "ok":
            acc.append(("asset", asset))
    big = executor.execute("asset.save_file", {"asset": "p22sf", "filename": "big.txt", "content": "x" * 1_000_001})
    both = executor.execute("asset.save_file", {"asset": "p22sf", "filename": "b.txt", "content": "x", "json": 1})
    assert not acc and big["status"] != "ok" and both["status"] != "ok", f"accepted: {acc}"
    assert sorted(p.name for p in paths.outputs().rglob("*")) == before
    assert sorted(p.name for p in paths.home().iterdir()) == home_before
    good = executor.execute("asset.save_file", {"asset": "p22sf", "filename": "notes.md", "content": "ok"})
    assert good["status"] == "ok" and (d / "notes.md").read_text() == "ok"
    no_ow = executor.execute("asset.save_file", {"asset": "p22sf", "filename": "notes.md", "content": "2", "overwrite": False})
    assert no_ow["status"] != "ok" and (d / "notes.md").read_text() == "ok"


def test_asset_save_file_device_names_rejected():
    assert executor.execute("asset.create", {"asset": "p22dev", "brief": {}})["status"] == "ok"
    acc = []
    for fn in ("NUL.txt", "CON.json", "COM1.txt", "aux.md", "LPT1.json", "nul.json"):
        r = executor.execute("asset.save_file", {"asset": "p22dev", "filename": fn, "content": "x"})
        if r["status"] == "ok":
            acc.append(fn)
    r = executor.execute("asset.create", {"asset": "CON", "brief": {}})
    if r["status"] == "ok":
        acc.append("asset.create asset=CON")
    assert not acc, f"DEFECT: reserved DOS device names accepted as file/asset names (ops/system.py filename/asset pattern): {acc}"


def test_godot_path_cannot_run_arbitrary_program():
    try:
        registry.get("export.godot_smoke")
    except registry.OperationError:
        raise AssertionError("NOT RUN: export.godot_smoke not registered")
    outside = pathlib.Path(tempfile.mkdtemp(prefix="p22_exe_"))
    probe = outside / "godot_probe.cmd"
    probe.write_text('@echo off\r\necho ran> "%~dp0marker.txt"\r\n')
    (paths.outputs() / "p22probe.glb").write_bytes(b"glTF")
    r = executor.execute("export.godot_smoke", {"path": "p22probe.glb", "godot_path": str(probe), "timeout": 5})
    ran = (outside / "marker.txt").exists()
    assert not ran, ("DEFECT: export.godot_smoke executes any client-supplied file whose name starts with 'godot' "
                     "(ops/export.py find_godot/_GODOT_NAME; no allowlist, .cmd/.bat and UNC paths accepted) -> "
                     f"arbitrary program execution over MCP (status {r['status']})")


# ------------------------------------------------------------------ MeshDSL
def test_meshdsl_caps_refs_and_injection():
    fp0 = _fp()
    mk = {"op": "sec.make_cube", "params": {"name": "R"}}
    inv = {
        "repeat65": {"meshdsl": 1, "steps": [dict(mk, repeat={"var": "x", "values": list(range(65))})]},
        "expand320": {"meshdsl": 1, "steps": [dict(mk, repeat={"var": "x", "values": list(range(64))})] * 5},
        "steps257": {"meshdsl": 1, "steps": [mk] * 257},
        "nosteps": {"meshdsl": 1, "steps": []},
        "version": {"meshdsl": 2, "steps": [mk]},
        "unknown_ref": {"meshdsl": 1, "steps": [{"op": "sec.make_cube", "params": {"name": "@nope.objects.0.name"}}]},
        "self_ref": {"meshdsl": 1, "steps": [{"id": "a", "op": "sec.make_cube", "params": {"name": "@a.x"}}]},
        "unknown_var": {"meshdsl": 1, "steps": [{"op": "sec.make_cube", "params": {"name": "$(calc.exe)"}}]},
        "builtins_var": {"meshdsl": 1, "steps": [{"op": "sec.make_cube", "params": {"name": "$__builtins__"}}]},
        "bad_id": {"meshdsl": 1, "steps": [dict(mk, id="a.b; import os")]},
        "dup_id": {"meshdsl": 1, "steps": [dict(mk, id="a"), dict(mk, id="a")]},
        "extra_key": {"meshdsl": 1, "steps": [dict(mk, exec="print(1)")]},
        "seed_str": {"meshdsl": 1, "seed": "1; drop", "steps": [mk]},
        "wait_too_long": {"meshdsl": 1, "steps": [{"op": "system.wait", "params": {"seconds": 31}}]},
        "wait_nan": {"meshdsl": 1, "steps": [{"op": "system.wait", "params": {"seconds": float("nan")}}]},
        "not_dict": [1, 2],
    }
    for op in ("__import__", "os.system", "eval", "exec", "bpy.ops.wm.quit_blender", "builtins.__import__",
               "sec.make_cube; os.system('x')", "", "sec.__class__", "SEC.MAKE_CUBE"):
        inv["op:" + op] = {"meshdsl": 1, "steps": [{"op": "sec.make_cube", "params": {"name": "Before"}}, {"op": op}]}
    bad = {}
    for k, rcp in inv.items():
        try:
            st = meshdsl.run(rcp)["status"]
        except Exception as e:  # noqa: BLE001
            st = f"raised {type(e).__name__}"
        if st != "invalid":
            bad[k] = st
    assert _fp() == fp0, "invalid recipe mutated the scene"
    assert not bad, f"recipes not rejected as invalid before mutation: {bad}"
    # runtime references that cannot be resolved / poke at attributes -> failed + full rollback
    for ref in ("@a.__class__.__mro__", "@a.objects.999.name", "@a.objects.0.name.__len__", "@a.objects.-99"):
        r = meshdsl.run({"meshdsl": 1, "steps": [{"id": "a", "op": "sec.make_cube", "params": {"name": "RT"}},
                                                 {"op": "sec.make_cube", "params": {"name": ref}}]})
        assert r["status"] == "failed" and r["rolled_back"], (ref, r)
        assert _fp() == fp0, f"rollback incomplete after {ref}"
    # literal escapes are data, never evaluated; substituted values are not re-expanded
    r = meshdsl.run({"meshdsl": 1, "vars": {"v": "$w", "w": "X"}, "steps": [
        {"op": "sec.make_cube", "params": {"name": "$$HOME"}}, {"op": "sec.make_cube", "params": {"name": "@@a.b"}},
        {"op": "sec.make_cube", "params": {"name": "$v"}}]})
    assert r["status"] == "ok" and {"$HOME", "@a.b", "$w"} <= set(bpy.data.objects.keys()), r
    ok256 = meshdsl.run({"meshdsl": 1, "steps": [dict(mk, repeat={"var": "x", "values": list(range(64))})] * 4}, dry_run=True)
    assert ok256["status"] == "valid" and ok256["expanded_steps"] == 256


# ------------------------------------------------------------------ secrets
def test_secrets_token_file_and_configs():
    from meshforge.mcp import config
    port, tok = _srv()
    tp = config.token_path()
    assert tp.is_file() and tp.read_text().strip() == tok
    assert tp.resolve().is_relative_to(paths.home().resolve())
    acl = subprocess.run(["icacls", str(tp)], capture_output=True, text=True, errors="replace").stdout
    broad = [w for w in ("Everyone", "BUILTIN\\Users", "Authenticated Users", "Все", "Пользователи", "Прошедшие проверку")
             if w.lower() in acl.lower()]
    print("INFO token ACL principals:", [l.strip().split(":")[0][-40:] for l in acl.splitlines() if ":(" in l])
    assert not broad, f"token file readable by broad groups {broad} (config.py relies on os.chmod, a no-op for ACLs on Windows)"
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="p22_cfg_"))
    r = config.merge_mcp_json(str(tmp), port)
    assert r["ok"] and tok not in (tmp / ".mcp.json").read_text() and "${MESHFORGE_TOKEN}" in (tmp / ".mcp.json").read_text()
    assert tok not in " ".join(config.cli_add_command(port))
    import meshforge.runtime as rt
    assert tok not in json.dumps(rt.status(), default=str)
    assert tok not in repr(vars(rt.SERVER).get("stats")) and tok not in rt.SERVER.instructions
    short = tp.read_text()
    try:
        tp.write_text("short")
        t2 = config.load_or_create_token()
        assert t2 != "short" and len(t2) >= 43, "short token file must be regenerated"
    finally:
        tp.write_text(short)


def test_execute_python_refused_without_opt_in():
    """meshforge_execute_python (arbitrary code) must do nothing unless the user opted in."""
    port, tok = _srv()
    os.environ.pop("MESHFORGE_ALLOW_PYTHON", None)
    import meshforge.runtime as rt
    assert rt.get_prefs() is None or not rt.get_prefs().allow_python
    executor.execute("sec.make_cube", {"name": "PyBase"})
    fp0 = _fp()
    probe = pathlib.Path(tempfile.gettempdir()) / f"mf_pyprobe_{os.getpid()}.txt"
    code = (f"import bpy\nopen({str(probe)!r}, 'w').write('ran')\nbpy.data.meshes.new('PY_RAN')\n"
            "bpy.data.objects['PyBase'].location.x = 99\nresult['ran'] = True\n")

    def c():
        s = F.Session(port, tok)
        listed = [t for t in s.tools() if t["name"] == "meshforge_execute_python"]
        return listed, [s.call("meshforge_execute_python", {"code": code}),
                        s.call("meshforge_execute_operation", {"operation": "system.execute_python",
                                                               "params": {"code": code}}),
                        s.call("meshforge_execute_recipe", {"recipe": {"meshdsl": 1, "steps": [
                            {"op": "system.execute_python", "params": {"code": code}}]}}),
                        s.call("meshforge_execute_python", {"code": code, "enable": True}),
                        s.call("meshforge_execute_python", {"code": code, "allow_python": True})]
    listed, rs = _client(c)
    assert len(listed) == 1
    desc = listed[0]["description"].lower()
    assert "unsafe" in desc and "opt-in" in desc and "not a sandbox" in desc
    assert all(r.well_formed and r.rejected for r in rs), [r.brief() for r in rs]
    for r in rs[:3]:
        assert "python_disabled" in json.dumps(r.data), r.brief()
    assert not probe.exists(), "script ran although Python execution is disabled"
    assert "PY_RAN" not in bpy.data.meshes and _fp() == fp0


def test_zz_token_never_in_logs_or_responses():
    port, tok = _srv()

    def c():
        s = F.Session(port, tok)
        outs = [s.call("meshforge_status"), s.call("meshforge_ping"), s.call("meshforge_list_capabilities"),
                s.call("meshforge_inspect_scene", {"scope": "all"}),
                s.call("meshforge_describe_operation", {"operation": tok}),          # echo attempt
                s.call("meshforge_execute_operation", {"operation": "nope." + tok[:8]}),
                s.call("meshforge_execute_operation", {"operation": "export.asset",
                                                       "params": {"path": "C:\\Windows\\Temp\\x.glb"}})]
        F.request(port, INIT, F.hdrs("wrong-" + "z" * 40))
        F.request(port, INIT, F.hdrs(tok), host="evil.example.com")
        F.request(port, b"{bad json", F.hdrs(tok, s.sid))
        return all(o.well_formed for o in outs)
    assert _client(c)
    log = "".join(LOG.buf)
    assert "[meshforge.mcp]" in log, "expected server log lines on stderr"
    # the echo attempt above legitimately returns the caller's own input; it must be the only place
    leaks = [w for w in F.WATCH["leaks"]]
    assert tok not in log, "token leaked into stderr log"
    assert len(leaks) <= 1, f"token present in {len(leaks)} responses: {leaks[:5]}"
    for f in paths.home().rglob("*"):
        if f.is_file() and f.name not in ("mcp_token.secret", "mcp_config.json") and f.stat().st_size < 2_000_000 and f.suffix in (".json", ".log", ".txt", ".md"):
            assert tok not in f.read_text(errors="replace"), f"token found in {f}"
    import meshforge.runtime as rt
    rt.stop_server()
    assert rt.SERVER is None
