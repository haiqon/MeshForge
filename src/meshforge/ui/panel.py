# SPDX-License-Identifier: GPL-3.0-or-later
"""Preferences and 3D Viewport N-panel. Every button is backed by a real implementation."""
from __future__ import annotations

import json

import bpy

from .. import runtime
from ..core import registry
from ..core.jobs import JOBS
from ..mcp import config

PKG = __package__.rsplit(".", 1)[0]


class MESHFORGE_Prefs(bpy.types.AddonPreferences):
    bl_idname = PKG
    port: bpy.props.IntProperty(name="Port", default=config.DEFAULT_PORT, min=1024, max=65535)
    autostart: bpy.props.BoolProperty(name="Start MCP server with Blender", default=False)
    project_dir: bpy.props.StringProperty(name="Claude project folder", subtype="DIR_PATH", default="")
    # TODO(assumption): off by default; read by ops/scripting.py (system.execute_python). See that module.
    allow_python: bpy.props.BoolProperty(
        name="Allow Python execution (unsafe)", default=False,
        description="Let the MCP client run arbitrary Python inside Blender (tool meshforge_execute_python). "
                    "This is not a sandbox: scripts have full access to your files, network and this Blender "
                    "session. Only the MESHFORGE collection is rolled back when a script fails")

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "port")
        col.prop(self, "autostart")
        col.prop(self, "project_dir")
        col.label(text=f"User data: {_home()}")
        tbox = self.layout.box()
        tok = config.current_token()
        tbox.label(text="MCP token (new on every Blender start, valid until Blender exits):", icon="KEYINGSET")
        if tok:
            row = tbox.row()
            row.label(text=tok)
            row.operator("meshforge.copy_token", text="", icon="COPYDOWN")
        else:
            tbox.label(text="Start the MCP server to generate this session's token.")
        tbox.label(text="Listening on 127.0.0.1 only. Audit log: meshforge_exec.log next to the .blend (or %TEMP%).")
        box = self.layout.box()
        box.prop(self, "allow_python")
        warn = box.column(align=True)
        warn.alert = self.allow_python
        warn.label(text="Unsafe: the AI agent can run any Python code in Blender. Not a sandbox.", icon="ERROR")
        warn.label(text="Scripts can read, change and delete files and data outside the MESHFORGE collection.")
        warn.label(text="Leave this off unless you need it and trust the connected client.")


def _home():
    from ..core import paths
    return str(paths.home())


class MESHFORGE_OT_server(bpy.types.Operator):
    bl_idname = "meshforge.server"
    bl_label = "MCP Server"
    bl_description = "Start, stop or restart the local MCP server"
    action: bpy.props.EnumProperty(items=[("START", "Start", ""), ("STOP", "Stop", ""), ("RESTART", "Restart", "")])

    def execute(self, context):
        if self.action in ("STOP", "RESTART"):
            runtime.stop_server()
        if self.action in ("START", "RESTART"):
            r = runtime.start_server()
            if not r["ok"]:
                self.report({"ERROR"}, r["error"])
                return {"CANCELLED"}
            self.report({"INFO"}, f"MCP at {r['endpoint']}")
        return {"FINISHED"}


class MESHFORGE_OT_configure_claude(bpy.types.Operator):
    bl_idname = "meshforge.configure_claude"
    bl_label = "Configure Claude Code"
    bl_description = "Register this server in Claude Code (user scope) using the Claude CLI. Requires your confirmation"

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        prefs = runtime.get_prefs()
        port = runtime.SERVER.port if runtime.SERVER else prefs.port
        r = config.configure_cli(port, config.load_or_create_token())
        self.report({"INFO" if r["ok"] else "ERROR"}, (r.get("output") or r.get("error") or "")[:200])
        return {"FINISHED" if r["ok"] else "CANCELLED"}


class MESHFORGE_OT_copy_config(bpy.types.Operator):
    bl_idname = "meshforge.copy_config"
    bl_label = "Copy configuration"
    bl_description = "Copy the 'claude mcp add' command including the secret token to the clipboard"
    with_token: bpy.props.BoolProperty(default=True)

    def execute(self, context):
        prefs = runtime.get_prefs()
        port = runtime.SERVER.port if runtime.SERVER else prefs.port
        tok = config.load_or_create_token()
        cmd = (f'claude mcp add --transport http --scope user {config.SERVER_NAME} '
               f'http://127.0.0.1:{port}/mcp --header "Authorization: Bearer {tok if self.with_token else "<TOKEN>"}"')
        context.window_manager.clipboard = cmd
        self.report({"INFO"}, "Command copied to clipboard")
        return {"FINISHED"}


class MESHFORGE_OT_copy_token(bpy.types.Operator):
    bl_idname = "meshforge.copy_token"
    bl_label = "Copy MCP token"
    bl_description = "Copy this Blender session's MCP token to the clipboard"

    def execute(self, context):
        tok = config.current_token()
        if not tok:
            self.report({"WARNING"}, "No token yet: start the MCP server first")
            return {"CANCELLED"}
        context.window_manager.clipboard = tok
        self.report({"INFO"}, "Token copied to clipboard")
        return {"FINISHED"}


