"""P03 core: schema, transactions, rollback, cancellation, idempotency, checkpoints, MeshDSL, MCP over HTTP."""
import json
import threading
import time
import urllib.request

import bpy

from helpers import run, run_fail
from meshforge.core import executor, ids, meshdsl, registry
from meshforge.core.dispatch import DISPATCHER
from meshforge.core.registry import OperationError, operation


@operation(name="test.make_cube", category="test", summary="test: create a cube mesh",
           params={"name": {"type": "string", "default": "TCube"}, "fail": {"type": "boolean", "default": False}})
def _make_cube(ctx, p):
    import bmesh
    me = bpy.data.meshes.new(p["name"])
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0); bm.to_mesh(me); bm.free()
    mat = bpy.data.materials.new(p["name"] + "_mat"); me.materials.append(mat)
    o = ctx.new_object(p["name"], me)
    if p["fail"]:
        raise OperationError("intentional failure after mutation", "test_failure")
    return {"objects": [ctx.describe(o)]}


@operation(name="test.edit_cube", category="test", summary="test: move verts then optionally crash",
           params={"object": {"type": "string"}, "crash": {"type": "boolean", "default": False}}, required=["object"])
def _edit_cube(ctx, p):
    o = ctx.resolve(p["object"], managed=True)
    for v in o.data.vertices:
        v.co.z += 5.0
    ids.bump(o)
    if p["crash"]:
        raise ZeroDivisionError("simulated bug")
    return {"objects": [ctx.describe(o)]}


def _managed_names():
    col = bpy.data.collections.get(ids.COLLECTION)
    return sorted(o.name for o in col.all_objects) if col else []


def test_schema_rejects_before_mutation():
    r = executor.execute("test.make_cube", {"name": 5})
    assert r["status"] == "invalid" and _managed_names() == []
    r = executor.execute("nope.nothing", {})
    assert r["status"] == "invalid" and r["errors"][0]["code"] == "unknown_operation"
    r = executor.execute("test.make_cube", {"bogus": 1})
    assert r["status"] == "invalid" and "unknown property" in json.dumps(r)


def test_rollback_on_failure_removes_new_object_and_datablocks():
    run("test.make_cube", name="Keep")
    nmesh, nmat = len(bpy.data.meshes), len(bpy.data.materials)
    r = executor.execute("test.make_cube", {"name": "Bad", "fail": True})
    assert r["status"] == "failed" and r["rolled_back"], r
    assert _managed_names() == ["Keep"], _managed_names()
    assert len(bpy.data.meshes) == nmesh and len(bpy.data.materials) == nmat
    assert bpy.data.objects["Keep"].data.materials[0].name == "Keep_mat"


def test_rollback_restores_edited_geometry_after_crash():
    run("test.make_cube", name="E")
    z0 = sorted(v.co.z for v in bpy.data.objects["E"].data.vertices)
    uuid0 = bpy.data.objects["E"][ids.UUID_KEY]
    r = executor.execute("test.edit_cube", {"object": "E", "crash": True})
    assert r["status"] == "failed" and r["error"]["code"] == "internal_error"
    o = bpy.data.objects["E"]
    assert sorted(v.co.z for v in o.data.vertices) == z0
    assert o[ids.UUID_KEY] == uuid0, "UUID must survive rollback"
    assert o.data.name == "E", o.data.name


def test_user_objects_are_protected():
    me = bpy.data.meshes.new("UserMesh")
    user = bpy.data.objects.new("UserObj", me)
    bpy.context.scene.collection.objects.link(user)
    r = executor.execute("test.edit_cube", {"object": "UserObj"})
    assert r["status"] == "failed" and r["error"]["code"] == "not_managed"
    res = run("scene.adopt", object="UserObj")
    assert res["objects"][0]["managed"] and res["objects"][0]["name"] == "UserObj_mf"
    # rollback of a later failure must not delete the user's object
    executor.execute("test.make_cube", {"name": "X", "fail": True})
    assert "UserObj" in bpy.data.objects


def test_revision_conflict():
    o = run("test.make_cube", name="R")["objects"][0]
    run("scene.transform", object=o["uuid"], location=[1, 2, 3], expected_revision=o["revision"])
    r = executor.execute("scene.transform", {"object": "R", "location": [0, 0, 0], "expected_revision": o["revision"]})
    assert r["status"] == "failed" and r["error"]["code"] == "revision_conflict"
    assert tuple(bpy.data.objects["R"].location) == (1, 2, 3)


