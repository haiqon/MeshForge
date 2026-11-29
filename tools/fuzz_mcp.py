"""Raw HTTP / MCP client helpers for negative testing (P22) + a small standalone fuzzer.

Used by tests/blender/test_security.py and test_stability.py (in-process server, main thread pumps).
Standalone:  python tools/fuzz_mcp.py --port 55470 --token-file <path> [--n 300] [--seed 1]
The token is read from a file / MESHFORGE_TOKEN and is never printed.
"""
from __future__ import annotations

import http.client
import json
import os
import random
import socket
import sys
import threading
import time
import traceback

WATCH = {"token": None, "leaks": [], "responses": 0}


def _watch(where: str, blob: bytes):
    WATCH["responses"] += 1
    tok = WATCH["token"]
    if tok and tok.encode() in blob:
        WATCH["leaks"].append(where)


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def raw_socket(port: int, data: bytes, timeout: float = 5.0, host: str = "127.0.0.1") -> bytes:
    """Send raw bytes, return everything received until close/timeout (b'' if nothing)."""
    s = socket.create_connection((host, port), timeout=timeout)
    out = b""
    try:
        s.sendall(data)
        while True:
            try:
                chunk = s.recv(65536)
            except (socket.timeout, ConnectionError):
                break
            if not chunk:
                break
            out += chunk
            if b"\r\n\r\n" in out:
                head, _, rest = out.partition(b"\r\n\r\n")
                cl = [l for l in head.split(b"\r\n") if l.lower().startswith(b"content-length:")]
                if cl and len(rest) >= int(cl[0].split(b":")[1]):
                    break
    finally:
        s.close()
    _watch("raw", out)
    return out


def status_of(raw: bytes):
    try:
        return int(raw.split(b" ", 2)[1])
    except (IndexError, ValueError):
        return None


def request(port: int, body, headers: dict | None = None, method: str = "POST", path: str = "/mcp",
            host: str | None = "default", timeout: float = 30.0, conn=None):
    """One HTTP request with full header control. host=None -> no Host header. Returns (status, bytes, headers)."""
    own = conn is None
    c = conn or http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        if host == "default":
            host = f"127.0.0.1:{port}"
        if host is not None:
            c.putheader("Host", host)
        hs = dict(headers or {})
        if body is not None and not any(k.lower() == "content-length" for k in hs):
            hs["Content-Length"] = str(len(body))
        for k, v in hs.items():
            c.putheader(k, v)
        c.endheaders(body if body else None)
        r = c.getresponse()
        data = r.read()
        _watch(f"{method} {path}", data + repr(r.getheaders()).encode())
        return r.status, data, {k.lower(): v for k, v in r.getheaders()}
    except (ConnectionError, http.client.HTTPException, socket.timeout, OSError) as e:
        return None, repr(e).encode(), {}
    finally:
        if own:
            c.close()


def hdrs(token=None, sid=None, ctype="application/json", **extra):
    h = {"Accept": "application/json, text/event-stream"}
    if ctype:
        h["Content-Type"] = ctype
    if token is not None:
        h["Authorization"] = f"Bearer {token}"
    if sid:
        h["Mcp-Session-Id"] = sid
    h.update(extra)
    return h


class ToolReply:
    def __init__(self, http, body):
        self.http = http
        self.raw = body
        self.rpc = None
        self.data = None
        self.is_error = None
        self.rpc_error = None
        try:
            self.rpc = json.loads(body) if body else None
        except ValueError:
            self.rpc = None
        if isinstance(self.rpc, dict):
            self.rpc_error = self.rpc.get("error")
            res = self.rpc.get("result")
            if isinstance(res, dict) and "content" in res:
                self.is_error = bool(res.get("isError"))
                try:
                    self.data = json.loads(res["content"][0]["text"])
                except (ValueError, LookupError, TypeError):
                    self.data = None

    @property
    def well_formed(self) -> bool:
        """HTTP 200 + JSON-RPC envelope with either a tool result (parseable text) or an error object."""
        if self.http != 200 or not isinstance(self.rpc, dict) or self.rpc.get("jsonrpc") != "2.0":
            return False
        return isinstance(self.rpc_error, dict) or (self.is_error is not None and self.data is not None)

    @property
    def rejected(self) -> bool:
        return bool(self.is_error) or isinstance(self.rpc_error, dict)

    def brief(self) -> str:
        return f"http={self.http} isError={self.is_error} rpc_error={self.rpc_error} data={str(self.data)[:200]}"


