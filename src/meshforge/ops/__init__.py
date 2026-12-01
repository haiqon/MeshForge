# SPDX-License-Identifier: GPL-3.0-or-later
"""Operation modules. Each module registers operations on import. A module that fails to
import disables only its own capability (reported via meshforge_status)."""
from __future__ import annotations

import importlib
import traceback

from ..core import capabilities

MODULES = ["system", "scripting", "geometry", "surfaces", "hard_surface", "topology", "uv", "materials",
           "render", "quality", "export", "printcheck", "rigging", "kitbash", "procedural", "organic",
           "environment", "baking", "assets", "cad", "animation", "optimization", "uv_pro", "weights", "measure", "estimate"]


def load_all() -> dict:
    for m in MODULES:
        try:
            importlib.import_module(f"{__name__}.{m}")
            capabilities.MODULE_STATUS[m] = {"ok": True}
        except ModuleNotFoundError as e:
            if e.name and e.name.endswith(f".{m}"):
                capabilities.MODULE_STATUS[m] = {"ok": False, "error": "not implemented"}
            else:
                capabilities.MODULE_STATUS[m] = {"ok": False, "error": traceback.format_exc()[-1500:]}
        except Exception:
            capabilities.MODULE_STATUS[m] = {"ok": False, "error": traceback.format_exc()[-1500:]}
    return capabilities.MODULE_STATUS
