"""Minimal MCP Streamable-HTTP client (stdlib) for connection tests and scripted E2E.
Usage: python tools/mcp_client.py <mcp_config.json> [tool_name json_args]...
Prints each JSON-RPC exchange summary; exit 1 on any protocol error."""
import json, sys, urllib.request, urllib.error

class Client:
    def __init__(self, url, headers):
        self.url, self.h, self.sid, self.n = url, dict(headers), None, 0
    def _post(self, body):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **self.h}
        if self.sid: h["Mcp-Session-Id"] = self.sid; h["MCP-Protocol-Version"] = self.ver
        req = urllib.request.Request(self.url, json.dumps(body).encode(), h, method="POST")
        with urllib.request.urlopen(req, timeout=600) as r:
            raw = r.read(); sid = r.headers.get("Mcp-Session-Id")
            return (json.loads(raw) if raw else None), sid
    def rpc(self, method, params=None):
        self.n += 1
        resp, _ = self._post({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        if "error" in resp: raise RuntimeError(resp["error"])
        return resp["result"]
    def initialize(self):
        resp, sid = self._post({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "meshforge-test", "version": "1"}}})
        self.sid, self.ver = sid, resp["result"]["protocolVersion"]
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return resp["result"]
    def call(self, name, args=None):
        r = self.rpc("tools/call", {"name": name, "arguments": args or {}})
        text = next((c["text"] for c in r["content"] if c["type"] == "text"), "{}")
        imgs = [c for c in r["content"] if c["type"] == "image"]
        return json.loads(text), imgs, r.get("isError", False)

def from_config(path):
    s = json.load(open(path))["mcpServers"]["meshforge"]
    return Client(s["url"], s.get("headers", {}))

if __name__ == "__main__":
    c = from_config(sys.argv[1]); info = c.initialize()
    print("initialize:", info["protocolVersion"], info["serverInfo"])
    tools = c.rpc("tools/list")["tools"]; print("tools:", len(tools), [t["name"] for t in tools])
    rest = sys.argv[2:] or ["meshforge_ping", "{}"]
    for i in range(0, len(rest), 2):
        data, imgs, err = c.call(rest[i], json.loads(rest[i + 1]) if i + 1 < len(rest) else {})
        print(f"{rest[i]} -> isError={err} images={len(imgs)}\n" + json.dumps(data, indent=1)[:3000])
