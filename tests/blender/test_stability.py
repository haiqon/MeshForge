"""P22 stability tests: concurrency, cancellation, idempotency, busy main thread, recovery, checkpoints, latency.
Assertions prefixed "DEFECT:" demonstrate a defect in src/ (see reports/P22_STABILITY.md)."""
import json
import pathlib
import statistics
import sys
import threading
import time

import bpy

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "tools"))
import fuzz_mcp as F  # noqa: E402

from meshforge.core import executor, ids, paths, transactions  # noqa: E402
from meshforge.core.dispatch import DISPATCHER  # noqa: E402
from meshforge.core.jobs import JOBS, TERMINAL  # noqa: E402
from meshforge.core.registry import operation  # noqa: E402


@operation(name="stab.make_cube", category="test", summary="test: cube (+material +image), optional failure",
           params={"name": {"type": "string", "default": "TC"},
                   "fail": {"type": "string", "enum": ["", "op", "runtime", "exit", "interrupt"], "default": ""}})
def _stab_make_cube(ctx, p):
    import bmesh
    me = bpy.data.meshes.new(p["name"])
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0); bm.to_mesh(me); bm.free()
    mat = bpy.data.materials.new(p["name"] + "_mat"); me.materials.append(mat)
    mat.use_nodes = True
    img = bpy.data.images.new(p["name"] + "_img", 8, 8)
    tex = mat.node_tree.nodes.new("ShaderNodeTexImage"); tex.image = img
    bpy.data.meshes.new(p["name"] + "_orphan")
    o = ctx.new_object(p["name"], me)
    if p["fail"] == "op":
        from meshforge.core.registry import OperationError
        raise OperationError("intentional", "test_failure")
    if p["fail"] == "runtime":
        raise RuntimeError("simulated bug")
    if p["fail"] == "exit":
        raise SystemExit(3)
    if p["fail"] == "interrupt":
        raise KeyboardInterrupt()
    return {"objects": [ctx.describe(o)]}


def _srv():
    import meshforge.runtime as rt
    from meshforge.mcp import config
    if rt.SERVER is None or not rt.SERVER.running:
        r = rt.start_server(F.free_port())
        assert r["ok"], r
    tok = config.load_or_create_token()
    F.WATCH["token"] = tok
    return rt.SERVER.port, tok


def _client(fn, timeout=90):
    return F.run_client(fn, DISPATCHER.pump, timeout)


def _counts():
    return {k: len(getattr(bpy.data, k)) for k in ("objects", "meshes", "materials", "images", "node_groups", "collections")}


def _managed():
    col = bpy.data.collections.get(ids.COLLECTION)
    return sorted(o.name for o in col.all_objects) if col else []


def _drain():
    for _ in range(200):
        if not DISPATCHER.pending():
            break
        DISPATCHER.pump(0.05)


# ------------------------------------------------------------------ concurrency
def test_concurrency_8_threads_50_mixed_calls():
    port, tok = _srv()
    NT, NC = 8, 50
    res = {}

    def worker(i):
        s = F.Session(port, tok)
        bad, made = [], []
        for k in range(NC):
            m = k % 6
            if m == 0:
                r = s.call("meshforge_ping")
            elif m == 1:
                r = s.call("meshforge_inspect_scene")
            elif m == 2:
                nm = f"T{i}_{k}"
                r = s.call("meshforge_execute_operation", {"operation": "stab.make_cube", "params": {"name": nm}})
                if r.well_formed and not r.rejected:
                    made.append(nm)
            elif m == 3:
                r = s.call("meshforge_execute_operation", {"operation": "nope.op", "params": {}})
                if not r.rejected:
                    bad.append((k, "invalid op accepted"))
            elif m == 4:
                r = s.call("meshforge_validate_recipe", {"recipe": {"meshdsl": 1, "steps": [{"op": "stab.make_cube"}]}})
            else:
                r = s.call("meshforge_status")
            if not r.well_formed or r.rpc.get("id") != r.expected_id:
                bad.append((k, r.brief()))
                s = F.Session(port, tok)
            elif m in (0, 1, 2, 4, 5) and r.rejected:
                bad.append((k, "unexpected error " + r.brief()))
        res[i] = (bad, made)

    def c():
        ts = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(NT)]
        t0 = time.time()
        [t.start() for t in ts]
        [t.join(100) for t in ts]
        assert not any(t.is_alive() for t in ts), "worker threads deadlocked"
        return time.time() - t0
    el = _client(c, 110)
    bad = [(i, b) for i, (b, _) in res.items() for b in b]
    made = [n for _, m in res.values() for n in m]
    print(f"INFO concurrency: {NT}x{NC} calls in {el:.1f}s, created={len(made)}, bad={len(bad)}")
    assert len(res) == NT and not bad, bad[:5]
    assert len(made) == NT * 8 and set(made) <= set(_managed()), (len(made), len(_managed()))
    assert DISPATCHER.pending() == 0
    assert len(JOBS._jobs) <= JOBS.keep and len(JOBS._idem) <= JOBS.keep


