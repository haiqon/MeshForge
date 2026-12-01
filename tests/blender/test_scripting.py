"""system.execute_python / meshforge_execute_python: opt-in gate, result/stdout contract, error trimming + rollback,
cooperative timeout, footgun guard (quit/exit/factory-reset operators), token hygiene, MCP Provider path.
The scripts executed here are real Python run by the operation inside this Blender process."""
import builtins
import contextlib
import io
import json
import os
import sys
import threading
import time
import types

import bpy

from meshforge.core import executor, ids
from meshforge.core.dispatch import DISPATCHER
from meshforge.ops import scripting

ENV = scripting.ENV_FLAG
OP = "system.execute_python"

MAKE_MANAGED = """
import bpy
col = bpy.data.collections.get("MESHFORGE") or bpy.data.collections.new("MESHFORGE")
if col.name not in bpy.context.scene.collection.children:
    bpy.context.scene.collection.children.link(col)
me = bpy.data.meshes.new({name!r})
me.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
ob = bpy.data.objects.new({name!r}, me)
col.objects.link(ob)
result["created"] = ob.name
"""


@contextlib.contextmanager
def _enabled():
    old = os.environ.get(ENV)
    os.environ[ENV] = "1"
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = old


def _exec(code, **kw):
    with _enabled():
        return executor.execute(OP, {"code": code, **kw})


def _ok(code, **kw):
    r = _exec(code, **kw)
    assert r["status"] == "ok", r
    return r


def _managed():
    col = bpy.data.collections.get(ids.COLLECTION)
    return sorted(o.name for o in col.all_objects) if col else []


def _pump_until(pred, timeout=30):
    end = time.time() + timeout
    while time.time() < end and not pred():
        DISPATCHER.pump(0.05)
        time.sleep(0.005)


def _guard_restored():
    assert isinstance(bpy.ops, types.ModuleType), type(bpy.ops)
    assert isinstance(sys.modules["bpy.ops"], types.ModuleType)
    assert sys.exit is not scripting._blocked_exit
    assert getattr(builtins, "exit", None) is not scripting._blocked_exit
    assert getattr(builtins, "quit", None) is not scripting._blocked_exit
    assert sys.gettrace() is None
    assert scripting.SCRIPT_NAME not in __import__("linecache").cache


# ------------------------------------------------------------------------------------------ opt-in
def test_disabled_by_default_returns_python_disabled_and_runs_nothing():
    os.environ.pop(ENV, None)
    assert scripting.is_enabled() == (False, "")
    r = executor.execute(OP, {"code": "import bpy\nbpy.data.meshes.new('MUST_NOT_EXIST')"})
    assert r["status"] == "failed" and r["error"]["code"] == "python_disabled", r
    assert "MESHFORGE_ALLOW_PYTHON" in r["error"]["message"] and "Allow Python execution" in r["error"]["message"]
    assert "MUST_NOT_EXIST" not in bpy.data.meshes
    for val in ("0", "true", "yes", ""):                 # only the exact value "1" enables
        os.environ[ENV] = val
        try:
            assert scripting.is_enabled()[0] is False, val
        finally:
            os.environ.pop(ENV, None)


def test_preference_flag_enables(monkey=None):
    import meshforge.runtime as rt
    os.environ.pop(ENV, None)
    orig = rt.get_prefs
    try:
        rt.get_prefs = lambda: types.SimpleNamespace(allow_python=False)
        assert scripting.is_enabled() == (False, "")
        rt.get_prefs = lambda: types.SimpleNamespace(allow_python=True)
        assert scripting.is_enabled() == (True, "preference")
        r = executor.execute(OP, {"code": "result['x'] = 1"})
        assert r["status"] == "ok" and r["result"]["result"] == {"x": 1}, r
    finally:
        rt.get_prefs = orig
    assert scripting.is_enabled() == (False, "")


