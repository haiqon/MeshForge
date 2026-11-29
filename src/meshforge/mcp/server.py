# SPDX-License-Identifier: GPL-3.0-or-later
"""Loopback-only MCP server, Streamable HTTP transport (JSON responses), stdlib only.

Security: binds 127.0.0.1 only; bearer token (constant-time compare); Host and
Origin header checks (DNS-rebinding defence); request size limit; session ids;
no bpy access on network threads (tools are dispatched to the main thread by the
tool provider). Tokens are never logged.
"""
from __future__ import annotations

import base64
import hmac
import json
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import urlsplit

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
MCP_PATH = "/mcp"
MAX_REQUEST_BYTES = 2 * 1024 * 1024
SERVER_INFO = {"name": "meshforge", "version": "0.1.0"}
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}


class ToolResult:
    def __init__(self, data: Any, images: list[tuple[bytes, str]] | None = None, is_error: bool = False):
        self.data = data
        self.images = images or []
        self.is_error = is_error


ToolProvider = Any  # object with list_tools() -> list[dict] and call(name, args, session_id) -> ToolResult


def log(msg: str):
    # stderr only; never include tokens
    print(f"[meshforge.mcp] {msg}", file=sys.stderr, flush=True)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, addr, owner):
        super().__init__(addr, _Handler)
        self.owner = owner


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30  # idle / half-sent requests cannot pin a handler thread forever
    server_version = "MeshForgeMCP/0.1"

    @property
    def owner(self) -> "MCPServer":
        return self.server.owner

    def log_message(self, fmt, *args):  # silence default logging (could include paths)
        return

    # --- helpers
    def _send(self, code: int, body: bytes = b"", ctype: str = "application/json", headers: dict | None = None):
        self.send_response(code)
        if body:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, code: int, obj: Any, headers: dict | None = None):
        self._send(code, json.dumps(obj, ensure_ascii=True).encode("ascii"), headers=headers)

    def _rpc_result(self, rid, result, headers=None):
        self._json(200, {"jsonrpc": "2.0", "id": rid, "result": result}, headers)

    def _rpc_error(self, rid, code, message, data=None, http=200):
        err = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        self._json(http, {"jsonrpc": "2.0", "id": rid, "error": err})

    def _guard(self) -> bool:
        if urlsplit(self.path).path != MCP_PATH:
            self._json(404, {"error": "not found"})
            return False
        try:
            host = urlsplit("//" + (self.headers.get("Host") or "")).hostname or ""
        except ValueError:
            host = ""
        if host not in ALLOWED_HOSTS:
            self._json(403, {"error": "invalid Host header"})
            return False
        origin = self.headers.get("Origin")
        if origin:
            oh = urlsplit(origin).hostname or ""
            if oh not in {"127.0.0.1", "localhost", "::1"}:
                self._json(403, {"error": "origin not allowed"})
                return False
        if not self.owner.is_authorized(self.headers.get("Authorization", "")):
            self.owner.stats["unauthorized"] += 1
            self._json(401, {"error": "unauthorized"}, {"WWW-Authenticate": 'Bearer realm="meshforge"'})
            return False
        return True

    # --- verbs
    def do_GET(self):
        if self._guard():
            self._send(405, headers={"Allow": "POST, DELETE"})

    def do_DELETE(self):
        if not self._guard():
            return
        sid = self.headers.get("Mcp-Session-Id", "")
        if sid and self.owner.sessions.pop(sid, None) is not None:
            self._send(204)
        else:
            self._json(404, {"error": "unknown session"})

    def do_POST(self):
        if not self._guard():
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._json(415, {"error": "Content-Type must be application/json"})
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = -1
        if n <= 0 or n > MAX_REQUEST_BYTES:
            self.close_connection = True
            if 0 < n <= 8 * MAX_REQUEST_BYTES:  # drain so the client can read the 413
                left = n
                while left > 0:
                    chunk = self.rfile.read(min(65536, left))
                    if not chunk:
                        break
                    left -= len(chunk)
            self._json(413, {"error": "invalid body size"}, {"Connection": "close"})
            return
        try:
            msg = json.loads(self.rfile.read(n).decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            self._rpc_error(None, -32700, "Parse error", http=400)
            return
        if isinstance(msg, list):
            self._rpc_error(None, -32600, "Batching is not supported", http=400)
            return
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            self._rpc_error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request", http=400)
            return
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}
        if method is None:  # a response from the client; we never send requests
            self._send(202)
            return
        if not isinstance(method, str) or not isinstance(params, dict):
            self._rpc_error(rid, -32600, "Invalid Request", http=400)
            return
        self.owner.stats["requests"] += 1
        if method == "initialize":
            ver = str(params.get("protocolVersion") or "")
            use = ver if ver in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
            sid = self.owner.new_session(use)
            self._rpc_result(rid, {"protocolVersion": use,
                                   "capabilities": {"tools": {"listChanged": False}},
                                   "serverInfo": SERVER_INFO,
                                   "instructions": self.owner.instructions},
                             {"Mcp-Session-Id": sid})
            return
        sid = self.headers.get("Mcp-Session-Id", "")
        sess = self.owner.sessions.get(sid)
        if sess is None:
            self._json(404 if sid else 400, {"error": "unknown or missing Mcp-Session-Id"})
            return
        sess["last"] = time.time()
        if method.startswith("notifications/"):
            if method == "notifications/initialized":
                sess["initialized"] = True
            self._send(202)
            return
        if method == "ping":
            self._rpc_result(rid, {})
        elif method == "tools/list":
            self._rpc_result(rid, {"tools": self.owner.provider.list_tools()})
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if not isinstance(name, str) or not isinstance(args, dict):
                self._rpc_error(rid, -32602, "Invalid params: name (string) and arguments (object) required")
                return
            known = {t["name"] for t in self.owner.provider.list_tools()}
            if name not in known:
                self._rpc_error(rid, -32602, f"Unknown tool: {name}")
                return
            try:
                res = self.owner.provider.call(name, args, sid)
            except Exception as e:  # provider bug -> tool error, never crash the server
                log(f"tool {name} raised {type(e).__name__}")
                res = ToolResult({"status": "failed", "error": {"code": "internal_error",
                                                                 "message": f"{type(e).__name__}: {e}"}}, is_error=True)
            st = res.data.get("status") if isinstance(res.data, dict) else None
            log(f"tools/call {name} session={sid[:6]} status={st} isError={bool(res.is_error)} images={len(res.images)}")
            content = [{"type": "text", "text": json.dumps(res.data, ensure_ascii=True, indent=1, default=str)}]
            for data, mime in res.images:
                content.append({"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": mime})
            self._rpc_result(rid, {"content": content, "isError": bool(res.is_error)})
        elif method in ("resources/list", "prompts/list"):
            self._rpc_result(rid, {method.split("/")[0]: []})
        else:
            self._rpc_error(rid, -32601, f"Method not found: {method}")