def test_job_store_bounded_under_flood():
    port, tok = _srv()

    def c():
        s = F.Session(port, tok)
        ok = 0
        for i in range(JOBS.keep + 150):
            r = s.call("meshforge_status", {"idempotency_key": f"flood{i}", "wait_seconds": 0})
            ok += bool(r.well_formed)
        return ok
    ok = _client(c, 90)
    _drain()
    assert ok == JOBS.keep + 150
    assert len(JOBS._jobs) <= JOBS.keep and len(JOBS._idem) <= JOBS.keep, (len(JOBS._jobs), len(JOBS._idem))


def test_cancellation_storm():
    port, tok = _srv()
    from meshforge.mcp.tools import Provider
    prov = Provider()
    _drain()
    jobs = []
    for i in range(30):  # queued while the main thread is not pumping
        rcp = {"meshdsl": 1, "steps": [{"op": "stab.make_cube", "params": {"name": f"CS{i}"}},
                                       {"op": "system.wait", "params": {"seconds": 0.5}}]}
        r = prov.call("meshforge_execute_recipe", {"recipe": rcp, "wait_seconds": 0}, "s")
        assert r.data["status"] == "queued", r.data
        jobs.append(r.data["job_id"])

    def c():
        def storm(off):
            s = F.Session(port, tok)
            for rep in range(3):
                for j in jobs[off::4] + jobs[::7] + ["job_doesnotexist", "", "x" * 5000]:
                    r = s.call("meshforge_cancel_job", {"job_id": j})
                    assert r.well_formed, r.brief()
        ts = [threading.Thread(target=storm, args=(o,), daemon=True) for o in range(4)]
        [t.start() for t in ts]
        [t.join(60) for t in ts]
        assert not any(t.is_alive() for t in ts), "cancel threads deadlocked"
        end = time.time() + 30
        while time.time() < end and any(JOBS.get(j).status not in TERMINAL for j in jobs):
            time.sleep(0.05)
    t0 = time.time()
    _client(c, 90)
    st = [JOBS.get(j).status for j in jobs]
    print(f"INFO cancel storm: {dict((s, st.count(s)) for s in set(st))} in {time.time() - t0:.1f}s")
    assert all(s in TERMINAL for s in st), st
    assert st.count("cancelled") >= 25, st
    for i, j in enumerate(jobs):
        exists = f"CS{i}" in bpy.data.objects
        assert exists == (JOBS.get(j).status == "done"), f"CS{i}: status {JOBS.get(j).status} but exists={exists}"
    assert DISPATCHER.pending() == 0


def test_idempotency_key_collision_across_sessions():
    port, tok = _srv()

    def c():
        a, b = F.Session(port, tok), F.Session(port, tok)
        ra = a.call("meshforge_execute_operation", {"operation": "stab.make_cube", "params": {"name": "IdemA"},
                                                    "idempotency_key": "p22-shared-key"})
        ra2 = a.call("meshforge_execute_operation", {"operation": "stab.make_cube", "params": {"name": "IdemA"},
                                                     "idempotency_key": "p22-shared-key"})
        rb = b.call("meshforge_execute_operation", {"operation": "stab.make_cube", "params": {"name": "IdemB"},
                                                    "idempotency_key": "p22-shared-key"})
        return ra, ra2, rb
    ra, ra2, rb = _client(c)
    assert ra.data["status"] == "ok" and ra2.data["job_id"] == ra.data["job_id"], "same-session replay must return the same job"
    assert len([o for o in bpy.data.objects if o.name.startswith("IdemA")]) == 1
    silently_reused = (not rb.rejected) and rb.data.get("job_id") == ra.data["job_id"] and "IdemB" not in bpy.data.objects
    assert not silently_reused, (
        "DEFECT: idempotency keys are global (core/jobs.py JobStore._idem) and not bound to session/operation/arguments: "
        "a different request from another session with the same key silently receives the first job's result "
        "and its own operation never runs")


