# SPDX-License-Identifier: GPL-3.0-or-later
"""Procedural operations: declarative Geometry Nodes graphs and deterministic generators.

Geometry Nodes are built only from a declarative spec (node type names, literal socket
values, allowlisted simple RNA properties, links). No code is evaluated; node types that
read files, nest other groups or need paired zones are rejected.

Generators (terrain, rock, scatter, array_pattern, math_surface, sdf, tree_simple) are
implemented with numpy / mathutils directly and are deterministic for a given
``ctx.seed + seed``. Every generator returns metrics and stores ``mf_generator``,
``mf_seed`` and ``mf_params`` (JSON) custom properties on the created object.
"""
from __future__ import annotations

import itertools
import json
import math
import random

import bmesh
import bpy
import numpy as np
from mathutils import Euler, Matrix, Quaternion, Vector, noise

from ..core import ids
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF, VEC2, VEC3

TAU = 2.0 * math.pi
SEED = {"type": "integer", "minimum": 0, "maximum": 2 ** 31 - 1, "default": 0,
        "description": "Explicit seed; the effective seed is ctx.seed + seed."}


# ----------------------------------------------------------------------------- shared helpers
def _name(default):
    return dict(NAME, default=default)


def _seed(ctx, p) -> int:
    return (int(ctx.seed) + int(p.get("seed", 0))) & 0x7FFFFFFF


def _build_mesh_raw(name, verts, loop_vi, loop_total, uvs=None):
    """Create a mesh from flat loop arrays (numpy). ``uvs`` is per-vertex (N,2) or None."""
    verts = np.ascontiguousarray(verts, dtype=np.float32).reshape(-1, 3)
    if not np.isfinite(verts).all():
        raise OperationError("generator produced non-finite coordinates", "non_finite")
    loop_vi = np.ascontiguousarray(loop_vi, dtype=np.int32)
    loop_total = np.ascontiguousarray(loop_total, dtype=np.int32)
    loop_start = np.zeros(len(loop_total), dtype=np.int32)
    if len(loop_total) > 1:
        np.cumsum(loop_total[:-1], out=loop_start[1:])
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(verts))
    me.vertices.foreach_set("co", verts.ravel())
    me.loops.add(len(loop_vi))
    me.loops.foreach_set("vertex_index", loop_vi)
    me.polygons.add(len(loop_total))
    me.polygons.foreach_set("loop_start", loop_start)
    me.polygons.foreach_set("loop_total", loop_total)
    if uvs is not None:
        layer = me.uv_layers.new(name="UVMap")
        layer.data.foreach_set("uv", np.asarray(uvs, dtype=np.float32)[loop_vi].ravel())
    me.update(calc_edges=True)
    return me


def _build_mesh(name, verts, face_blocks, uvs=None):
    """face_blocks: list of (M,k) int arrays and/or python lists of index lists."""
    vi, tot = [], []
    for blk in face_blocks:
        if isinstance(blk, np.ndarray):
            if blk.size:
                vi.append(blk.ravel())
                tot.append(np.full(blk.shape[0], blk.shape[1], dtype=np.int32))
        elif blk:
            vi.append(np.fromiter(itertools.chain.from_iterable(blk), dtype=np.int32))
            tot.append(np.fromiter((len(f) for f in blk), dtype=np.int32))
    if not vi:
        raise OperationError("generator produced no faces", "empty_result")
    return _build_mesh_raw(name, verts, np.concatenate(vi), np.concatenate(tot), uvs)