class Session:
    """Initialized MCP session on a keep-alive connection (one per thread)."""

    def __init__(self, port: int, token: str, timeout: float = 150.0):
        self.port, self.token = port, token
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        self._id = 0
        st, body, h = self._post({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                                  "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                             "clientInfo": {"name": "p22", "version": "0"}}}, sid=None)
        if st != 200 or "mcp-session-id" not in h:
            raise AssertionError(f"initialize failed: {st} {body[:200]!r}")
        self.sid = h["mcp-session-id"]
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid=self.sid)

    def _post(self, msg, sid):
        body = msg if isinstance(msg, bytes) else json.dumps(msg).encode("utf-8")
        st, data, h = request(self.port, body, hdrs(self.token, sid), conn=self.conn)
        if st is None:  # connection dropped: reopen for the next call
            self.conn.close()
        return st, data, h

    def rpc(self, method: str, params=None, raw: bytes | None = None):
        self._id += 1
        msg = raw if raw is not None else {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}}
        st, data, _ = self._post(msg, self.sid)
        r = ToolReply(st, data)
        r.expected_id = self._id
        return r

    def call(self, tool: str, args=None) -> ToolReply:
        return self.rpc("tools/call", {"name": tool, "arguments": {} if args is None else args})

    def tools(self) -> list:
        return self.rpc("tools/list").rpc["result"]["tools"]

    def ping_ok(self) -> bool:
        r = self.call("meshforge_ping")
        return bool(r.well_formed and r.data and r.data.get("status") == "ok")

    def close(self):
        self.conn.close()


def run_client(fn, pump, timeout: float = 90.0):
    """Run fn() in a client thread while the calling (main) thread pumps the dispatcher."""
    box = {}

    def w():
        try:
            box["r"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["e"], box["tb"] = e, traceback.format_exc()

    t = threading.Thread(target=w, daemon=True)
    t.start()
    end = time.time() + timeout
    while t.is_alive() and time.time() < end:
        pump(0.05)
        time.sleep(0.002)
    if t.is_alive():
        raise AssertionError(f"client thread still running after {timeout}s (deadlock or hang)")
    if "e" in box:
        if isinstance(box["e"], AssertionError):
            raise box["e"]
        raise AssertionError("client thread error:\n" + box["tb"][-1500:])
    return box.get("r")


# ----------------------------------------------------------------- garbage generators
def wrong_value(schema: dict):
    """A value that violates schema['type'] (None when the schema is untyped)."""
    t = schema.get("type")
    if t is None:
        return None
    types = set(t if isinstance(t, list) else [t])
    cands = [("string", "garbage"), ("object", {"a": 1}), ("array", [1]), ("boolean", True), ("integer", 12345)]
    for name, val in cands:
        if name in types or (name == "integer" and "number" in types):
            continue
        return val
    return None


def garbage_args(tool: dict) -> dict:
    """name -> args for one tool: extra key, wrong types, NaN/Infinity numbers, negative numbers, huge strings."""
    props = tool["inputSchema"].get("properties", {})
    out = {"extra_key": {"__garbage__": 1}}
    wt = {k: wrong_value(v) for k, v in props.items() if wrong_value(v) is not None}
    if wt:
        out["wrong_types"] = wt
    nums = [k for k, v in props.items() if v.get("type") in ("number", "integer")]
    if nums:
        out["nan"] = {k: float("nan") for k in nums}
        out["infinity"] = {k: float("inf") for k in nums}
    loose = {}
    for k, v in props.items():
        t = v.get("type")
        if t in ("number", "integer"):
            loose[k] = -10 ** 9
        elif t == "string":
            loose[k] = "A" * 100_000
        elif t == "array":
            loose[k] = [-10 ** 9] * 3
    if loose:
        out["negative_huge"] = loose
    return out


RAW_FRAMES = [
    b"", b"{", b"nul", b"[]", b"[1,2]", b"123", b'"x"', b"null", b"\xff\xfe\x00garbage", b'{"jsonrpc":"1.0","id":1,"method":"ping"}',
    b'{"jsonrpc":"2.0","id":1}', b'{"jsonrpc":"2.0","id":1,"method":5}', b'{"jsonrpc":"2.0","id":1,"method":"ping","params":[1]}',
    b'{"jsonrpc":"2.0","id":1,"method":"rm -rf /"}', b'{"jsonrpc":"2.0","id":{"a":1},"method":"tools/call","params":{"name":5}}',
    b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"meshforge_ping","arguments":[1]}}',
    b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"__import__(\'os\').system(\'x\')","arguments":{}}}',
]


def main(argv):  # standalone random fuzz against a live server
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=55470)
    ap.add_argument("--token-file")
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args(argv)
    tok = (open(a.token_file, encoding="utf-8").read().strip() if a.token_file else os.environ.get("MESHFORGE_TOKEN", ""))
    if not tok:
        print("no token (use --token-file or MESHFORGE_TOKEN)")
        return 2
    WATCH["token"] = tok
    rnd = random.Random(a.seed)
    s = Session(a.port, tok)
    tools = s.tools()
    bad = 0
    for i in range(a.n):
        if rnd.random() < 0.4:
            st, body, _ = request(a.port, rnd.choice(RAW_FRAMES) or b" ", hdrs(tok, s.sid))
            if st is None or st >= 500:
                bad += 1
                print("frame", i, st, body[:120])
        else:
            t = rnd.choice(tools)
            kind, args = rnd.choice(list(garbage_args(t).items()))
            r = s.call(t["name"], args)
            if not r.well_formed:
                bad += 1
                print("tool", t["name"], kind, r.brief())
    alive = s.ping_ok()
    print(f"FUZZ n={a.n} malformed_or_dropped={bad} alive_after={alive} token_leaks={len(WATCH['leaks'])}")
    return 0 if (alive and not bad and not WATCH["leaks"]) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