def test_long_operation_returns_job_id_then_completes():
    port, tok = _srv()

    def c():
        s = F.Session(port, tok)
        t0 = time.time()
        r = s.call("meshforge_execute_recipe", {"wait_seconds": 0.3, "recipe": {"meshdsl": 1, "steps": [
            {"op": "stab.make_cube", "params": {"name": "Long"}}, {"op": "system.wait", "params": {"seconds": 1.5}}]}})
        first = time.time() - t0
        assert r.well_formed and not r.is_error and r.data["status"] in ("queued", "running") and r.data["job_id"], r.brief()
        end = time.time() + 15
        while time.time() < end:
            g = s.call("meshforge_get_job_status", {"job_id": r.data["job_id"]})
            if g.data["status"] not in ("queued", "running"):
                break
            time.sleep(0.1)
        return first, g
    first, g = _client(c)
    assert first < 1.2, f"call did not return near wait_seconds (took {first:.2f}s)"
    assert g.data["status"] == "ok" and not g.is_error and "Long" in bpy.data.objects, g.brief()


def test_ping_answers_while_main_thread_busy():
    port, tok = _srv()

    def c():
        s = F.Session(port, tok)
        r = s.call("meshforge_execute_operation", {"operation": "system.wait", "params": {"seconds": 3.5}, "wait_seconds": 0})
        jid = r.data["job_id"]
        end = time.time() + 5
        while time.time() < end and JOBS.get(jid).status != "running":
            time.sleep(0.02)
        time.sleep(2.4)
        t0 = time.time()
        p = s.call("meshforge_ping")
        dt = time.time() - t0
        q = s.call("meshforge_status", {"wait_seconds": 0.2})   # needs the main thread -> queued job, not a hang
        end = time.time() + 10
        while time.time() < end and JOBS.get(jid).status not in TERMINAL:
            time.sleep(0.05)
        return p, dt, q, s.call("meshforge_ping")
    p, dt, q, after = _client(c)
    assert p.well_formed and p.data["main_thread_responsive"] is False, p.brief()
    assert dt < 1.0, f"ping blocked for {dt:.2f}s while main thread was busy"
    assert q.well_formed and q.data["status"] == "queued" and q.data.get("job_id"), q.brief()
    assert after.data["main_thread_responsive"] is True


# ------------------------------------------------------------------ recovery
def test_failed_operations_leave_no_orphan_datablocks():
    executor.execute("stab.make_cube", {"name": "Keep"})
    c0, m0 = _counts(), _managed()
    for mode in ("op", "runtime", "exit", "interrupt"):
        r = executor.execute("stab.make_cube", {"name": "Bad_" + mode, "fail": mode})
        assert r["status"] == "failed" and r["rolled_back"], (mode, r)
        assert _counts() == c0 and _managed() == m0, f"orphans after fail={mode}: {c0} -> {_counts()}"
    from meshforge.core import meshdsl
    r = meshdsl.run({"meshdsl": 1, "steps": [{"op": "stab.make_cube", "params": {"name": "R1"}},
                                             {"op": "stab.make_cube", "params": {"name": "R2"}},
                                             {"op": "stab.make_cube", "params": {"name": "R3", "fail": "runtime"}}]})
    assert r["status"] == "failed" and _counts() == c0 and _managed() == m0, (r["status"], _counts())
    assert bpy.data.objects["Keep"].data.materials[0].name == "Keep_mat"


def test_failures_via_mcp_do_not_grow_tx_dir_or_break_server():
    port, tok = _srv()
    executor.execute("stab.make_cube", {"name": "Keep2"})
    tx = paths.sub("tx")
    n0, c0 = len(list(tx.iterdir())), _counts()

    def c():
        s = F.Session(port, tok)
        errs = 0
        for i in range(50):
            r = s.call("meshforge_execute_operation", {"operation": "stab.make_cube", "params": {
                "name": f"F{i}", "fail": ("op", "runtime", "exit", "interrupt")[i % 4]}})
            errs += bool(r.well_formed and r.is_error and r.data.get("rolled_back"))
        return errs, s.ping_ok()
    errs, alive = _client(c, 100)
    assert errs == 50 and alive, errs
    assert len(list(tx.iterdir())) == n0, f"tx dir grew: {n0} -> {len(list(tx.iterdir()))}"
    assert _counts() == c0 and _managed() == ["Keep2"]