def _coords(me) -> np.ndarray:
    co = np.empty(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    return co.reshape(-1, 3)


def _metrics(me) -> dict:
    co = _coords(me)
    tris = int(sum(len(p.vertices) - 2 for p in me.polygons)) if len(me.polygons) < 20000 else None
    if tris is None:
        lt = np.empty(len(me.polygons), dtype=np.int32)
        me.polygons.foreach_get("loop_total", lt)
        tris = int((lt - 2).sum())
    m = {"verts": len(me.vertices), "edges": len(me.edges), "faces": len(me.polygons), "tris": tris}
    if len(co):
        lo, hi = co.min(axis=0), co.max(axis=0)
        m["bounds"] = {"min": [round(float(v), 6) for v in lo], "max": [round(float(v), 6) for v in hi]}
    else:
        m["bounds"] = None
    return m


def _topology(me) -> dict:
    """Measured edge topology and signed volume (volume only meaningful if closed/orientable)."""
    bm = bmesh.new()
    bm.from_mesh(me)
    boundary = sum(1 for e in bm.edges if e.is_boundary)
    nonmanifold = sum(1 for e in bm.edges if not e.is_manifold and not e.is_boundary)
    wire = sum(1 for e in bm.edges if e.is_wire)
    vol = bm.calc_volume(signed=True)
    bm.free()
    return {"boundary_edges": boundary, "non_manifold_edges": nonmanifold - wire, "wire_edges": wire,
            "watertight": boundary == 0 and nonmanifold == 0, "volume": round(float(vol), 8)}


def _provenance(obj, op_name, seed, p):
    obj["mf_generator"] = op_name
    obj["mf_seed"] = int(seed)
    obj["mf_params"] = json.dumps(p, sort_keys=True, default=str)


def _finish(ctx, obj, op_name, seed, p, extra=None, topology=False):
    _provenance(obj, op_name, seed, p)
    m = _metrics(obj.data)
    if topology:
        m.update(_topology(obj.data))
    if extra:
        m.update(extra)
    return {"objects": [ctx.describe(obj)], "metrics": m, "seed": int(seed)}


def _quad_grid(U, V, wrap_u=False, wrap_v=False, flip=None):
    """Quads over a U x V vertex grid (vertex index = i*V + j). ``flip`` applies on the
    u-wrap seam: 'mirror' j -> V-1-j (Moebius), 'negate' j -> (-j) mod V (Klein)."""
    i = np.arange(U if wrap_u else U - 1)
    j = np.arange(V if wrap_v else V - 1)
    I, J = (a.ravel() for a in np.meshgrid(i, j, indexing="ij"))
    J1 = (J + 1) % V
    seam = (I + 1) == U
    I1 = (I + 1) % U

    def col(jj):
        if flip == "mirror":
            return np.where(seam, V - 1 - jj, jj)
        if flip == "negate":
            return np.where(seam, (-jj) % V, jj)
        return jj
    return np.stack([I * V + J, I1 * V + col(J), I1 * V + col(J1), I * V + J1], axis=1).astype(np.int32)


def _fbm(pts, offset, octaves, lacunarity, gain, ctx=None):
    """Fractal Perlin noise (mathutils.noise.noise) for (N,3) points -> (N,) float64."""
    out = np.empty(len(pts), dtype=np.float64)
    ox, oy, oz = (float(v) for v in offset)
    nz = noise.noise
    for n, (x, y, z) in enumerate(pts.tolist()):
        a, f, s = 1.0, 1.0, 0.0
        for _ in range(octaves):
            s += a * nz(Vector((x * f + ox, y * f + oy, z * f + oz)))
            a *= gain
            f *= lacunarity
        out[n] = s
        if ctx is not None and (n & 0x3FFF) == 0:
            ctx.check_cancel()
    return out


# ----------------------------------------------------------------------------- geometry nodes
_SOCKET_TYPES = {"GEOMETRY": "NodeSocketGeometry", "FLOAT": "NodeSocketFloat", "INT": "NodeSocketInt",
                 "BOOLEAN": "NodeSocketBool", "VECTOR": "NodeSocketVector", "COLOR": "NodeSocketColor",
                 "STRING": "NodeSocketString"}
_SOCKET_KIND = {v: k for k, v in _SOCKET_TYPES.items()}
_ALLOWED_PREFIX = ("GeometryNode", "ShaderNode", "FunctionNode")
_DENIED_PREFIX = ("GeometryNodeImport", "GeometryNodeGroup", "GeometryNodeSimulation", "GeometryNodeRepeat",
                  "GeometryNodeForeach", "GeometryNodeBake", "GeometryNodeTool", "GeometryNodeCustomGroup",
                  "ShaderNodeGroup", "ShaderNodeCustomGroup", "ShaderNodeScript", "ShaderNodeTexImage",
                  "ShaderNodeTexEnvironment", "ShaderNodeTexIES", "GeometryNodeImageTexture",
                  "GeometryNodeInputImage", "GeometryNodeImageInfo", "GeometryNodeWarning",
                  "GeometryNodeClosure", "GeometryNodeCombineBundle", "GeometryNodeSeparateBundle",
                  "GeometryNodeEvaluateClosure")
_PROP_TYPES = {"BOOLEAN", "INT", "FLOAT", "ENUM", "STRING"}
_GI, _GO = "group_input", "group_output"
_ID = {"type": "string", "minLength": 1, "maxLength": 48, "pattern": r"[A-Za-z0-9_]+"}
_SOCK_REF = {"type": ["string", "integer"], "description": "Socket name, identifier, or integer index."}
_IFACE = {"type": "object", "additionalProperties": False, "required": ["name", "type"], "properties": {
    "name": {"type": "string", "minLength": 1, "maxLength": 63},
    "type": {"type": "string", "enum": sorted(_SOCKET_TYPES)},
    "default": {"description": "Default value (inputs only): number, bool, string, or list for VECTOR(3)/COLOR(4)."},
    "min": {"type": "number"}, "max": {"type": "number"}}}
_GRAPH_PARAMS = {
    "nodes": {"type": "array", "minItems": 1, "maxItems": 256, "items": {
        "type": "object", "additionalProperties": False, "required": ["id", "type"], "properties": {
            "id": dict(_ID, description="Unique node id; 'group_input'/'group_output' are reserved."),
            "type": {"type": "string", "minLength": 1, "maxLength": 80,
                     "description": "Node bl_idname, e.g. GeometryNodeMeshGrid, ShaderNodeMath, FunctionNodeRandomValue."},
            "inputs": {"type": "object", "description": "{socket name|identifier|index-as-string: literal value}"},
            "properties": {"type": "object", "description": "{RNA attr: value}; only bool/int/float/enum/string/vector properties of the node type."}}}},
    "links": {"type": "array", "maxItems": 1024, "default": [], "items": {
        "type": "array", "minItems": 4, "maxItems": 4, "items": _SOCK_REF,
        "description": "[from_id, from_socket, to_id, to_socket]; use ids 'group_input' / 'group_output' for the group interface."}},
    "group_inputs": {"type": "array", "maxItems": 64, "items": _IFACE,
                     "default": [{"name": "Geometry", "type": "GEOMETRY"}]},
    "group_outputs": {"type": "array", "minItems": 1, "maxItems": 16, "items": _IFACE,
                      "default": [{"name": "Geometry", "type": "GEOMETRY"}],
                      "description": "First output must be GEOMETRY (modifier requirement)."},
}


def _coerce(value, kind, what):
    """Coerce a JSON literal to a socket value. kind: VALUE/FLOAT, INT, BOOLEAN, VECTOR, RGBA/COLOR, STRING, ROTATION."""
    def num(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise OperationError(f"{what}: expected a finite number, got {v!r}", "bad_value")
        return float(v)
    if kind in ("VALUE", "FLOAT"):
        return num(value)
    if kind == "INT":
        if isinstance(value, bool) or not isinstance(value, int):
            raise OperationError(f"{what}: expected an integer, got {value!r}", "bad_value")
        return int(value)
    if kind == "BOOLEAN":
        if not isinstance(value, bool):
            raise OperationError(f"{what}: expected a boolean, got {value!r}", "bad_value")
        return value
    if kind in ("VECTOR", "ROTATION", "RGBA", "COLOR"):
        n = 4 if kind in ("RGBA", "COLOR") else 3
        if not isinstance(value, list) or len(value) != n:
            raise OperationError(f"{what}: expected a list of {n} numbers", "bad_value")
        return [num(v) for v in value]
    if kind == "STRING":
        if not isinstance(value, str) or len(value) > 1024:
            raise OperationError(f"{what}: expected a string (<=1024 chars)", "bad_value")
        return value
    raise OperationError(f"{what}: sockets of type {kind} cannot be set from a literal", "socket_not_settable")


def _find_socket(sockets, ref, what):
    if isinstance(ref, str) and ref.isdigit():
        ref = int(ref)
    if isinstance(ref, int) and not isinstance(ref, bool):
        if 0 <= ref < len(sockets):
            return sockets[ref]
        raise OperationError(f"{what}: socket index {ref} out of range (0..{len(sockets) - 1})", "unknown_socket")
    for pred in (lambda s: s.enabled and s.name == ref, lambda s: s.enabled and s.identifier == ref,
                 lambda s: s.name == ref or s.identifier == ref):
        for s in sockets:
            if s.bl_idname != "NodeSocketVirtual" and pred(s):
                return s
    raise OperationError(f"{what}: no socket '{ref}'", "unknown_socket",
                         {"available": [s.name for s in sockets if s.enabled and s.bl_idname != "NodeSocketVirtual"]})


def _allowed_props(node) -> dict:
    base = bpy.types.Node.bl_rna.properties
    out = {}
    for prop in node.bl_rna.properties:
        k = prop.identifier
        if k in base or prop.is_readonly or prop.type not in _PROP_TYPES:
            continue
        if prop.type == "STRING" and prop.subtype in ("FILE_PATH", "DIR_PATH", "FILE_NAME"):
            continue
        out[k] = prop
    return out


def _set_prop(node, nid, attr, value):
    props = _allowed_props(node)
    prop = props.get(attr)
    what = f"node '{nid}' property '{attr}'"
    if prop is None:
        raise OperationError(f"{what} is not an allowed simple property of {node.bl_idname}",
                             "property_not_allowed", {"allowed": sorted(props)})
    if prop.type == "ENUM":
        if prop.is_enum_flag or not isinstance(value, str):
            raise OperationError(f"{what}: expected an enum identifier string", "bad_value")
        items = [e.identifier for e in prop.enum_items]
        if items and value not in items:
            raise OperationError(f"{what}: '{value}' not in enum", "bad_value", {"allowed": items})
    elif prop.type == "STRING":
        value = _coerce(value, "STRING", what)
    elif prop.type == "BOOLEAN" and not prop.array_length:
        value = _coerce(value, "BOOLEAN", what)
    else:
        kind = {"INT": "INT", "FLOAT": "FLOAT", "BOOLEAN": "BOOLEAN"}[prop.type]
        if prop.array_length:
            if not isinstance(value, list) or len(value) != prop.array_length:
                raise OperationError(f"{what}: expected a list of {prop.array_length} values", "bad_value")
            value = [_coerce(v, kind, what) for v in value]
        else:
            value = _coerce(value, kind, what)
    try:
        setattr(node, attr, value)
    except (TypeError, ValueError, AttributeError, RuntimeError) as e:
        raise OperationError(f"{what}: Blender rejected value {value!r}: {e}", "bad_value")


def _iface_sockets(ng, in_out):
    return [it for it in ng.interface.items_tree if it.item_type == "SOCKET" and it.in_out == in_out]


def _build_group(name, p):
    """Build and fully validate a node group. On any failure the group is removed."""
    outs, ins = p["group_outputs"], p["group_inputs"]
    if outs[0]["type"] != "GEOMETRY":
        raise OperationError("first group output must be of type GEOMETRY", "bad_interface")
    seen = set()
    for n in p["nodes"]:
        nid, t = n["id"], n["type"]
        if nid in (_GI, _GO) or nid in seen:
            raise OperationError(f"node id '{nid}' is reserved or duplicated", "bad_node_id")
        seen.add(nid)
        if not t.startswith(_ALLOWED_PREFIX) or t.startswith(_DENIED_PREFIX):
            raise OperationError(f"node type '{t}' is not allowed (file access, nested groups, zones, "
                                 "images and scripts are excluded)", "node_type_not_allowed")
    ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    try:
        for spec in outs:
            ng.interface.new_socket(name=spec["name"], in_out="OUTPUT", socket_type=_SOCKET_TYPES[spec["type"]])
        for spec in ins:
            s = ng.interface.new_socket(name=spec["name"], in_out="INPUT", socket_type=_SOCKET_TYPES[spec["type"]])
            what = f"group input '{spec['name']}'"
            if spec["type"] == "GEOMETRY":
                if "default" in spec:
                    raise OperationError(f"{what}: GEOMETRY has no default", "bad_interface")
                continue
            if spec["type"] in ("FLOAT", "INT"):
                for key, attr in (("min", "min_value"), ("max", "max_value")):
                    if key in spec:
                        setattr(s, attr, _coerce(spec[key] if spec["type"] == "FLOAT" else int(spec[key]),
                                                 spec["type"], what))
            if "default" in spec:
                s.default_value = _coerce(spec["default"], spec["type"], what)
        nodes = {}
        gi = ng.nodes.new("NodeGroupInput")
        gi.name, gi.location = _GI, (-400, 0)
        go = ng.nodes.new("NodeGroupOutput")
        go.name, go.location, go.is_active_output = _GO, (400 + 200 * len(p["nodes"]), 0), True
        nodes[_GI], nodes[_GO] = gi, go
        for k, spec in enumerate(p["nodes"]):
            try:
                node = ng.nodes.new(spec["type"])
            except RuntimeError as e:
                raise OperationError(f"node '{spec['id']}': unknown or unsupported node type '{spec['type']}' "
                                     f"({str(e).strip().splitlines()[0]})", "unknown_node_type")
            node.name = node.label = spec["id"]
            node.location = (200 * k, 0)
            nodes[spec["id"]] = node
            for attr, val in (spec.get("properties") or {}).items():
                _set_prop(node, spec["id"], attr, val)
        for spec in p["nodes"]:
            node = nodes[spec["id"]]
            for ref, val in (spec.get("inputs") or {}).items():
                what = f"node '{spec['id']}' input '{ref}'"
                sock = _find_socket(node.inputs, ref, what)
                if not hasattr(sock, "default_value"):
                    raise OperationError(f"{what}: sockets of type {sock.type} cannot be set from a literal",
                                         "socket_not_settable")
                try:
                    sock.default_value = _coerce(val, sock.type, what)
                except (TypeError, ValueError) as e:
                    raise OperationError(f"{what}: Blender rejected value {val!r}: {e}", "bad_value")
        for k, (fid, fs, tid, ts) in enumerate(p["links"]):
            for nid in (fid, tid):
                if nid not in nodes:
                    raise OperationError(f"link {k}: unknown node id '{nid}'", "unknown_node")
            a = _find_socket(nodes[fid].outputs, fs, f"link {k} from '{fid}'")
            b = _find_socket(nodes[tid].inputs, ts, f"link {k} to '{tid}'")
            ng.links.new(a, b)
        ng.update_tag()
        bad = [_link_dict(l) for l in ng.links if not l.is_valid]
        if bad:
            raise OperationError(f"{len(bad)} link(s) are invalid (incompatible socket types)", "invalid_link",
                                 {"invalid_links": bad})
        ng["mf_generator"] = "proc.nodes_create"
    except BaseException:
        bpy.data.node_groups.remove(ng)
        raise
    return ng


def _link_dict(l):
    return {"from": l.from_node.name, "from_socket": l.from_socket.name, "to": l.to_node.name,
            "to_socket": l.to_socket.name, "valid": bool(l.is_valid)}


def _jsonable(v):
    if isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return round(v, 6)
    try:
        return [round(float(x), 6) for x in v]
    except TypeError:
        return str(v)


def _gn_modifier(obj, mod_name=None):
    mods = [m for m in obj.modifiers if m.type == "NODES" and (mod_name is None or m.name == mod_name)]
    if not mods:
        raise OperationError(f"object '{obj.name}' has no Geometry Nodes modifier"
                             + (f" named '{mod_name}'" if mod_name else ""), "no_gn_modifier")
    if mods[0].node_group is None:
        raise OperationError(f"modifier '{mods[0].name}' has no node group", "no_node_group")
    return mods[0]


def _gn_input(mod, identifier: str):
    """RNA struct holding a Geometry Nodes modifier input on Blender versions that expose inputs as
    ``modifier.properties.inputs.<identifier>.value`` (5.x); None where inputs are ID properties (<= 4.5)."""
    iface = getattr(getattr(mod, "properties", None), "inputs", None)
    return getattr(iface, identifier, None) if iface is not None else None


def _gn_get(mod, identifier: str, default):
    slot = _gn_input(mod, identifier)
    if slot is not None:
        return slot.value if hasattr(slot, "value") else default
    try:
        return mod[identifier] if identifier in mod.keys() else default
    except TypeError:       # neither API knows the input (socket type without a modifier value)
        return default


def _gn_set(mod, identifier: str, value):
    slot = _gn_input(mod, identifier)
    if slot is not None:
        slot.value = value
    else:
        mod[identifier] = value


def _set_mod_inputs(obj, mod, values: dict):
    ng = mod.node_group
    socks = _iface_sockets(ng, "INPUT")
    for ref, val in values.items():
        it = next((s for s in socks if s.name == ref), None) or next((s for s in socks if s.identifier == ref), None)
        if it is None:
            raise OperationError(f"group input '{ref}' not found", "unknown_input",
                                 {"available": [s.name for s in socks]})
        kind = _SOCKET_KIND.get(it.socket_type)
        if kind is None or kind == "GEOMETRY":
            raise OperationError(f"group input '{ref}' ({it.socket_type}) cannot be set", "socket_not_settable")
        v = _coerce(val, kind, f"group input '{ref}'")
        if kind in ("FLOAT", "INT"):
            v = min(max(v, it.min_value), it.max_value)
        _gn_set(mod, it.identifier, v)
    obj.update_tag()


def _mod_inputs(mod):
    out = []
    for it in _iface_sockets(mod.node_group, "INPUT"):
        kind = _SOCKET_KIND.get(it.socket_type, it.socket_type)
        d = {"name": it.name, "identifier": it.identifier, "type": kind}
        if kind != "GEOMETRY" and hasattr(it, "default_value"):
            d["default"] = _jsonable(it.default_value)
            d["value"] = _jsonable(_gn_get(mod, it.identifier, it.default_value))
        out.append(d)
    return out


def _evaluated_stats(obj):
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.data
    if me is None or not hasattr(me, "polygons"):
        return {"verts": 0, "edges": 0, "faces": 0, "tris": 0, "bounds": None}
    return _metrics(me)


@operation(name="proc.nodes_create", category="procedural",
           summary="Create a Geometry Nodes group from a declarative graph and attach it as a modifier",
           params=dict(_GRAPH_PARAMS, **{
               "name": _name("MF_Nodes"),
               "object": dict(OBJ_REF, description="Managed mesh object to receive the modifier; omitted = new empty mesh object named `name`."),
               "inputs": {"type": "object", "default": {}, "description": "Initial modifier values {group input name: value}."}}),
           required=["nodes"], side_effects="creates node group + NODES modifier (and an object if none given)",
           limitations="No zones (simulation/repeat/for-each), nested groups, image/file/import/script nodes or "
                       "object/collection/material socket values. Any invalid node type, socket, property, value "
                       "or link aborts with nothing created. Node properties are set before inputs and links.",
           examples=[{"name": "Wavy", "nodes": [
               {"id": "grid", "type": "GeometryNodeMeshGrid", "inputs": {"Vertices X": 8, "Vertices Y": 8}},
               {"id": "noise", "type": "ShaderNodeTexNoise", "inputs": {"Scale": 2.0}},
               {"id": "setpos", "type": "GeometryNodeSetPosition"}],
               "links": [["grid", "Mesh", "setpos", "Geometry"], ["noise", "Color", "setpos", "Offset"],
                         ["setpos", "Geometry", "group_output", "Geometry"]]}])
def nodes_create(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True) if p.get("object") else None
    ng = _build_group(p["name"], p)
    try:
        if obj is None:
            obj = ctx.new_object(p["name"], bpy.data.meshes.new(p["name"]))
        mod = obj.modifiers.new(p["name"], "NODES")
        mod.node_group = ng
        _set_mod_inputs(obj, mod, p["inputs"])
    except BaseException:
        if obj is not None and obj.modifiers.get(p["name"]) is not None and obj.modifiers[p["name"]].node_group == ng:
            obj.modifiers.remove(obj.modifiers[p["name"]])
        bpy.data.node_groups.remove(ng)
        raise
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "node_group": ng.name, "modifier": mod.name,
            "nodes": len(ng.nodes), "links": len(ng.links), "invalid_links": [],
            "inputs": _mod_inputs(mod), "evaluated": _evaluated_stats(obj)}


@operation(name="proc.nodes_inspect", category="procedural", mutates=False,
           summary="Inspect a Geometry Nodes modifier: nodes, links, inputs, invalid links, evaluated mesh stats",
           params={"object": OBJ_REF, "modifier": {"type": "string", "description": "Modifier name; default first NODES modifier."}},
           required=["object"],
           limitations="Evaluated stats describe the object's final evaluated mesh (all modifiers); non-mesh "
                       "output components (instances, curves, points) are not counted.",
           examples=[{"object": "Wavy"}])
def nodes_inspect(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH")
    mod = _gn_modifier(obj, p.get("modifier"))
    ng = mod.node_group
    nodes = []
    for n in ng.nodes:
        d = {"id": n.name, "type": n.bl_idname,
             "properties": {k: _jsonable(getattr(n, k)) for k in sorted(_allowed_props(n))},
             "inputs": [], "outputs": []}
        for i, s in enumerate(n.inputs):
            if s.bl_idname == "NodeSocketVirtual":
                continue
            sd = {"index": i, "name": s.name, "identifier": s.identifier, "type": s.type,
                  "enabled": bool(s.enabled), "linked": bool(s.is_linked)}
            if hasattr(s, "default_value") and s.type in ("VALUE", "INT", "BOOLEAN", "VECTOR", "RGBA", "STRING", "ROTATION"):
                sd["value"] = _jsonable(s.default_value)
            d["inputs"].append(sd)
        d["outputs"] = [{"index": i, "name": s.name, "type": s.type, "enabled": bool(s.enabled)}
                        for i, s in enumerate(n.outputs) if s.bl_idname != "NodeSocketVirtual"]
        nodes.append(d)
    links = [_link_dict(l) for l in ng.links]
    return {"object": obj.name, "modifier": mod.name, "node_group": ng.name, "nodes": nodes, "links": links,
            "invalid_links": [l for l in links if not l["valid"]], "inputs": _mod_inputs(mod),
            "outputs": [{"name": it.name, "type": _SOCKET_KIND.get(it.socket_type, it.socket_type)}
                        for it in _iface_sockets(ng, "OUTPUT")],
            "evaluated": _evaluated_stats(obj)}


@operation(name="proc.nodes_set_input", category="procedural",
           summary="Set group input values on a Geometry Nodes modifier",
           params={"object": OBJ_REF, "modifier": {"type": "string"},
                   "inputs": {"type": "object", "description": "{group input name or identifier: value}"}},
           required=["object", "inputs"], side_effects="changes modifier inputs",
           limitations="FLOAT/INT values are clamped to the input's min/max. GEOMETRY and datablock inputs cannot be set.",
           examples=[{"object": "Wavy", "inputs": {"Amplitude": 0.4}}])
def nodes_set_input(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    mod = _gn_modifier(obj, p.get("modifier"))
    if not p["inputs"]:
        raise OperationError("inputs is empty", "invalid_params")
    _set_mod_inputs(obj, mod, p["inputs"])
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "inputs": _mod_inputs(mod), "evaluated": _evaluated_stats(obj)}


@operation(name="proc.nodes_apply", category="procedural",
           summary="Apply a Geometry Nodes modifier to real mesh data (via the evaluated mesh; works headless)",
           params={"object": OBJ_REF, "modifier": {"type": "string"},
                   "remove_group": {"type": "boolean", "default": True,
                                    "description": "Delete the node group afterwards if nothing else uses it."}},
           required=["object"], side_effects="replaces mesh data, removes the modifier",
           limitations="The modifier must be first in the stack (apply order). Only the mesh component is kept; "
                       "instances must be realized inside the graph. Other modifiers are kept unapplied.",
           examples=[{"object": "Wavy"}])
def nodes_apply(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    mod = _gn_modifier(obj, p.get("modifier"))
    if obj.modifiers[0] != mod:
        raise OperationError(f"modifier '{mod.name}' is not first in the stack; apply or reorder the "
                             "preceding modifiers first", "modifier_order")
    ng = mod.node_group
    others = [(m, m.show_viewport) for m in obj.modifiers if m != mod]
    for m, _ in others:
        m.show_viewport = False
    try:
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        new = bpy.data.meshes.new_from_object(obj.evaluated_get(dg), depsgraph=dg)
    finally:
        for m, vis in others:
            m.show_viewport = vis
    old = obj.data
    name = old.name
    obj.modifiers.remove(mod)
    obj.data = new
    if old.users == 0:
        bpy.data.meshes.remove(old)
    new.name = name
    if p["remove_group"] and ng.users == 0:
        bpy.data.node_groups.remove(ng)
    if len(new.vertices) == 0:
        ctx.warn("applied geometry has no mesh vertices (graph may output instances/curves; realize them in the graph)")
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "metrics": _metrics(new)}


# ----------------------------------------------------------------------------- terrain
def _thermal(h, iterations, talus, rate):
    """Mass-conserving thermal-erosion-lite: move material across neighbours steeper than talus."""
    for _ in range(iterations):
        for a, b in ((h[:-1, :], h[1:, :]), (h[:, :-1], h[:, 1:])):
            d = a - b
            t = 0.5 * rate * np.sign(d) * np.clip(np.abs(d) - talus, 0.0, None)
            a -= t
            b += t
    return h


def _height_grid(size, nx, ny, h, name):
    xs = np.linspace(-size[0] / 2, size[0] / 2, nx + 1)
    ys = np.linspace(-size[1] / 2, size[1] / 2, ny + 1)
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    verts = np.stack([X.ravel(), Y.ravel(), h.ravel()], axis=1)
    uv = np.stack([(X.ravel() / size[0]) + 0.5, (Y.ravel() / size[1]) + 0.5], axis=1)
    return _build_mesh(name, verts, [_quad_grid(nx + 1, ny + 1)], uvs=uv)


@operation(name="proc.terrain", category="procedural",
           summary="Heightfield terrain: fractal Perlin noise, thermal-erosion-lite, optional terraces",
           params={"name": _name("Terrain"), "seed": SEED,
                   "size": dict(VEC2, default=[20.0, 20.0], description="Extent in X and Y (m), centred on origin."),
                   "resolution": {"type": "integer", "minimum": 2, "maximum": 512, "default": 64,
                                  "description": "Cells along X; vertices = (resolution+1)*(resolution_y+1)."},
                   "resolution_y": {"type": "integer", "minimum": 2, "maximum": 512,
                                    "description": "Cells along Y (default = resolution)."},
                   "feature_size": {"type": "number", "exclusiveMinimum": 0, "default": 8.0,
                                    "description": "Wavelength of the first noise octave (m)."},
                   "octaves": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
                   "lacunarity": {"type": "number", "minimum": 1.0, "maximum": 4.0, "default": 2.0},
                   "gain": {"type": "number", "minimum": 0.0, "maximum": 1.0, "default": 0.5},
                   "height_min": {"type": "number", "default": 0.0},
                   "height_max": {"type": "number", "default": 3.0},
                   "erosion_iterations": {"type": "integer", "minimum": 0, "maximum": 200, "default": 8},
                   "erosion_talus": {"type": "number", "minimum": 0, "default": 0.6,
                                     "description": "Slope (rise/run, in final metres) above which material slides."},
                   "erosion_rate": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.5},
                   "terraces": {"type": "integer", "minimum": 0, "maximum": 64, "default": 0,
                                "description": "Number of terrace steps (0 = off)."},
                   "terrace_sharpness": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.7}},
           side_effects="creates object",
           limitations="Open quad sheet (not a solid). Erosion is a thermal slope-relaxation pass, not hydraulic "
                       "simulation. Heights are renormalised so min/max equal height_min/height_max exactly.",
           examples=[{"name": "Hills", "seed": 7, "size": [40, 40], "resolution": 128, "height_max": 6, "terraces": 0}])
