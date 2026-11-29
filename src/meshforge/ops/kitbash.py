# SPDX-License-Identifier: GPL-3.0-or-later
"""Kitbash: library of generated parametric components with metadata, provenance and sockets.

Every component is built by a MESH FORGE operation (hard.*), carries id/version/license/
provenance as custom properties on its root object and exposes *sockets*: child empties
named ``SOCKET_<name>`` (custom prop ``mf_socket``) whose local +Z is the attach normal.
Snapping aligns two socket frames so origins coincide and normals are opposed.
"""
from __future__ import annotations

import json
import math
import re

import bpy
from mathutils import Matrix, Vector

from ..core import ids, registry
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF, VEC3
from . import _profiles as P
from . import hard_surface as H

LICENSE = P.LICENSE
_RESERVED = ("name", "location", "rotation")


# ----------------------------------------------------------------------------- socket math
def world_matrix(obj) -> Matrix:
    """World matrix from the parent chain (does not depend on depsgraph evaluation)."""
    m = obj.matrix_basis.copy()
    if obj.parent is not None:
        if obj.parent_type != "OBJECT":
            raise OperationError(f"'{obj.name}' uses parent type {obj.parent_type}; only object parenting is "
                                 "supported for sockets", "unsupported")
        m = world_matrix(obj.parent) @ obj.matrix_parent_inverse @ m
    return m


def set_world_matrix(obj, mw: Matrix):
    if obj.parent is not None:
        mw = (world_matrix(obj.parent) @ obj.matrix_parent_inverse).inverted() @ mw
    obj.matrix_basis = mw


def frame_of(obj) -> Matrix:
    """Rigid (unscaled, orthonormal) world frame of a socket."""
    loc, rot, _ = world_matrix(obj).decompose()
    return Matrix.Translation(loc) @ rot.to_matrix().to_4x4()


def is_socket(obj) -> bool:
    return obj.type == "EMPTY" and "mf_socket" in obj


def component_root(obj):
    o = obj
    while o is not None:
        if "mf_component" in o:
            return o
        if o.parent is None:
            return o
        o = o.parent
    return obj


def sockets_of(obj, nested: bool = False) -> list:
    """Sockets below obj (breadth first). Sub-components attached below are skipped unless nested."""
    out, queue = [], [obj]
    if is_socket(obj):
        return [obj]
    while queue:
        o = queue.pop(0)
        for c in sorted(o.children, key=lambda x: x.name):
            if is_socket(c):
                out.append(c)
            elif nested or "mf_component" not in c:
                queue.append(c)
    return out


def find_socket(obj, name: str | None):
    socks = sockets_of(obj)
    if not socks:
        raise OperationError(f"object '{obj.name}' has no sockets", "no_socket")
    if name is None:
        return socks[0]
    for s in socks:
        if s["mf_socket"] == name or s.name == name:
            return s
    raise OperationError(f"object '{obj.name}' has no socket '{name}'", "no_socket",
                         {"available": [s["mf_socket"] for s in socks]})


def describe_socket(s) -> dict:
    f = frame_of(s)
    return {"socket": s["mf_socket"], "kind": s.get("mf_socket_kind", "generic"), "object": s.name,
            "owner": s.parent.name if s.parent else None, "component_root": component_root(s).name,
            "location": [round(c, 6) for c in f.translation],
            "normal": [round(c, 6) for c in f.col[2].xyz], "x_axis": [round(c, 6) for c in f.col[0].xyz]}