def test_checkpoint_restore_after_manual_collection_delete():
    executor.execute("stab.make_cube", {"name": "CP_A"})
    cp = executor.execute("system.checkpoint_create", {"label": "p22manual"})["result"]["checkpoint"]
    col = bpy.data.collections[ids.COLLECTION]
    for o in list(col.all_objects):
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.data.collections.remove(col)
    assert _managed() == []
    r = executor.execute("system.checkpoint_restore", {"action": "restore", "checkpoint": cp["id"]})
    assert r["status"] == "ok", r
    assert _managed() == ["CP_A"] and len(bpy.data.objects["CP_A"].data.vertices) == 8
    assert bpy.data.collections[ids.COLLECTION].name in bpy.context.scene.collection.children
    for bad in ("..\\..\\x", "C:\\Windows\\x", "\\\\127.0.0.1\\c$\\x", "nope", "*", ""):
        r = executor.execute("system.checkpoint_restore", {"action": "restore", "checkpoint": bad})
        assert r["status"] == "failed" and r["error"]["code"] in ("not_found", "invalid_params"), (bad, r)
    assert _managed() == ["CP_A"]
    r = executor.execute("system.checkpoint_create", {"label": "..\\evil"})
    assert r["status"] == "invalid"


def test_corrupted_checkpoint_blend_clean_error_and_scene_intact():
    executor.execute("stab.make_cube", {"name": "CB_A"})
    cp = executor.execute("system.checkpoint_create", {"label": "p22corrupt"})["result"]["checkpoint"]
    executor.execute("stab.make_cube", {"name": "CB_B"})
    c0 = (len(bpy.data.objects), len(bpy.data.materials), len(bpy.data.objects["CB_B"].data.vertices))
    pathlib.Path(cp["path"]).write_bytes(b"BLENDER-garbage" + bytes(range(256)) * 20)
    r = executor.execute("system.checkpoint_restore", {"action": "restore", "checkpoint": cp["id"]})
    assert r["status"] == "failed", r
    now = (len(bpy.data.objects), len(bpy.data.materials), len(bpy.data.objects["CB_B"].data.vertices))
    assert _managed() == ["CB_A", "CB_B"] and now == c0, f"scene damaged by failed restore: {_managed()} {now}"
    pathlib.Path(cp["path"]).unlink()
    r2 = executor.execute("system.checkpoint_restore", {"action": "restore", "checkpoint": cp["id"]})
    assert r2["status"] == "failed" and r2["error"]["code"] == "checkpoint_missing" and _managed() == ["CB_A", "CB_B"]
    assert r["error"]["code"] != "internal_error", (
        "DEFECT: corrupted checkpoint .blend surfaces as internal_error with a traceback "
        f"({r['error']['message'][:80]!r}) instead of a clean checkpoint_corrupt error (core/transactions.py restore: "
        "bpy.data.libraries.load not guarded; managed collection is purged before the file is validated)")


def test_corrupted_checkpoint_json_does_not_break_other_checkpoints():
    executor.execute("stab.make_cube", {"name": "CJ_A"})
    cp = executor.execute("system.checkpoint_create", {"label": "p22good"})["result"]["checkpoint"]
    junk = paths.checkpoints() / "000-junk.json"
    defects = []
    try:
        for content, what in (("{not json", "invalid JSON"), ("[1, 2, 3]", "non-object JSON")):
            junk.write_text(content, encoding="utf-8")
            lst = executor.execute("system.checkpoint_restore", {"action": "list"})
            if lst["status"] != "ok":
                defects.append(f"list fails with {what} file (list_checkpoints): {lst['error']['message'][:70]}")
            r = executor.execute("system.checkpoint_restore", {"action": "restore", "checkpoint": cp["id"]})
            if r["status"] != "ok":
                defects.append(f"restore of a valid checkpoint fails with {what} file (load_checkpoint): {r['error']['message'][:70]}")
    finally:
        junk.unlink()
    assert _managed() == ["CJ_A"]
    assert not defects, "DEFECT: one unreadable *.json in checkpoints/ breaks checkpoint handling (core/transactions.py): " + "; ".join(defects)