class MCPServer:
    def __init__(self, provider: ToolProvider, token: str, instructions: str = ""):
        self.provider = provider
        self._token = token
        self.instructions = instructions
        self.sessions: dict[str, dict] = {}
        self.httpd: _Server | None = None
        self.thread: threading.Thread | None = None
        self.port = 0
        self.started_at = 0.0
        self.stats = {"requests": 0, "unauthorized": 0}

    @staticmethod
    def generate_token() -> str:
        return secrets.token_urlsafe(32)

    def is_authorized(self, header: str) -> bool:
        prefix = "Bearer "
        tok = header[len(prefix):] if header.startswith(prefix) else ""
        return bool(self._token) and hmac.compare_digest(tok.encode(), self._token.encode())

    def new_session(self, version: str) -> str:
        if len(self.sessions) > 64:  # drop oldest idle sessions
            for k in sorted(self.sessions, key=lambda k: self.sessions[k]["last"])[:16]:
                self.sessions.pop(k, None)
        sid = secrets.token_urlsafe(24)
        self.sessions[sid] = {"version": version, "initialized": False, "last": time.time()}
        return sid

    @property
    def running(self) -> bool:
        return self.httpd is not None

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self.port}{MCP_PATH}"

    def start(self, port: int = 55470) -> int:
        if self.httpd is not None:
            return self.port
        last = None
        for p in [port] + list(range(port + 1, port + 10)):
            try:
                self.httpd = _Server(("127.0.0.1", p), self)
                self.port = p
                break
            except OSError as e:
                last = e
        if self.httpd is None:
            raise OSError(f"cannot bind MCP server near port {port}: {last}")
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.2},
                                       name="meshforge-mcp", daemon=True)
        self.thread.start()
        self.started_at = time.time()
        log(f"listening on {self.endpoint}")
        return self.port

    def stop(self):
        if self.httpd is None:
            return
        self.httpd.shutdown()
        self.httpd.server_close()
        self.httpd = None
        self.sessions.clear()
        log("stopped")
