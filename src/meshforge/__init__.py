# SPDX-License-Identifier: GPL-3.0-or-later
"""MESH FORGE — Blender extension: typed modeling operations exposed to Claude Code over local MCP."""
from __future__ import annotations

import bpy

from . import runtime


def register():
    from .core import paths
    try:
        paths.set_home(bpy.utils.extension_path_user(__package__, create=True))
    except Exception:
        pass  # legacy add-on install: falls back to %LOCALAPPDATA%/MeshForge
    runtime.load_operations()
    from .ui import panel
    panel.register()
    if not bpy.app.timers.is_registered(runtime.pump_timer):
        bpy.app.timers.register(runtime.pump_timer, first_interval=0.1, persistent=True)
    prefs = runtime.get_prefs()
    if prefs is not None and prefs.autostart and not bpy.app.background:
        bpy.app.timers.register(runtime.autostart, first_interval=1.0)


def unregister():
    runtime.stop_server()
    if bpy.app.timers.is_registered(runtime.pump_timer):
        bpy.app.timers.unregister(runtime.pump_timer)
    from .ui import panel
    panel.unregister()
