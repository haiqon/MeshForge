"""Security/integration additions (2026-12-01): 127.0.0.1-only bind, per-start uuid4 token,
append-only audit log meshforge_exec.log, and the single command entry point meshforge.command."""
import json
import os
import pathlib
import tempfile
import urllib.request

import meshforge
from meshforge import runtime as rt
from meshforge.core import execlog
from meshforge.mcp import config

ENV_LOG = "MESHFORGE_EXEC_LOG"


def _tmp_log():
    p = pathlib.Path(tempfile.mkdtemp(prefix="mf_execlog_")) / "meshforge_exec.log"
    os.environ[ENV_LOG] = str(p)
    return p


def _lines(p):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def _ensure_server():
    if rt.SERVER is None or not rt.SERVER.running:
        r = rt.start_server(56110)
        assert r["ok"], r
    return rt.SERVER


def test_server_binds_loopback_only():
    s = _ensure_server()
    host = s.httpd.server_address[0]
    assert host == "127.0.0.1", host
    assert s.endpoint.startswith("http://127.0.0.1:")


def test_token_is_new_per_process_and_not_reused_from_disk():
    old_session = config._SESSION_TOKEN
    try:
        config._SESSION_TOKEN = None                      # simulate a fresh Blender process
        config.token_path().write_text("f" * 64, encoding="utf-8")   # token left by an earlier run
        t1 = config.load_or_create_token()
        assert t1 != "f" * 64, "stale token from disk must not be reused"
        assert len(t1) == 32 and int(t1, 16) >= 0, "uuid4 hex expected"
        assert config.load_or_create_token() == t1 == config.current_token(), "stable within the process"
        assert config.token_path().read_text(encoding="utf-8").strip() == t1
        config._SESSION_TOKEN = None
        assert config.load_or_create_token() != t1, "next Blender start gets a different token"
    finally:
        config._SESSION_TOKEN = old_session
        if old_session:
            config.token_path().write_text(old_session, encoding="utf-8")


def test_running_server_rejects_previous_token():
    s = _ensure_server()
    stale = "0" * 32
    req = urllib.request.Request(s.endpoint, data=b'{"jsonrpc":"2.0","id":1,"method":"ping"}',
                                 headers={"Authorization": f"Bearer {stale}", "Content-Type": "application/json",
                                          "Accept": "application/json, text/event-stream"}, method="POST")
    try:
        urllib.request.urlopen(req, timeout=5)
        raise AssertionError("stale token accepted")
    except urllib.error.HTTPError as e:
        assert e.code == 401


def test_exec_log_is_append_only_and_records_every_command():
    p = _tmp_log()
    try:
        p.write_text('{"preexisting": true}\n', encoding="utf-8")
        before = p.read_bytes()
        ok = meshforge.command("geometry.primitive", {"kind": "cube", "name": "AuditCube"})
        assert ok["status"] == "ok", ok
        bad = meshforge.command("geometry.primitive", {"kind": "no_such_kind"})
        assert bad["status"] != "ok"
        meshforge.command("scene.measure", {"mode": "bbox", "objects": ["AuditCube"]})
        data = p.read_bytes()
        assert data.startswith(before), "existing records must never be rewritten"
        recs = _lines(p)
        assert recs[0] == {"preexisting": True}
        ops = [r["steps"][0]["op"] for r in recs[1:]]
        assert ops[:3] == ["geometry.primitive", "geometry.primitive", "scene.measure"], ops
        assert recs[1]["status"] == "ok" and recs[2]["status"] == "invalid" and recs[2]["steps"][0]["params"]
        assert all("ts" in r and "elapsed" in r for r in recs[1:])
    finally:
        os.environ.pop(ENV_LOG, None)


def test_exec_log_python_code_hash_and_token_redaction():
    p = _tmp_log()
    _ensure_server()
    tok = config.load_or_create_token()
    try:
        meshforge.command("system.execute_python", {"code": f"x = '{tok}'\nresult['n'] = 1"})  # refused (opt-in off) or run
        rec = _lines(p)[-1]
        st = rec["steps"][0]
        assert st["op"] == "system.execute_python" and len(st["code_sha256"]) == 64 and st["code_len"] > 0
        assert tok not in p.read_text(encoding="utf-8"), "token must be redacted from the audit log"
        assert "<REDACTED>" in st["code"]
    finally:
        os.environ.pop(ENV_LOG, None)


def test_default_log_location_temp_for_unsaved_file():
    os.environ.pop(ENV_LOG, None)
    import bpy
    assert not bpy.data.filepath
    assert execlog.log_path() == os.path.join(tempfile.gettempdir(), "meshforge_exec.log")


def test_single_registry_contains_all_migration_commands():
    names = [c["name"] for c in meshforge.commands()]
    assert len(names) == len(set(names)), "duplicate command names"
    for n in ("system.execute_python", "scene.rename", "scene.duplicate", "scene.set_visibility", "scene.set_parent",
              "analyze.mesh", "cleanup.make_manifold", "cleanup.degenerate", "cleanup.distorted", "edit.hollow",
              "edit.align_xy", "edit.scale_to_volume", "edit.scale_to_bounds", "scene.measure", "render.snapshot",
              "system.estimate", "anim.retarget", "export.asset"):
        assert n in names, n
    d = meshforge.describe("analyze.mesh")
    assert d["params_schema"]["type"] == "object" and "properties" in d["params_schema"]
    v = meshforge.command("analyze.mesh", {"objects": ["nope"]}, dry_run=True)
    assert v["status"] == "valid"


def test_command_accepts_python_tuples_like_json_lists():
    r = meshforge.command("geometry.mesh_from_data", {"name": "TupleTri", "vertices": [(0, 0, 0), (1, 0, 0), (0, 1, 0)],
                                                      "faces": [(0, 1, 2)]})
    assert r["status"] == "ok", r