def test_preference_property_is_declared_off_by_default():
    from meshforge.ui import panel
    bpy.utils.register_class(panel.MESHFORGE_Prefs)          # real RNA registration of the preferences class
    try:
        prop = panel.MESHFORGE_Prefs.bl_rna.properties["allow_python"]
        assert prop.type == "BOOLEAN" and prop.default is False
        assert prop.name == "Allow Python execution (unsafe)" and "not a sandbox" in prop.description.lower()
    finally:
        bpy.utils.unregister_class(panel.MESHFORGE_Prefs)


def test_schema_limits():
    with _enabled():
        assert executor.execute(OP, {})["status"] == "invalid"
        assert executor.execute(OP, {"code": ""})["status"] == "invalid"
        assert executor.execute(OP, {"code": "x" * 100_001})["status"] == "invalid"
        assert executor.execute(OP, {"code": "pass", "timeout_s": 301})["status"] == "invalid"
        assert executor.execute(OP, {"code": "pass", "timeout_s": 0})["status"] == "invalid"
        assert executor.execute(OP, {"code": "pass", "bogus": 1})["status"] == "invalid"
        assert executor.execute(OP, {"code": "x = 1  #" + "y" * 99_000})["status"] == "ok"


# ---------------------------------------------------------------------------------- result / output
def test_result_dict_namespace_and_json_conversion():
    code = """
result["names"] = sorted(k for k in globals() if not k.startswith("__"))
result["version"] = bpy.app.version[0]
result["vec"] = mathutils.Vector((1, 2, 3)) * 2
result["mat"] = mathutils.Matrix.Identity(2)
result["tuple"] = (1, "a", None, True)
result["set"] = {5}
result[7] = "int key"
result["obj"] = bpy.context.scene
result["nan"] = float("nan")
result["bytes"] = b"abc"
bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0); result["cube_verts"] = len(bm.verts); bm.free()
result["nested"] = {"deep": [{"fn": len}]}
"""
    r = _ok(code)
    res = r["result"]["result"]
    json.dumps(r, allow_nan=False)                           # the whole envelope is strict JSON
    assert res["names"] == ["bmesh", "bpy", "mathutils", "result"], res["names"]
    assert res["version"] == bpy.app.version[0]
    assert res["vec"] == [2.0, 4.0, 6.0] and res["mat"] == [[1.0, 0.0], [0.0, 1.0]]
    assert res["tuple"] == [1, "a", None, True] and res["set"] == [5] and res["7"] == "int key"
    assert res["obj"].startswith("bpy.data.scenes[") and res["nan"] == "nan" and res["bytes"] == "b'abc'"
    assert res["cube_verts"] == 8 and "built-in function len" in res["nested"]["deep"][0]["fn"]
    assert r["result"]["sandbox"] is False and r["result"]["result_truncated"] is False
    assert any("repr()" in w for w in r["warnings"]), r["warnings"]
    assert len(r["result"]["code_sha256"]) == 64 and r["result"]["code_chars"] == len(code)
    _guard_restored()


def test_result_rebound_to_non_dict_is_wrapped():
    r = _ok("result = [1, 2, 3]")
    assert r["result"]["result"] == {"value": [1, 2, 3]} and any("rebound" in w for w in r["warnings"])


def test_result_size_cap():
    r = _ok("result['big'] = 'x' * 1_200_000")
    res = r["result"]
    assert res["result_truncated"] is True and res["result"]["truncated"] is True
    assert res["result"]["bytes"] > 1_000_000 and len(res["result"]["preview"]) == 4000
    assert len(json.dumps(r)) < 50_000
    r = _ok("result['many'] = [0] * 250_000")                # value-count cap (200k nodes incl. the 2 containers)
    assert r["result"]["result_truncated"] is True and len(r["result"]["result"]["many"]) == 199_999, \
        len(r["result"]["result"]["many"])
    assert r["result"]["result"]["many"][-1] == "<truncated>"


def test_stdout_stderr_captured_and_truncated():
    real_out, real_err = sys.stdout, sys.stderr
    r = _ok("import sys\nprint('hello', 42)\nprint('oops', file=sys.stderr)\nsys.stdout.write('tail')")
    res = r["result"]
    assert res["stdout"] == "hello 42\ntail" and res["stderr"] == "oops\n"
    assert res["stdout_truncated"] is False and res["stderr_truncated"] is False and res["output_captured"] is True
    assert sys.stdout is real_out and sys.stderr is real_err
    r = _ok("print('z' * 100_000)\nresult['after'] = 1")
    res = r["result"]
    assert res["stdout_truncated"] is True and len(res["stdout"].encode()) == 64 * 1024 and res["result"] == {"after": 1}
    assert any("truncated" in w for w in r["warnings"])