def test_persistent_checkpoint_restore():
    run("test.make_cube", name="A")
    cp = run("system.checkpoint_create", label="before_b")["checkpoint"]
    run("test.make_cube", name="B")
    run("scene.transform", object="A", location=[9, 9, 9])
    assert _managed_names() == ["A", "B"]
    run("system.checkpoint_restore", action="restore", checkpoint=cp["id"])
    assert _managed_names() == ["A"], _managed_names()
    assert tuple(bpy.data.objects["A"].location) == (0, 0, 0)
    lst = run("system.checkpoint_restore", action="list")["checkpoints"]
    assert any(c["id"] == cp["id"] for c in lst)


def _pump_until(pred, timeout=10):
    end = time.time() + timeout
    while time.time() < end and not pred():
        DISPATCHER.pump(0.05)
        time.sleep(0.005)


def test_cancellation_running_job_rolls_back():
    from meshforge.mcp.tools import Provider
    prov = Provider()
    out = {}
    recipe = {"meshdsl": 1, "steps": [{"op": "test.make_cube", "params": {"name": "C1"}},
                                      {"op": "system.wait", "params": {"seconds": 5}}]}
    t = threading.Thread(target=lambda: out.setdefault("r", prov.call("meshforge_execute_recipe",
                                                                      {"recipe": recipe, "wait_seconds": 20}, "s")))
    from meshforge.core.jobs import JOBS

    def canceller():  # runs off the main thread while the main thread executes the recipe
        end = time.time() + 10
        while time.time() < end:
            running = [j for j in JOBS.recent(3) if j["status"] == "running"]
            if running:
                time.sleep(0.3)
                JOBS.cancel(running[0]["job_id"])
                return
            time.sleep(0.02)
    t.start()
    threading.Thread(target=canceller, daemon=True).start()
    _pump_until(lambda: not t.is_alive(), 15)
    t.join(1)
    data = out["r"].data
    assert data["status"] == "cancelled", data
    assert data["rolled_back"] and "C1" not in bpy.data.objects


def test_cancel_queued_job_never_runs_and_idempotency():
    from meshforge.mcp.tools import Provider
    from meshforge.core.jobs import JOBS
    prov = Provider()
    r = prov.call("meshforge_execute_operation", {"operation": "test.make_cube", "params": {"name": "Q"},
                                                  "wait_seconds": 0, "idempotency_key": "k1"}, "s")
    assert r.data["status"] == "queued"
    JOBS.cancel(r.data["job_id"])
    DISPATCHER.pump(0.1)
    assert "Q" not in bpy.data.objects
    r2 = prov.call("meshforge_execute_operation", {"operation": "test.make_cube", "params": {"name": "Q"},
                                                   "wait_seconds": 0, "idempotency_key": "k1"}, "s")
    assert r2.data.get("job_id") == r.data["job_id"], "same idempotency key must return the same job"


def test_meshdsl_dry_run_refs_repeat_and_rollback():
    recipe = {"meshdsl": 1, "name": "t", "vars": {"nm": "D0"},
              "steps": [{"id": "a", "op": "test.make_cube", "params": {"name": "$nm"}},
                        {"op": "scene.transform", "repeat": {"var": "x", "values": [1, 2, 3]},
                         "params": {"object": "@a.objects.0.uuid", "location": ["$x", 0, 0]}}]}
    v = meshdsl.run(recipe, dry_run=True)
    assert v["status"] == "valid" and v["expanded_steps"] == 4, v
    assert bpy.data.objects.get("D0") is None
    r = meshdsl.run(recipe)
    assert r["status"] == "ok", r
    assert tuple(bpy.data.objects["D0"].location) == (3, 0, 0)
    bad = {"meshdsl": 1, "steps": [{"op": "scene.transform", "params": {"object": "@later.x"}},
                                   {"id": "later", "op": "test.make_cube"}]}
    assert meshdsl.run(bad)["status"] == "invalid"
    unknown = {"meshdsl": 1, "steps": [{"op": "test.make_cube", "params": {"name": "Z"}}, {"op": "evil.exec"}]}
    assert meshdsl.run(unknown)["status"] == "invalid" and "Z" not in bpy.data.objects
    failing = {"meshdsl": 1, "steps": [{"op": "test.make_cube", "params": {"name": "F1"}},
                                       {"op": "test.make_cube", "params": {"name": "F2", "fail": True}}]}
    r = meshdsl.run(failing)
    assert r["status"] == "failed" and r["rolled_back"] and "F1" not in bpy.data.objects


