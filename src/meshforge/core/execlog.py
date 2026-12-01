# SPDX-License-Identifier: GPL-3.0-or-later
"""Append-only audit log of every executed MeshForge command (meshforge_exec.log).

* Location: next to the open .blend file; for an unsaved file, in %TEMP% (tempfile.gettempdir()).
  MESHFORGE_EXEC_LOG overrides the full path (tests / headless servers).
* One JSON object per line. The file is only ever opened in append mode: the add-on never
  truncates, rotates, rewrites or deletes it.
* The MCP token is redacted from every record. Python source sent to system.execute_python is
  logged (truncated to CODE_LIMIT chars) together with its SHA-256, because this log exists to
  audit what ran.  # TODO(assumption): full code text is useful for auditing; truncate long scripts.
* Logging must never break an operation: I/O errors are swallowed and counted in STATS.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import tempfile
import threading

FILE_NAME = "meshforge_exec.log"
PARAMS_LIMIT = 2000
CODE_LIMIT = 4000
STATS = {"written": 0, "errors": 0, "last_path": ""}
_LOCK = threading.Lock()


def log_path() -> str:
    env = os.environ.get("MESHFORGE_EXEC_LOG")
    if env:
        return env
    try:
        import bpy
        fp = bpy.data.filepath
    except Exception:  # bpy-free contexts
        fp = ""
    folder = os.path.dirname(fp) if fp else tempfile.gettempdir()
    return os.path.join(folder, FILE_NAME)


def _token() -> str:
    try:
        from ..mcp import config
        return config.current_token() or ""
    except Exception:
        return ""


def _summarize(name: str, params) -> dict:
    p = dict(params or {}) if isinstance(params, dict) else {"_": params}
    out = {}
    code = p.pop("code", None) if name == "system.execute_python" else None
    if code is not None:
        s = str(code)
        out["code_sha256"] = hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()
        out["code_len"] = len(s)
        out["code"] = s[:CODE_LIMIT]
        out["code_truncated"] = len(s) > CODE_LIMIT
    try:
        txt = json.dumps(p, ensure_ascii=False, default=repr, sort_keys=True)
    except Exception:
        txt = repr(p)
    out["params"] = txt[:PARAMS_LIMIT]
    out["params_truncated"] = len(txt) > PARAMS_LIMIT
    return out


def record(steps, envelope: dict, elapsed: float, job=None) -> None:
    """Append one line for a command (single operation or recipe) after it finished."""
    try:
        err = envelope.get("error") or {}
        rec = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds"),
            "pid": os.getpid(),
            "job": getattr(job, "id", None),
            "status": envelope.get("status"),
            "error_code": err.get("code") if isinstance(err, dict) else None,
            "elapsed": round(float(elapsed), 4),
            "scene_revision": envelope.get("scene_revision"),
            "steps": [dict(op=str(n), **_summarize(str(n), p)) for n, p in steps],
        }
        line = json.dumps(rec, ensure_ascii=False, default=repr)
        tok = _token()
        if tok and len(tok) >= 16:
            line = line.replace(tok, "<REDACTED>")
        path = log_path()
        with _LOCK:
            with open(path, "a", encoding="utf-8", newline="\n") as f:  # append-only by design
                f.write(line + "\n")
            STATS["written"] += 1
            STATS["last_path"] = path
    except Exception:
        STATS["errors"] += 1
