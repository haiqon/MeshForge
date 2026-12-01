# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in execution of caller-supplied Python inside Blender (``system.execute_python``).

THIS IS NOT A SECURITY SANDBOX. The script runs in Blender's own interpreter with the full
rights of the Blender process: files, network, subprocesses, every ``bpy`` API. The guard
below only stops a handful of calls that would kill or reset the running session by accident
(``sys.exit``/``quit``, quit / factory-reset / preferences operators); it is trivially
bypassable by a script that wants to (cached references, ``os._exit``, ``ctypes`` ...).

What the operation does guarantee:

* disabled unless the user opted in (add-on preference or ``MESHFORGE_ALLOW_PYTHON=1``);
* runs on Blender's main thread as a normal operation, inside the normal transaction: the
  MESHFORGE collection is snapshotted first and restored when the script fails or times out.
  Objects and data OUTSIDE the MESHFORGE collection, files on disk, preferences and any other
  side effect are NOT covered by that rollback;
* a cooperative timeout (``sys.settrace`` deadline check). It cannot interrupt a long call
  into C code (a render, a heavy operator, ``time.sleep``): the deadline fires at the next
  Python line after such a call returns. A script that catches ``BaseException`` can swallow
  it once (Python removes a trace function that raised);
* Python-level stdout/stderr capture (C-level prints of Blender are not captured);
* error tracebacks limited to the frames of the submitted script;
* the MCP token is never placed in the namespace and is redacted from everything returned;
* only the length and a SHA-256 prefix of the code are logged, never the code text.
"""
from __future__ import annotations

import builtins
import hashlib
import io
import json
import linecache
import math
import os
import sys
import time
import traceback

import bpy

from ..core import ids
from ..core.registry import Cancelled, OperationError, operation

SCRIPT_NAME = "<meshforge_script>"
ENV_FLAG = "MESHFORGE_ALLOW_PYTHON"
PREF_ATTR = "allow_python"
MAX_CODE_CHARS = 100_000
MAX_OUTPUT_BYTES = 64 * 1024
MAX_RESULT_BYTES = 1_000_000
MAX_RESULT_NODES = 200_000
MAX_REPR_CHARS = 2_000
MAX_DEPTH = 32

# Operators that end or reset the running session (or silently rewrite the user's preferences).
BLOCKED_OPERATORS = {
    "wm.quit_blender": "it would terminate Blender and the MCP server",
    "wm.read_factory_settings": "it would reset the session and unload the add-on",
    "wm.read_homefile": "it would replace the whole session, including the transaction state",
    "wm.read_factory_userpref": "it would reset the user's preferences and disable the add-on",
    "wm.read_userpref": "it would reload preferences and can disable the add-on",
    "wm.save_userpref": "a script must not persist changes to the user's preferences",
}


class ScriptTimeout(BaseException):
    """Deadline reached. BaseException so that ``except Exception`` in a script does not swallow it."""


# ------------------------------------------------------------------------------------------ opt-in
def is_enabled() -> tuple[bool, str]:
    """(enabled, source). Source is 'env', 'preference' or ''."""
    # TODO(assumption): arbitrary code execution is opt-in and OFF by default. The typed
    # operations are the supported interface; this tool removes every guarantee they give
    # (schema validation, managed-collection confinement, path allow-list), so the user has to
    # switch it on knowingly. The environment variable exists because headless servers and the
    # test-suite run with --factory-startup, where the add-on preferences are not available.
    if os.environ.get(ENV_FLAG, "").strip() == "1":
        return True, "env"
    try:
        from .. import runtime
        prefs = runtime.get_prefs()
    except Exception:
        prefs = None
    if prefs is not None and bool(getattr(prefs, PREF_ATTR, False)):
        return True, "preference"
    return False, ""


# ------------------------------------------------------------------------------------------- guard
class _BlockedOperator:
    """Stands in for a blocked ``bpy.ops.<module>.<name>`` while a script runs."""
    __slots__ = ("_idname", "_reason", "_attempts")

    def __init__(self, idname: str, reason: str, attempts: list):
        self._idname, self._reason, self._attempts = idname, reason, attempts

    def __call__(self, *args, **kw):
        self._attempts.append(self._idname)
        raise RuntimeError(f"bpy.ops.{self._idname}() is blocked inside system.execute_python: {self._reason}")

    def poll(self, *args, **kw):
        return False

    def idname(self):
        mod, name = self._idname.split(".", 1)
        return f"{mod.upper()}_OT_{name}"

    def idname_py(self):
        return self._idname

    def __repr__(self):
        return f"<blocked operator bpy.ops.{self._idname}>"


class _GuardedOpsSubmodule:
    __slots__ = ("_real", "_module", "_attempts")

    def __init__(self, real, module: str, attempts: list):
        self._real, self._module, self._attempts = real, module, attempts

    def __getattr__(self, name):
        idname = f"{self._module}.{name}"
        if idname in BLOCKED_OPERATORS:
            return _BlockedOperator(idname, BLOCKED_OPERATORS[idname], self._attempts)
        return getattr(self._real, name)

    def __dir__(self):
        return dir(self._real)


class _GuardedOps:
    """Proxy for the ``bpy.ops`` module. Uses only public attribute access (``bpy.ops.<mod>.<op>``),
    not Blender's private operator factory, so it does not depend on the layout of ``bpy/ops.py``
    (which changed between Blender 4.x and 5.x)."""
    __slots__ = ("_real", "_attempts", "_modules")

    def __init__(self, real, attempts: list):
        self._real, self._attempts = real, attempts
        self._modules = {i.split(".", 1)[0] for i in BLOCKED_OPERATORS}

    def __getattr__(self, name):
        sub = getattr(self._real, name)
        if name in self._modules:
            return _GuardedOpsSubmodule(sub, name, self._attempts)
        return sub

    def __dir__(self):
        return dir(self._real)


def _blocked_exit(*args, **kw):
    raise RuntimeError("sys.exit()/quit()/exit() are blocked inside system.execute_python: "
                       "they would terminate Blender and the MCP server")


class _Guard:
    """Context manager: footgun guard for the duration of one script. NOT a security boundary."""
    _MISSING = object()

    def __init__(self):
        self.attempts: list[str] = []
        self._saved: list = []

    def _swap(self, owner, name, value, *, item=False):
        if item:
            old = owner.get(name, self._MISSING)
            owner[name] = value
        else:
            old = owner.__dict__.get(name, self._MISSING)
            setattr(owner, name, value)
        self._saved.append((owner, name, old, item))

    def __enter__(self):
        try:
            real_ops = bpy.ops
            proxy = _GuardedOps(real_ops, self.attempts)
            self._swap(bpy, "ops", proxy)
            if sys.modules.get("bpy.ops") is real_ops:      # `import bpy.ops as x` / `from bpy import ops`
                self._swap(sys.modules, "bpy.ops", proxy, item=True)
            self._swap(sys, "exit", _blocked_exit)
            for name in ("exit", "quit"):
                if hasattr(builtins, name):
                    self._swap(builtins, name, _blocked_exit)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc):
        while self._saved:                                    # always restore, newest first
            owner, name, old, item = self._saved.pop()
            try:
                if item:
                    if old is self._MISSING:
                        owner.pop(name, None)
                    else:
                        owner[name] = old
                elif old is self._MISSING:
                    delattr(owner, name)
                else:
                    setattr(owner, name, old)
            except Exception:                                 # keep restoring the rest
                pass
        return False


# ------------------------------------------------------------------------------------------ output
class _Capture(io.TextIOBase):
    """Bounded in-memory text sink (Python-level writes only)."""

    def __init__(self, limit: int):
        self._limit, self._size, self._parts, self.truncated = limit, 0, [], False

    def writable(self):
        return True

    def write(self, s):
        if not isinstance(s, str):
            s = str(s)
        room = self._limit - self._size
        if room <= 0:
            self.truncated = self.truncated or bool(s)
            return len(s)
        b = s.encode("utf-8", "replace")
        if len(b) > room:
            self.truncated = True
            b = b[:room]
        self._size += len(b)
        self._parts.append(b)
        return len(s)

    def flush(self):
        pass

    def isatty(self):
        return False

    def text(self) -> str:
        return b"".join(self._parts).decode("utf-8", "ignore")


# ------------------------------------------------------------------------------------------ result
class _Budget:
    def __init__(self, nodes: int):
        self.nodes, self.exhausted, self.repr_used = nodes, False, 0


def _short_repr(v, budget: _Budget) -> str:
    budget.repr_used += 1
    try:
        s = repr(v)
    except Exception as e:  # a broken __repr__ must not fail the call
        s = f"<unrepresentable {type(v).__name__}: {type(e).__name__}>"
    return s if len(s) <= MAX_REPR_CHARS else s[:MAX_REPR_CHARS] + "...<truncated>"


def _mathutils_types():
    import mathutils
    return (mathutils.Vector, mathutils.Euler, mathutils.Quaternion, mathutils.Color), mathutils.Matrix


def to_json_safe(value, budget: _Budget | None = None, depth: int = 0):
    """Convert to plain JSON types. dict keys become strings; tuples/sets become lists; mathutils
    vectors/eulers/quaternions/colors/matrices become (nested) float lists; non-finite floats and
    everything else (bpy structs, functions, bytes, ...) become ``repr`` strings."""
    budget = budget or _Budget(MAX_RESULT_NODES)
    budget.nodes -= 1
    if budget.nodes < 0:
        budget.exhausted = True
        return "<truncated>"
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value if abs(value) < 2 ** 63 else _short_repr(value, budget)
    if isinstance(value, float):
        return value if math.isfinite(value) else _short_repr(value, budget)
    if depth >= MAX_DEPTH:
        return _short_repr(value, budget)
    vec_types, mat_type = _mathutils_types()
    if isinstance(value, mat_type):
        return [[float(x) for x in row] for row in value]
    if isinstance(value, vec_types):
        return [float(x) for x in value]
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if budget.exhausted:
                break
            out[k if isinstance(k, str) else _short_repr(k, budget)] = to_json_safe(v, budget, depth + 1)
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        out = []
        for v in value:
            if budget.exhausted:
                break
            out.append(to_json_safe(v, budget, depth + 1))
        return out
    return _short_repr(value, budget)


# ------------------------------------------------------------------------------------------- misc
def _token() -> str | None:
    """Current MCP token if one exists on disk (never creates one)."""
    try:
        from ..mcp import config
        p = config.token_path()
        if p.exists():
            t = p.read_text(encoding="utf-8").strip()
            return t if len(t) >= 16 else None
    except Exception:
        pass
    return None


def _redact(text: str, token: str | None) -> str:
    return text.replace(token, "<redacted>") if (token and text) else text


def _script_traceback(exc: BaseException) -> str:
    """Traceback restricted to frames of the submitted script (no add-on / Blender / stdlib paths)."""
    if isinstance(exc, SyntaxError) and exc.filename == SCRIPT_NAME and exc.__traceback__ is None:
        return "".join(traceback.format_exception_only(type(exc), exc))
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if f.filename == SCRIPT_NAME]
    head = "Traceback (most recent call last):\n" if frames else ""
    return head + "".join(traceback.format_list(frames)) + "".join(traceback.format_exception_only(type(exc), exc))


def _log(msg: str):
    print(f"[meshforge.scripting] {msg}", file=sys.__stderr__ or sys.stderr, flush=True)


# --------------------------------------------------------------------------------------- operation
@operation(
    name="system.execute_python", category="system", mutates=True,
    summary="UNSAFE, opt-in, NOT a sandbox: run a Python script inside Blender (full bpy access) and return "
            "its `result` dict plus captured stdout/stderr. Disabled unless the user enabled 'Allow Python "
            "execution (unsafe)' in the add-on preferences or set MESHFORGE_ALLOW_PYTHON=1.",
    params={"code": {"type": "string", "minLength": 1, "maxLength": MAX_CODE_CHARS,
                     "description": "Python source. Pre-defined names: bpy, mathutils, bmesh and `result` "
                                    "(a dict the script fills; it is returned)."},
            "timeout_s": {"type": "number", "exclusiveMinimum": 0, "maximum": 300, "default": 30,
                          "description": "Cooperative deadline in seconds (checked between Python lines)."},
            "capture_output": {"type": "boolean", "default": True,
                               "description": "Capture Python-level stdout/stderr and return them (64 KB "
                                              "each, then truncated). false = leave them on the console."}},
    required=["code"], units="seconds",
    side_effects="arbitrary: whatever the script does (scene, files, preferences, network). Bumps the scene "
                 "revision.",
    limitations="NOT a security sandbox: the script has the full rights of the Blender process. Rollback on "
                "failure/timeout covers only the MESHFORGE collection; objects outside it, files and other "
                "side effects are not undone. The timeout is cooperative (sys.settrace): it cannot interrupt "
                "a long C call (render, heavy operator, time.sleep) and a script catching BaseException can "
                "swallow it. Blocked for the duration (footgun guard, bypassable): sys.exit/quit/exit and "
                "bpy.ops." + ", bpy.ops.".join(sorted(BLOCKED_OPERATORS)) + ". Non-JSON values in `result` "
                "are returned as repr strings (mathutils types as float lists); result is capped at ~1 MB. "
                "Only Python-level output is captured. Runs on the main thread: Blender is blocked meanwhile.",
    examples=[{"code": "result['objects'] = [o.name for o in bpy.data.objects]"},
              {"code": "import bmesh\nprint('hello')\nresult['v'] = mathutils.Vector((1, 2, 3)) * 2",
               "timeout_s": 10}])
def execute_python(ctx, p):
    enabled, source = is_enabled()
    if not enabled:
        raise OperationError(
            "Python execution is disabled. It is unsafe (arbitrary code, not a sandbox) and must be enabled "
            "by the user: Blender Preferences > Add-ons > MESH FORGE > 'Allow Python execution (unsafe)', "
            f"or start Blender with the environment variable {ENV_FLAG}=1 (headless).", "python_disabled")
    code = p["code"]
    digest = hashlib.sha256(code.encode("utf-8", "replace")).hexdigest()
    _log(f"execute_python len={len(code)} sha256={digest[:16]} timeout_s={p['timeout_s']} via={source}")
    token = _token()

    def fail(message, code_, **details):
        details = {k: (_redact(v, token) if isinstance(v, str) else v) for k, v in details.items()}
        details["code_sha256"] = digest
        _log(f"execute_python sha256={digest[:16]} -> {code_}")
        return OperationError(_redact(message, token), code_, details)

    try:
        compiled = compile(code, SCRIPT_NAME, "exec")
    except (SyntaxError, ValueError) as e:      # ValueError: source contains null bytes
        raise fail(f"script does not compile: {type(e).__name__}: {e}", "script_error",
                   traceback=_script_traceback(e), stdout="", stderr="")

    import bmesh
    import mathutils
    namespace = {"__name__": "__meshforge_script__", "__builtins__": builtins, "bpy": bpy,
                 "mathutils": mathutils, "bmesh": bmesh, "result": {}}
    out, err = _Capture(MAX_OUTPUT_BYTES), _Capture(MAX_OUTPUT_BYTES)
    job = ctx.job
    deadline = time.perf_counter() + float(p["timeout_s"])
    clock = time.perf_counter

    def tracer(frame, event, arg):              # runs for every new frame / line of the script
        if clock() > deadline:
            raise ScriptTimeout()
        if job is not None and job.cancel_requested:
            raise Cancelled("cancelled by request")
        return tracer

    lines = code.splitlines(True)
    linecache.cache[SCRIPT_NAME] = (len(code), None, lines, SCRIPT_NAME)     # source lines in tracebacks
    prev_trace = sys.gettrace()
    old_out, old_err = sys.stdout, sys.stderr
    caught, caught_tb = None, ""
    t0 = clock()
    guard = _Guard()
    try:
        with guard:
            if p["capture_output"]:
                sys.stdout, sys.stderr = out, err
            try:
                sys.settrace(tracer)
                try:
                    exec(compiled, namespace)   # noqa: S102 - the whole point of this opt-in operation
                finally:
                    sys.settrace(prev_trace)    # first thing: nothing below may be traced
            except BaseException as e:  # noqa: BLE001 - SystemExit/KeyboardInterrupt must not reach Blender
                caught = e
                caught_tb = _script_traceback(e)   # formatted now: needs the linecache entry
            finally:
                sys.stdout, sys.stderr = old_out, old_err
    finally:
        linecache.cache.pop(SCRIPT_NAME, None)
    elapsed = round(clock() - t0, 4)
    stdout, stderr = _redact(out.text(), token), _redact(err.text(), token)
    io_info = {"stdout": stdout, "stderr": stderr, "stdout_truncated": out.truncated,
               "stderr_truncated": err.truncated}

    if caught is not None:
        if isinstance(caught, Cancelled):
            raise caught
        tb = caught_tb
        if isinstance(caught, ScriptTimeout):
            raise fail(f"script exceeded timeout_s={p['timeout_s']} and was stopped (MESHFORGE collection "
                       "rolled back; other side effects are not undone)", "script_timeout",
                       traceback=tb, elapsed=elapsed, blocked_calls=list(guard.attempts), **io_info)
        raise fail(f"script raised {type(caught).__name__}: {caught}", "script_error",
                   traceback=tb, elapsed=elapsed, blocked_calls=list(guard.attempts), **io_info)

    raw = namespace.get("result")
    if not isinstance(raw, dict):
        ctx.warn(f"`result` was rebound to {type(raw).__name__}; returned as {{'value': ...}}")
        raw = {"value": raw}
    budget = _Budget(MAX_RESULT_NODES)
    safe = to_json_safe(raw, budget)
    text = _redact(json.dumps(safe, ensure_ascii=False), token)
    size = len(text.encode("utf-8", "replace"))
    truncated = budget.exhausted or size > MAX_RESULT_BYTES
    if size > MAX_RESULT_BYTES:
        ctx.warn(f"result is {size} bytes (> {MAX_RESULT_BYTES}); only a preview is returned")
        safe = {"truncated": True, "bytes": size, "preview": text[:4000]}
    else:
        safe = json.loads(text)
        if budget.exhausted:
            ctx.warn(f"result has more than {MAX_RESULT_NODES} values; the rest was replaced by '<truncated>'")
    if budget.repr_used:
        ctx.warn(f"{budget.repr_used} non-JSON value(s) in result were converted with repr()")
    if guard.attempts:
        ctx.warn("blocked calls were attempted and caught by the script: " + ", ".join(guard.attempts))
    if out.truncated or err.truncated:
        ctx.warn(f"captured output truncated at {MAX_OUTPUT_BYTES} bytes per stream")
    try:
        ids.scene_bump()                        # the script may have changed anything
        bpy.context.view_layer.update()
    except Exception as e:  # e.g. the script removed the scene the context pointed at
        ctx.warn(f"scene revision not bumped: {type(e).__name__}")
    _log(f"execute_python sha256={digest[:16]} -> ok in {elapsed}s")
    return {"result": safe, "result_truncated": truncated, **io_info, "output_captured": bool(p["capture_output"]),
            "elapsed_script": elapsed, "code_chars": len(code), "code_sha256": digest,
            "sandbox": False}