def _rpc(url, token, body, sid=None, extra=None):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
         "MCP-Protocol-Version": "2025-06-18"}
    if token is not None:
        h["Authorization"] = f"Bearer {token}"
    if sid:
        h["Mcp-Session-Id"] = sid
    h.update(extra or {})
    req = urllib.request.Request(url, json.dumps(body).encode(), h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, None, e.headers


def test_mcp_http_protocol_auth_and_tool_call():
    import meshforge.runtime as rt
    from meshforge.mcp import config
    rt.stop_server()
    r = rt.start_server(56123)
    assert r["ok"], r
    url, tok = rt.SERVER.endpoint, config.load_or_create_token()
    res = {}

    def client():
        res["noauth"] = _rpc(url, None, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})[0]
        res["badtok"] = _rpc(url, "x" * 43, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})[0]
        res["badhost"] = _rpc(url, tok, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                              extra={"Host": "evil.example.com"})[0]
        res["badorigin"] = _rpc(url, tok, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                                extra={"Origin": "http://evil.example.com"})[0]
        st, body, hdr = _rpc(url, tok, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                   "clientInfo": {"name": "t", "version": "0"}}})
        sid = hdr["Mcp-Session-Id"]
        res["init"] = (st, body)
        res["nosession"] = _rpc(url, tok, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})[0]
        _rpc(url, tok, {"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
        res["list"] = _rpc(url, tok, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, sid)[1]
        res["ping"] = _rpc(url, tok, {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                      "params": {"name": "meshforge_ping", "arguments": {}}}, sid)[1]
        res["exec"] = _rpc(url, tok, {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                      "params": {"name": "meshforge_execute_operation",
                                                 "arguments": {"operation": "test.make_cube", "params": {"name": "Net"}}}}, sid)[1]
        res["unknown_tool"] = _rpc(url, tok, {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                                              "params": {"name": "bpy_exec", "arguments": {}}}, sid)[1]
        res["big"] = _rpc(url, tok, {"jsonrpc": "2.0", "id": 7, "method": "ping", "params": {"pad": "x" * 3_000_000}}, sid)[0]
        res["done"] = True

    t = threading.Thread(target=client)
    t.start()
    _pump_until(lambda: res.get("done"), 30)
    t.join(2)
    rt.stop_server()
    assert res["noauth"] == 401 and res["badtok"] == 401, res
    assert res["badhost"] == 403 and res["badorigin"] == 403, res
    assert res["init"][0] == 200 and res["init"][1]["result"]["protocolVersion"] == "2025-06-18"
    assert res["nosession"] == 400
    names = {t["name"] for t in res["list"]["result"]["tools"]}
    assert {"meshforge_ping", "meshforge_execute_operation", "meshforge_inspect_scene"} <= names, names
    assert json.loads(res["ping"]["result"]["content"][0]["text"])["main_thread_responsive"] is True
    ex = json.loads(res["exec"]["result"]["content"][0]["text"])
    assert ex["status"] == "ok" and "Net" in bpy.data.objects, ex
    assert "error" in res["unknown_tool"] and res["big"] == 413


def test_asset_scoping_save_file_and_compact_recipe():
    r = run("asset.create", asset="T_asset", brief={"purpose": "test"})
    assert r["collection"] == "MF_T_asset"
    o = run("test.make_cube", name="InAsset")["objects"][0]
    assert "InAsset" in bpy.data.collections["MF_T_asset"].objects
    assert [x["name"] for x in run("scene.inspect", scope="asset")["objects"]] == ["InAsset"]
    sv = run("asset.save_file", asset="T_asset", filename="recipe.json", json={"meshdsl": 1})
    import json as _j, pathlib
    assert _j.loads(pathlib.Path(sv["path"]).read_text())["meshdsl"] == 1
    assert run_fail("asset.save_file", asset="T_asset", filename="..evil.py", content="x")["status"] in ("invalid", "failed")
    assert run_fail("asset.save_file", asset="T_asset", filename="x.py", content="x")["status"] in ("invalid", "failed")
    run("asset.activate", asset=None)
    run("test.make_cube", name="Loose")
    assert "Loose" not in bpy.data.collections["MF_T_asset"].objects
    rec = {"meshdsl": 1, "steps": [{"id": "a", "op": "test.make_cube", "params": {"name": "C2"}}]}
    res = meshdsl.run(rec)
    assert set(res["results"]["a"]["objects"][0]) == {"name", "uuid", "revision", "dimensions"}, res["results"]
    # rollback must keep the asset sub-collection structure
    run("asset.activate", asset="T_asset")
    executor.execute("test.make_cube", {"name": "Bad", "fail": True})
    assert "InAsset" in bpy.data.collections["MF_T_asset"].objects


def test_validate_recipe_status_valid_and_flags():
    # BACKLOG #2: validation reports status "valid" (nothing ran, so not "ok") + explicit booleans, also via MCP
    from meshforge.mcp.tools import Provider
    recipe = {"meshdsl": 1, "steps": [{"id": "a", "op": "test.make_cube", "params": {"name": "V0"}}]}
    v = meshdsl.run(recipe, dry_run=True)
    assert v["status"] == "valid" and v["valid"] is True and v["executed"] is False, v
    assert v["steps"] == [{"id": "a", "op": "test.make_cube", "label": "steps[0]"}]
    assert "V0" not in bpy.data.objects
    prov = Provider()
    for tool, args in (("meshforge_validate_recipe", {"recipe": recipe}),
                       ("meshforge_execute_recipe", {"recipe": recipe, "dry_run": True})):
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("r", prov.call(tool, dict(args, wait_seconds=20), "s")))
        t.start()
        while t.is_alive():
            DISPATCHER.pump(0.05)
        r = out["r"]
        assert not r.is_error and r.data["status"] == "valid" and r.data["valid"] is True, (tool, r.data)
        assert r.data["executed"] is False and r.data["expanded_steps"] == 1 and "V0" not in bpy.data.objects
    bad = meshdsl.run({"meshdsl": 1, "steps": [{"op": "test.make_cube", "params": {"name": 5}}]}, dry_run=True)
    assert bad["status"] == "invalid" and bad["valid"] is False and bad["executed"] is False
    done = meshdsl.run(recipe)
    assert done["status"] == "ok" and done["valid"] is True and done["executed"] is True
    desc = {t["name"]: t["description"] for t in prov.list_tools()}
    assert "'valid'" in desc["meshforge_validate_recipe"]


def test_recipe_errors_name_step_id_and_op():
    # BACKLOG #3: every recipe error identifies the step by label, index, id and op (not only steps[N])
    recipe = {"meshdsl": 1, "steps": [
        {"id": "base", "op": "test.make_cube", "params": {"name": "R0"}},
        {"id": "broken", "op": "test.make_cube", "params": {"name": 7}},
        {"id": "rep", "op": "scene.transform", "repeat": {"var": "x", "values": [1, 2]},
         "params": {"object": "$missing", "location": ["$x", 0, 0]}},
        {"op": "scene.transform", "params": {"object": "@nowhere.objects.0.name"}},
        {"id": "base", "op": "test.make_cube"},
        {"id": "evil", "op": "Evil.<script>"}]}
    r = meshdsl.run(recipe)
    assert r["status"] == "invalid" and "R0" not in bpy.data.objects
    by = {}
    for e in r["errors"]:
        by.setdefault(e["step"], []).append(e)
    e = by["steps[1]"][0]
    assert (e["index"], e["id"], e["op"], e["code"]) == (1, "broken", "test.make_cube", "invalid_params"), e
    assert e["message"].startswith("steps[1] (op test.make_cube, id 'broken'): "), e
    e = by["steps[2]#1"][0]
    assert (e["index"], e["id"], e["op"]) == (2, "rep_1", "scene.transform"), e
    assert e["message"].startswith("steps[2]#1 (op scene.transform, id 'rep_1'): params.object: unknown variable")
    e = by["steps[3]"][0]
    assert e["id"] is None and e["message"].startswith("steps[3] (op scene.transform): params.object: reference")
    dup = [x for x in by["steps[4]"] if "duplicate id" in x["message"]][0]
    assert dup["id"] == "base" and dup["op"] == "test.make_cube" and "id 'base'" in dup["message"]
    e = by["steps[5]"][0]                                   # unregistered op names are never echoed in messages
    assert e["code"] == "unknown_operation" and "script" not in e["message"] and "id 'evil'" in e["message"]
    # run-time failure: the error itself names the failing step, its op and the object it worked on
    run("test.make_cube", name="RT")
    rt = meshdsl.run({"meshdsl": 1, "steps": [
        {"id": "ok1", "op": "test.make_cube", "params": {"name": "RT2"}},
        {"id": "boom", "op": "test.edit_cube", "params": {"object": "RT", "crash": True}}]})
    assert rt["status"] == "failed" and rt["rolled_back"] and "RT2" not in bpy.data.objects
    assert (rt["failed_step"], rt["failed_step_id"], rt["failed_op"]) == ("steps[1]", "boom", "test.edit_cube"), rt
    assert rt["error"]["step"] == {"step": "steps[1]", "index": 1, "id": "boom", "op": "test.edit_cube",
                                   "object": "RT"}, rt["error"]
    assert rt["error"]["message"].startswith("steps[1] (op test.edit_cube, id 'boom') on object 'RT': "), rt["error"]
    # a reference that cannot be resolved at run time is attributed to its step as well
    rr = meshdsl.run({"meshdsl": 1, "steps": [
        {"id": "a", "op": "test.make_cube", "params": {"name": "RT3"}},
        {"id": "mv", "op": "scene.transform", "params": {"object": "@a.objects.5.name"}}]})
    assert rr["status"] == "failed" and rr["failed_step_id"] == "mv" and rr["failed_op"] == "scene.transform"
    assert rr["error"]["step"]["id"] == "mv" and "RT3" not in bpy.data.objects


def test_recipe_step_limit_is_documented_and_enforced():
    """Backlog #18: the 256-expanded-step limit is stated in the recipe tool descriptions and in the error."""
    from meshforge.mcp.tools import Provider
    assert meshdsl.MAX_STEPS == 256 and meshdsl.MAX_REPEAT == 64
    tools = {t["name"]: t["description"] for t in Provider().list_tools()}
    for name in ("meshforge_execute_recipe", "meshforge_validate_recipe"):
        d = tools[name]
        assert "256 steps" in d and "repeat" in d and "64" in d and "several recipes" in d, d
    step = lambda i, n: {"op": "test.make_cube", "repeat": {"var": "k", "values": list(range(n))},   # noqa: E731
                         "params": {"name": f"L{i}"}}
    ok = meshdsl.run({"meshdsl": 1, "steps": [step(i, 64) for i in range(4)]}, dry_run=True)
    assert ok["status"] == "valid" and ok["expanded_steps"] == 256, ok
    over = {"meshdsl": 1, "steps": [step(i, 64) for i in range(4)] + [step(9, 1)]}
    for r in (meshdsl.run(over, dry_run=True), meshdsl.run(over)):
        assert r["status"] == "invalid" and r["executed"] is False, r
        msg = " ".join(e["message"] for e in r["errors"])
        assert "256" in msg and "several recipes" in msg, msg
    assert not _managed_names()


def test_mcp_render_tool_returns_sheet_path():
    """Backlog #23: meshforge_render (render.contact_sheet) names the composed sheet file in its result."""
    import os
    from meshforge.mcp.tools import Provider
    executor.execute("test.make_cube", {"name": "RC"})
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("r", Provider().call(
        "meshforge_render", {"cell_resolution": 128, "wait_seconds": 120}, "s")))
    t.start()
    _pump_until(lambda: not t.is_alive(), 120)
    t.join(1)
    res = out["r"]
    assert res.data["status"] == "ok", res.data
    r = res.data["result"]
    assert r["sheet"] == r["path"] == r["images"][0] and r["sheet"] not in r["views"].values()
    assert os.path.isabs(r["sheet"]) and os.path.isfile(r["sheet"]) and r["sheet"].lower().endswith(".png")
    assert open(r["sheet"], "rb").read(8) == b"\x89PNG\r\n\x1a\n"
    assert len(res.images) == 1 and res.images[0][0] == open(r["sheet"], "rb").read()
    v = executor.execute("render.view", {"view": "front", "resolution": 96})["result"]
    assert v["path"] == v["images"][0] and os.path.isfile(v["path"])


