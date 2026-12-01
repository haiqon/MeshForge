"""MVP chain: MCP client -> MeshForge MCP server -> Blender -> analyze/cleanup -> GLB.

Run against a running MeshForge server (headless or GUI) configured in .mcp.json:
    python work/migration/mvp_chain.py
Writes work/migration/mvp_result.json. Never prints the token.
"""
import json, sys, time, pathlib
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import mcp_client  # noqa: E402

c = mcp_client.from_config(str(ROOT / ".mcp.json"))
c.initialize()
log = []


def call(tool, args=None):
    args = dict(args or {})
    if tool not in ("meshforge_ping", "meshforge_status", "meshforge_list_capabilities",
                    "meshforge_describe_operation", "meshforge_get_job_status"):
        args.setdefault("wait_seconds", 300)
    t = time.time()
    d, imgs, err = c.call(tool, args)
    log.append({"tool": tool, "op": args.get("operation"), "error": bool(err),
                "status": (d or {}).get("status") if isinstance(d, dict) else None,
                "seconds": round(time.time() - t, 2), "images": len(imgs or [])})
    print(("ERR " if err else "ok  ") + tool, args.get("operation", ""), (d or {}).get("status") if isinstance(d, dict) else "")
    return d


def op(name, params):
    return call("meshforge_execute_operation", {"operation": name, "params": params})


status = call("meshforge_status")
call("meshforge_create_asset", {"asset": "MVP_crate", "profile": "small_prop",
                                 "brief": {"what": "simple crate, MVP chain test"}})

# 1) "AI makes a model": a simple crate with deliberate defects (open top face, duplicate verts)
verts = [(-.25, -.25, 0), (.25, -.25, 0), (.25, .25, 0), (-.25, .25, 0),
         (-.25, -.25, .5), (.25, -.25, .5), (.25, .25, .5), (-.25, .25, .5),
         (.25, -.25, 0)]  # index 8 duplicates vertex 1
faces = [(0, 3, 2, 8), (0, 8, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]  # no top face -> hole
built = op("geometry.mesh_from_data", {"name": "Crate", "vertices": verts, "faces": faces, "allow_defects": True})

# 2) analyze
before = op("analyze.mesh", {"objects": ["Crate"]})
# 3) cleanup
fixed = op("cleanup.make_manifold", {"object": "Crate"})
after = op("analyze.mesh", {"objects": ["Crate"]})
# 4) QA + preview
sheet = call("meshforge_render", {"objects": ["Crate"], "cell_resolution": 384})
op("uv.auto", {"objects": ["Crate"]})
qa = call("meshforge_validate_asset", {})
# 5) export GLB with verify
exp = call("meshforge_export_asset", {"path": "MVP_crate.glb", "format": "glb", "profile": "godot"})

out = {"status": status, "built": built, "analyze_before": before, "make_manifold": fixed,
       "analyze_after": after, "sheet": sheet, "qa": qa, "export": exp, "calls": log}
p = ROOT / "work" / "migration" / "mvp_result.json"
p.write_text(json.dumps(out, indent=1, default=str)[:2_000_000], encoding="utf-8")
print("written", p)
