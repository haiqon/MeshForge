"""Run inside Blender with the installed extension (clean profile). Verifies registration, operations, panel, MCP start/stop."""
import addon_utils, bpy, json, sys, time, urllib.request
out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else None
res = {"blender": bpy.app.version_string}
mods = [m.__name__ for m in addon_utils.modules() if m.__name__.endswith("meshforge")]
res["module"] = mods
if mods:
    addon_utils.enable(mods[0], default_set=True)
pkg = mods[0] if mods else None
mod = sys.modules.get(pkg) if pkg else None
res["enabled"] = bool(pkg and pkg in bpy.context.preferences.addons)
res["panel_registered"] = hasattr(bpy.types, "MESHFORGE_PT_main")
res["operator_registered"] = hasattr(bpy.ops.meshforge, "server")
if mod:
    rt = sys.modules[pkg + ".runtime"]
    from importlib import import_module
    reg = import_module(pkg + ".core.registry"); caps = import_module(pkg + ".core.capabilities")
    paths = import_module(pkg + ".core.paths")
    res["operations"] = len(reg.all_operations())
    res["modules"] = {k: v["ok"] for k, v in caps.MODULE_STATUS.items()}
    res["user_data_dir"] = str(paths.home())
    r = rt.start_server(56200); res["server_start"] = r["ok"]
    try:
        req = urllib.request.Request(rt.SERVER.endpoint, b"{}", {"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=5)
        res["unauth_status"] = 200
    except urllib.error.HTTPError as e:
        res["unauth_status"] = e.code
    rt.stop_server(); res["server_stopped"] = not rt.status()["running"]
    addon_utils.disable(pkg, default_set=True)
    res["disabled_cleanly"] = not hasattr(bpy.types, "MESHFORGE_PT_main")
ok = res.get("enabled") and res.get("panel_registered") and res.get("server_start") and res.get("unauth_status") == 401 \
     and res.get("server_stopped") and res.get("disabled_cleanly") and res.get("operations", 0) > 0
res["verdict"] = "PASS" if ok else "FAIL"
print(json.dumps(res, indent=1))
if out:
    open(out, "w").write(json.dumps(res, indent=1))
sys.stdout.flush()
import os; os._exit(0 if ok else 1)