def test_capture_output_false_leaves_streams_alone():
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        r = _exec("print('to console')", capture_output=False)
    finally:
        sys.stdout = old
    assert r["status"] == "ok" and r["result"]["stdout"] == "" and r["result"]["output_captured"] is False
    assert "to console" in buf.getvalue()


# ----------------------------------------------------------------------------------- errors/rollback
def test_exception_fails_with_trimmed_traceback_and_rolls_back_managed_object():
    _ok(MAKE_MANAGED.format(name="Keep"))
    assert _managed() == ["Keep"]
    rev = ids.scene_rev()
    nmesh = len(bpy.data.meshes)
    code = MAKE_MANAGED.format(name="Doomed") + """
print("before the crash")
def inner(v):
    import json
    return json.loads(v)
def outer():
    return inner("{not json")
outer()
"""
    r = _exec(code)
    assert r["status"] == "failed" and r["rolled_back"] is True, r
    e = r["error"]
    assert e["code"] == "script_error" and "JSONDecodeError" in e["message"], e
    tb = e["details"]["traceback"]
    assert tb.startswith("Traceback (most recent call last):"), tb
    frames = [ln for ln in tb.splitlines() if ln.strip().startswith("File ")]
    assert len(frames) == 3 and all('File "<meshforge_script>"' in ln for ln in frames), tb
    assert "in outer" in tb and "in inner" in tb and "return json.loads(v)" in tb, tb
    assert "JSONDecodeError" in tb.splitlines()[-1]
    low = json.dumps(r).lower()
    for leak in ("scripting.py", "executor.py", "site-packages", "decoder.py", os.sep + "json" + os.sep):
        assert leak not in low, f"internal frame/path leaked: {leak}\n{tb}"
    assert e["details"]["stdout"] == "before the crash\n"
    assert _managed() == ["Keep"], _managed()                 # managed object created by the script is gone
    assert "Doomed" not in bpy.data.objects and len(bpy.data.meshes) == nmesh
    assert ids.scene_rev() >= rev
    _guard_restored()


def test_rollback_does_not_cover_objects_outside_meshforge():
    code = """
ob = bpy.data.objects.new("OutsideEmpty", None)
bpy.context.scene.collection.objects.link(ob)
raise ValueError("boom")
"""
    r = _exec(code)
    assert r["status"] == "failed" and r["error"]["code"] == "script_error"
    assert "OutsideEmpty" in bpy.data.objects, "documented limitation: only the MESHFORGE collection is rolled back"


def test_syntax_error_reports_line_without_running():
    r = _exec("result['a'] = 1\ndef broken(:\n")
    assert r["status"] == "failed" and r["error"]["code"] == "script_error"
    tb = r["error"]["details"]["traceback"]
    assert "SyntaxError" in tb and '"<meshforge_script>", line 2' in tb and "def broken(:" in tb, tb


def test_system_exit_and_exit_functions_do_not_kill_blender():
    for code, needle in [("import sys\nsys.exit(3)", "blocked"), ("quit()", "blocked"), ("exit(1)", "blocked"),
                         ("raise SystemExit(5)", "SystemExit"), ("raise KeyboardInterrupt()", "KeyboardInterrupt")]:
        r = _exec(code)
        assert r["status"] == "failed" and r["error"]["code"] == "script_error", (code, r)
        assert needle in r["error"]["message"], (code, r["error"]["message"])
        _guard_restored()
    assert _ok("result['alive'] = bpy.app.version_string")["result"]["result"]["alive"] == bpy.app.version_string


