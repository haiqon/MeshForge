# MESH FORGE — developer contract (for every module author)

Extension source: `src/meshforge/` (Blender 4.5 LTS, Python 3.11, numpy available; no other deps).
Built with `scripts/build.ps1` → `dist/MESH_FORGE.zip`.

## Writing an operation
```python
# src/meshforge/ops/<module>.py
# SPDX-License-Identifier: GPL-3.0-or-later
import bpy, bmesh
from ..core import ids
from ..core.registry import operation, OperationError
from ..core.schema import VEC3, NAME, OBJ_REF

@operation(name="<module>.<verb>", category="<module>", summary="one line",
           params={"object": OBJ_REF, "width": {"type": "number", "exclusiveMinimum": 0, "default": 0.01}},
           required=["object"], side_effects="modifies mesh", units="meters",
           limitations="honest limits", examples=[{"object": "Body", "width": 0.01}], mutates=True)
def verb(ctx, p):               # p is validated and has defaults applied
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)   # managed=True for anything you modify
    ...                         # bmesh work; raise OperationError(msg, code) for expected failures
    ids.bump(obj)               # bump revision of every modified/created object (new_object() bumps already)
    return {"objects": [ctx.describe(obj)], "metrics": {...}}
```
Rules:
* New objects: `ctx.new_object(name, mesh_data)` (links into MESHFORGE collection, assigns UUID).
* Never modify objects outside MESHFORGE (`managed=True`). Never call `exec/eval`. No network. No new deps.
* Operations run on the Blender main thread inside a transaction; raising anything rolls back. Do not catch-and-hide errors.
* Long loops: call `ctx.check_cancel()` and `ctx.progress(f, msg)`.
* Use `ctx.seed` for any randomness (`random.Random(ctx.seed)`), never global random.
* Avoid `bpy.ops` where bmesh / data API works; if you must use bpy.ops, use `bpy.context.temp_override(...)` and make it work in `blender -b` (background) mode.
* Output files: `paths.check_output_path(p["path"])` (relative paths go under user outputs dir), register via `ctx.artifact(path)`.
  Image results: put PNG file paths under key `"images"` in the result — the MCP layer attaches them as image content.
* Read-only operations: `mutates=False`.
* Units: meters, radians. Document limitations truthfully. Every schema property gets a `description` where not obvious.
* Module file names are fixed (see `ops/__init__.py MODULES`); a module failing to import disables only itself.
* Add the module's operations to nothing else — registration is automatic on import.

## Tests (mandatory, real)
* `tests/blender/test_<module>.py`, functions `test_*`, scene reset to empty before each test.
* Helpers: `from helpers import run, run_fail, approx` (`run(op, **params)` asserts status ok and returns result).
* Run one file: `"C:\Steam\steamapps\common\Blender\blender.exe" -b --factory-startup --python tools/run_blender_tests.py -- tests/blender/test_<module>.py`
  (run whole suite with no file args). Exit code 0 only if everything passes.
* Test real geometry numerically (vertex counts, bounds, manifoldness, volumes, normals) and include invalid input / failure cases (rollback leaves scene unchanged).
* Renders in tests: use small resolutions (<=512) and EEVEE/Workbench to stay fast; Cycles only where required (baking), CPU, low samples.
* No fake tests, no skipped asserts. If something can't run in this environment, the test must fail or be explicitly reported as NOT RUN in your report — never PASS.

## Core API (do not modify core/ or mcp/ without coordinating; report needed changes instead)
* `core/ids.py`: managed_collection, resolve, resolve_mesh, new_object, describe, bump, check_revision.
* `core/executor.py`: execute(name, params) / run_steps — used by tests and MCP.
* `core/meshdsl.py`: recipes; `core/transactions.py`: snapshots; `core/paths.py`: user dirs + path allowlist.