def terrain(ctx, p):
    if p["height_max"] < p["height_min"]:
        raise OperationError("height_max must be >= height_min", "invalid_params")
    seed = _seed(ctx, p)
    nx, ny = p["resolution"], p.get("resolution_y") or p["resolution"]
    size = [float(v) for v in p["size"]]
    if min(size) <= 0:
        raise OperationError("size components must be > 0", "invalid_params")
    rng = np.random.default_rng(seed)
    off = rng.uniform(-500.0, 500.0, 3)
    xs = np.linspace(-size[0] / 2, size[0] / 2, nx + 1) / p["feature_size"]
    ys = np.linspace(-size[1] / 2, size[1] / 2, ny + 1) / p["feature_size"]
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    pts = np.stack([X.ravel(), Y.ravel(), np.zeros(X.size)], axis=1)
    h = _fbm(pts, off, p["octaves"], p["lacunarity"], p["gain"], ctx).reshape(nx + 1, ny + 1)
    span = p["height_max"] - p["height_min"]

    def norm(a):
        r = float(a.max() - a.min())
        return (a - a.min()) / r if r > 1e-12 else np.zeros_like(a)
    h = norm(h)
    if p["erosion_iterations"] and span > 0:
        cell = min(size[0] / nx, size[1] / ny)
        _thermal(h, p["erosion_iterations"], p["erosion_talus"] * cell / span, p["erosion_rate"])
        h = norm(h)
    if p["terraces"]:
        s = h * p["terraces"]
        fl = np.floor(s)
        h = norm((fl + (s - fl) ** (1.0 + 12.0 * p["terrace_sharpness"])) / p["terraces"])
    h = p["height_min"] + h * span
    me = _height_grid(size, nx, ny, h, p["name"])
    obj = ctx.new_object(p["name"], me)
    return _finish(ctx, obj, "proc.terrain", seed, p,
                   {"height_range": [round(float(h.min()), 6), round(float(h.max()), 6)], "cells": [nx, ny]})