def snap(a_sock, b_sock, roll: float = 0.0, offset: float = 0.0, parent: bool = True) -> dict:
    """Move a_sock's component so that its socket frame mates with b_sock (opposed normals)."""
    a_root = component_root(a_sock)
    b_owner = b_sock.parent or b_sock
    o = b_owner
    while o is not None:
        if o == a_root:
            raise OperationError("cannot attach a component to a socket of itself or of its own children",
                                 "cyclic_attach")
        o = o.parent
    T = frame_of(b_sock)
    S = frame_of(a_sock)
    desired = T @ Matrix.Translation((0, 0, offset)) @ Matrix.Rotation(math.pi, 4, "X") @ Matrix.Rotation(roll, 4, "Z")
    new_world = desired @ S.inverted() @ world_matrix(a_root)
    if parent:
        a_root.parent = b_owner
        a_root.matrix_parent_inverse = Matrix.Identity(4)
    set_world_matrix(a_root, new_world)
    ids.bump(a_root)
    fa, fb = frame_of(a_sock), frame_of(b_sock)
    return {"moved": a_root.name, "parented_to": b_owner.name if parent else None,
            "position_error": round((fa.translation - fb.translation - fb.col[2].xyz * offset).length, 9),
            "normal_dot": round(fa.col[2].xyz.dot(fb.col[2].xyz), 9),
            "x_axis_dot": round(fa.col[0].xyz.dot(fb.col[0].xyz), 9)}


# ----------------------------------------------------------------------------- component library
def _by_suffix(objs, suffix):
    for o in objs:
        if re.sub(r"\.\d{3}$", "", o.name).endswith(suffix):
            return o
    raise OperationError(f"internal: component part '{suffix}' missing", "internal_error")


def _s_fastener(p, r, objs):
    return [("seat", objs[0], (0, 0, 0), (0, 0, -1), "fastener_seat")]


def _s_gear(p, r, objs):
    return [("bore_bottom", objs[0], (0, 0, 0), (0, 0, -1), "shaft"),
            ("bore_top", objs[0], (0, 0, p["width"]), (0, 0, 1), "shaft")]


def _s_hinge(p, r, objs):
    x = (r["metrics"]["leaf_inner_edge"] + p["leaf_width"]) / 2
    t, L = p["leaf_thickness"], p["length"]
    return [("leaf_a", _by_suffix(objs, "_A"), (x, -t / 2, L / 2), (0, -1, 0), "plate"),
            ("leaf_b", _by_suffix(objs, "_B"), (x, t / 2, L / 2), (0, 1, 0), "plate")]


def _s_joint(p, r, objs):
    m = r["metrics"]
    return [("base", _by_suffix(objs, "_Socket"), (0, 0, m["seat_z"]), (0, 0, -1), "plate"),
            ("stud", _by_suffix(objs, "_Ball"), (0, 0, m["stud_top_z"]), (0, 0, 1), "stud")]


def _s_piston(p, r, objs):
    return [("rear", _by_suffix(objs, "_Barrel"), (0, 0, 0), (0, 0, -1), "clevis"),
            ("rod_end", _by_suffix(objs, "_Rod"), (0, 0, r["metrics"]["rod_eye_z_retracted"]), (0, 0, 1), "clevis")]


def _s_housing(p, r, objs):
    top = objs[-1]
    return [("bottom", objs[0], (0, 0, 0), (0, 0, -1), "plate"),
            ("top", top, (0, 0, p["height"] if p["lid"] else r["metrics"]["split"]), (0, 0, 1), "plate")]


def _s_mount(p, r, objs):
    return [("base", objs[0], (0, 0, 0), (0, 0, -1), "plate")]


def _s_cable(p, r, objs):
    m = r["metrics"]
    end = Vector(m["end_point"]) - Vector(p["points"][0])
    return [("start", objs[0], (0, 0, 0), tuple(-Vector(m["start_tangent"])), "cable_end"),
            ("end", objs[0], tuple(end), tuple(m["end_tangent"]), "cable_end")]


def _s_vent(p, r, objs):
    return [("back", objs[0], (0, 0, 0), (0, 0, -1), "plate")]


VENT_PANEL_SCHEMA = {"type": "object", "additionalProperties": False, "required": [], "properties": {
    "width": {"type": "number", "exclusiveMinimum": 0, "default": 0.12, "description": "panel X size"},
    "height": {"type": "number", "exclusiveMinimum": 0, "default": 0.08, "description": "panel Y size"},
    "thickness": {"type": "number", "exclusiveMinimum": 0, "default": 0.006},
    "count": {"type": "integer", "minimum": 1, "maximum": 100, "default": 6},
    "depth": {"type": "number", "exclusiveMinimum": 0, "description": "slot depth (default 60% of thickness)"},
    "frame_height": {"type": "number", "minimum": 0, "default": 0.0},
    "name": dict(NAME, default="VentPanel")}}