class MESHFORGE_OT_merge_mcp_json(bpy.types.Operator):
    bl_idname = "meshforge.merge_mcp_json"
    bl_label = "Write project .mcp.json"
    bl_description = "Merge MESH FORGE into <project>/.mcp.json (backup kept; token via MESHFORGE_TOKEN env var)"

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        prefs = runtime.get_prefs()
        if not prefs.project_dir:
            self.report({"ERROR"}, "Set the Claude project folder in preferences")
            return {"CANCELLED"}
        port = runtime.SERVER.port if runtime.SERVER else prefs.port
        r = config.merge_mcp_json(bpy.path.abspath(prefs.project_dir), port)
        self.report({"INFO" if r["ok"] else "ERROR"}, json.dumps(r)[:200])
        return {"FINISHED" if r["ok"] else "CANCELLED"}


class MESHFORGE_OT_diagnostics(bpy.types.Operator):
    bl_idname = "meshforge.diagnostics"
    bl_label = "Diagnostics"
    bl_description = "Probe capabilities, modules and server state; writes diagnostics.json to the user data folder"

    def execute(self, context):
        from ..core import capabilities, paths
        rep = {"server": runtime.status(), "capabilities": capabilities.report(),
               "operations": [o.name for o in registry.all_operations()],
               "claude_cli": config.find_claude_cli()}
        p = paths.home() / "diagnostics.json"
        p.write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")
        bad = [m for m, s in rep["capabilities"]["modules"].items() if not s["ok"]]
        self.report({"INFO"}, f"{len(rep['operations'])} operations; unavailable modules: {', '.join(bad) or 'none'}; {p}")
        return {"FINISHED"}


class MESHFORGE_OT_cancel_job(bpy.types.Operator):
    bl_idname = "meshforge.cancel_job"
    bl_label = "Cancel job"
    job_id: bpy.props.StringProperty()

    def execute(self, context):
        j = JOBS.cancel(self.job_id)
        self.report({"INFO"}, f"{self.job_id}: {j.status if j else 'unknown'}")
        return {"FINISHED"}


class MESHFORGE_OT_run_op(bpy.types.Operator):
    """Run a registered MESH FORGE operation on the active object (validate / export)"""
    bl_idname = "meshforge.run_op"
    bl_label = "Run operation"
    operation: bpy.props.StringProperty()
    params_json: bpy.props.StringProperty(default="{}")

    def execute(self, context):
        from ..core import executor
        params = json.loads(self.params_json or "{}")
        if context.active_object and "object" in registry.get(self.operation).schema["properties"]:
            params.setdefault("object", context.active_object.name)
        r = executor.execute(self.operation, params)
        self.report({"INFO" if r["status"] == "ok" else "ERROR"}, f"{self.operation}: {r['status']}")
        if r["status"] != "ok":
            print(json.dumps(r, indent=1, default=str))
        return {"FINISHED"}


class MESHFORGE_PT_main(bpy.types.Panel):
    bl_label = "MESH FORGE"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "MESH FORGE"

    def draw(self, context):
        lay = self.layout
        st = runtime.status()
        box = lay.box()
        box.label(text=("Running: " + st["endpoint"]) if st["running"] else "MCP server stopped",
                  icon="CHECKMARK" if st["running"] else "X")
        if st["running"]:
            box.label(text=f"Sessions {st['sessions']} · requests {st['requests']} · queued {st['pending']}")
            if st["unauthorized"]:
                box.label(text=f"Rejected unauthorized requests: {st['unauthorized']}", icon="ERROR")
        if st["error"]:
            box.label(text=st["error"][:80], icon="ERROR")
        row = box.row(align=True)
        if st["running"]:
            row.operator("meshforge.server", text="Stop").action = "STOP"
            row.operator("meshforge.server", text="Restart").action = "RESTART"
        else:
            row.operator("meshforge.server", text="Start").action = "START"
        col = lay.column(align=True)
        col.operator("meshforge.configure_claude", icon="LINKED")
        col.operator("meshforge.copy_config", icon="COPYDOWN")
        col.operator("meshforge.merge_mcp_json", icon="FILE")
        col.operator("meshforge.diagnostics", icon="INFO")
        names = {o.name for o in registry.all_operations()}
        if context.active_object is not None:
            c2 = lay.column(align=True)
            if "quality.validate" in names:
                c2.operator("meshforge.run_op", text="Validate active", icon="CHECKBOX_HLT").operation = "quality.validate"
            if "export.asset" in names:
                c2.operator("meshforge.run_op", text="Export active (GLB)", icon="EXPORT").operation = "export.asset"
        jobs = JOBS.recent(6)
        if jobs:
            jb = lay.box()
            jb.label(text="Jobs")
            for j in reversed(jobs):
                r = jb.row()
                r.label(text=f"{j['summary'][:24]} {j['status']} {int(j['progress'] * 100)}%")
                if j["status"] in ("queued", "running"):
                    r.operator("meshforge.cancel_job", text="", icon="CANCEL").job_id = j["job_id"]


CLASSES = (MESHFORGE_Prefs, MESHFORGE_OT_server, MESHFORGE_OT_configure_claude, MESHFORGE_OT_copy_config,
           MESHFORGE_OT_copy_token,
           MESHFORGE_OT_merge_mcp_json, MESHFORGE_OT_diagnostics, MESHFORGE_OT_cancel_job, MESHFORGE_OT_run_op,
           MESHFORGE_PT_main)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
