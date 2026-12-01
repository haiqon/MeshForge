# SPDX-License-Identifier: GPL-3.0-or-later
"""Token persistence and Claude Code configuration helpers (bpy-free)."""
from __future__ import annotations

import glob
import json
import os
import pathlib
import shutil
import subprocess
import time

from ..core import paths

SERVER_NAME = "meshforge"
DEFAULT_PORT = 55470


def token_path() -> pathlib.Path:
    return paths.home() / "mcp_token.secret"


_SESSION_TOKEN: str | None = None


def current_token() -> str | None:
    """Token of this Blender process (None before the first server start)."""
    return _SESSION_TOKEN


def new_session_token() -> str:
    """Per-process token: generated fresh (uuid4, 122 random bits from os.urandom) once per Blender
    start and valid until Blender exits. # TODO(assumption): uuid4 per user requirement; previously
    secrets.token_urlsafe(32)."""
    import uuid
    return uuid.uuid4().hex


def load_or_create_token(rotate: bool = False) -> str:
    """Return this process's session token, creating it on first use (or when rotate=True).
    It is also written to token_path()/mcp_config.json so local clients can pick up the current
    value; a token left on disk from an earlier Blender run is never reused."""
    global _SESSION_TOKEN
    p = token_path()
    if _SESSION_TOKEN and not rotate:
        if not p.exists() or p.read_text(encoding="utf-8").strip() != _SESSION_TOKEN:
            p.write_text(_SESSION_TOKEN, encoding="utf-8")
        return _SESSION_TOKEN
    t = _SESSION_TOKEN = new_session_token()
    p.write_text(t, encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return t


def find_claude_cli() -> str | None:
    exe = shutil.which("claude")
    if exe:
        return exe
    local = os.environ.get("LOCALAPPDATA", "")
    cands = glob.glob(os.path.join(local, "Claude-Data", "*", "claude-code", "*", "*", "claude.exe")) + \
        glob.glob(os.path.join(local, "Claude-Data", "*", "claude-code", "*", "claude.exe")) + \
        glob.glob(os.path.join(os.path.expanduser("~"), ".local", "bin", "claude*"))
    cands = [c for c in cands if os.path.isfile(c)]
    return max(cands, key=os.path.getmtime) if cands else None


def server_entry(port: int, token: str | None) -> dict:
    return {"type": "http", "url": f"http://127.0.0.1:{port}/mcp",
            "headers": {"Authorization": f"Bearer {token}" if token else "Bearer ${MESHFORGE_TOKEN}"}}


def cli_add_command(port: int, scope: str = "user") -> list[str]:
    """Command list (token placeholder) suitable for display; never logs the real token."""
    return ["claude", "mcp", "add", "--transport", "http", "--scope", scope, SERVER_NAME,
            f"http://127.0.0.1:{port}/mcp", "--header", "Authorization: Bearer <TOKEN>"]


def configure_cli(port: int, token: str, scope: str = "user", timeout: float = 60) -> dict:
    exe = find_claude_cli()
    if not exe:
        return {"ok": False, "error": "Claude Code CLI not found; use 'Copy configuration'."}
    subprocess.run([exe, "mcp", "remove", "--scope", scope, SERVER_NAME], capture_output=True, timeout=timeout)
    r = subprocess.run([exe, "mcp", "add", "--transport", "http", "--scope", scope, SERVER_NAME,
                        f"http://127.0.0.1:{port}/mcp", "--header", f"Authorization: Bearer {token}"],
                       capture_output=True, text=True, timeout=timeout)
    out = (r.stdout + r.stderr).replace(token, "<TOKEN>")
    return {"ok": r.returncode == 0, "returncode": r.returncode, "output": out[-2000:], "cli": exe}


def merge_mcp_json(project_dir: str, port: int, use_env_token: bool = True, token: str | None = None) -> dict:
    """Merge the meshforge server into <project>/.mcp.json, keeping other servers; backup first.
    By default the token is referenced as ${MESHFORGE_TOKEN} so no secret lands in the repo."""
    p = pathlib.Path(project_dir) / ".mcp.json"
    data = {}
    backup = None
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError as e:
            return {"ok": False, "error": f".mcp.json is not valid JSON ({e}); not modified"}
        backup = p.with_name(f".mcp.json.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(p, backup)
    data.setdefault("mcpServers", {})[SERVER_NAME] = server_entry(port, None if use_env_token else token)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"ok": True, "path": str(p), "backup": str(backup) if backup else None,
            "env_var_required": "MESHFORGE_TOKEN" if use_env_token else None}


def write_client_config(port: int, token: str, path: str) -> str:
    """Write a standalone --mcp-config file (contains the token; stored in user data dir)."""
    pathlib.Path(path).write_text(json.dumps({"mcpServers": {SERVER_NAME: server_entry(port, token)}}, indent=2),
                                  encoding="utf-8")
    return path