# ------------------------------------------------------------------ performance smoke
def test_perf_200_sequential_calls_latency():
    port, tok = _srv()
    executor.execute("stab.make_cube", {"name": "Perf"})

    def c():
        s = F.Session(port, tok)
        out = {}
        for label, tool in (("ping(network thread)", "meshforge_ping"), ("inspect_scene(main thread)", "meshforge_inspect_scene")):
            ts = []
            for _ in range(200):
                t0 = time.perf_counter()
                r = s.call(tool)
                ts.append((time.perf_counter() - t0) * 1000)
                assert r.well_formed and not r.rejected, r.brief()
            ts.sort()
            out[label] = {"p50_ms": round(statistics.median(ts), 2), "p95_ms": round(ts[189], 2), "max_ms": round(ts[-1], 2)}
        return out
    out = _client(c, 120)
    print("PERF " + json.dumps(out))
    assert out["ping(network thread)"]["p95_ms"] < 250 and out["inspect_scene(main thread)"]["p95_ms"] < 1000, out


def test_zz_server_alive_no_leaks_and_stops():
    port, tok = _srv()
    assert _client(lambda: F.Session(port, tok).ping_ok())
    assert not F.WATCH["leaks"], f"token appeared in responses: {F.WATCH['leaks'][:3]}"
    assert DISPATCHER.pending() == 0 and len(JOBS._jobs) <= JOBS.keep
    import meshforge.runtime as rt
    n_threads = threading.active_count()
    rt.stop_server()
    assert rt.SERVER is None
    try:
        import socket
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        raise AssertionError("port still accepting connections after stop_server()")
    except OSError:
        pass
    print(f"INFO threads at stop: {n_threads}")



def test_mcp_restore_checkpoint_tool_restores_by_id():
    """Backlog #33: meshforge_restore_checkpoint {"checkpoint": id} returned the list and restored nothing."""
    from meshforge.mcp.tools import Provider
    prov = Provider()
    _drain()
    executor.execute("stab.make_cube", {"name": "RC_A"})
    out = {}

    def c():
        out["cp"] = prov.call("meshforge_create_checkpoint", {"label": "mcp33"}, "s33")
        out["cube"] = prov.call("meshforge_execute_operation",
                                {"operation": "stab.make_cube", "params": {"name": "RC_B"}}, "s33")
        out["mid"] = prov.call("meshforge_status", {}, "s33")
        cid = out["cp"].data["result"]["checkpoint"]["id"]
        out["restore"] = prov.call("meshforge_restore_checkpoint", {"checkpoint": cid}, "s33")
        out["after"] = prov.call("meshforge_status", {}, "s33")
        out["list"] = prov.call("meshforge_restore_checkpoint", {}, "s33")
        out["by_label"] = prov.call("meshforge_restore_checkpoint", {"checkpoint": "mcp33", "action": "restore"}, "s33")
        out["ambiguous"] = prov.call("meshforge_restore_checkpoint", {"checkpoint": cid, "action": "list"}, "s33")
        out["missing"] = prov.call("meshforge_restore_checkpoint", {"checkpoint": "no_such_checkpoint"}, "s33")
    _client(c, 90)
    cid = out["cp"].data["result"]["checkpoint"]["id"]
    assert out["cube"].data["status"] == "ok" and out["mid"].data["managed_objects"] == ["RC_A", "RC_B"], out["mid"].data
    r = out["restore"]
    assert not r.is_error and r.data["status"] == "ok", r.data
    assert r.data["result"]["action"] == "restore" and r.data["result"]["checkpoint"] == cid, r.data
    assert "checkpoints" not in r.data["result"]
    assert out["after"].data["managed_objects"] == ["RC_A"], out["after"].data
    assert _managed() == ["RC_A"] and "RC_B" not in bpy.data.objects
    lst = out["list"].data
    assert lst["status"] == "ok" and lst["result"]["action"] == "list"
    assert any(x["id"] == cid for x in lst["result"]["checkpoints"]), lst
    assert out["by_label"].data["status"] == "ok" and out["by_label"].data["result"]["action"] == "restore"
    assert out["ambiguous"].is_error and out["ambiguous"].data["error"]["code"] == "invalid_params", out["ambiguous"].data
    assert out["missing"].is_error and out["missing"].data["error"]["code"] == "not_found", out["missing"].data
    assert _managed() == ["RC_A"]
    tool = next(t for t in prov.list_tools() if t["name"] == "meshforge_restore_checkpoint")
    assert "default" not in tool["inputSchema"]["properties"]["action"]