# ------------------------------------------------------------------------------------------ timeout
def test_timeout_stops_infinite_loop_and_rolls_back():
    code = MAKE_MANAGED.format(name="LoopObj") + "\nprint('looping')\nwhile True:\n    pass\n"
    t0 = time.perf_counter()
    r = _exec(code, timeout_s=1.0)
    dt = time.perf_counter() - t0
    assert r["status"] == "failed" and r["error"]["code"] == "script_timeout", r
    assert 0.9 < dt < 15, dt
    d = r["error"]["details"]
    assert d["stdout"] == "looping\n" and 0.9 < d["elapsed"] < 10
    assert '"<meshforge_script>"' in d["traceback"] and "ScriptTimeout" in d["traceback"], d["traceback"]
    assert "LoopObj" not in bpy.data.objects and _managed() == []
    _guard_restored()
    # `except Exception` inside the loop cannot swallow the deadline
    r = _exec("while True:\n    try:\n        x = 1\n    except Exception:\n        pass\n", timeout_s=0.5)
    assert r["error"]["code"] == "script_timeout", r
    # deadline also fires inside functions called by the script (nested frames)
    r = _exec("def spin():\n    n = 0\n    while True:\n        n += 1\nspin()\n", timeout_s=0.5)
    assert r["error"]["code"] == "script_timeout" and "in spin" in r["error"]["details"]["traceback"], r
    assert _ok("result['ok'] = True")["result"]["result"] == {"ok": True}


def test_timeout_is_cooperative_c_call_finishes_first():
    """Documented limitation: a long C call (time.sleep) is not interrupted; the deadline fires right after."""
    t0 = time.perf_counter()
    r = _exec("import time\ntime.sleep(1.2)\nresult['reached'] = True\n", timeout_s=0.3)
    dt = time.perf_counter() - t0
    assert r["status"] == "failed" and r["error"]["code"] == "script_timeout", r
    assert dt >= 1.2, f"sleep was interrupted after {dt}s?"


# -------------------------------------------------------------------------------------------- guard
def test_quit_and_reset_operators_blocked_and_blender_alive():
    assert set(scripting.BLOCKED_OPERATORS) == {"wm.quit_blender", "wm.read_factory_settings", "wm.read_homefile",
                                                "wm.read_factory_userpref", "wm.read_userpref", "wm.save_userpref"}
    marker = bpy.data.meshes.new("SessionMarker")            # a factory reset / homefile load would drop this
    marker.use_fake_user = True
    for idname in sorted(scripting.BLOCKED_OPERATORS):
        mod, fn = idname.split(".")
        r = _exec(f"bpy.ops.{mod}.{fn}()")
        assert r["status"] == "failed" and r["error"]["code"] == "script_error", (idname, r)
        assert "blocked" in r["error"]["message"] and idname in r["error"]["message"], r["error"]
        assert r["error"]["details"]["blocked_calls"] == [idname]
        assert "SessionMarker" in bpy.data.meshes, f"{idname} was executed"
        _guard_restored()
    # other access paths to the same operators
    for code in ("from bpy import ops\nops.wm.quit_blender()",
                 "import bpy.ops as o\no.wm.quit_blender()",
                 "import sys\nsys.modules['bpy.ops'].wm.quit_blender()",
                 "getattr(getattr(bpy.ops, 'wm'), 'quit_blender')()",
                 "f = bpy.ops.wm.read_factory_settings\nf(use_empty=True)",
                 "bpy.ops.wm.read_homefile('EXEC_DEFAULT', use_empty=True)"):
        r = _exec(code)
        assert r["status"] == "failed" and "blocked" in r["error"]["message"], (code, r)
        assert "SessionMarker" in bpy.data.meshes
    # a script that catches the error continues; the attempt is reported as a warning
    r = _ok("try:\n    bpy.ops.wm.quit_blender()\nexcept RuntimeError as e:\n    result['msg'] = str(e)\n"
            "result['poll'] = bpy.ops.wm.quit_blender.poll()")
    assert "blocked" in r["result"]["result"]["msg"] and r["result"]["result"]["poll"] is False
    assert any("wm.quit_blender" in w for w in r["warnings"]), r["warnings"]
    # Blender is alive and the real operators work again after the call
    _guard_restored()
    assert "SessionMarker" in bpy.data.meshes
    assert bpy.ops.wm.read_homefile.poll() in (True, False)
    assert "quit_blender" in dir(bpy.ops.wm)