# ------------------------------------------------------------------ backlog #56 (B08)
def test_scene_inspect_paging_and_auxiliary_filter():
    for i in range(7):
        executor.execute("test.make_cube", {"name": f"Pg_{i}"})
    bpy.data.objects["Pg_3"][ids.ROLE_KEY] = "collision"
    bpy.data.objects["Pg_5"][ids.ROLE_KEY] = "lod"
    e = bpy.data.objects.new("Pg_empty", None)
    ids.managed_collection().objects.link(e)
    full = run("scene.inspect")
    assert full["count"] == 8 and full["returned"] == 8 and not full["truncated"] and full["next_offset"] is None
    assert [o["name"] for o in full["objects"]] == sorted(o["name"] for o in full["objects"])
    assert full["auxiliary"] == {"count": 2, "included": True} and full["metrics"]["triangles_base_mesh"] == 7 * 12
    assert full["metrics"]["objects_by_type"] == {"MESH": 7, "EMPTY": 1}
    assert {o["name"]: o.get("role") for o in full["objects"]}["Pg_3"] == "collision"
    # walk the pages: every object exactly once, in order
    seen, off, pages = [], 0, 0
    while off is not None:
        pg = run("scene.inspect", limit=3, offset=off)
        assert pg["offset"] == off and pg["count"] == 8 and pg["returned"] == len(pg["objects"]) <= 3
        assert pg["metrics"]["triangles_base_mesh"] == 7 * 12          # totals describe the whole listing
        seen += [o["name"] for o in pg["objects"]]
        assert pg["truncated"] == (pg["next_offset"] is not None)
        off, pages = pg["next_offset"], pages + 1
    assert pages == 3 and seen == [o["name"] for o in full["objects"]]
    past = run("scene.inspect", limit=3, offset=50)
    assert past["objects"] == [] and past["returned"] == 0 and not past["truncated"] and past["count"] == 8
    # filters
    no_aux = run("scene.inspect", include_auxiliary=False)
    assert no_aux["count"] == 6 and "Pg_3" not in [o["name"] for o in no_aux["objects"]]
    assert no_aux["auxiliary"] == {"count": 2, "included": False}
    assert no_aux["metrics"]["triangles_base_mesh"] == 5 * 12
    only = run("scene.inspect", types=["EMPTY"])
    assert [o["name"] for o in only["objects"]] == ["Pg_empty"] and only["count"] == 1
    assert run_fail("scene.inspect", offset=-1)["status"] != "ok"
    assert run_fail("scene.inspect", limit=0)["status"] != "ok"


