"""Generate docs/OPERATIONS.md from the live operation registry. Usage:
  blender -b --factory-startup --python tools/gen_operations_doc.py -- docs/OPERATIONS.md
Read-only with respect to the scene: only imports meshforge and dumps registry metadata."""
import json, os, pathlib, sys, tempfile
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("MESHFORGE_HOME", tempfile.mkdtemp(prefix="meshforge_doc_"))
import bpy
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
out = pathlib.Path(argv[0] if argv else ROOT / "docs" / "OPERATIONS.md")
if not out.is_absolute():
    out = ROOT / out
import meshforge.runtime as rt
rt.load_operations()
from meshforge.core import capabilities, registry
from meshforge.mcp import tools as mcp_tools

CONSTRAINT_KEYS = ("enum", "const", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
                   "minLength", "maxLength", "pattern", "minItems", "maxItems")


def esc(s) -> str:
    return str(s).replace("|", "\\|").replace("\r", "").replace("\n", " ").strip()


def code(v) -> str:
    return "`" + json.dumps(v, ensure_ascii=False).replace("|", "\\|").replace("`", "'") + "`"


def type_of(sch: dict) -> str:
    if not isinstance(sch, dict):
        return "any"
    alts = sch.get("anyOf") or sch.get("oneOf")
    if alts:
        return " \\| ".join(type_of(a) for a in alts)
    t = sch.get("type")
    if isinstance(t, list):
        t = "/".join(t)
    if t == "array":
        items = sch.get("items")
        return f"array<{type_of(items)}>" if isinstance(items, dict) else "array"
    if t is None:
        return "enum" if "enum" in sch else ("const" if "const" in sch else "any")
    return t


def constraints(sch: dict) -> str:
    if not isinstance(sch, dict):
        return ""
    parts = []
    for k in CONSTRAINT_KEYS:
        if k in sch:
            v = sch[k]
            if k == "enum":
                parts.append("one of " + ", ".join(code(x) for x in v))
            else:
                parts.append(f"{k}={code(v)}")
    items = sch.get("items")
    if isinstance(items, dict):
        sub = constraints(items)
        if sub:
            parts.append(f"items: {sub}")
    if sch.get("type") == "object" and sch.get("properties"):
        parts.append("keys: " + ", ".join(f"`{k}`" for k in sch["properties"]))
    return "; ".join(parts)


def params_table(schema: dict) -> list[str]:
    props = schema.get("properties") or {}
    if not props:
        return ["_No parameters._", ""]
    req = set(schema.get("required") or [])
    rows = ["| Param | Type | Required | Default | Constraints | Description |", "|---|---|---|---|---|---|"]
    for name, sch in props.items():
        sch = sch if isinstance(sch, dict) else {}
        default = code(sch["default"]) if "default" in sch else ""
        rows.append(f"| `{name}` | {type_of(sch)} | {'yes' if name in req else ''} | {default} | "
                    f"{constraints(sch)} | {esc(sch.get('description', ''))} |")
    return rows + [""]


ops = registry.all_operations()
groups: dict[str, list] = {}
for op in ops:
    groups.setdefault(op.category, []).append(op)
tool_list = mcp_tools.Provider().list_tools()
backing = {t: o for t, (o, _d) in mcp_tools.OP_TOOLS.items()}
registered = {o.name for o in ops}

L = ["# MESH FORGE — operation reference", "",
     "> GENERATED FILE — do not edit by hand. Regenerate with",
     "> `blender -b --factory-startup --python tools/gen_operations_doc.py -- docs/OPERATIONS.md`.", "",
     f"Generated from the live registry on Blender {bpy.app.version_string}; extension version "
     f"{mcp_tools.registry and __import__('meshforge.mcp.server', fromlist=['SERVER_INFO']).SERVER_INFO['version']}. "
     f"**{len(ops)} operations** in **{len(groups)} categories**; **{len(tool_list)} MCP tools**.", "",
     "Every operation is called through `meshforge_execute_operation` (`operation`, `params`), as a step of a "
     "MeshDSL recipe (`meshforge_execute_recipe`), or through its dedicated MCP tool where one exists. Parameters "
     "are validated against the schema below before anything is mutated; unknown parameters are rejected "
     "(`additionalProperties: false`).", "",
     "## Module load status", "", "| Module (`meshforge.ops.*`) | Status |", "|---|---|"]
for m, s in capabilities.MODULE_STATUS.items():
    if s.get("ok"):
        st = "loaded"
    elif s.get("error") == "not implemented":
        st = "NOT IMPLEMENTED (module file absent)"
    else:
        st = "IMPORT ERROR: " + esc(s.get("error", ""))[-200:]
    L.append(f"| `{m}` | {st} |")
L += ["", "## MCP tools", "", "| Tool | Backing operation | Required args | Description |", "|---|---|---|---|"]
for t in tool_list:
    req = ", ".join(f"`{r}`" for r in t["inputSchema"].get("required", []))
    L.append(f"| `{t['name']}` | {('`' + backing[t['name']] + '`') if t['name'] in backing else '—'} | {req} | {esc(t['description'])} |")
missing = [(t, o) for t, o in backing.items() if o not in registered]
if missing:
    L += ["", "Declared in `mcp/tools.py` but NOT listed by the server because the backing operation is not registered:", ""]
    L += [f"* `{t}` → `{o}`" for t, o in missing]
L += ["", "Operation-backed tools also accept `wait_seconds` (0–600, default 120) and `idempotency_key` in addition to "
      "the operation parameters.", "", "## Index", ""]
for cat in sorted(groups):
    L.append(f"* **{cat}** ({len(groups[cat])}): " + ", ".join(f"`{o.name}`" for o in groups[cat]))
L.append("")
for cat in sorted(groups):
    L += [f"## Category: {cat}", ""]
    for op in groups[cat]:
        L += [f"### `{op.name}`", "", esc(op.summary), "",
              f"* Mutates scene: **{'yes' if op.mutates else 'no'}**",
              f"* Side effects: {esc(op.side_effects) or 'none'}",
              f"* Units: {esc(op.units) or '—'}"]
        if op.limitations:
            L.append(f"* Limitations: {esc(op.limitations)}")
        if op.requires:
            L.append("* Requires capabilities: " + ", ".join(f"`{r}`" for r in op.requires))
        req = op.schema.get("required") or []
        L.append("* Required params: " + (", ".join(f"`{r}`" for r in req) if req else "none"))
        L.append("")
        L += params_table(op.schema)
        if op.examples:
            L += ["Examples:", "", "```json"]
            L += [json.dumps(e, ensure_ascii=False) for e in op.examples]
            L += ["```", ""]
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text("\n".join(L).rstrip() + "\n", encoding="utf-8")
print(f"WROTE {out} operations={len(ops)} categories={len(groups)} tools={len(tool_list)}")
bad = {m: s for m, s in capabilities.MODULE_STATUS.items() if not s.get("ok")}
print("MODULES NOT OK:", json.dumps({m: s.get("error", "")[-300:] for m, s in bad.items()}, indent=1))
sys.stdout.flush()
os._exit(0)