def test_unblocked_operators_still_work_inside_script():
    r = _ok("res = bpy.ops.mesh.primitive_cube_add(size=2)\nresult['res'] = sorted(res)\n"
            "result['n'] = len(bpy.context.scene.objects)\nresult['wm_dir'] = 'save_as_mainfile' in dir(bpy.ops.wm)\n"
            "result['ops_dir'] = 'mesh' in dir(bpy.ops)\nresult['idname'] = bpy.ops.wm.quit_blender.idname()")
    res = r["result"]["result"]
    assert res == {"res": ["FINISHED"], "n": 1, "wm_dir": True, "ops_dir": True, "idname": "WM_OT_quit_blender"}, res


def test_guard_restores_after_error_inside_guard_setup_or_script():
    before = (bpy.ops, sys.modules["bpy.ops"], sys.exit, sys.stdout, sys.stderr)
    _exec("raise RuntimeError('x')")
    _exec("while True: pass", timeout_s=0.2)
    _exec("import sys\nsys.stdout = None\nsys.exit = None\nbpy.ops = None")     # script vandalises the hooks
    assert (bpy.ops, sys.modules["bpy.ops"], sys.exit, sys.stdout, sys.stderr) == before
    _guard_restored()


# -------------------------------------------------------------------------------------------- token
def test_token_not_in_namespace_or_output_and_code_not_logged():
    from meshforge.mcp import config
    tok = config.load_or_create_token()
    assert len(tok) >= 32
    secret_marker = "CODE_TEXT_MARKER_7f3a"
    log = io.StringIO()
    real = sys.__stderr__
    sys.__stderr__ = log
    try:
        code = f"""
# {secret_marker}
import gc
vals = dict(globals())
result["names"] = sorted(vals)
result["has_token_value"] = any(isinstance(v, str) and len(v) >= 32 and v == TOKEN_PROBE for v in vals.values()) \\
    if "TOKEN_PROBE" in vals else False
result["dump"] = repr({{k: v for k, v in vals.items() if k != "__builtins__"}})
print(sorted(vals))
"""
        r = _exec(code)
        assert r["status"] == "ok", r
        blob = json.dumps(r)
        assert tok not in blob and "token" not in " ".join(r["result"]["result"]["names"]).lower()
        # a script that reads the token file itself (not a sandbox!) still gets it redacted from every channel
        leak = ("import pathlib, os\nt = (pathlib.Path(os.environ['MESHFORGE_HOME']) / 'mcp_token.secret').read_text()\n"
                "result['t'] = t\nresult['nested'] = {'k': ['x' + t + 'y']}\nprint(t)\n"
                "import sys\nprint(t, file=sys.stderr)\n")
        r = _exec(leak)
        assert r["status"] == "ok" and tok not in json.dumps(r), "token leaked through result/stdout/stderr"
        assert r["result"]["result"]["t"] == "<redacted>" and r["result"]["stdout"] == "<redacted>\n"
        r = _exec(leak + "raise RuntimeError('token is ' + t)\n")
        assert r["status"] == "failed" and tok not in json.dumps(r), "token leaked through the error/traceback"
        assert "<redacted>" in r["error"]["message"]
    finally:
        sys.__stderr__ = real
    text = log.getvalue()
    assert "[meshforge.scripting] execute_python len=" in text and "sha256=" in text, text
    assert secret_marker not in text and "TOKEN_PROBE" not in text and tok not in text, "code text or token was logged"


