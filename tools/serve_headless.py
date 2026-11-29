"""Run MESH FORGE MCP server inside headless Blender (blender -b --factory-startup --python tools/serve_headless.py -- [--port N] [--seconds S] [--config-out path]).
The Blender main thread pumps the dispatcher; network threads never touch bpy."""
import os, sys, time, pathlib, json
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
def arg(name, default):
    return type(default)(argv[argv.index(name) + 1]) if name in argv else default
port = arg("--port", 55470); seconds = arg("--seconds", 3600.0); cfg_out = arg("--config-out", "")
import meshforge.runtime as rt
from meshforge.core.dispatch import DISPATCHER
from meshforge.mcp import config
rt.load_operations()
r = rt.start_server(port)
if not r["ok"]:
    print("START FAILED", r, file=sys.stderr); sys.exit(2)
if cfg_out:
    config.write_client_config(rt.SERVER.port, config.load_or_create_token(), cfg_out)
print(json.dumps({"ready": True, "endpoint": rt.SERVER.endpoint}), file=sys.stderr, flush=True)
stop_file = os.environ.get("MESHFORGE_STOP_FILE")
end = time.time() + seconds
while time.time() < end:
    DISPATCHER.pump(0.05)
    if stop_file and os.path.exists(stop_file):
        break
    time.sleep(0.01)
rt.stop_server()
