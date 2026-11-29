# SPDX-License-Identifier: GPL-3.0-or-later
"""User data locations (outside the extension directory). bpy-free when MESHFORGE_HOME is set."""
from __future__ import annotations

import os
import pathlib
import re


_HOME: pathlib.Path | None = None


def set_home(path) -> None:
    """Called at add-on register with bpy.utils.extension_path_user(...)."""
    global _HOME
    _HOME = pathlib.Path(path)


def home() -> pathlib.Path:
    env = os.environ.get("MESHFORGE_HOME")
    if env:
        p = pathlib.Path(env)
    elif _HOME is not None:
        p = _HOME
    else:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        p = pathlib.Path(base) / "MeshForge"
    p.mkdir(parents=True, exist_ok=True)
    return p


def sub(*parts: str) -> pathlib.Path:
    p = home().joinpath(*parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def checkpoints() -> pathlib.Path:
    return sub("checkpoints")


def outputs() -> pathlib.Path:
    return sub("outputs")


def logs() -> pathlib.Path:
    return sub("logs")


_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


def is_reserved_name(name: str) -> bool:
    """Windows device names (CON, NUL.txt, COM1.glb ...) are never valid file/folder names."""
    stem = name.split(".")[0].strip().lower()
    return stem in _RESERVED


def allowed_roots() -> list[pathlib.Path]:
    # Only the outputs folder (+ explicit MESHFORGE_ALLOWED_PATHS). The rest of home holds the token,
    # client config, checkpoints and transaction files, which must never be request targets.
    roots = [outputs()]
    extra = os.environ.get("MESHFORGE_ALLOWED_PATHS", "")
    roots += [pathlib.Path(x) for x in extra.split(os.pathsep) if x]
    return [r.resolve() for r in roots]


def check_output_path(path: str, must_exist_parent: bool = True) -> pathlib.Path:
    """Resolve *path*; relative paths go under outputs(). Reject anything outside allowlisted roots."""
    from .registry import OperationError
    raw = str(path)
    drive_rest = raw[2:] if len(raw) > 1 and raw[1] == ":" else raw
    if ":" in drive_rest:
        raise OperationError("':' is not allowed in paths (alternate data streams)", "path_not_allowed")
    if raw.startswith(("\\\\", "//")):
        raise OperationError("UNC/device paths are not allowed", "path_not_allowed")
    if any(is_reserved_name(part) for part in re.split(r"[\\/]", raw) if part and part not in (".", "..")):
        raise OperationError("Windows reserved device names are not allowed in paths", "path_not_allowed")
    p = pathlib.Path(path)
    if not p.is_absolute():
        p = outputs() / p
    p = p.resolve()
    if not any(p == r or r in p.parents for r in allowed_roots()):
        raise OperationError(f"path '{p}' is outside allowed roots", "path_not_allowed",
                             {"allowed": [str(r) for r in allowed_roots()]})
    if must_exist_parent:
        p.parent.mkdir(parents=True, exist_ok=True)
    return p