# ---------------------------------------------------------------------------------------------- MCP
def test_mcp_provider_call_path():
    from meshforge.mcp.tools import Provider
    prov = Provider()
    tool = next(t for t in prov.list_tools() if t["name"] == "meshforge_execute_python")
    desc = tool["description"].lower()
    assert "unsafe" in desc and "opt-in" in desc and "not a sandbox" in desc, desc
    props = tool["inputSchema"]["properties"]
    assert {"code", "timeout_s", "capture_output", "wait_seconds", "idempotency_key"} <= set(props)
    assert props["code"]["maxLength"] == 100_000 and props["timeout_s"]["maximum"] == 300
    assert props["timeout_s"]["default"] == 30 and props["capture_output"]["default"] is True
    assert tool["inputSchema"]["required"] == ["code"]
    out = {}
    os.environ.pop(ENV, None)

    def client():
        out["off"] = prov.call("meshforge_execute_python", {"code": "result['x'] = 1"}, "s")
        os.environ[ENV] = "1"
        try:
            out["ok"] = prov.call("meshforge_execute_python",
                                  {"code": "import threading\nprint('via mcp')\nresult['n'] = len(bpy.data.objects)\n"
                                           "result['main'] = threading.current_thread() is threading.main_thread()"},
                                  "s")
            out["err"] = prov.call("meshforge_execute_python", {"code": "1/0"}, "s")
            out["slow"] = prov.call("meshforge_execute_python", {"code": "while True: pass", "timeout_s": 0.5}, "s")
            out["quit"] = prov.call("meshforge_execute_python", {"code": "bpy.ops.wm.quit_blender()"}, "s")
            out["bad1"] = prov.call("meshforge_execute_python", {"code": 5}, "s")
            out["bad2"] = prov.call("meshforge_execute_python", {"code": "pass", "timeout_s": 9999}, "s")
            out["bad3"] = prov.call("meshforge_execute_python", {"code": "pass", "extra": 1}, "s")
            out["bad4"] = prov.call("meshforge_execute_python", {}, "s")
            out["generic"] = prov.call("meshforge_execute_operation",
                                       {"operation": "system.execute_python", "params": {"code": "result['g'] = 2"}}, "s")
        finally:
            os.environ.pop(ENV, None)

    t = threading.Thread(target=client)
    t.start()
    _pump_until(lambda: not t.is_alive(), 60)
    t.join(1)
    assert not t.is_alive() and len(out) == 10, sorted(out)
    off = out["off"]
    assert off.is_error and off.data["status"] == "failed" and off.data["error"]["code"] == "python_disabled", off.data
    ok = out["ok"].data
    assert not out["ok"].is_error and ok["status"] == "ok", ok
    assert ok["result"]["result"] == {"n": 0, "main": True} and ok["result"]["stdout"] == "via mcp\n"
    assert out["err"].is_error and out["err"].data["error"]["code"] == "script_error"
    assert "ZeroDivisionError" in out["err"].data["error"]["details"]["traceback"]
    assert out["slow"].is_error and out["slow"].data["error"]["code"] == "script_timeout"
    assert out["quit"].is_error and "blocked" in out["quit"].data["error"]["message"]
    for k in ("bad1", "bad2", "bad3", "bad4"):
        assert out[k].is_error and out[k].data["status"] == "invalid", (k, out[k].data)
    assert out["generic"].data["status"] == "ok" and out["generic"].data["result"]["result"] == {"g": 2}
    _guard_restored()


def test_mcp_cancel_running_script():
    from meshforge.core.jobs import JOBS
    from meshforge.mcp.tools import Provider
    prov = Provider()
    out = {}
    code = MAKE_MANAGED.format(name="CancelMe") + "\nwhile True:\n    pass\n"

    def client():
        os.environ[ENV] = "1"
        try:
            out["r"] = prov.call("meshforge_execute_python", {"code": code, "timeout_s": 60, "wait_seconds": 30}, "s")
        finally:
            os.environ.pop(ENV, None)

    def canceller():
        end = time.time() + 10
        while time.time() < end:
            running = [j for j in JOBS.recent(3) if j["status"] == "running"]
            if running:
                time.sleep(0.3)
                JOBS.cancel(running[0]["job_id"])
                return
            time.sleep(0.02)
    t = threading.Thread(target=client)
    t.start()
    threading.Thread(target=canceller, daemon=True).start()
    _pump_until(lambda: not t.is_alive(), 30)
    t.join(1)
    data = out["r"].data
    assert data["status"] == "cancelled" and data["rolled_back"], data
    assert "CancelMe" not in bpy.data.objects
    _guard_restored()