def test_mcp_inspect_scene_tool_accepts_paging_and_include_auxiliary():
    from meshforge.mcp.tools import Provider
    for i in range(5):
        executor.execute("test.make_cube", {"name": f"Mi_{i}"})
    bpy.data.objects["Mi_1"][ids.ROLE_KEY] = "collision"
    prov = Provider()
    schema = next(t for t in prov.list_tools() if t["name"] == "meshforge_inspect_scene")["inputSchema"]
    assert {"scope", "limit", "offset", "include_auxiliary", "types"} <= set(schema["properties"])
    out = {}

    def client():
        out["a"] = prov.call("meshforge_inspect_scene", {"include_auxiliary": False, "limit": 2, "offset": 2}, "s")
        out["b"] = prov.call("meshforge_inspect_scene", {"include_auxiliary": True}, "s")
        out["bad"] = prov.call("meshforge_inspect_scene", {"include_aux": False}, "s")

    t = threading.Thread(target=client)
    t.start()
    _pump_until(lambda: not t.is_alive(), 60)
    t.join(1)
    a = out["a"].data
    assert a["status"] == "ok", a                                   # B08: was rejected as an unknown property
    ra = a["result"]
    assert [o["name"] for o in ra["objects"]] == ["Mi_3", "Mi_4"] and ra["count"] == 4 and ra["offset"] == 2
    assert ra["next_offset"] is None and ra["auxiliary"] == {"count": 1, "included": False}
    rb = out["b"].data["result"]
    assert rb["count"] == 5 and "Mi_1" in [o["name"] for o in rb["objects"]]
    assert out["bad"].data["status"] == "invalid" and out["bad"].is_error