def _build_vent_panel(ctx, p):
    w, h, t = p["width"], p["height"], p["thickness"]
    ring = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    v, f = P.rings_to_mesh([[Vector((x, y, 0.0)) for x, y in ring], [Vector((x, y, t)) for x, y in ring]],
                           False, "ngon", "ngon")
    me = P.build_mesh(p["name"], v, P.orient_outward(v, f))
    obj = ctx.new_object(p["name"], me)
    depth = p.get("depth", 0.6 * t)
    if depth >= t:
        raise OperationError("vent depth must be smaller than the panel thickness", "invalid_params")
    with H._edit(ctx, obj.name) as (_, bm):
        faces = H._region_faces(bm, {"normal": [0, 0, 1], "angle": 0.01})
        extra = H.vent_bm(bm, faces, {"count": p["count"], "depth": depth, "frame_height": p["frame_height"],
                                      "direction": [1, 0, 0]})
    m = H._solid_metrics(obj, "vent panel")
    m.update(extra)
    return {"objects": [ctx.describe(obj)], "metrics": m}


COMPONENTS = {
    "fastener": {"version": "1.0.0", "operation": "hard.fastener", "sockets": ["seat"], "socket_fn": _s_fastener,
                 "summary": "Single ISO fastener (hex bolt / socket cap / nut / rivet, M3-M24).",
                 "defaults": {}, "locked": {"points": [[0, 0, 0]]}, "forbidden": ("target", "normal", "parent")},
    "spur_gear": {"version": "1.0.0", "operation": "hard.gear", "sockets": ["bore_bottom", "bore_top"],
                  "socket_fn": _s_gear, "summary": "Involute spur gear (module, teeth, pressure angle, bore).",
                  "defaults": {"bore": 0.006}},
    "hinge": {"version": "1.0.0", "operation": "hard.hinge", "sockets": ["leaf_a", "leaf_b"], "socket_fn": _s_hinge,
              "summary": "Pin hinge with interleaved knuckles; one mounting socket per leaf.", "defaults": {}},
    "ball_joint": {"version": "1.0.0", "operation": "hard.joint", "sockets": ["base", "stud"], "socket_fn": _s_joint,
                   "summary": "Ball joint: socket cup with seat + ball stud.", "defaults": {}},
    "piston": {"version": "1.0.0", "operation": "hard.piston", "sockets": ["rear", "rod_end"], "socket_fn": _s_piston,
               "summary": "Linear actuator with stroke/extension; sockets at both clevis eyes.", "defaults": {}},
    "housing": {"version": "1.0.0", "operation": "hard.housing", "sockets": ["bottom", "top"], "socket_fn": _s_housing,
                "summary": "Rounded enclosure shell with split line and lid.", "defaults": {}},
    "mount_socket": {"version": "1.0.0", "operation": "hard.socket", "sockets": ["base", "<socket param>"],
                     "socket_fn": _s_mount, "summary": "Bolted mounting flange exposing a named attach socket.",
                     "defaults": {}, "forbidden": ("parent",)},
    "cable": {"version": "1.0.0", "operation": "hard.cable", "sockets": ["start", "end"], "socket_fn": _s_cable,
              "summary": "Sagging cable between anchor points; sockets at both ends along the tangents.",
              "defaults": {"points": [[0, 0, 0], [0.5, 0, 0]]}},
    "vent_panel": {"version": "1.0.0", "builder": _build_vent_panel, "schema": VENT_PANEL_SCHEMA,
                   "operation": "hard.vent", "sockets": ["back"], "socket_fn": _s_vent,
                   "summary": "Rectangular plate with a framed slot vent cut into its front face.", "defaults": {}},
}


def _component(cid: str) -> dict:
    c = COMPONENTS.get(cid)
    if c is None:
        raise OperationError(f"unknown component '{cid}'", "unknown_component", {"available": sorted(COMPONENTS)})
    return c