# ----------------------------------------------------------------------------- rock
@operation(name="proc.rock", category="procedural",
           summary="Rock: ico sphere displaced by fractal noise with flattened facet cuts",
           params={"name": _name("Rock"), "seed": SEED,
                   "radius": {"type": "number", "exclusiveMinimum": 0, "default": 0.5},
                   "scale": dict(VEC3, default=[1.0, 0.85, 0.65], description="Non-uniform stretch applied last."),
                   "subdivisions": {"type": "integer", "minimum": 1, "maximum": 6, "default": 4},
                   "noise_strength": {"type": "number", "minimum": 0, "maximum": 0.6, "default": 0.22,
                                      "description": "Radial displacement amplitude as a fraction of radius."},
                   "noise_scale": {"type": "number", "exclusiveMinimum": 0, "default": 1.4,
                                   "description": "Noise frequency on the unit sphere."},
                   "octaves": {"type": "integer", "minimum": 1, "maximum": 8, "default": 4},
                   "facets": {"type": "integer", "minimum": 0, "maximum": 64, "default": 9,
                              "description": "Number of random planar cuts (vertices beyond a plane are projected onto it)."},
                   "facet_depth": {"type": "number", "minimum": 0.02, "maximum": 0.6, "default": 0.18,
                                   "description": "Maximum cut depth as a fraction of radius."}},
           side_effects="creates object",
           limitations="Closed triangle mesh with ico topology; facets are projections (flat regions keep the ico "
                       "tessellation, no clean n-gon caps). No UVs/materials.",
           examples=[{"name": "Boulder", "seed": 3, "radius": 1.2, "subdivisions": 4}])
def rock(ctx, p):
    seed = _seed(ctx, p)
    if min(p["scale"]) <= 0:
        raise OperationError("scale components must be > 0", "invalid_params")
    rng = np.random.default_rng(seed)
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=p["subdivisions"], radius=1.0)
    me = bpy.data.meshes.new(p["name"])
    bm.to_mesh(me)
    bm.free()
    unit = _coords(me).astype(np.float64)
    unit /= np.linalg.norm(unit, axis=1, keepdims=True)
    off = rng.uniform(-500.0, 500.0, 3)
    n = _fbm(unit * p["noise_scale"], off, p["octaves"], 2.0, 0.5, ctx)
    amp = float(np.abs(n).max()) or 1.0
    co = unit * (1.0 + p["noise_strength"] * (n / amp))[:, None]
    for _ in range(p["facets"]):
        d = rng.normal(size=3)
        d /= np.linalg.norm(d)
        dist = 1.0 - rng.uniform(0.25, 1.0) * p["facet_depth"]
        over = co @ d - dist
        mask = over > 0
        co[mask] -= over[mask, None] * d
    co *= p["radius"] * np.asarray(p["scale"], dtype=np.float64)
    me.vertices.foreach_set("co", co.astype(np.float32).ravel())
    me.update()
    obj = ctx.new_object(p["name"], me)
    return _finish(ctx, obj, "proc.rock", seed, p, topology=True)


# ----------------------------------------------------------------------------- instancing
_OUTPUT = {"type": "string", "enum": ["instances", "joined"], "default": "instances",
           "description": "'instances': linked-duplicate objects (shared mesh data) parented to an Empty named "
                          "`name`; 'joined': one mesh object with all copies."}