# ---------------------------------------------------------------- scene CRUD: rename / duplicate / visibility / parent
def _user_object(name="UserThing"):
    o = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    bpy.context.scene.collection.objects.link(o)
    return o


def test_scene_rename():
    a = run("test.make_cube", name="RenA")["objects"][0]
    run("test.make_cube", name="RenB")
    rev0, srev0 = a["revision"], ids.scene_rev()
    r = run("scene.rename", object="RenA", name="Crate_A")
    d = r["objects"][0]
    assert d["name"] == "Crate_A" and r["previous_name"] == "RenA" and d["uuid"] == a["uuid"]
    assert d["revision"] == rev0 + 1 and ids.scene_rev() > srev0
    assert "RenA" not in bpy.data.objects and bpy.data.objects["Crate_A"].data.name == "RenA" and r["data_name"] is None
    assert run("scene.inspect_object", object=a["uuid"])["objects"][0]["name"] == "Crate_A"      # UUID still resolves
    r = run("scene.rename", object="Crate_A", name="Crate_B", rename_data=True)
    assert r["data_name"] == "Crate_B" and bpy.data.objects["Crate_B"].data.name == "Crate_B"
    # taken name is an error, never a silent ".001"
    e = run_fail("scene.rename", object="Crate_B", name="RenB")
    assert e["error"]["code"] == "already_exists" and "Crate_B" in bpy.data.objects and "RenB.001" not in bpy.data.objects
    assert run_fail("scene.rename", object="Crate_B", name="X", expected_revision=999)["error"]["code"] == "revision_conflict"
    assert executor.execute("scene.rename", {"object": "Crate_B", "name": "bad/name"})["status"] == "invalid"
    assert executor.execute("scene.rename", {"object": "Crate_B", "name": "n" * 64})["status"] == "invalid"
    # shared data is not renamed
    run("scene.duplicate", object="Crate_B", linked=True, name="Crate_L")
    r = executor.execute("scene.rename", {"object": "Crate_B", "name": "Crate_C", "rename_data": True})
    assert r["status"] == "ok" and r["result"]["data_name"] is None and any("shared" in w for w in r["warnings"])
    assert bpy.data.objects["Crate_C"].data.name == "Crate_B"
    # user objects are never renamed
    _user_object()
    assert run_fail("scene.rename", object="UserThing", name="Mine")["error"]["code"] == "not_managed"
    assert "UserThing" in bpy.data.objects and "Mine" not in bpy.data.objects