def _component_schema(c: dict) -> dict:
    if "schema" in c:
        return c["schema"]
    sch = registry.get(c["operation"]).schema
    hidden = set(c.get("locked", {})) | set(c.get("forbidden", ())) | {"location", "rotation"}
    return {"type": "object", "additionalProperties": False,
            "properties": {k: v for k, v in sch["properties"].items() if k not in hidden},
            "required": [r for r in sch.get("required", []) if r not in hidden]}


def build_component(ctx, cid: str, user_params: dict, name: str | None):
    c = _component(cid)
    bad = [k for k in user_params if k in c.get("locked", {}) or k in c.get("forbidden", ()) or k in _RESERVED]
    if bad:
        raise OperationError(f"component '{cid}' does not accept parameters {bad} (use spawn name/location/"
                             "rotation/target instead)", "invalid_params")
    params = dict(c["defaults"])
    params.update(user_params)
    params.update(c.get("locked", {}))
    params["name"] = name or cid
    if "builder" in c:
        from ..core import schema as S
        try:
            params = S.check(params, c["schema"])
        except S.SchemaError as e:
            raise OperationError(f"invalid params for component '{cid}': {e}", "invalid_params", e.errors)
        result = c["builder"](ctx, params)
    else:
        params = registry.validate_params(c["operation"], params)
        result = registry.get(c["operation"]).fn(ctx, params)
    objs = [bpy.data.objects[d["name"]] for d in result["objects"]]
    root = objs[0]
    parts = [o for o in objs if not is_socket(o)]
    for name_, owner, loc, nrm, kind in c["socket_fn"](params, result, parts):
        H.make_socket(ctx, owner, name_, loc, nrm, kind, size=max(max(root.dimensions) * 0.25, 0.005))
    prov = {"operation": "kitbash.spawn", "component": cid, "version": c["version"],
            "builder_operation": c["operation"], "params": params, "seed": ctx.seed}
    root["mf_component"] = cid
    root["mf_component_version"] = c["version"]
    root["mf_license"] = LICENSE
    root["mf_provenance"] = json.dumps(prov, sort_keys=True, default=str)
    for o in parts[1:]:
        o["mf_component_part"] = cid
        o["mf_license"] = LICENSE
    return root, parts, result, params


# ----------------------------------------------------------------------------- operations
@operation(name="kitbash.list_components", category="kitbash", mutates=False, side_effects="none",
           summary="List the generated component library: id, version, license, parameter schema, sockets.",
           params={"component": {"type": "string", "description": "only this component id"}},
           limitations="All components are generated procedurally by MESH FORGE operations; there are no "
                       "imported third-party assets and no preview thumbnails.")
def list_components(ctx, p):
    idsel = [p["component"]] if "component" in p else sorted(COMPONENTS)
    out = []
    for cid in idsel:
        c = _component(cid)
        out.append({"id": cid, "version": c["version"], "summary": c["summary"], "license": LICENSE,
                    "provenance": {"generator": "MESH FORGE", "operation": c["operation"]},
                    "defaults": c["defaults"], "sockets": c["sockets"], "params_schema": _component_schema(c)})
    return {"components": out, "count": len(out)}


@operation(name="kitbash.spawn", category="kitbash", side_effects="creates objects",
           summary="Instantiate a library component with parameters, record provenance, create its SOCKET_ "
                   "empties and optionally snap one of them onto a target socket (opposed normals).",
           params={"component": {"type": "string", "minLength": 1, "description": "id from kitbash.list_components"},
                   "params": {"type": "object", "default": {}, "description": "component parameters (see params_schema)"},
                   "name": NAME, "location": VEC3, "rotation": dict(VEC3, description="XYZ euler, radians"),
                   "socket": dict(H.SOCKET_NAME, description="socket of the new component to mate (default: first)"),
                   "target": {"type": "object", "additionalProperties": False, "required": ["object"],
                              "properties": {"object": OBJ_REF, "socket": H.SOCKET_NAME},
                              "description": "existing object + socket name to snap onto"},
                   "roll": {"type": "number", "default": 0.0, "description": "rotation about the mated normal, radians"},
                   "offset": {"type": "number", "default": 0.0, "description": "gap along the target normal"},
                   "parent": {"type": "boolean", "default": True, "description": "parent to the target socket's owner"}},
           required=["component"],
           limitations="Snapping is a rigid alignment of socket frames (no collision or fit check; socket 'kind' "
                       "mismatch only produces a warning).",
           examples=[{"component": "spur_gear", "params": {"teeth": 24, "module": 0.002}},
                     {"component": "fastener", "params": {"size": "M6"}, "target": {"object": "MountSocket", "socket": "mount"}}])
