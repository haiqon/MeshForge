# SPDX-License-Identifier: GPL-3.0-or-later
"""Capability probes: what this Blender/runtime can actually do (main thread)."""
from __future__ import annotations

import importlib.util

MODULE_STATUS: dict[str, dict] = {}   # filled by ops.load_all(): module -> {"ok": bool, "error": str}


def report() -> dict:
    import bpy
    caps = {"blender": bpy.app.version_string, "background": bpy.app.background,
            "numpy": importlib.util.find_spec("numpy") is not None, "modules": MODULE_STATUS}
    engines = set()
    try:
        engines = {e.bl_idname for e in bpy.types.RenderEngine.__subclasses__()}
    except Exception:
        pass
    eevee = "BLENDER_EEVEE" if bpy.app.version >= (5, 0, 0) else "BLENDER_EEVEE_NEXT"   # renamed in 5.0
    caps["render_engines"] = sorted(engines | {eevee, "CYCLES", "BLENDER_WORKBENCH"})
    caps["exporters"] = {fmt: hasattr(getattr(bpy.ops, mod, None), op) for fmt, (mod, op) in {
        "glb": ("export_scene", "gltf"), "fbx": ("export_scene", "fbx"), "obj": ("wm", "obj_export"),
        "stl": ("wm", "stl_export"), "ply": ("wm", "ply_export")}.items()}
    try:
        prefs = bpy.context.preferences.addons.get("cycles")
        if prefs:
            cp = prefs.preferences
            caps["cycles_device_type"] = cp.compute_device_type
            caps["cycles_devices"] = [{"name": d.name, "type": d.type, "use": d.use} for d in cp.devices]
    except Exception as e:  # report, don't fail
        caps["cycles_probe_error"] = str(e)
    return caps