def test_scene_duplicate_full_and_linked():
    src = run("test.make_cube", name="Src")["objects"][0]
    so = bpy.data.objects["Src"]
    so.location = (1, 2, 3)
    so["custom"] = 7
    srev = ids.scene_rev()
    r = run("scene.duplicate", object="Src")
    d = r["objects"][0]
    co = bpy.data.objects[d["name"]]
    assert d["name"] == "Src_copy" and d["managed"] and d["uuid"] != src["uuid"] and d["revision"] >= 1
    assert r["linked"] is False and co.data is not so.data and r["metrics"]["data_users"] == 1
    assert len(co.data.vertices) == 8 and co["custom"] == 7 and co["mf_duplicate_of"] == "Src"
    assert d["location"] == [1, 2, 3] and ids.scene_rev() > srev
    co.data.vertices[0].co.z += 10                                   # independent geometry
    assert abs(so.data.vertices[0].co.z - co.data.vertices[0].co.z) > 9
    assert co.data.materials[0] is so.data.materials[0]             # documented: materials stay shared
    # linked duplicate shares data; offset is world-space
    r = run("scene.duplicate", object="Src", linked=True, name="Src_L", offset=[10, 0, 0])
    lo = bpy.data.objects["Src_L"]
    assert r["linked"] is True and lo.data is so.data and r["metrics"]["data_users"] == 2
    assert r["objects"][0]["location"] == [11, 2, 3] and tuple(so.location) == (1, 2, 3)
    # default names never collide; explicit collision is an error
    assert run("scene.duplicate", object="Src")["objects"][0]["name"] == "Src_copy_002"
    assert run_fail("scene.duplicate", object="Src", name="Src_L")["error"]["code"] == "already_exists"
    # goes into the active asset collection
    run("asset.create", asset="dupasset", brief={"t": 1})
    r = run("scene.duplicate", object="Src", name="Src_in_asset")
    assert r["collection"] == "MF_dupasset" and "Src_in_asset" in bpy.data.collections["MF_dupasset"].objects
    assert "Src" not in bpy.data.collections["MF_dupasset"].objects
    # explicit collection must be inside MESHFORGE
    bpy.context.scene.collection.children.link(bpy.data.collections.new("UserCol"))
    assert run_fail("scene.duplicate", object="Src", collection="UserCol")["error"]["code"] == "not_managed"
    assert run_fail("scene.duplicate", object="Src", collection="Nope")["error"]["code"] == "not_found"
    # parented source + offset: the copy keeps the parent and lands at world position + offset
    run("test.make_cube", name="Par")
    bpy.data.objects["Par"].location = (0, 0, 5)
    run("scene.set_parent", object="Src", parent="Par")
    r = run("scene.duplicate", object="Src", name="Src_P", offset=[0, 1, 0])
    po = bpy.data.objects["Src_P"]
    assert po.parent is not None and po.parent.name == "Par"
    assert [round(v, 5) for v in po.matrix_world.translation] == [1, 3, 3]
    # user objects: adopt first
    _user_object()
    assert run_fail("scene.duplicate", object="UserThing")["error"]["code"] == "not_managed"
    # failure inside a recipe rolls the duplicate back
    n = len(bpy.data.objects)
    res = meshdsl.run({"meshdsl": 1, "steps": [{"op": "scene.duplicate", "params": {"object": "Src", "name": "Gone"}},
                                               {"op": "test.make_cube", "params": {"name": "F", "fail": True}}]})
    assert res["status"] == "failed" and "Gone" not in bpy.data.objects and len(bpy.data.objects) == n


def test_scene_set_visibility():
    a = run("test.make_cube", name="VisA")["objects"][0]
    run("test.make_cube", name="VisB")
    oa, ob = bpy.data.objects["VisA"], bpy.data.objects["VisB"]
    srev = ids.scene_rev()
    r = run("scene.set_visibility", objects=["VisA", "VisB", "VisA"], hide_viewport=True)
    assert [v["name"] for v in r["visibility"]] == ["VisA", "VisB"]
    assert all(v["hide_viewport"] and not v["hide_render"] and not v["visible_in_view_layer"] for v in r["visibility"])
    assert oa.hide_viewport and ob.hide_viewport and not oa.hide_render and not oa.visible_get()
    assert r["objects"][0]["revision"] == a["revision"] + 1 and ids.scene_rev() > srev
    r = run("scene.set_visibility", objects=["VisA"], hide_render=True)
    assert oa.hide_render and oa.hide_viewport and not ob.hide_render          # viewport flag untouched
    r = run("scene.set_visibility", objects=["VisA"], hide_viewport=False)
    oa.hide_set(True)                                                          # "eye" hide on top
    assert not oa.visible_get()
    r = run("scene.set_visibility", objects=["VisA"], hide_viewport=False, hide_render=False)
    v = r["visibility"][0]
    assert v == {"name": "VisA", "hide_viewport": False, "hide_render": False, "visible_in_view_layer": True}, v
    assert not oa.hide_get() and oa.visible_get() and ob.hide_viewport
    assert run_fail("scene.set_visibility", objects=["VisA"])["error"]["code"] == "invalid_params"
    assert executor.execute("scene.set_visibility", {"objects": [], "hide_render": True})["status"] == "invalid"
    assert executor.execute("scene.set_visibility", {"objects": ["VisA"], "hide_render": "yes"})["status"] == "invalid"
    u = _user_object()
    e = run_fail("scene.set_visibility", objects=["VisB", "UserThing"], hide_render=True)
    assert e["error"]["code"] == "not_managed" and not u.hide_render and not bpy.data.objects["VisB"].hide_render