def spawn(ctx, p):
    root, parts, result, params = build_component(ctx, p["component"], p["params"], p.get("name"))
    if "location" in p:
        root.location = p["location"]
    if "rotation" in p:
        root.rotation_euler = p["rotation"]
    own = find_socket(root, p.get("socket"))
    out = {"component": p["component"], "version": COMPONENTS[p["component"]]["version"], "license": LICENSE,
           "params": params, "metrics": result.get("metrics", {})}
    if "target" in p:
        tobj = ctx.resolve(p["target"]["object"], managed=True)
        tsock = find_socket(tobj, p["target"].get("socket"))
        if own.get("mf_socket_kind") != tsock.get("mf_socket_kind"):
            ctx.warn(f"socket kinds differ: {own.get('mf_socket_kind')} -> {tsock.get('mf_socket_kind')}")
        out["snap"] = snap(own, tsock, p["roll"], p["offset"], p["parent"])
    bpy.context.view_layer.update()
    socks = sockets_of(root)
    out["objects"] = [ctx.describe(o) for o in parts]
    out["sockets"] = [describe_socket(s) for s in socks]
    return out


@operation(name="kitbash.list_sockets", category="kitbash", mutates=False, side_effects="none",
           summary="List sockets of an object/assembly with world position, attach normal (+Z) and X axis.",
           params={"object": OBJ_REF, "nested": {"type": "boolean", "default": False,
                                                 "description": "include sockets of sub-components attached below"}},
           required=["object"],
           limitations="World frames are computed from the object parent chain (constraints/drivers ignored).")
def list_sockets(ctx, p):
    obj = ctx.resolve(p["object"])
    socks = sockets_of(obj, p["nested"])
    return {"object": obj.name, "sockets": [describe_socket(s) for s in socks], "count": len(socks)}


@operation(name="kitbash.attach", category="kitbash", side_effects="moves (and optionally re-parents) an object",
           summary="Snap a socket of object A onto a socket of object B: origins coincide, normals opposed, "
                   "X axes aligned (plus roll); A's component root is moved.",
           params={"object": dict(OBJ_REF, description="object A (moved)"), "socket": H.SOCKET_NAME,
                   "target_object": dict(OBJ_REF, description="object B (stays)"), "target_socket": H.SOCKET_NAME,
                   "roll": {"type": "number", "default": 0.0}, "offset": {"type": "number", "default": 0.0},
                   "parent": {"type": "boolean", "default": True}},
           required=["object", "target_object"],
           limitations="Rigid alignment only; scale of A is preserved, no collision check. Socket names default "
                       "to the first socket of each object.",
           examples=[{"object": "Gear", "socket": "bore_bottom", "target_object": "Flange", "target_socket": "mount"}])
def attach(ctx, p):
    a = ctx.resolve(p["object"], managed=True)
    b = ctx.resolve(p["target_object"], managed=True)
    sa = find_socket(a, p.get("socket"))
    sb = find_socket(b, p.get("target_socket"))
    if sa == sb:
        raise OperationError("cannot attach a socket to itself", "invalid_params")
    if sa.get("mf_socket_kind") != sb.get("mf_socket_kind"):
        ctx.warn(f"socket kinds differ: {sa.get('mf_socket_kind')} -> {sb.get('mf_socket_kind')}")
    r = snap(sa, sb, p["roll"], p["offset"], p["parent"])
    bpy.context.view_layer.update()
    return {"objects": [ctx.describe(component_root(sa))], "snap": r,
            "sockets": [describe_socket(sa), describe_socket(sb)]}
