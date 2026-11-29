"""In-Blender test runner. Usage:
  blender -b --factory-startup --python tools/run_blender_tests.py -- [-k substring] [--report path] [files...]
Each tests/blender/test_*.py module exposes test_* functions; scene is reset to empty before each test.
Exit code 1 when any test fails. No test is reported PASS without running."""
import importlib.util, json, os, pathlib, sys, tempfile, time, traceback
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src")); sys.path.insert(0, str(ROOT / "tests" / "blender"))
os.environ.setdefault("MESHFORGE_HOME", tempfile.mkdtemp(prefix="meshforge_test_"))
import bpy
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
kw = argv[argv.index("-k") + 1] if "-k" in argv else ""
report = argv[argv.index("--report") + 1] if "--report" in argv else ""
files = [a for a in argv if a.endswith(".py")]
import meshforge.runtime as rt
rt.load_operations()
from meshforge.core import capabilities
bad = {m: s["error"][-300:] for m, s in capabilities.MODULE_STATUS.items() if not s["ok"] and s["error"] != "not implemented"}
if bad:
    print("MODULE IMPORT ERRORS:", json.dumps(bad, indent=1))
paths = [pathlib.Path(f) for f in files] or sorted((ROOT / "tests" / "blender").glob("test_*.py"))
results = []
for path in paths:
    spec = importlib.util.spec_from_file_location(path.stem, path); mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:
        results.append({"test": path.stem, "status": "ERROR", "error": traceback.format_exc()[-3000:]}); continue
    for name in sorted(n for n in dir(mod) if n.startswith("test_")):
        full = f"{path.stem}::{name}"
        if kw and kw not in full:
            continue
        bpy.ops.wm.read_homefile(use_empty=True)
        t0 = time.perf_counter()
        try:
            getattr(mod, name)()
            st, err = "PASS", None
        except Exception:
            st, err = "FAIL", traceback.format_exc()[-3000:]
        results.append({"test": full, "status": st, "elapsed": round(time.perf_counter() - t0, 3), "error": err})
        print(f"{st:5} {full} ({results[-1]['elapsed']}s)", flush=True)
        if err: print(err, flush=True)
summary = {"blender": bpy.app.version_string, "passed": sum(r["status"] == "PASS" for r in results),
           "failed": sum(r["status"] != "PASS" for r in results), "module_errors": bad, "results": results}
print(f"SUMMARY passed={summary['passed']} failed={summary['failed']}")
if report:
    pathlib.Path(report).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(report).write_text(json.dumps(summary, indent=1), encoding="utf-8")
sys.stdout.flush()
os._exit(1 if summary["failed"] or bad else 0)