def test_scene_set_parent_keep_transform_and_loops():
    from mathutils import Matrix
    run("test.make_cube", name="P")
    c = run("test.make_cube", name="C")["objects"][0]
    run("test.make_cube", name="G")
    run("scene.transform", object="P", location=[10, 0, 0], rotation=[0, 0, 1.5707963267948966], scale=[2, 2, 2])
    run("scene.transform", object="C", location=[1, 2, 3])
    srev = ids.scene_rev()
    r = run("scene.set_parent", object="C", parent="P")                       # keep_transform default true
    co, po = bpy.data.objects["C"], bpy.data.objects["P"]
    assert co.parent == po and r["parent"] == "P" and r["previous_parent"] is None
    assert r["world_transform_changed"] is False and r["world_location"] == [1, 2, 3]
    assert r["objects"][0]["parent"] == "P" and r["objects"][0]["revision"] == c["revision"] + 2
    assert ids.scene_rev() > srev
    bpy.context.view_layer.update()
    assert all(abs(a - b) < 1e-5 for a, b in zip(co.matrix_world.translation, (1, 2, 3)))
    po.location.x = 20                                                         # child follows the parent
    bpy.context.view_layer.update()
    assert abs(co.matrix_world.translation.x - 11) < 1e-5
    # clear keeping the world transform
    r = run("scene.set_parent", object="C", parent=None)
    bpy.context.view_layer.update()
    assert co.parent is None and r["previous_parent"] == "P" and r["world_transform_changed"] is False
    assert all(abs(a - b) < 1e-5 for a, b in zip(co.matrix_world.translation, (11, 2, 3)))
    # keep_transform=false: local values are reinterpreted in the parent's space -> the object moves
    run("scene.transform", object="C", location=[1, 0, 0])
    r = run("scene.set_parent", object="C", parent="P", keep_transform=False)
    bpy.context.view_layer.update()
    assert r["world_transform_changed"] is True and co.matrix_parent_inverse == Matrix.Identity(4)
    assert tuple(round(v, 5) for v in co.location) == (1, 0, 0)
    expect = po.matrix_world @ Matrix.Translation((1, 0, 0))
    assert all(abs(a - b) < 1e-4 for a, b in zip(co.matrix_world.translation, expect.translation)), r
    assert all(abs(a - b) < 1e-5 for a, b in zip(r["world_location"], co.matrix_world.translation))
    r = run("scene.set_parent", object="C", parent=None, keep_transform=False)
    bpy.context.view_layer.update()
    assert r["world_location"] == [1, 0, 0] and r["world_transform_changed"] is True
    # loops and self-parenting are rejected, nothing changes
    run("scene.set_parent", object="C", parent="P")
    run("scene.set_parent", object="G", parent="C")
    assert run_fail("scene.set_parent", object="P", parent="G")["error"]["code"] == "invalid_params"
    assert run_fail("scene.set_parent", object="P", parent="P")["error"]["code"] == "invalid_params"
    po, co = bpy.data.objects["P"], bpy.data.objects["C"]                      # re-fetch: failed ops were rolled back
    assert po.parent is None and bpy.data.objects["G"].parent == co
    assert run_fail("scene.set_parent", object="C", parent="P", expected_revision=0)["error"]["code"] == "revision_conflict"
    assert executor.execute("scene.set_parent", {"object": "C"})["status"] == "invalid"      # parent is required
    # managed only, on both sides
    _user_object()
    assert run_fail("scene.set_parent", object="UserThing", parent="P")["error"]["code"] == "not_managed"
    assert run_fail("scene.set_parent", object="C", parent="UserThing")["error"]["code"] == "not_managed"
    assert bpy.data.objects["UserThing"].parent is None and bpy.data.objects["C"].parent == bpy.data.objects["P"]