def _source_arrays(src):
    me = src.data
    nl = len(me.loops)
    vi = np.empty(nl, dtype=np.int32)
    me.loops.foreach_get("vertex_index", vi)
    lt = np.empty(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("loop_total", lt)
    mi = np.empty(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("material_index", mi)
    return _coords(me).astype(np.float64), vi, lt, mi


def _emit(ctx, src, mats, name, output, max_count):
    """Create copies of ``src`` at world matrices ``mats`` (list of mathutils.Matrix)."""
    if not mats:
        raise OperationError("no instances could be placed with the given parameters", "empty_result")
    if len(mats) > max_count:
        raise OperationError(f"{len(mats)} instances exceed max_count={max_count}", "too_many_instances")
    if output == "instances":
        root = ctx.new_object(name, None)
        root.empty_display_size = 0.25
        objs = []
        for i, M in enumerate(mats):
            o = ctx.new_object(f"{name}_{i:04d}", src.data)
            o.parent = root
            o.matrix_basis = M
            o["mf_instance_of"] = ids.ensure_uuid(src)
            objs.append(o)
            if (i & 0xFF) == 0:
                ctx.check_cancel()
        bpy.context.view_layer.update()
        return root, objs
    co, vi, lt, mi = _source_arrays(src)
    if not len(lt):
        raise OperationError(f"source '{src.name}' has no faces", "empty_source")
    A = np.array([np.array(M) for M in mats], dtype=np.float64)
    V = np.einsum("kij,nj->kni", A[:, :3, :3], co) + A[:, None, :3, 3]
    k, nv = len(mats), len(co)
    loops = (vi[None, :] + (np.arange(k, dtype=np.int64) * nv)[:, None]).ravel()
    me = _build_mesh_raw(name, V.reshape(-1, 3), loops, np.tile(lt, k))
    for m in src.data.materials:
        me.materials.append(m)
    me.polygons.foreach_set("material_index", np.tile(mi, k))
    me.update()
    return ctx.new_object(name, me), []


def _emit_result(ctx, root, objs, op_name, seed, p, mats, extra):
    _provenance(root, op_name, seed, p)
    pts = [[round(float(M[i][3]), 6) for i in range(3)] for M in mats]
    arr = np.array(pts)
    m = {"instances": len(mats)}
    if root.type == "MESH":
        m.update(_metrics(root.data))
    else:
        nv, nf = len(root.children[0].data.vertices), len(root.children[0].data.polygons)
        m.update({"verts": nv * len(mats), "faces": nf * len(mats),
                  "tris": int(sum(len(q.vertices) - 2 for q in root.children[0].data.polygons)) * len(mats),
                  "bounds": {"min": [round(float(v), 6) for v in arr.min(axis=0)],
                             "max": [round(float(v), 6) for v in arr.max(axis=0)]},
                  "bounds_note": "bounds of instance origins"})
    m.update(extra)
    return {"objects": [ctx.describe(root)] + [ctx.describe(o) for o in objs[:50]],
            "instance_names": [o.name for o in objs], "points": pts[:5000], "metrics": m, "seed": int(seed)}


@operation(name="proc.scatter", category="procedural",
           summary="Scatter copies of an object over a mesh surface (Poisson-disk rejection, slope/height masks)",
           params={"object": dict(OBJ_REF, description="Managed mesh object to copy."),
                   "surface": dict(OBJ_REF, description="Mesh object to scatter on (read-only; any collection)."),
                   "name": _name("Scatter"), "seed": SEED, "output": _OUTPUT,
                   "density": {"type": "number", "exclusiveMinimum": 0, "default": 1.0,
                               "description": "Target instances per square metre of surface before masks."},
                   "min_distance": {"type": "number", "minimum": 0, "default": 0.0,
                                    "description": "Minimum Euclidean distance between instance origins (m)."},
                   "align_to_normal": {"type": "boolean", "default": True,
                                       "description": "Rotate local +Z onto the surface face normal."},
                   "rotation_range": dict(VEC2, default=[0.0, TAU], description="Random twist about local Z [min,max] rad."),
                   "scale_range": dict(VEC2, default=[1.0, 1.0], description="Uniform random scale [min,max]."),
                   "slope_range": dict(VEC2, default=[0.0, math.pi],
                                       description="Keep points whose face normal is within [min,max] rad of world +Z."),
                   "height_range": dict(VEC2, description="Keep points whose world Z is within [min,max]."),
                   "max_count": {"type": "integer", "minimum": 1, "maximum": 100000, "default": 5000}},
           required=["object", "surface"], side_effects="creates objects",
           limitations="Samples the surface's base mesh (modifiers ignored) with flat face normals. Candidates are "
                       "uniform by area; min_distance is enforced by dart-throwing rejection with up to 30 refill "
                       "rounds, so the placed count can be below density*area (reported). The source object's own "
                       "transform is ignored. 'joined' output copies geometry and material slots only (no UVs/attributes).",
           examples=[{"object": "Rock", "surface": "Terrain", "density": 0.2, "min_distance": 1.0,
                      "scale_range": [0.6, 1.4], "slope_range": [0.0, 0.6]}])
def scatter(ctx, p):
    src = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    surf = ctx.resolve(p["surface"], expect_type="MESH")
    seed = _seed(ctx, p)
    for key in ("rotation_range", "scale_range", "slope_range", "height_range"):
        if p.get(key) is not None and p[key][0] > p[key][1]:
            raise OperationError(f"{key}: min must be <= max", "invalid_params")
    if p["scale_range"][0] <= 0:
        raise OperationError("scale_range must be > 0", "invalid_params")
    bpy.context.view_layer.update()      # matrix_world may be stale (e.g. right after a rollback restore)
    me = surf.data
    me.calc_loop_triangles()
    nt = len(me.loop_triangles)
    if nt == 0:
        raise OperationError(f"surface '{surf.name}' has no faces", "empty_surface")
    tri = np.empty(nt * 3, dtype=np.int32)
    me.loop_triangles.foreach_get("vertices", tri)
    W = np.array(surf.matrix_world, dtype=np.float64)
    co = _coords(me).astype(np.float64) @ W[:3, :3].T + W[:3, 3]
    A, B, C = (co[tri.reshape(-1, 3)[:, i]] for i in range(3))
    cr = np.cross(B - A, C - A)
    dbl = np.linalg.norm(cr, axis=1)
    area = 0.5 * dbl
    total = float(area.sum())
    if total <= 1e-12:
        raise OperationError("surface has zero area", "empty_surface")
    nrm = cr / np.maximum(dbl, 1e-30)[:, None]
    slope = np.arccos(np.clip(nrm[:, 2], -1.0, 1.0))
    target = int(round(p["density"] * total))
    if target < 1:
        raise OperationError(f"density*area = {p['density'] * total:.3f} < 1 instance", "empty_result")
    if target > p["max_count"]:
        raise OperationError(f"density*area = {target} exceeds max_count={p['max_count']}", "too_many_instances")
    rng = np.random.default_rng(seed)
    prob = area / total
    hr = p.get("height_range")

    def sample(n):
        t = rng.choice(nt, size=n, p=prob)
        su, r2 = np.sqrt(rng.random(n)), rng.random(n)
        pts = (1 - su)[:, None] * A[t] + (su * (1 - r2))[:, None] * B[t] + (su * r2)[:, None] * C[t]
        keep = (slope[t] >= p["slope_range"][0] - 1e-9) & (slope[t] <= p["slope_range"][1] + 1e-9)
        if hr is not None:
            keep &= (pts[:, 2] >= hr[0]) & (pts[:, 2] <= hr[1])
        return pts[keep], t[keep]
    pts, tix = sample(target)
    goal = len(pts)
    md = float(p["min_distance"])
    if md > 0:
        grid, acc_p, acc_t, md2 = {}, [], [], md * md
        rounds = 0
        while True:
            for q, t in zip(pts.tolist(), tix.tolist()):
                if len(acc_p) >= goal:
                    break
                cx, cy, cz = (int(math.floor(v / md)) for v in q)
                ok = True
                for key in itertools.product((cx - 1, cx, cx + 1), (cy - 1, cy, cy + 1), (cz - 1, cz, cz + 1)):
                    for o in grid.get(key, ()):
                        if (o[0] - q[0]) ** 2 + (o[1] - q[1]) ** 2 + (o[2] - q[2]) ** 2 < md2:
                            ok = False
                            break
                    if not ok:
                        break
                if ok:
                    grid.setdefault((cx, cy, cz), []).append(q)
                    acc_p.append(q)
                    acc_t.append(t)
            rounds += 1
            if len(acc_p) >= goal or rounds > 30:
                break
            ctx.check_cancel()
            pts, tix = sample(max(16, 2 * (goal - len(acc_p))))
        pts, tix = np.array(acc_p).reshape(-1, 3), np.array(acc_t, dtype=np.int64)
        if len(pts) < goal:
            ctx.warn(f"min_distance limited placement to {len(pts)} of {goal} mask-passing candidates")
    twist = rng.uniform(p["rotation_range"][0], p["rotation_range"][1], len(pts))
    scl = rng.uniform(p["scale_range"][0], p["scale_range"][1], len(pts))
    up = Vector((0, 0, 1))
    mats = []
    for q, t, a, s in zip(pts.tolist(), tix.tolist(), twist.tolist(), scl.tolist()):
        M = Matrix.Translation(q)
        if p["align_to_normal"]:
            M = M @ up.rotation_difference(Vector(nrm[t])).to_matrix().to_4x4()
        mats.append(M @ Matrix.Rotation(a, 4, "Z") @ Matrix.Diagonal((s, s, s, 1.0)))
    root, objs = _emit(ctx, src, mats, p["name"], p["output"], p["max_count"])
    return _emit_result(ctx, root, objs, "proc.scatter", seed, p, mats,
                        {"surface_area": round(total, 6), "requested": target, "passed_masks": goal,
                         "placed": len(mats), "min_distance": md})


def _resample_polyline(pts, count, closed=False):
    P = np.asarray(pts, dtype=np.float64)
    if closed:
        P = np.vstack([P, P[:1]])
    seg = np.linalg.norm(np.diff(P, axis=0), axis=1)
    L = float(seg.sum())
    if L <= 1e-12:
        raise OperationError("path has zero length", "invalid_params")
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    d = np.linspace(0.0, L, count, endpoint=not closed) if count > 1 else np.array([0.0])
    idx = np.clip(np.searchsorted(cum, d, side="right") - 1, 0, len(seg) - 1)
    t = (d - cum[idx]) / np.maximum(seg[idx], 1e-30)
    pos = P[idx] + (P[idx + 1] - P[idx]) * t[:, None]
    tan = (P[idx + 1] - P[idx]) / np.maximum(seg[idx], 1e-30)[:, None]
    return pos, tan, L


@operation(name="proc.array_pattern", category="procedural",
           summary="Array copies of an object in a grid, radially, or along a curve/polyline",
           params={"object": dict(OBJ_REF, description="Managed mesh object to copy."),
                   "name": _name("Array"), "output": _OUTPUT,
                   "mode": {"type": "string", "enum": ["grid", "radial", "curve"]},
                   "count": {"type": "integer", "minimum": 1, "maximum": 10000, "default": 8,
                             "description": "radial/curve: number of copies."},
                   "grid_count": {"type": "array", "items": {"type": "integer", "minimum": 1, "maximum": 1000},
                                  "minItems": 3, "maxItems": 3, "default": [3, 3, 1]},
                   "spacing": dict(VEC3, default=[1.0, 1.0, 1.0], description="grid: step along world X/Y/Z (m)."),
                   "center": dict(VEC3, default=[0.0, 0.0, 0.0], description="radial: centre; grid: position of the first copy."),
                   "radius": {"type": "number", "minimum": 0, "default": 2.0},
                   "axis": {"type": "string", "enum": ["X", "Y", "Z"], "default": "Z"},
                   "angle": {"type": "number", "default": TAU,
                             "description": "radial: total sweep (rad). Full turn spaces copies by angle/count, otherwise by angle/(count-1)."},
                   "rotate_instances": {"type": "boolean", "default": True,
                                        "description": "radial: rotate copies with the sweep; curve: local +X follows the tangent."},
                   "curve": dict(OBJ_REF, description="curve mode: CURVE object (first evaluated spline polyline is used)."),
                   "path_points": {"type": "array", "items": VEC3, "minItems": 2, "maxItems": 10000,
                                   "description": "curve mode alternative: world-space polyline."},
                   "closed": {"type": "boolean", "default": False, "description": "curve mode: treat the polyline as closed."},
                   "max_count": {"type": "integer", "minimum": 1, "maximum": 100000, "default": 5000}},
           required=["object", "mode"], side_effects="creates objects",
           limitations="Copies are placed at even arc-length steps; the source's world transform is ignored (copies use "
                       "identity rotation/scale plus the pattern transform). Curve objects are sampled from their "
                       "evaluated polyline (set resolution on the curve); only un-bevelled curves give a clean path.",
           examples=[{"object": "Bolt", "mode": "radial", "count": 6, "radius": 0.4},
                     {"object": "Post", "mode": "grid", "grid_count": [5, 1, 1], "spacing": [2, 0, 0]}])
def array_pattern(ctx, p):
    src = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    mode, mats, extra = p["mode"], [], {"mode": p["mode"]}
    c = Vector(p["center"])
    if mode == "grid":
        gx, gy, gz = p["grid_count"]
        if gx * gy * gz > p["max_count"]:
            raise OperationError(f"{gx * gy * gz} copies exceed max_count={p['max_count']}", "too_many_instances")
        sx, sy, sz = p["spacing"]
        mats = [Matrix.Translation(c + Vector((i * sx, j * sy, k * sz)))
                for i in range(gx) for j in range(gy) for k in range(gz)]
    elif mode == "radial":
        n, ang = p["count"], p["angle"]
        full = abs(abs(ang) - TAU) < 1e-9
        step = ang / n if full or n == 1 else ang / (n - 1)
        arm = {"X": Vector((0, 1, 0)), "Y": Vector((0, 0, 1)), "Z": Vector((1, 0, 0))}[p["axis"]] * p["radius"]
        for i in range(n):
            R = Matrix.Rotation(step * i, 4, p["axis"])
            pos = c + R @ arm
            mats.append(Matrix.Translation(pos) @ R if p["rotate_instances"] else Matrix.Translation(pos))
        extra["step_angle"] = round(step, 8)
    else:
        if (p.get("curve") is None) == (p.get("path_points") is None):
            raise OperationError("curve mode needs exactly one of 'curve' or 'path_points'", "invalid_params")
        if p.get("curve") is not None:
            cu = ctx.resolve(p["curve"], expect_type="CURVE")
            bpy.context.view_layer.update()
            ev = cu.evaluated_get(bpy.context.evaluated_depsgraph_get())
            tmp = ev.to_mesh()
            W = cu.matrix_world
            path = [list(W @ v.co) for v in tmp.vertices] if tmp else []
            ev.to_mesh_clear()
            if len(path) < 2:
                raise OperationError(f"curve '{cu.name}' evaluates to fewer than 2 points", "empty_curve")
        else:
            path = p["path_points"]
        pos, tan, L = _resample_polyline(path, p["count"], p["closed"])
        for q, t in zip(pos.tolist(), tan.tolist()):
            M = Matrix.Translation(q)
            if p["rotate_instances"]:
                M = M @ Vector(t).to_track_quat("X", "Z").to_matrix().to_4x4()
            mats.append(M)
        extra["path_length"] = round(L, 6)
    root, objs = _emit(ctx, src, mats, p["name"], p["output"], p["max_count"])
    return _emit_result(ctx, root, objs, "proc.array_pattern", 0, p, mats, extra)


# ----------------------------------------------------------------------------- math surfaces
def _superformula(phi, m, n1, n2, n3):
    t = np.abs(np.cos(m * phi / 4.0)) ** n2 + np.abs(np.sin(m * phi / 4.0)) ** n3
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        return t ** (-1.0 / n1)


@operation(name="proc.math_surface", category="procedural",
           summary="Parametric surfaces: torus-knot tube, Moebius strip, Klein figure-8, supershape, sinusoidal heightfield",
           params={"kind": {"type": "string", "enum": ["torus_knot", "mobius", "klein", "supershape", "heightfield"]},
                   "name": _name("MathSurface"),
                   "segments_u": {"type": "integer", "minimum": 3, "maximum": 2048, "default": 96},
                   "segments_v": {"type": "integer", "minimum": 2, "maximum": 1024, "default": 16},
                   "radius": {"type": "number", "exclusiveMinimum": 0, "default": 1.0,
                              "description": "torus_knot/mobius/klein: major radius; supershape: overall scale."},
                   "minor_radius": {"type": "number", "exclusiveMinimum": 0, "default": 0.4,
                                    "description": "torus_knot: radius of the torus the knot winds on."},
                   "tube_radius": {"type": "number", "exclusiveMinimum": 0, "default": 0.08,
                                   "description": "torus_knot: tube radius; klein: figure-8 scale."},
                   "p": {"type": "integer", "minimum": 1, "maximum": 32, "default": 2,
                         "description": "torus_knot: turns around the axis (coprime with q)."},
                   "q": {"type": "integer", "minimum": 1, "maximum": 32, "default": 3,
                         "description": "torus_knot: turns around the tube."},
                   "width": {"type": "number", "exclusiveMinimum": 0, "default": 0.6, "description": "mobius: strip width."},
                   "m1": {"type": "number", "minimum": 0, "maximum": 64, "default": 6.0, "description": "supershape longitude symmetry."},
                   "m2": {"type": "number", "minimum": 0, "maximum": 64, "default": 3.0, "description": "supershape latitude symmetry."},
                   "n": dict(VEC3, default=[1.0, 1.0, 1.0], description="supershape longitude exponents n1,n2,n3 (n1 != 0, n2,n3 > 0)."),
                   "n_lat": dict(VEC3, description="supershape latitude exponents (default = n)."),
                   "size": dict(VEC2, default=[4.0, 4.0], description="heightfield extent."),
                   "amplitude": {"type": "number", "default": 0.3, "description": "heightfield amplitude (m)."},
                   "frequency": dict(VEC2, default=[2.0, 2.0], description="heightfield: whole waves across X and Y.")},
           required=["kind"], side_effects="creates object",
           limitations="mobius is an open, non-orientable sheet (one boundary loop; normals cannot be globally consistent). "
                       "klein is a closed non-orientable immersion that self-intersects by construction (flagged). "
                       "torus_knot requires tube_radius < minor_radius < radius and coprime p,q; thick tubes of dense "
                       "knots can still self-intersect (not checked). supershape has pole triangle fans.",
           examples=[{"kind": "torus_knot", "p": 2, "q": 3}, {"kind": "mobius", "segments_u": 64, "segments_v": 8},
                     {"kind": "supershape", "m1": 7, "m2": 3, "n": [0.2, 1.7, 1.7], "segments_u": 96, "segments_v": 48}])
def math_surface(ctx, p):
    kind, U, V, R = p["kind"], p["segments_u"], p["segments_v"], p["radius"]
    flags = {"kind": kind, "closed": True, "orientable": True, "self_intersecting": False}
    if kind == "torus_knot":
        r, tr, kp, kq = p["minor_radius"], p["tube_radius"], p["p"], p["q"]
        if math.gcd(kp, kq) != 1:
            raise OperationError(f"p={kp} and q={kq} must be coprime for a single knot", "invalid_params")
        if not (tr < r < R):
            raise OperationError("require tube_radius < minor_radius < radius", "invalid_params")
        if V < 3:
            raise OperationError("torus_knot needs segments_v >= 3", "invalid_params")
        t = np.linspace(0, TAU, U, endpoint=False)

        def curve(t):
            w = R + r * np.cos(kq * t)
            return np.stack([w * np.cos(kp * t), w * np.sin(kp * t), r * np.sin(kq * t)], axis=1)
        Cc = curve(t)
        T = curve(t + 1e-5) - curve(t - 1e-5)
        T /= np.linalg.norm(T, axis=1, keepdims=True)
        N = Cc - np.stack([R * np.cos(kp * t), R * np.sin(kp * t), np.zeros_like(t)], axis=1)
        N /= np.linalg.norm(N, axis=1, keepdims=True)
        Bn = np.cross(N, T)
        a = np.linspace(0, TAU, V, endpoint=False)
        verts = (Cc[:, None, :] + tr * (np.cos(a)[None, :, None] * N[:, None, :] + np.sin(a)[None, :, None] * Bn[:, None, :]))
        blocks = [_quad_grid(U, V, True, True)]
    elif kind == "mobius":
        w = p["width"]
        if w >= 2 * R:
            raise OperationError("width must be < 2*radius", "invalid_params")
        u = np.linspace(0, TAU, U, endpoint=False)[:, None]
        s = np.linspace(-w / 2, w / 2, V + 1)[None, :]
        rad = R + s * np.cos(u / 2)
        verts = np.stack([rad * np.cos(u), rad * np.sin(u), s * np.sin(u / 2)], axis=2)
        blocks = [_quad_grid(U, V + 1, wrap_u=True, flip="mirror")]
        flags.update(closed=False, orientable=False)
    elif kind == "klein":
        if V < 4:
            raise OperationError("klein needs segments_v >= 4", "invalid_params")
        sc = p["tube_radius"]
        if R <= 2 * sc:
            raise OperationError("klein requires radius > 2*tube_radius", "invalid_params")
        u = np.linspace(0, TAU, U, endpoint=False)[:, None]
        v = np.linspace(0, TAU, V, endpoint=False)[None, :]
        w = R + sc * (np.cos(u / 2) * np.sin(v) - np.sin(u / 2) * np.sin(2 * v))
        z = sc * (np.sin(u / 2) * np.sin(v) + np.cos(u / 2) * np.sin(2 * v))
        verts = np.stack([w * np.cos(u), w * np.sin(u), z + 0 * u], axis=2)
        blocks = [_quad_grid(U, V, True, True, flip="negate")]
        flags.update(orientable=False, self_intersecting=True)
        ctx.warn("klein figure-8 immersion self-intersects by construction and is non-orientable")
    elif kind == "supershape":
        n1, n2, n3 = p["n"]
        l1, l2, l3 = p.get("n_lat") or p["n"]
        if n1 == 0 or l1 == 0 or min(n2, n3, l2, l3) <= 0:
            raise OperationError("supershape exponents: n1 != 0 and n2, n3 > 0", "invalid_params")
        if V < 3:
            raise OperationError("supershape needs segments_v >= 3", "invalid_params")
        th = np.linspace(-math.pi, math.pi, U, endpoint=False)[:, None]
        ph_all = np.linspace(-math.pi / 2, math.pi / 2, V + 1)
        ph = ph_all[1:-1][None, :]
        r1, r2 = _superformula(th, p["m1"], n1, n2, n3), _superformula(ph, p["m2"], l1, l2, l3)
        body = R * np.stack([r1 * np.cos(th) * r2 * np.cos(ph), r1 * np.sin(th) * r2 * np.cos(ph),
                             (r2 * np.sin(ph)) + 0 * th], axis=2).reshape(-1, 3)
        rp = _superformula(np.array([-math.pi / 2, math.pi / 2]), p["m2"], l1, l2, l3)
        poles = np.array([[0, 0, -R * rp[0]], [0, 0, R * rp[1]]])
        verts = np.vstack([body, poles])
        if not np.isfinite(verts).all() or np.abs(verts).max() > 1e4 * R:
            raise OperationError("supershape parameters give an unbounded radius; change m/n", "invalid_params")
        W = V - 1
        i = np.arange(U, dtype=np.int32)
        i1 = (i + 1) % U
        S, Np = U * W, U * W + 1
        south = np.stack([np.full(U, S, dtype=np.int32), i1 * W, i * W], axis=1)
        north = np.stack([i * W + W - 1, i1 * W + W - 1, np.full(U, Np, dtype=np.int32)], axis=1)
        blocks = [_quad_grid(U, W, wrap_u=True), south.astype(np.int32), north.astype(np.int32)]
    else:
        size = p["size"]
        if min(size) <= 0:
            raise OperationError("size components must be > 0", "invalid_params")
        x = np.linspace(-0.5, 0.5, U + 1)[:, None]
        y = np.linspace(-0.5, 0.5, V + 1)[None, :]
        z = p["amplitude"] * np.sin(TAU * p["frequency"][0] * x) * np.cos(TAU * p["frequency"][1] * y)
        verts = np.stack([x * size[0] + 0 * y, y * size[1] + 0 * x, z], axis=2)
        blocks = [_quad_grid(U + 1, V + 1)]
        flags.update(closed=False)
    me = _build_mesh(p["name"], np.asarray(verts).reshape(-1, 3), blocks)
    obj = ctx.new_object(p["name"], me)
    topo = _topology(me)
    if not (flags["closed"] and flags["orientable"]):
        topo.pop("volume")
    for k, v in flags.items():
        obj[f"mf_{k}"] = v
    return _finish(ctx, obj, "proc.math_surface", 0, p, dict(flags, **topo))


# ----------------------------------------------------------------------------- SDF
_SDF_PRIM = {"type": "object", "additionalProperties": False, "required": ["type"], "properties": {
    "type": {"type": "string", "enum": ["sphere", "box", "capsule", "torus", "cylinder"]},
    "op": {"type": "string", "enum": ["union", "subtract", "intersect"], "default": "union",
           "description": "How this primitive combines with the result so far (first primitive must be union)."},
    "k": {"type": "number", "minimum": 0, "default": 0.0, "description": "Smooth blend radius (m); 0 = hard."},
    "position": dict(VEC3, default=[0.0, 0.0, 0.0]),
    "rotation": dict(VEC3, default=[0.0, 0.0, 0.0], description="XYZ euler (rad)."),
    "radius": {"type": "number", "exclusiveMinimum": 0, "default": 0.5,
               "description": "sphere/capsule/cylinder radius; torus major radius."},
    "minor_radius": {"type": "number", "exclusiveMinimum": 0, "default": 0.15, "description": "torus tube radius."},
    "height": {"type": "number", "exclusiveMinimum": 0, "default": 1.0,
               "description": "cylinder height / capsule segment length, along local Z."},
    "size": dict(VEC3, default=[1.0, 1.0, 1.0], description="box full dimensions."),
    "rounding": {"type": "number", "minimum": 0, "default": 0.0, "description": "box edge rounding radius (added outward)."}}}


def _prim_extent(pr):
    t = pr["type"]
    if t == "sphere":
        return pr["radius"]
    if t == "box":
        return 0.5 * math.sqrt(sum(s * s for s in pr["size"])) + pr["rounding"]
    if t == "capsule":
        return pr["height"] / 2 + pr["radius"]
    if t == "torus":
        return pr["radius"] + pr["minor_radius"]
    return math.hypot(pr["radius"], pr["height"] / 2)


def _prim_sdf(P, pr):
    M = Matrix.Translation(pr["position"]) @ Euler(pr["rotation"], "XYZ").to_matrix().to_4x4()
    inv = np.array(M.inverted(), dtype=np.float64)
    L = P @ inv[:3, :3].T + inv[:3, 3]
    t = pr["type"]
    if t == "sphere":
        return np.linalg.norm(L, axis=1) - pr["radius"]
    if t == "box":
        q = np.abs(L) - 0.5 * np.asarray(pr["size"], dtype=np.float64)
        return (np.linalg.norm(np.maximum(q, 0.0), axis=1) + np.minimum(q.max(axis=1), 0.0)) - pr["rounding"]
    if t == "capsule":
        L = L.copy()
        L[:, 2] -= np.clip(L[:, 2], -pr["height"] / 2, pr["height"] / 2)
        return np.linalg.norm(L, axis=1) - pr["radius"]
    if t == "torus":
        qx = np.hypot(L[:, 0], L[:, 1]) - pr["radius"]
        return np.hypot(qx, L[:, 2]) - pr["minor_radius"]
    dx = np.hypot(L[:, 0], L[:, 1]) - pr["radius"]
    dz = np.abs(L[:, 2]) - pr["height"] / 2
    return np.minimum(np.maximum(dx, dz), 0.0) + np.hypot(np.maximum(dx, 0.0), np.maximum(dz, 0.0))


def _combine(d1, d2, op, k):
    if k <= 0:
        return {"union": np.minimum, "intersect": np.maximum}[op](d1, d2) if op != "subtract" else np.maximum(d1, -d2)
    if op == "union":
        h = np.clip(0.5 + 0.5 * (d2 - d1) / k, 0.0, 1.0)
        return d2 + (d1 - d2) * h - k * h * (1.0 - h)
    if op == "subtract":
        h = np.clip(0.5 - 0.5 * (d1 + d2) / k, 0.0, 1.0)
        return d1 + (-d2 - d1) * h + k * h * (1.0 - h)
    h = np.clip(0.5 - 0.5 * (d2 - d1) / k, 0.0, 1.0)
    return d2 + (d1 - d2) * h + k * h * (1.0 - h)


def _march_tets(f, origin, voxel):
    """Marching tetrahedra (Kuhn 6-tet split of every cube) in numpy.
    f: (nx,ny,nz) signed distances, negative inside. Returns (verts (N,3), tris (M,3)), outward winding.
    Shared edges are welded by grid-edge key, so the surface is a closed 2-manifold when the
    field is positive on the whole grid boundary."""
    nx, ny, nz = f.shape
    ff = f.ravel().copy()
    ff[np.abs(ff) < 1e-9] = 1e-9
    neg = (ff < 0).reshape(f.shape)
    cnt = np.zeros((nx - 1, ny - 1, nz - 1), dtype=np.int8)
    for di, dj, dk in itertools.product((0, 1), repeat=3):
        cnt += neg[di:nx - 1 + di, dj:ny - 1 + dj, dk:nz - 1 + dk]
    ci, cj, ck = np.nonzero((cnt > 0) & (cnt < 8))
    if not len(ci):
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int32)
    base = (ci.astype(np.int64) * ny + cj) * nz + ck
    strides = (ny * nz, nz, 1)
    ins_l, outs_l = [], []
    for perm in itertools.permutations(range(3)):
        o1 = strides[perm[0]]
        o2 = o1 + strides[perm[1]]
        o3 = o2 + strides[perm[2]]
        tet = np.stack([base, base + o1, base + o2, base + o3], axis=1)
        inside = ff[tet] < 0
        code = inside @ np.array([1, 2, 4, 8])
        for c in range(1, 15):
            rows = tet[code == c]
            if not len(rows):
                continue
            I = [b for b in range(4) if c >> b & 1]
            O = [b for b in range(4) if not c >> b & 1]
            if len(I) == 1:
                tri_sets = [[(I[0], O[0]), (I[0], O[1]), (I[0], O[2])]]
            elif len(I) == 3:
                tri_sets = [[(I[0], O[0]), (I[1], O[0]), (I[2], O[0])]]
            else:
                e = [(I[0], O[0]), (I[0], O[1]), (I[1], O[1]), (I[1], O[0])]
                tri_sets = [[e[0], e[1], e[2]], [e[0], e[2], e[3]]]
            for ts in tri_sets:
                ins_l.append(rows[:, [a for a, _ in ts]])
                outs_l.append(rows[:, [b for _, b in ts]])
    a = np.concatenate(ins_l)          # (M,3) inside grid-vertex of each triangle corner's edge
    b = np.concatenate(outs_l)         # (M,3) outside grid-vertex
    ntot = np.int64(ff.size)
    uniq, inv = np.unique(a.ravel() * ntot + b.ravel(), return_inverse=True)
    ua, ub = uniq // ntot, uniq % ntot

    def pos(idx):
        return np.stack([idx // (ny * nz), (idx // nz) % ny, idx % nz], axis=1).astype(np.float64)
    pa, pb = pos(ua), pos(ub)
    t = np.clip(ff[ua] / (ff[ua] - ff[ub]), 1e-3, 1.0 - 1e-3)
    verts = (pa + (pb - pa) * t[:, None]) * voxel + np.asarray(origin, dtype=np.float64)
    tris = inv.reshape(-1, 3)
    nrm = np.cross(verts[tris[:, 1]] - verts[tris[:, 0]], verts[tris[:, 2]] - verts[tris[:, 0]])
    ref = pos(b[:, 0]) - pos(a[:, 0])
    flip = np.einsum("ij,ij->i", nrm, ref) < 0
    tris[flip] = tris[flip][:, ::-1]
    return verts, tris.astype(np.int32)


@operation(name="proc.sdf", category="procedural",
           summary="Signed-distance composition (smooth union/subtract/intersect) meshed to a watertight triangle mesh",
           params={"name": _name("SDF"),
                   "primitives": {"type": "array", "minItems": 1, "maxItems": 64, "items": _SDF_PRIM,
                                  "description": "Combined in order: result = op(result, primitive, k)."},
                   "resolution": {"type": "integer", "minimum": 8, "maximum": 160, "default": 48,
                                  "description": "Voxels along the longest axis of the bounds."},
                   "bounds_min": dict(VEC3, description="Optional explicit sampling bounds (default: auto from primitives)."),
                   "bounds_max": VEC3,
                   "smooth_shading": {"type": "boolean", "default": True}},
           required=["primitives"], side_effects="creates object",
           limitations="Meshing is marching tetrahedra (numpy, Kuhn 6-tet cube split), not classic 256-case marching "
                       "cubes: output is a closed, consistently oriented triangle 2-manifold but contains thin sliver "
                       "triangles and ~2x the triangles of marching cubes; features smaller than one voxel are lost "
                       "and sharp edges are chamfered at voxel scale. Geometry reaching the sampling bounds is capped "
                       "there (warning). No UVs. Use topology/remesh operations for production topology.",
           examples=[{"name": "Blob", "resolution": 64, "primitives": [
               {"type": "sphere", "radius": 0.5}, {"type": "sphere", "radius": 0.35, "position": [0.55, 0, 0], "k": 0.15},
               {"type": "cylinder", "radius": 0.15, "height": 2, "op": "subtract", "k": 0.03}]}])
def sdf(ctx, p):
    prims = p["primitives"]
    if prims[0]["op"] != "union":
        raise OperationError("the first primitive must use op 'union'", "invalid_params")
    for pr in prims:
        if pr["type"] == "torus" and pr["minor_radius"] >= pr["radius"]:
            raise OperationError("torus requires minor_radius < radius", "invalid_params")
    if (p.get("bounds_min") is None) != (p.get("bounds_max") is None):
        raise OperationError("give both bounds_min and bounds_max or neither", "invalid_params")
    if p.get("bounds_min") is not None:
        lo, hi = np.array(p["bounds_min"], dtype=np.float64), np.array(p["bounds_max"], dtype=np.float64)
        if (hi - lo).min() <= 0:
            raise OperationError("bounds_max must exceed bounds_min on every axis", "invalid_params")
        voxel = float((hi - lo).max()) / p["resolution"]
    else:
        add = [pr for pr in prims if pr["op"] != "subtract"]
        los = np.array([np.array(pr["position"]) - _prim_extent(pr) for pr in add])
        his = np.array([np.array(pr["position"]) + _prim_extent(pr) for pr in add])
        lo, hi = los.min(axis=0), his.max(axis=0)
        kmax = max(pr["k"] for pr in prims)
        voxel = float((hi - lo).max() + 2 * kmax) / max(4, p["resolution"] - 4)
        lo, hi = lo - (kmax + 2 * voxel), hi + (kmax + 2 * voxel)
    dims = np.maximum(2, np.ceil((hi - lo) / voxel - 1e-9).astype(int)) + 1
    if int(dims.prod()) > 6_000_000:
        raise OperationError(f"grid {dims.tolist()} too large; lower resolution", "grid_too_large")
    ax = [lo[i] + voxel * np.arange(dims[i]) for i in range(3)]
    G = np.stack(np.meshgrid(*ax, indexing="ij"), axis=-1).reshape(-1, 3)
    d = None
    for n, pr in enumerate(prims):
        ctx.check_cancel()
        ctx.progress(0.6 * n / len(prims), "sampling")
        dp = _prim_sdf(G, pr)
        d = dp if d is None else _combine(d, dp, pr["op"], pr["k"])
    f = d.reshape(dims)
    capped = False
    for axis in range(3):
        for sl in (0, -1):
            face = np.take(f, sl, axis=axis)
            if (face < 0).any():
                capped = True
            idx = [slice(None)] * 3
            idx[axis] = sl
            f[tuple(idx)] = np.maximum(face, 1e-6)
    if capped:
        ctx.warn("surface reaches the sampling bounds and was capped there; enlarge bounds")
    ctx.progress(0.7, "meshing")
    verts, tris = _march_tets(f, lo, voxel)
    if not len(tris):
        raise OperationError("SDF has no surface inside the sampling bounds (empty result)", "empty_result")
    me = _build_mesh(p["name"], verts, [tris])
    if p["smooth_shading"]:
        me.polygons.foreach_set("use_smooth", np.ones(len(me.polygons), dtype=bool))
        me.update()
    obj = ctx.new_object(p["name"], me)
    return _finish(ctx, obj, "proc.sdf", 0, p,
                   {"voxel_size": round(voxel, 8), "grid": [int(v) for v in dims], "capped_at_bounds": capped,
                    "mesher": "marching_tetrahedra"}, topology=True)


# ----------------------------------------------------------------------------- tree
def _perp(d):
    a = Vector((1, 0, 0)) if abs(d.x) < 0.9 else Vector((0, 1, 0))
    return d.cross(a).normalized()


def _tube(verts, faces, pts, radii, sides):
    """Append a closed tapered tube: n-gon base cap, quad rings, triangle-fan tip at the last point."""
    n = len(pts)
    base = len(verts)
    N = None
    prev_t = None
    for k in range(n - 1):
        t = (pts[k + 1] - pts[max(k - 1, 0)]).normalized()
        if N is None:
            N = _perp(t)
        else:
            N = (prev_t.rotation_difference(t) @ N)
            N = (N - t * N.dot(t)).normalized()
        prev_t = t
        B = t.cross(N)
        for s in range(sides):
            a = TAU * s / sides
            verts.append(pts[k] + radii[k] * (math.cos(a) * N + math.sin(a) * B))
    tip = len(verts)
    verts.append(pts[-1])
    faces.append([base + s for s in range(sides - 1, -1, -1)])
    for k in range(n - 2):
        r0, r1 = base + k * sides, base + (k + 1) * sides
        for s in range(sides):
            s1 = (s + 1) % sides
            faces.append([r0 + s, r0 + s1, r1 + s1, r1 + s])
    last = base + (n - 2) * sides
    for s in range(sides):
        faces.append([last + s, last + (s + 1) % sides, tip])


@operation(name="proc.tree_simple", category="procedural",
           summary="Simple recursive tree: trunk and branches as tapered swept tubes, optional leaf cards",
           params={"name": _name("Tree"), "seed": SEED,
                   "height": {"type": "number", "exclusiveMinimum": 0, "default": 3.0, "description": "Trunk length (m)."},
                   "trunk_radius": {"type": "number", "exclusiveMinimum": 0, "default": 0.18},
                   "levels": {"type": "integer", "minimum": 0, "maximum": 5, "default": 3, "description": "Branching depth."},
                   "branches": {"type": "integer", "minimum": 1, "maximum": 5, "default": 3, "description": "Children per branch."},
                   "branch_angle": {"type": "number", "minimum": 0.05, "maximum": 1.5, "default": 0.7},
                   "angle_jitter": {"type": "number", "minimum": 0, "maximum": 0.6, "default": 0.2},
                   "length_ratio": {"type": "number", "minimum": 0.2, "maximum": 1.0, "default": 0.65},
                   "radius_ratio": {"type": "number", "minimum": 0.2, "maximum": 1.0, "default": 0.6},
                   "taper": {"type": "number", "minimum": 0.05, "maximum": 1.0, "default": 0.55,
                             "description": "Radius at the last ring as a fraction of the branch base radius."},
                   "wobble": {"type": "number", "minimum": 0, "maximum": 0.6, "default": 0.12},
                   "segments": {"type": "integer", "minimum": 2, "maximum": 24, "default": 6},
                   "sides": {"type": "integer", "minimum": 3, "maximum": 32, "default": 8},
                   "leaves": {"type": "boolean", "default": False},
                   "leaves_per_tip": {"type": "integer", "minimum": 1, "maximum": 16, "default": 4},
                   "leaf_size": {"type": "number", "exclusiveMinimum": 0, "default": 0.25}},
           side_effects="creates object",
           limitations="Each branch is its own closed tube that interpenetrates its parent (no welded junctions, so "
                       "the mesh self-intersects at forks and is not a single solid). Leaves are single-sided quad "
                       "cards (open boundaries) marked by the integer face attribute 'mf_leaf'. No UVs/materials. "
                       "Stylised blockout quality, not botanical accuracy.",
           examples=[{"name": "Oak", "seed": 11, "levels": 3, "branches": 3, "leaves": True}])
def tree_simple(ctx, p):
    seed = _seed(ctx, p)
    rng = random.Random(seed)
    verts, faces, leaf_faces = [], [], []
    segs, sides = p["segments"], p["sides"]
    stack = [(Vector((0, 0, 0)), Vector((0, 0, 1)), p["height"], p["trunk_radius"], 0)]
    n_branches = 0
    while stack:
        ctx.check_cancel()
        start, d, length, radius, level = stack.pop()
        n_branches += 1
        pts, dirs = [start], [d]
        for _ in range(segs):
            w = Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1))) * p["wobble"]
            d = (d + w + Vector((0, 0, 0.04 * level))).normalized()
            pts.append(pts[-1] + d * (length / segs))
            dirs.append(d)
        radii = [radius * (1.0 + (p["taper"] - 1.0) * k / max(1, segs - 1)) for k in range(segs)]
        _tube(verts, faces, pts, radii, sides)
        if level < p["levels"]:
            az0 = rng.uniform(0, TAU)
            children = []
            for c in range(p["branches"]):
                frac = rng.uniform(0.45, 0.95)
                k = min(segs - 1, int(frac * segs))
                pd = dirs[k]
                ang = p["branch_angle"] + rng.uniform(-p["angle_jitter"], p["angle_jitter"])
                cd = pd.copy()
                cd.rotate(Quaternion(_perp(pd), ang))
                cd.rotate(Quaternion(pd, az0 + TAU * c / p["branches"] + rng.uniform(-0.3, 0.3)))
                children.append((pts[k].copy(), cd.normalized(), length * p["length_ratio"] * rng.uniform(0.85, 1.1),
                                 radii[min(k, segs - 1)] * p["radius_ratio"], level + 1))
            stack.extend(reversed(children))
        elif p["leaves"]:
            for _ in range(p["leaves_per_tip"]):
                k = rng.randint(max(1, segs // 2), segs)
                o = pts[k]
                ax = Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-0.3, 1))).normalized()
                side = _perp(ax)
                side.rotate(Quaternion(ax, rng.uniform(0, TAU)))
                s = p["leaf_size"] * rng.uniform(0.7, 1.2)
                b = len(verts)
                verts.extend([o - side * (s * 0.3), o + side * (s * 0.3), o + side * (s * 0.3) + ax * s,
                              o - side * (s * 0.3) + ax * s])
                leaf_faces.append([b, b + 1, b + 2, b + 3])
    me = _build_mesh(p["name"], np.array([tuple(v) for v in verts]), [faces, leaf_faces])
    if leaf_faces:
        attr = me.attributes.new("mf_leaf", "INT", "FACE")
        flag = np.zeros(len(me.polygons), dtype=np.int32)
        flag[len(faces):] = 1
        attr.data.foreach_set("value", flag)
    obj = ctx.new_object(p["name"], me)
    topo = _topology(me)
    topo.pop("volume")
    return _finish(ctx, obj, "proc.tree_simple", seed, p,
                   dict(topo, branches=n_branches, leaf_cards=len(leaf_faces), self_intersecting=n_branches > 1))
