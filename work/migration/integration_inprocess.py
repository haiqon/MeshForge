"""In-process integration: meshforge.command -> analyze -> cleanup -> GLB, all through the single
command entry point. Run: blender -b --factory-startup --python work/migration/integration_inprocess.py
Writes work/migration/integration_inprocess.json."""
import json, os, pathlib, sys, tempfile, time
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("MESHFORGE_HOME", tempfile.mkdtemp(prefix="mf_integ_"))
log_path = pathlib.Path(os.environ["MESHFORGE_HOME"]) / "meshforge_exec.log"
os.environ["MESHFORGE_EXEC_LOG"] = str(log_path)
import meshforge  # noqa: E402

steps, t_all = [], time.perf_counter()


def cmd(name, args):
    t = time.perf_counter()
    r = meshforge.command(name, args)
    steps.append({"command": name, "status": r["status"], "seconds": round(time.perf_counter() - t, 3),
                  "error": (r.get("error") or {}).get("code") if isinstance(r.get("error"), dict) else None})
    return r


cmd("asset.create", {"asset": "INTEG_crate", "profile": "small_prop", "brief": {"what": "integration crate"}})
verts = [(-.25, -.25, 0), (.25, -.25, 0), (.25, .25, 0), (-.25, .25, 0),
         (-.25, -.25, .5), (.25, -.25, .5), (.25, .25, .5), (-.25, .25, .5), (.25, -.25, 0)]
faces = [(0, 3, 2, 8), (0, 8, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
cmd("geometry.mesh_from_data", {"name": "Crate", "vertices": verts, "faces": faces, "allow_defects": True})
a0 = cmd("analyze.mesh", {"objects": ["Crate"]})
cmd("cleanup.make_manifold", {"object": "Crate"})
a1 = cmd("analyze.mesh", {"objects": ["Crate"]})
cmd("scene.measure", {"mode": "mesh", "objects": ["Crate"]})
cmd("uv.auto", {"objects": ["Crate"]})
cmd("quality.validate", {"objects": ["Crate"]})  # MCP meshforge_validate_asset defaults to the active asset; direct calls pass objects
ex = cmd("export.asset", {"path": "INTEG_crate.glb", "format": "glb", "profile": "godot"})
ex2 = cmd("export.asset", {"path": "INTEG_crate.usdz", "format": "usdz"})


def checks(r):
    if r["status"] != "ok":
        return {"_error": r.get("error") or r.get("errors")}
    rep = r["result"]["reports"][0]
    return {k: v["status"] for k, v in rep["checks"].items()}


out = {"blender": __import__("bpy").app.version_string, "commands_registered": len(meshforge.commands()),
       "steps": steps, "total_seconds": round(time.perf_counter() - t_all, 3),
       "analyze_before": checks(a0), "analyze_after": checks(a1),
       "glb_verify": ex["result"]["verify"]["status"] if ex["status"] == "ok" else ex.get("error"),
       "usdz_verify": ex2["result"]["verify"]["status"] if ex2["status"] == "ok" else ex2.get("error"),
       "exec_log_lines": len(log_path.read_text(encoding="utf-8").splitlines()) if log_path.exists() else 0}
(ROOT / "work" / "migration" / "integration_inprocess.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
print("INTEG_JSON", json.dumps(out))
