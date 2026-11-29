# SPDX-License-Identifier: GPL-3.0-or-later
"""Runtime glue: operation loading, main-thread pump timer, server lifecycle."""
from __future__ import annotations

import time

from .core.dispatch import DISPATCHER

SERVER = None
LAST_ERROR = ""
_LOADED = False


def load_operations():
    global _LOADED
    if not _LOADED:
        from . import ops
        ops.load_all()
        _LOADED = True


def pump_timer():
    try:
        DISPATCHER.pump(0.05)
    except Exception as e:  # never raise inside a timer
        global LAST_ERROR
        LAST_ERROR = f"pump: {e}"
    return 0.02 if DISPATCHER.pending() else 0.05


def get_prefs():
    import bpy
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def start_server(port: int | None = None) -> dict:
    global SERVER, LAST_ERROR
    from .mcp import config, server, tools
    if SERVER is not None and SERVER.running:
        return {"ok": True, "endpoint": SERVER.endpoint, "already_running": True}
    prefs = get_prefs()
    port = port or (prefs.port if prefs else config.DEFAULT_PORT)
    try:
        SERVER = server.MCPServer(tools.Provider(), config.load_or_create_token(), tools.INSTRUCTIONS)
        SERVER.start(port)
        LAST_ERROR = ""
        try:  # used by scripts/test_connection.ps1 and `claude --mcp-config`; lives next to the token
            from .core import paths
            config.write_client_config(SERVER.port, config.load_or_create_token(), str(paths.home() / "mcp_config.json"))
        except OSError:
            pass
        return {"ok": True, "endpoint": SERVER.endpoint}
    except OSError as e:
        LAST_ERROR = str(e)
        SERVER = None
        return {"ok": False, "error": LAST_ERROR}


def stop_server():
    global SERVER
    if SERVER is not None:
        SERVER.stop()
        SERVER = None


def autostart():
    start_server()
    return None


def status() -> dict:
    s = SERVER
    age = time.time() - DISPATCHER.last_pump if DISPATCHER.last_pump else None
    return {"running": bool(s and s.running), "endpoint": s.endpoint if s and s.running else None,
            "sessions": len(s.sessions) if s else 0, "requests": s.stats["requests"] if s else 0,
            "unauthorized": s.stats["unauthorized"] if s else 0, "pending": DISPATCHER.pending(),
            "pump_age": age, "error": LAST_ERROR}
