# SPDX-License-Identifier: GPL-3.0-or-later
"""Geometry operations: primitives, selectors, bmesh editing, modifier lifecycle.

Everything works in background mode: no ``bpy.ops``; modifiers are applied by
evaluating the object through the depsgraph and writing the result back.

SELECTORS (shared by every editing operation, parameter ``select``)
-------------------------------------------------------------------
A selector is a JSON object with exactly one selector key (plus optional ``domain``):

* ``{"all": true}``
* ``{"index": [0, 5, 7]}``                      indices in the evaluation domain
* ``{"faces_by_normal": {"direction": [x,y,z], "max_angle_deg": 1, "space": "object"|"world"}}``
* ``{"region": {"min": [..], "max": [..], "space": "object"|"world", "mode": "all_verts"|"center"}}``
* ``{"sharp_edges": {"min_angle_deg": 30}}``    edges whose two faces meet at >= the angle
* ``{"boundary": true}``                        edges with exactly one face
* ``{"attribute": "name"}``                     bool/int/float attribute (see geometry.store_selection)
* ``{"vertex_group": {"name": "g", "min_weight": 0.5}}``
* ``{"and": [...]}``, ``{"or": [...]}``, ``{"not": {...}}``

``"domain": "verts"|"edges"|"faces"`` inside a leaf overrides the domain in which that
leaf is evaluated; the result is then converted to the domain the operation needs
(verts->edges/faces: element selected when ALL its verts are; faces/edges->smaller: ANY).
Element indices are NOT stable across topology-changing operations. Selectors are
resolved at call time; pass ``expected_revision`` to make sure the mesh is the one you
inspected, or store a selection as an attribute (it follows the elements).
"""
from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

from ..core import ids
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF, VEC3

MAX_VERTS = 200_000
DOMAINS = ("verts", "edges", "faces")
SELECTOR = {"type": "object",
            "description": "Selector spec: {all:true} | {index:[..]} | {faces_by_normal:{direction,max_angle_deg,space}} | "
                           "{region:{min,max,space,mode}} | {sharp_edges:{min_angle_deg}} | {boundary:true} | "
                           "{attribute:name} | {vertex_group:{name,min_weight}} | {and:[..]} | {or:[..]} | {not:{..}}; "
                           "optional 'domain' per leaf. Indices are not stable across topology changes. "
                           "region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is "
                           "selected when all its vertices are inside) or 'center' (its centre is inside); "
                           "space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, "
                           "min_angle_deg).",
            "properties": {
                "region": {"type": "object",
                           "properties": {"space": {"type": "string", "enum": ["object", "world"],
                                                    "description": "Coordinate space of min/max. Default object."},
                                          "mode": {"type": "string", "enum": ["all_verts", "center"],
                                                   "description": "all_verts (default): every vertex of the "
                                                                  "element inside the box; center: the element "
                                                                  "centre inside the box."}}},
                "faces_by_normal": {"type": "object",
                                    "properties": {"max_angle_deg": {"description": "DEGREES (0..180); default 1."},
                                                   "space": {"description": "'object' (default) or 'world'."}}},
                "sharp_edges": {"type": "object",
                                "properties": {"min_angle_deg": {"description": "DEGREES between the two face "
                                                                                "normals."}}}}}
REV = {"type": "integer", "description": "Fail with revision_conflict unless the object has this revision."}
DOMAIN = {"type": "string", "enum": list(DOMAINS)}


# ----------------------------------------------------------------------------- helpers
def bm_open(ctx, p, key: str = "object"):
    """Resolve a managed mesh object, check revision, return (obj, bmesh)."""
    obj = ctx.resolve(p[key], expect_type="MESH", managed=True)
    ids.check_revision(obj, p.get("expected_revision"))
    if obj.data.users > 1:
        ctx.warn(f"mesh data of '{obj.name}' is shared by {obj.data.users} objects; all of them change")
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    ensure_tables(bm)
    return obj, bm


def ensure_tables(bm):
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.verts.index_update()
    bm.edges.index_update()
    bm.faces.index_update()


def mesh_metrics(bm) -> dict:
    nonman = sum(1 for e in bm.edges if not e.is_manifold)
    boundary = sum(1 for e in bm.edges if e.is_boundary)
    return {"vertices": len(bm.verts), "edges": len(bm.edges), "faces": len(bm.faces),
            "non_manifold_edges": nonman, "boundary_edges": boundary}


def bm_close(ctx, obj, bm, extra: dict | None = None) -> dict:
    """Write bmesh back, bump revision, return the standard result."""
    if len(bm.verts) > MAX_VERTS * 10:
        bm.free()
        raise OperationError("result exceeds 2,000,000 vertices", "too_large")
    bm.normal_update()
    metrics = mesh_metrics(bm)
    bm.to_mesh(obj.data)
    bm.free()
    refresh(obj)
    ids.bump(obj)
    metrics.update(extra or {})
    return {"objects": [ctx.describe(obj)], "metrics": metrics}


def refresh(obj):
    """Mesh data changed: recalc mesh caches and re-evaluate the view layer so that obj.dimensions /
    bound_box (used by describe() and every later read-only op) are current, not those of the old mesh."""
    obj.data.update()
    obj.update_tag(refresh={"DATA"})
    bpy.context.view_layer.update()


def _vec(v, what="vector", nonzero=False) -> Vector:
    out = Vector((float(v[0]), float(v[1]), float(v[2])))
    if nonzero and out.length < 1e-12:
        raise OperationError(f"{what} must be non-zero", "invalid_params")
    return out


def _sel_err(msg):
    raise OperationError(f"invalid selector: {msg}", "invalid_selector")


_SEL_KEYS = ("all", "index", "faces_by_normal", "region", "sharp_edges", "boundary", "attribute",
             "vertex_group", "and", "or", "not")
_NATIVE = {"faces_by_normal": "faces", "sharp_edges": "edges", "boundary": "edges"}


def _seq(bm, domain):
    return {"verts": bm.verts, "edges": bm.edges, "faces": bm.faces}[domain]


def _convert(bm, idx: set, src: str, dst: str) -> set:
    if src == dst:
        return idx
    if src == "verts":
        if dst == "edges":
            return {e.index for e in bm.edges if all(v.index in idx for v in e.verts)}
        return {f.index for f in bm.faces if all(v.index in idx for v in f.verts)}
    if src == "edges":
        if dst == "verts":
            out = set()
            for i in idx:
                out.update(v.index for v in bm.edges[i].verts)
            return out
        return {f.index for f in bm.faces if all(e.index in idx for e in f.edges)}
    out = set()
    for i in idx:
        f = bm.faces[i]
        out.update((v.index for v in f.verts) if dst == "verts" else (e.index for e in f.edges))
    return out


def _num(d, key, default=None, lo=None, hi=None):
    v = d.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        _sel_err(f"'{key}' must be a finite number")
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        _sel_err(f"'{key}'={v} out of range [{lo}, {hi}]")
    return float(v)


def _vec3(d, key):
    v = d.get(key)
    if (not isinstance(v, list) or len(v) != 3
            or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in v)):
        _sel_err(f"'{key}' must be [x, y, z]")
    return Vector(v)


def _space(d):
    s = d.get("space", "object")
    if s not in ("object", "world"):
        _sel_err("'space' must be 'object' or 'world'")
    return s


def _resolve(bm, obj, spec, domain: str, depth: int = 0) -> set:
    if depth > 16:
        _sel_err("nesting deeper than 16")
    if not isinstance(spec, dict):
        _sel_err("selector must be an object")
    keys = [k for k in spec if k != "domain"]
    if len(keys) != 1 or keys[0] not in _SEL_KEYS:
        _sel_err(f"expected exactly one of {list(_SEL_KEYS)} (plus optional 'domain'), got {sorted(spec)}")
    key, arg = keys[0], spec[keys[0]]
    if "domain" in spec and spec["domain"] not in DOMAINS:
        _sel_err(f"'domain' must be one of {list(DOMAINS)}")
    if key in ("and", "or"):
        if not isinstance(arg, list) or not arg:
            _sel_err(f"'{key}' needs a non-empty list")
        sets = [_resolve(bm, obj, s, domain, depth + 1) for s in arg]
        out = sets[0]
        for s in sets[1:]:
            out = (out & s) if key == "and" else (out | s)
        return out
    if key == "not":
        return set(range(len(_seq(bm, domain)))) - _resolve(bm, obj, arg, domain, depth + 1)
    native = _NATIVE.get(key) or spec.get("domain") or domain
    if key in _NATIVE and spec.get("domain") not in (None, _NATIVE[key]):
        _sel_err(f"'{key}' is evaluated on {_NATIVE[key]}; remove 'domain' (conversion is automatic)")
    seq = _seq(bm, native)
    mw = obj.matrix_world
    if key == "all":
        if arg is not True:
            _sel_err("'all' must be true")
        out = set(range(len(seq)))
    elif key == "index":
        if not isinstance(arg, list) or any(isinstance(i, bool) or not isinstance(i, int) for i in arg):
            _sel_err("'index' must be a list of integers")
        n = len(seq)
        bad = [i for i in arg if i < 0 or i >= n]
        if bad:
            raise OperationError(f"selector index out of range for {n} {native}: {bad[:10]}",
                                 "index_out_of_range", {"count": n, "domain": native})
        out = set(arg)
    elif key == "faces_by_normal":
        if not isinstance(arg, dict):
            _sel_err("'faces_by_normal' must be an object")
        d = _vec3(arg, "direction")
        if d.length < 1e-12:
            _sel_err("'direction' must be non-zero")
        d.normalize()
        ang = math.radians(_num(arg, "max_angle_deg", 1.0, 0.0, 180.0))
        cos_lim = math.cos(ang) - 1e-9
        if _space(arg) == "world":
            nm = mw.to_3x3().inverted_safe().transposed()
            out = {f.index for f in bm.faces if f.normal.length > 0 and (nm @ f.normal).normalized().dot(d) >= cos_lim}
        else:
            out = {f.index for f in bm.faces if f.normal.dot(d) >= cos_lim}
    elif key == "region":
        if not isinstance(arg, dict):
            _sel_err("'region' must be an object")
        lo, hi = _vec3(arg, "min"), _vec3(arg, "max")
        if any(lo[i] > hi[i] for i in range(3)):
            _sel_err("region min must be <= max")
        world = _space(arg) == "world"
        mode = arg.get("mode", "all_verts")
        if mode not in ("all_verts", "center"):
            _sel_err("region 'mode' must be 'all_verts' or 'center'")
        eps = 1e-6

        def inside(co):
            c = (mw @ co) if world else co
            return all(lo[i] - eps <= c[i] <= hi[i] + eps for i in range(3))
        if native == "verts":
            out = {v.index for v in bm.verts if inside(v.co)}
        elif mode == "center":
            if native == "edges":
                out = {e.index for e in bm.edges if inside((e.verts[0].co + e.verts[1].co) * 0.5)}
            else:
                out = {f.index for f in bm.faces if inside(f.calc_center_median())}
        else:
            vin = [inside(v.co) for v in bm.verts]
            out = {el.index for el in seq if all(vin[v.index] for v in el.verts)}
    elif key == "sharp_edges":
        if not isinstance(arg, dict):
            _sel_err("'sharp_edges' must be an object")
        lim = math.radians(_num(arg, "min_angle_deg", 30.0, 0.0, 180.0)) - 1e-7
        out = {e.index for e in bm.edges if len(e.link_faces) == 2 and e.calc_face_angle(0.0) >= lim}
    elif key == "boundary":
        if arg is not True:
            _sel_err("'boundary' must be true")
        out = {e.index for e in bm.edges if e.is_boundary}
    elif key == "attribute":
        if not isinstance(arg, str) or not arg:
            _sel_err("'attribute' must be an attribute name")
        found = None
        for dom in ((native,) + tuple(d for d in DOMAINS if d != native)):
            layers = _seq(bm, dom).layers
            for kind in ("bool", "int", "float"):
                lay = getattr(layers, kind).get(arg)
                if lay is not None:
                    found = (dom, kind, lay)
                    break
            if found:
                break
        if not found:
            raise OperationError(f"attribute '{arg}' not found (bool/int/float on verts/edges/faces)",
                                 "attribute_not_found")
        dom, kind, lay = found
        out = {el.index for el in _seq(bm, dom) if (el[lay] > 0.5 if kind == "float" else bool(el[lay]))}
        native = dom
    else:  # vertex_group
        if not isinstance(arg, dict) or not isinstance(arg.get("name"), str):
            _sel_err("'vertex_group' must be {name, min_weight}")
        vg = obj.vertex_groups.get(arg["name"])
        if vg is None:
            raise OperationError(f"vertex group '{arg['name']}' not found", "attribute_not_found")
        mn = _num(arg, "min_weight", 0.5, 0.0, 1.0)
        lay = bm.verts.layers.deform.active
        out = set() if lay is None else {v.index for v in bm.verts if v[lay].get(vg.index, -1.0) >= mn}
        native = "verts"
    return _convert(bm, out, native, domain)


def select(bm, obj, spec, domain: str, *, allow_empty: bool = False) -> list:
    """Resolve a selector against the current bmesh; returns elements in index order."""
    ensure_tables(bm)
    idx = _resolve(bm, obj, spec, domain)
    if not idx and not allow_empty:
        raise OperationError(f"selector matched no {domain}", "empty_selection")
    seq = _seq(bm, domain)
    return [seq[i] for i in sorted(idx)]


def evaluated_mesh(obj, only: str | None = None):
    """New temporary Mesh datablock with modifiers evaluated (caller removes it).
    ``only``: evaluate with just that one modifier enabled (like Blender's apply)."""
    saved = [(m, m.show_viewport) for m in obj.modifiers]
    try:
        if only is not None:
            for m in obj.modifiers:
                m.show_viewport = (m.name == only)
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(dg)
        return bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
    finally:
        for m, sv in saved:
            m.show_viewport = sv


def write_evaluated(obj, only: str | None = None) -> None:
    """Replace the object's base mesh geometry with its evaluated result (keeps the datablock)."""
    if obj.data.shape_keys is not None:
        raise OperationError("cannot apply modifiers on a mesh with shape keys", "has_shape_keys")
    tmp = evaluated_mesh(obj, only)
    try:
        bm = bmesh.new()
        bm.from_mesh(tmp)
        mats = list(tmp.materials)
        if [m for m in obj.data.materials] != mats:
            obj.data.materials.clear()
            for m in mats:
                obj.data.materials.append(m)
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
    finally:
        bpy.data.meshes.remove(tmp)


def apply_modifier(obj, mod) -> None:
    name = mod.name
    write_evaluated(obj, only=name)
    obj.modifiers.remove(obj.modifiers[name])


def object_metrics(obj) -> dict:
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    m = mesh_metrics(bm)
    bm.free()
    return m


def boolean_apply(obj, cutter, operation: str = "DIFFERENCE", solver: str = "EXACT") -> None:
    """Destructive boolean of ``cutter`` into ``obj`` (headless-safe)."""
    mod = obj.modifiers.new("mf_boolean_tmp", "BOOLEAN")
    mod.operation = operation
    mod.solver = solver
    mod.object = cutter
    apply_modifier(obj, mod)


def _delete_object(o):
    data = o.data
    bpy.data.objects.remove(o, do_unlink=True)
    if isinstance(data, bpy.types.Mesh) and data.users == 0:
        bpy.data.meshes.remove(data)


def _done(ctx, obj, extra=None):
    ids.bump(obj)
    m = object_metrics(obj)
    m.update(extra or {})
    return {"objects": [ctx.describe(obj)], "metrics": m}


# ----------------------------------------------------------------------------- creation
def _grid_bm(bm, sx, sy, nx, ny):
    verts = [[bm.verts.new((-sx / 2 + sx * i / nx, -sy / 2 + sy * j / ny, 0.0)) for i in range(nx + 1)]
             for j in range(ny + 1)]
    for j in range(ny):
        for i in range(nx):
            bm.faces.new((verts[j][i], verts[j][i + 1], verts[j + 1][i + 1], verts[j + 1][i]))


def _torus_bm(bm, R, r, nmaj, nmin):
    rings = []
    for i in range(nmaj):
        a = 2 * math.pi * i / nmaj
        ca, sa = math.cos(a), math.sin(a)
        rings.append([bm.verts.new(((R + r * math.cos(b)) * ca, (R + r * math.cos(b)) * sa, r * math.sin(b)))
                      for b in (2 * math.pi * j / nmin for j in range(nmin))])
    for i in range(nmaj):
        a, b = rings[i], rings[(i + 1) % nmaj]
        for j in range(nmin):
            k = (j + 1) % nmin
            bm.faces.new((a[j], b[j], b[k], a[k]))


@operation(name="geometry.primitive", category="geometry", side_effects="creates object",
           summary="Create a mesh primitive: cube/box, cylinder, cone, uv_sphere, ico_sphere, torus, plane, grid.",
           params={"type": {"type": "string", "enum": ["cube", "box", "cylinder", "cone", "uv_sphere", "ico_sphere",
                                                       "torus", "plane", "grid"]},
                   "kind": {"type": "string", "enum": ["cube", "box", "cylinder", "cone", "uv_sphere", "ico_sphere",
                                                       "torus", "plane", "grid"],
                            "description": "alias of 'type' (give exactly one of them)"},
                   "size": {"anyOf": [{"type": "number", "exclusiveMinimum": 0}, VEC3], "default": 1.0,
                            "description": "cube/box: edge lengths (number or [x,y,z]); plane/grid: side lengths [x,y,(ignored)]"},
                   "radius": {"type": "number", "exclusiveMinimum": 0, "default": 0.5,
                              "description": "cylinder/cone base/sphere radius; torus major radius"},
                   "radius_top": {"type": "number", "minimum": 0, "default": 0.0, "description": "cone top radius"},
                   "minor_radius": {"type": "number", "exclusiveMinimum": 0, "default": 0.125, "description": "torus tube radius"},
                   "depth": {"type": "number", "exclusiveMinimum": 0, "default": 1.0, "description": "cylinder/cone height (Z)"},
                   "segments": {"type": "integer", "minimum": 3, "maximum": 1024, "default": 32,
                                "description": "around-axis segments (cylinder/cone/uv_sphere/torus major)"},
                   "rings": {"type": "integer", "minimum": 2, "maximum": 1024, "default": 16,
                             "description": "uv_sphere latitude rings; torus minor segments (min 3)"},
                   "subdivisions": {"type": "integer", "minimum": 1, "maximum": 7, "default": 2, "description": "ico_sphere"},
                   "cells": {"type": "array", "items": {"type": "integer", "minimum": 1, "maximum": 1000},
                             "minItems": 2, "maxItems": 2, "default": [10, 10], "description": "grid cells [x, y]"},
                   "cap_ends": {"type": "boolean", "default": True},
                   "location": dict(VEC3, default=[0, 0, 0]), "rotation": dict(VEC3, default=[0, 0, 0],
                                                                              description="XYZ euler, radians"),
                   "name": NAME},
           required=[], units="meters, radians",
           limitations="Polygonal approximations: cylinder/sphere vertices lie on the nominal radius (inscribed). "
                       "Flat shaded; use geometry.set_shading. Primitives are a starting point, not a finished asset.",
           examples=[{"type": "box", "size": [2, 1, 0.5], "name": "Body"},
                     {"type": "cylinder", "radius": 0.2, "depth": 1.0, "segments": 48}])
def primitive(ctx, p):
    if ("type" in p) == ("kind" in p):
        raise OperationError("give exactly one of 'type' or 'kind'", "invalid_params")
    t = p.get("type") or p["kind"]
    size = p["size"]
    sx, sy, sz = (size, size, size) if isinstance(size, (int, float)) else size
    if min(sx, sy) <= 0 or (t in ("cube", "box") and sz <= 0):
        raise OperationError("size components must be > 0", "invalid_params")
    bm = bmesh.new()
    if t in ("cube", "box"):
        bmesh.ops.create_cube(bm, size=1.0, calc_uvs=True)
        bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=bm.verts)
    elif t in ("cylinder", "cone"):
        r2 = p["radius"] if t == "cylinder" else p["radius_top"]
        bmesh.ops.create_cone(bm, cap_ends=p["cap_ends"], cap_tris=False, segments=p["segments"],
                              radius1=p["radius"], radius2=r2, depth=p["depth"], calc_uvs=True)
    elif t == "uv_sphere":
        bmesh.ops.create_uvsphere(bm, u_segments=p["segments"], v_segments=p["rings"], radius=p["radius"], calc_uvs=True)
    elif t == "ico_sphere":
        bmesh.ops.create_icosphere(bm, subdivisions=p["subdivisions"], radius=p["radius"], calc_uvs=True)
    elif t == "torus":
        if p["minor_radius"] >= p["radius"]:
            bm.free()
            raise OperationError("torus minor_radius must be < radius", "invalid_params")
        _torus_bm(bm, p["radius"], p["minor_radius"], p["segments"], max(3, p["rings"]))
    elif t == "plane":
        _grid_bm(bm, sx, sy, 1, 1)
    else:
        _grid_bm(bm, sx, sy, p["cells"][0], p["cells"][1])
    bm.normal_update()
    metrics = mesh_metrics(bm)
    name = p.get("name") or t.capitalize()
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = ctx.new_object(name, me)
    obj.location = p["location"]
    obj.rotation_mode = "XYZ"
    obj.rotation_euler = p["rotation"]
    bpy.context.view_layer.update()
    return {"objects": [ctx.describe(obj)], "metrics": metrics}


@operation(name="geometry.mesh_from_data", category="geometry", side_effects="creates object",
           summary="Create a mesh object from explicit vertices and faces (validated).",
           params={"vertices": {"type": "array", "items": VEC3, "minItems": 3, "maxItems": MAX_VERTS},
                   "faces": {"type": "array", "minItems": 1, "maxItems": 4 * MAX_VERTS,
                             "items": {"type": "array", "items": {"type": "integer", "minimum": 0},
                                       "minItems": 3, "maxItems": 4096}},
                   "name": NAME, "location": dict(VEC3, default=[0, 0, 0]),
                   "recalc_normals": {"type": "boolean", "default": False,
                                      "description": "Make winding consistent/outward (closed meshes)."},
                   "allow_loose_vertices": {"type": "boolean", "default": False},
                   "edges": {"type": "array", "maxItems": 4 * MAX_VERTS, "default": [],
                             "items": {"type": "array", "items": {"type": "integer", "minimum": 0},
                                       "minItems": 2, "maxItems": 2},
                             "description": "Extra edges as vertex index pairs. An edge that no face uses is a "
                                            "loose (wire) edge and needs allow_defects=true."},
                   "allow_defects": {"type": "boolean", "default": False,
                                     "description": "Test fixtures / damaged-mesh reproduction only: keep "
                                                    "zero-area faces, duplicate faces (same vertex set), loose "
                                                    "edges and loose vertices instead of rejecting them. Every "
                                                    "kept defect is counted in metrics.defects and in a warning."}},
           required=["vertices", "faces"],
           limitations="Max 200k vertices. Rejects out-of-range indices, repeated indices in a face or edge, "
                       "zero-area faces, duplicate faces and loose edges unless allow_defects=true (which never "
                       "relaxes index checks: a face that repeats a vertex cannot exist in a Blender mesh). "
                       "Does not check self-intersection. A mesh built with allow_defects fails quality gates "
                       "until topology.repair is run.",
           examples=[{"vertices": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], "faces": [[0, 1, 2, 3]]},
                     {"vertices": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [2, 0, 0], [2, 1, 0]],
                      "faces": [[0, 1, 2, 3], [0, 1, 2, 3]], "edges": [[4, 5]], "allow_defects": True}])
def mesh_from_data(ctx, p):
    vs, fs, es = p["vertices"], p["faces"], p["edges"]
    n = len(vs)
    defects_ok = p["allow_defects"]
    used = set()
    for ei, e in enumerate(es):
        bad = [i for i in e if i >= n]
        if bad:
            raise OperationError(f"edge {ei} references vertex {bad[0]} but only {n} vertices exist",
                                 "index_out_of_range", {"edge": ei})
        if e[0] == e[1]:
            raise OperationError(f"edge {ei} repeats a vertex index", "degenerate_edge", {"edge": ei})
    for fi, f in enumerate(fs):
        bad = [i for i in f if i >= n]
        if bad:
            raise OperationError(f"face {fi} references vertex {bad[0]} but only {n} vertices exist",
                                 "index_out_of_range", {"face": fi})
        if len(set(f)) != len(f):
            raise OperationError(f"face {fi} repeats a vertex index", "degenerate_face", {"face": fi})
        used.update(f)
    in_edge = {i for e in es for i in e}
    lone = n - len(used | in_edge)
    if lone and not (p["allow_loose_vertices"] or defects_ok):
        raise OperationError(f"{lone} vertices are not used by any face "
                             "(pass allow_loose_vertices=true to keep them)", "loose_vertices")
    defects = {"zero_area_faces": 0, "duplicate_faces": 0, "loose_edges": 0, "loose_vertices": lone}
    bm = bmesh.new()
    try:
        bv = [bm.verts.new(v) for v in vs]
        for fi, f in enumerate(fs):
            if fi % 20000 == 0:
                ctx.check_cancel()
            fv = [bv[i] for i in f]
            twin = bm.faces.get(fv) if defects_ok else None
            if twin is not None:
                # a second face on the same vertices: bm.faces.new refuses it, a copy that shares the verts and
                # edges is exactly the defect topology.inspect reports as duplicate_faces
                face = twin.copy(verts=False, edges=False)
                tv = list(twin.verts)
                k = tv.index(fv[0])
                if tv[(k + 1) % len(tv)] is not fv[1]:
                    face.normal_flip()      # requested winding is the reverse of the first face
                defects["duplicate_faces"] += 1
            else:
                try:
                    face = bm.faces.new(fv)
                except ValueError as e:
                    raise OperationError(f"face {fi} is invalid or duplicates another face: {e}"
                                         " (allow_defects=true keeps duplicate faces)",
                                         "duplicate_face", {"face": fi})
            if face.calc_area() < 1e-14:
                if not defects_ok:
                    raise OperationError(f"face {fi} has zero area (allow_defects=true keeps it)",
                                         "degenerate_face", {"face": fi})
                defects["zero_area_faces"] += 1
        for ei, e in enumerate(es):
            a, b = bv[e[0]], bv[e[1]]
            edge = bm.edges.get((a, b)) or bm.edges.new((a, b))
            if not edge.link_faces and not edge.tag:      # the same pair given twice is one edge
                edge.tag = True
                defects["loose_edges"] += 1
        if defects["loose_edges"] and not defects_ok:
            raise OperationError(f"{defects['loose_edges']} edges are not used by any face "
                                 "(pass allow_defects=true to keep loose edges)", "loose_edges")
        if p["recalc_normals"]:
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.normal_update()
        metrics = mesh_metrics(bm)
        if defects_ok:
            metrics["defects"] = defects
            kept = {k: v for k, v in defects.items() if v}
            if kept:
                ctx.warn("allow_defects kept " + ", ".join(f"{v} {k}" for k, v in kept.items())
                         + "; the mesh will fail quality gates until topology.repair")
        name = p.get("name") or "Mesh"
        me = bpy.data.meshes.new(name)
        bm.to_mesh(me)
    finally:
        bm.free()
    obj = ctx.new_object(name, me)
    obj.location = p["location"]
    bpy.context.view_layer.update()
    return {"objects": [ctx.describe(obj)], "metrics": metrics}


# ----------------------------------------------------------------------------- query / selection
def _selection_stats(bm, obj, elems, domain, space):
    mw = obj.matrix_world if space == "world" else Matrix.Identity(4)
    verts = {}
    for el in elems:
        for v in ((el,) if domain == "verts" else el.verts):
            verts[v.index] = v
    pts = [mw @ v.co for v in verts.values()]
    out = {"count": len(elems), "total": len(_seq(bm, domain)), "vertex_count": len(pts)}
    if pts:
        out["bounds"] = {"min": [round(min(q[i] for q in pts), 6) for i in range(3)],
                         "max": [round(max(q[i] for q in pts), 6) for i in range(3)]}
        c = sum(pts, Vector()) / len(pts)
        out["centroid"] = [round(x, 6) for x in c]
    if domain == "faces":
        area, wc = 0.0, Vector()
        for f in elems:
            tris_area = 0.0
            ps = [mw @ v.co for v in f.verts]
            for i in range(1, len(ps) - 1):
                tris_area += ((ps[i] - ps[0]).cross(ps[i + 1] - ps[0])).length * 0.5
            area += tris_area
            wc += (sum(ps, Vector()) / len(ps)) * tris_area
        out["area"] = round(area, 9)
        if area > 0:
            out["centroid"] = [round(x, 6) for x in (wc / area)]
            n = sum((f.normal * f.calc_area() for f in elems), Vector())
            if space == "world":
                n = obj.matrix_world.to_3x3().inverted_safe().transposed() @ n
            out["average_normal"] = [round(x, 6) for x in (n.normalized() if n.length > 0 else n)]
    elif domain == "edges":
        out["length"] = round(sum(((mw @ e.verts[0].co) - (mw @ e.verts[1].co)).length for e in elems), 9)
    return out


@operation(name="geometry.query", category="geometry", mutates=False,
           summary="Resolve a selector on a mesh: counts, bounds, centroid, area/length, optional indices.",
           params={"object": OBJ_REF, "select": dict(SELECTOR, default={"all": True}),
                   "domain": dict(DOMAIN, default="faces"),
                   "space": {"type": "string", "enum": ["object", "world"], "default": "object",
                             "description": "space of the reported bounds/centroid/area"},
                   "include_indices": {"type": "boolean", "default": False},
                   "max_indices": {"type": "integer", "minimum": 1, "maximum": 20000, "default": 1000},
                   "expected_revision": REV},
           required=["object"],
           limitations="Element indices are NOT stable: any topology-changing operation renumbers them. "
                       "Use the returned 'revision' as expected_revision in the next call, or geometry.store_selection. "
                       "Works on the base mesh (modifiers not evaluated). Read-only; also works on non-managed objects.",
           examples=[{"object": "Body", "select": {"faces_by_normal": {"direction": [0, 0, 1], "max_angle_deg": 5}}}])
def query(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH")
    ids.check_revision(obj, p.get("expected_revision"))
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    try:
        bm.normal_update()
        elems = select(bm, obj, p["select"], p["domain"], allow_empty=True)
        out = _selection_stats(bm, obj, elems, p["domain"], p["space"])
        out.update({"object": obj.name, "uuid": obj[ids.UUID_KEY], "domain": p["domain"], "space": p["space"],
                    "revision": int(obj.get(ids.REV_KEY, 0)), "indices_stable": False})
        if p["include_indices"]:
            out["indices"] = [e.index for e in elems[: p["max_indices"]]]
            out["indices_truncated"] = len(elems) > p["max_indices"]
        return {"selection": out, "metrics": mesh_metrics(bm)}
    finally:
        bm.free()


_RESERVED_ATTR = {"position", "sharp_edge", "sharp_face", "material_index", "crease_edge", "crease_vert",
                  "bevel_weight_edge", "bevel_weight_vert", "uv_seam", "custom_normal"}


@operation(name="geometry.store_selection", category="geometry", side_effects="adds/overwrites a boolean mesh attribute",
           summary="Store a selector result as a named boolean attribute that survives topology edits; "
                   "reuse with {\"attribute\": name}.",
           params={"object": OBJ_REF, "select": SELECTOR, "domain": dict(DOMAIN, default="faces"),
                   "name": {"type": "string", "pattern": r"[A-Za-z_][A-Za-z0-9_]{0,40}"}, "expected_revision": REV},
           required=["object", "select", "name"],
           limitations="Attribute propagation through later operations follows Blender's bmesh rules "
                       "(new faces created from tagged faces usually inherit the tag); verify with geometry.query.",
           examples=[{"object": "Body", "select": {"faces_by_normal": {"direction": [0, 0, 1]}}, "name": "top"}])
def store_selection(ctx, p):
    if p["name"] in _RESERVED_ATTR:
        raise OperationError(f"'{p['name']}' is a reserved attribute name", "invalid_params")
    obj, bm = bm_open(ctx, p)
    try:
        elems = select(bm, obj, p["select"], p["domain"], allow_empty=True)
        for dom in DOMAINS:
            for kind in ("bool", "int", "float"):
                coll = getattr(_seq(bm, dom).layers, kind)
                old = coll.get(p["name"])
                if old is not None:
                    coll.remove(old)
        idx = [el.index for el in elems]      # adding a layer invalidates element references
        seq = _seq(bm, p["domain"])
        lay = seq.layers.bool.new(p["name"])
        seq.ensure_lookup_table()
        for i in idx:
            seq[i][lay] = True
        n = len(idx)
    except BaseException:
        bm.free()
        raise
    return bm_close(ctx, obj, bm, {"stored": n, "attribute": p["name"], "domain": p["domain"]})


# ----------------------------------------------------------------------------- editing ops
def _guard(bm, fn):
    """Run bmesh work; free the bmesh on any failure (transaction restores the scene)."""
    try:
        return fn()
    except OperationError:
        bm.free()
        raise
    except (RuntimeError, ValueError) as e:
        bm.free()
        raise OperationError(f"bmesh operation failed: {e}", "bmesh_error")
    except BaseException:
        bm.free()
        raise


@operation(name="geometry.extrude", category="geometry", side_effects="modifies mesh",
           summary="Extrude a face region along its normals or along a vector by an exact distance.",
           params={"object": OBJ_REF, "select": SELECTOR,
                   "distance": {"type": "number", "description": "meters; negative extrudes inward"},
                   "direction": dict(VEC3, description="object-space direction (normalized internally). "
                                                       "Omit to move along the averaged normals of the region."),
                   "individual": {"type": "boolean", "default": False, "description": "extrude each face separately along its own normal"},
                   "expected_revision": REV},
           required=["object", "select", "distance"],
           limitations="Region mode moves each new vertex along the normalized average of adjacent extruded face normals "
                       "(exact offset only for planar regions). No self-intersection check.",
           examples=[{"object": "Body", "select": {"faces_by_normal": {"direction": [0, 0, 1]}}, "distance": 0.2}])
def extrude(ctx, p):
    if p["distance"] == 0:
        raise OperationError("distance must be non-zero", "invalid_params")
    obj, bm = bm_open(ctx, p)

    def work():
        faces = select(bm, obj, p["select"], "faces")
        direction = _vec(p["direction"], "direction", nonzero=True).normalized() if "direction" in p else None
        if p["individual"]:
            new_faces = bmesh.ops.extrude_discrete_faces(bm, faces=faces)["faces"]
            for f in new_faces:
                d = direction or f.normal.copy()
                bmesh.ops.translate(bm, vec=d * p["distance"], verts=list(f.verts))
        else:
            region = set(faces)
            # like Blender's edit-mode extrude: drop the source faces when the region is attached to
            # other faces (they would become interior walls); keep them for an isolated sheet (closed solid).
            delorig = any(f not in region for src in faces for e in src.edges for f in e.link_faces)
            geom = bmesh.ops.extrude_face_region(bm, geom=faces)["geom"]
            if delorig:
                bmesh.ops.delete(bm, geom=faces, context="FACES")   # also drops edges/verts left without faces
            new_faces = [g for g in geom if isinstance(g, bmesh.types.BMFace)]
            new_verts = [g for g in geom if isinstance(g, bmesh.types.BMVert)]
            if direction is not None:
                bmesh.ops.translate(bm, vec=direction * p["distance"], verts=new_verts)
            else:
                fset = set(new_faces)
                for f in new_faces:
                    f.normal_update()
                moves = []
                for v in new_verts:
                    nrm = sum((f.normal for f in v.link_faces if f in fset), Vector())
                    if nrm.length < 1e-9:
                        raise OperationError("cannot determine an extrusion normal (opposing faces); pass 'direction'",
                                             "ambiguous_normal")
                    moves.append((v, nrm.normalized() * p["distance"]))
                for v, d in moves:
                    v.co += d
        return len(new_faces)
    n = _guard(bm, work)
    return bm_close(ctx, obj, bm, {"extruded_faces": n})


@operation(name="geometry.inset", category="geometry", side_effects="modifies mesh",
           summary="Inset faces by thickness (and optional depth), as a region or individually.",
           params={"object": OBJ_REF, "select": SELECTOR,
                   "thickness": {"type": "number", "exclusiveMinimum": 0},
                   "depth": {"type": "number", "default": 0.0},
                   "individual": {"type": "boolean", "default": False},
                   "even_offset": {"type": "boolean", "default": True},
                   "outset": {"type": "boolean", "default": False, "description": "region mode only"},
                   "expected_revision": REV},
           required=["object", "select", "thickness"],
           limitations="Thickness larger than the face allows produces overlapping geometry (not clamped).",
           examples=[{"object": "Body", "select": {"faces_by_normal": {"direction": [0, 0, 1]}}, "thickness": 0.05, "depth": -0.02}])
def inset(ctx, p):
    obj, bm = bm_open(ctx, p)

    def work():
        faces = select(bm, obj, p["select"], "faces")
        if p["individual"]:
            r = bmesh.ops.inset_individual(bm, faces=faces, thickness=p["thickness"], depth=p["depth"],
                                           use_even_offset=p["even_offset"])
        else:
            r = bmesh.ops.inset_region(bm, faces=faces, thickness=p["thickness"], depth=p["depth"],
                                       use_even_offset=p["even_offset"], use_boundary=True, use_outset=p["outset"])
        return len(r["faces"])
    n = _guard(bm, work)
    return bm_close(ctx, obj, bm, {"new_rim_faces": n})


def bevel_edges(bm, edges, width, segments, profile, clamp, harden=False, offset_type="OFFSET"):
    return bmesh.ops.bevel(bm, geom=list(edges), offset=width, offset_type=offset_type, segments=segments,
                           profile=profile, affect="EDGES", clamp_overlap=clamp, harden_normals=harden,
                           miter_outer="SHARP", miter_inner="SHARP")


@operation(name="geometry.bevel", category="geometry", side_effects="modifies mesh or adds a Bevel modifier",
           summary="Bevel edges (selector or sharp edges by angle) destructively, or add/configure a non-destructive "
                   "Bevel modifier with angle limit and harden normals.",
           params={"object": OBJ_REF,
                   "select": dict(SELECTOR, description="edge selector; omit to use sharp edges >= sharp_angle_deg. "
                                                        "In modifier mode a selector is written to bevel weights."),
                   "sharp_angle_deg": {"type": "number", "minimum": 0, "maximum": 180, "default": 30.0},
                   "width": {"type": "number", "exclusiveMinimum": 0},
                   "segments": {"type": "integer", "minimum": 1, "maximum": 64, "default": 1},
                   "profile": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 1, "default": 0.5,
                               "description": "0.5 = round"},
                   "clamp": {"type": "boolean", "default": True, "description": "clamp overlap"},
                   "width_type": {"type": "string", "enum": ["OFFSET", "WIDTH", "DEPTH", "PERCENT", "ABSOLUTE"],
                                  "default": "OFFSET"},
                   "mode": {"type": "string", "enum": ["mesh", "modifier"], "default": "mesh"},
                   "harden_normals": {"type": "boolean", "default": False},
                   "weighted_normals": {"type": "boolean", "default": False,
                                        "description": "Also add/configure a WEIGHTED_NORMAL modifier "
                                                       "'MF_WeightedNormal' (face-area weighting, keep_sharp, face "
                                                       "influence; placed last) so large flat faces - e.g. boolean-cut "
                                                       "ngon fans - shade flat next to the bevel. Use this instead of "
                                                       "harden_normals when smooth shading shows diagonal streaks; "
                                                       "in modifier mode the Bevel then marks face strength "
                                                       "(FSTR_AFFECTED) and its own harden_normals is turned off."},
                   "modifier_name": dict(NAME, default="MF_Bevel"),
                   "expected_revision": REV},
           required=["object", "width"],
           limitations="With clamp=true the effective width may be smaller than requested where edges are short. "
                       "harden_normals in mesh mode needs smooth shading to be visible. harden_normals only fixes the "
                       "faces next to the bevel; it does NOT fix streaks on large boolean-cut faces - use "
                       "weighted_normals=true for that (works in both modes, always as a modifier; needs smooth or "
                       "auto shading - on a flat-shaded mesh it has no visible effect and a warning is returned). "
                       "Modifier mode is non-destructive; "
                       "the base mesh counts do not change until geometry.modifier action=apply.",
           examples=[{"object": "Body", "width": 0.01, "segments": 2},
                     {"object": "Body", "width": 0.005, "segments": 3, "mode": "modifier", "sharp_angle_deg": 35,
                      "harden_normals": True}])
def bevel(ctx, p):
    if p["mode"] == "modifier":
        obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
        ids.check_revision(obj, p.get("expected_revision"))
        weighted = 0
        if "select" in p:
            bm = bmesh.new()
            bm.from_mesh(obj.data)

            def work():
                idx = {e.index for e in select(bm, obj, p["select"], "edges")}
                lay = bm.edges.layers.float.get("bevel_weight_edge") or bm.edges.layers.float.new("bevel_weight_edge")
                for e in bm.edges:            # (re-iterate: adding a layer invalidates references)
                    e[lay] = 1.0 if e.index in idx else 0.0
                return len(idx)
            weighted = _guard(bm, work)
            bm.to_mesh(obj.data)
            bm.free()
        mod = obj.modifiers.get(p["modifier_name"])
        if mod is not None and mod.type != "BEVEL":
            raise OperationError(f"modifier '{mod.name}' exists and is {mod.type}", "modifier_conflict")
        if mod is None:
            mod = obj.modifiers.new(p["modifier_name"], "BEVEL")
        mod.width = p["width"]
        mod.segments = p["segments"]
        mod.profile = p["profile"]
        mod.offset_type = p["width_type"]
        mod.use_clamp_overlap = p["clamp"]
        mod.affect = "EDGES"
        mod.harden_normals = p["harden_normals"] and not p["weighted_normals"]
        mod.face_strength_mode = "FSTR_AFFECTED" if p["weighted_normals"] else "FSTR_NONE"
        if "select" in p:
            mod.limit_method = "WEIGHT"
        else:
            mod.limit_method = "ANGLE"
            mod.angle_limit = math.radians(p["sharp_angle_deg"])
        extra = {"modifier": mod.name, "limit_method": mod.limit_method, "weighted_edges": weighted}
        if p["weighted_normals"]:
            extra["weighted_normal_modifier"] = add_weighted_normals(ctx, obj, face_influence=True)
        return _done(ctx, obj, extra)
    obj, bm = bm_open(ctx, p)

    def work():
        spec = p.get("select") or {"sharp_edges": {"min_angle_deg": p["sharp_angle_deg"]}}
        edges = select(bm, obj, spec, "edges")
        r = bevel_edges(bm, edges, p["width"], p["segments"], p["profile"], p["clamp"], p["harden_normals"],
                        p["width_type"])
        if not r["faces"]:
            raise OperationError("bevel produced no geometry (edges may be non-manifold or width clamped to 0)",
                                 "no_result")
        return len(edges), len(r["faces"])
    ne, nf = _guard(bm, work)
    res = bm_close(ctx, obj, bm, {"beveled_edges": ne, "bevel_faces": nf})
    if p["weighted_normals"]:
        res["metrics"]["weighted_normal_modifier"] = add_weighted_normals(ctx, obj, face_influence=False)
        res["objects"] = [ctx.describe(obj)]
    return res


WN_NAME = "MF_WeightedNormal"


def add_weighted_normals(ctx, obj, face_influence: bool) -> str:
    """Add or reconfigure the WEIGHTED_NORMAL modifier (face area, keep sharp) and move it to the end of the stack."""
    mod = obj.modifiers.get(WN_NAME)
    if mod is not None and mod.type != "WEIGHTED_NORMAL":
        raise OperationError(f"modifier '{mod.name}' exists and is {mod.type}", "modifier_conflict")
    if mod is None:
        mod = obj.modifiers.new(WN_NAME, "WEIGHTED_NORMAL")
    mod.mode = "FACE_AREA"
    mod.weight = 100
    mod.thresh = 0.01
    mod.keep_sharp = True
    mod.use_face_influence = face_influence
    last = len(obj.modifiers) - 1
    idx = obj.modifiers.find(mod.name)
    if idx != last:
        obj.modifiers.move(idx, last)
    if len(obj.data.polygons) and not any(f.use_smooth for f in obj.data.polygons):
        ctx.warn(f"'{obj.name}' is flat shaded: weighted normals have no visible effect until "
                 "geometry.set_shading mode=smooth/auto is applied")
    return mod.name


@operation(name="geometry.bridge", category="geometry", side_effects="modifies mesh",
           summary="Bridge two (or more) edge loops with faces.",
           params={"object": OBJ_REF, "select": dict(SELECTOR, description="edges of all loops to bridge"),
                   "select_b": dict(SELECTOR, description="optional second loop (unioned with 'select')"),
                   "twist": {"type": "integer", "default": 0, "description": "twist offset for closed loops"},
                   "cyclic": {"type": "boolean", "default": False, "description": "also connect last loop to first"},
                   "expected_revision": REV},
           required=["object", "select"],
           limitations="Loops should have the same edge count for clean quads; otherwise Blender triangulates the bridge.",
           examples=[{"object": "Pipe", "select": {"boundary": True}}])
def bridge(ctx, p):
    obj, bm = bm_open(ctx, p)

    def work():
        edges = set(select(bm, obj, p["select"], "edges"))
        if "select_b" in p:
            edges |= set(select(bm, obj, p["select_b"], "edges"))
        r = bmesh.ops.bridge_loops(bm, edges=list(edges), use_cyclic=p["cyclic"], twist_offset=p["twist"])
        if not r["faces"]:
            raise OperationError("bridge created no faces (need at least two separate edge loops)", "no_result")
        return len(r["faces"])
    n = _guard(bm, work)
    return bm_close(ctx, obj, bm, {"bridge_faces": n})


@operation(name="geometry.bisect", category="geometry", side_effects="modifies mesh",
           summary="Cut the mesh with a plane; optionally clear one side and fill the cut.",
           params={"object": OBJ_REF, "plane_point": VEC3, "plane_normal": VEC3,
                   "space": {"type": "string", "enum": ["object", "world"], "default": "object"},
                   "clear_inner": {"type": "boolean", "default": False, "description": "remove geometry behind the plane (-normal side)"},
                   "clear_outer": {"type": "boolean", "default": False, "description": "remove geometry in front of the plane (+normal side)"},
                   "fill": {"type": "boolean", "default": False, "description": "cap the cut (requires clearing exactly one side)"},
                   "threshold": {"type": "number", "minimum": 0, "default": 1e-5},
                   "expected_revision": REV},
           required=["object", "plane_point", "plane_normal"],
           limitations="Fill triangulates then dissolves the cap (Blender triangle_fill); caps of open meshes may be incomplete.",
           examples=[{"object": "Body", "plane_point": [0, 0, 0.5], "plane_normal": [0, 0, 1], "clear_outer": True, "fill": True}])
def bisect(ctx, p):
    if p["fill"] and (p["clear_inner"] == p["clear_outer"]):
        raise OperationError("fill requires clearing exactly one side", "invalid_params")
    if p["clear_inner"] and p["clear_outer"]:
        raise OperationError("clearing both sides would delete the mesh", "invalid_params")
    obj, bm = bm_open(ctx, p)

    def work():
        co, no = _vec(p["plane_point"]), _vec(p["plane_normal"], "plane_normal", nonzero=True)
        if p["space"] == "world":
            inv = obj.matrix_world.inverted()
            co = inv @ co
            no = obj.matrix_world.to_3x3().transposed() @ no
        no.normalize()
        r = bmesh.ops.bisect_plane(bm, geom=list(bm.verts) + list(bm.edges) + list(bm.faces), dist=p["threshold"],
                                   plane_co=co, plane_no=no, clear_inner=p["clear_inner"], clear_outer=p["clear_outer"])
        cut_edges = [g for g in r["geom_cut"] if isinstance(g, bmesh.types.BMEdge)]
        if not cut_edges:
            raise OperationError("plane does not intersect the mesh", "no_intersection")
        caps = 0
        if p["fill"]:
            fr = bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=True, edges=cut_edges, normal=no)
            want = no if p["clear_outer"] else -no
            new_faces = [g for g in fr["geom"] if isinstance(g, bmesh.types.BMFace)]
            for f in new_faces:
                f.normal_update()
            flip = [f for f in new_faces if f.normal.dot(want) < 0]
            if flip:
                bmesh.ops.reverse_faces(bm, faces=flip)
            caps = len(new_faces)
        if not bm.faces:
            raise OperationError("bisect removed all geometry", "no_result")
        return len(cut_edges), caps
    ce, caps = _guard(bm, work)
    return bm_close(ctx, obj, bm, {"cut_edges": ce, "cap_faces": caps})


@operation(name="geometry.mirror", category="geometry", side_effects="adds a Mirror modifier or modifies mesh",
           summary="Mirror across object-local axes with merge threshold, as a modifier or applied.",
           params={"object": OBJ_REF,
                   "axis": {"type": "array", "items": {"type": "string", "enum": ["x", "y", "z"]}, "minItems": 1,
                            "maxItems": 3, "default": ["x"]},
                   "merge_threshold": {"type": "number", "minimum": 0, "default": 1e-4,
                                       "description": "0 disables merging"},
                   "bisect": {"type": "boolean", "default": False, "description": "cut away geometry crossing the mirror plane first"},
                   "clipping": {"type": "boolean", "default": False},
                   "mirror_object": dict(OBJ_REF, description="optional object whose origin/orientation defines the mirror plane"),
                   "apply": {"type": "boolean", "default": False},
                   "modifier_name": dict(NAME, default="MF_Mirror"),
                   "expected_revision": REV},
           required=["object"],
           limitations="apply=true evaluates only this modifier on the base mesh. Vertices on the plane merge only within merge_threshold.",
           examples=[{"object": "Half", "axis": ["x"], "apply": True}])
def mirror(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    ids.check_revision(obj, p.get("expected_revision"))
    mod = obj.modifiers.get(p["modifier_name"])
    if mod is not None and mod.type != "MIRROR":
        raise OperationError(f"modifier '{mod.name}' exists and is {mod.type}", "modifier_conflict")
    if mod is None:
        mod = obj.modifiers.new(p["modifier_name"], "MIRROR")
    for i, a in enumerate("xyz"):
        mod.use_axis[i] = a in p["axis"]
        mod.use_bisect_axis[i] = p["bisect"] and a in p["axis"]
    mod.use_mirror_merge = p["merge_threshold"] > 0
    mod.merge_threshold = p["merge_threshold"]
    mod.use_clip = p["clipping"]
    if "mirror_object" in p:
        mod.mirror_object = ctx.resolve(p["mirror_object"])
    name = mod.name
    if p["apply"]:
        apply_modifier(obj, mod)
    return _done(ctx, obj, {"applied": p["apply"], "modifier": None if p["apply"] else name})


@operation(name="geometry.subdivide", category="geometry", side_effects="modifies mesh",
           summary="Subdivide selected edges (default all) with N cuts and optional smoothing.",
           params={"object": OBJ_REF, "select": dict(SELECTOR, default={"all": True}),
                   "cuts": {"type": "integer", "minimum": 1, "maximum": 64, "default": 1},
                   "smooth": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.0},
                   "expected_revision": REV},
           required=["object"],
           limitations="Topological subdivision (not Catmull-Clark; use geometry.modifier SUBSURF for that). "
                       "Partial selections create triangles/ngons at the transition.",
           examples=[{"object": "Body", "cuts": 2}])
def subdivide(ctx, p):
    obj, bm = bm_open(ctx, p)

    def work():
        edges = select(bm, obj, p["select"], "edges")
        bmesh.ops.subdivide_edges(bm, edges=edges, cuts=p["cuts"], smooth=p["smooth"], use_grid_fill=True)
        return len(edges)
    n = _guard(bm, work)
    return bm_close(ctx, obj, bm, {"subdivided_edges": n})


def edge_rings(seed_edges) -> list:
    """Expand edges to their quad edge rings (edges opposite across quads)."""
    seen = set(seed_edges)
    stack = list(seed_edges)
    while stack:
        e = stack.pop()
        for f in e.link_faces:
            if len(f.verts) != 4:
                continue
            for o in f.edges:
                if o is not e and o not in seen and not (set(o.verts) & set(e.verts)):
                    seen.add(o)
                    stack.append(o)
    return sorted(seen, key=lambda x: x.index)


@operation(name="geometry.loop_cut", category="geometry", side_effects="modifies mesh",
           summary="Insert edge loops across the quad edge ring(s) containing the selected edge(s).",
           params={"object": OBJ_REF, "select": dict(SELECTOR, description="one or more seed edges of the ring to cut"),
                   "cuts": {"type": "integer", "minimum": 1, "maximum": 64, "default": 1},
                   "expand_ring": {"type": "boolean", "default": True,
                                   "description": "false: cut exactly the selected edges"},
                   "expected_revision": REV},
           required=["object", "select"],
           limitations="Cuts are evenly spaced (no slide factor). The ring stops at non-quad faces.",
           examples=[{"object": "Body", "select": {"index": [0]}, "cuts": 2}])
def loop_cut(ctx, p):
    obj, bm = bm_open(ctx, p)

    def work():
        edges = select(bm, obj, p["select"], "edges")
        ring = edge_rings(edges) if p["expand_ring"] else edges
        bmesh.ops.subdivide_edges(bm, edges=ring, cuts=p["cuts"], use_grid_fill=True)
        return len(ring)
    n = _guard(bm, work)
    return bm_close(ctx, obj, bm, {"ring_edges": n})


@operation(name="geometry.dissolve", category="geometry", side_effects="modifies mesh",
           summary="Dissolve verts/edges/faces by selector, or limited dissolve by angle.",
           params={"object": OBJ_REF, "mode": {"type": "string", "enum": ["verts", "edges", "faces", "limited"]},
                   "select": dict(SELECTOR, description="elements to dissolve; in 'limited' mode restricts the affected edges (default all)"),
                   "angle_deg": {"type": "number", "exclusiveMinimum": 0, "maximum": 180, "default": 5.0,
                                 "description": "limited dissolve: max angle between faces"},
                   "dissolve_verts": {"type": "boolean", "default": True,
                                      "description": "edges/faces mode: also dissolve leftover 2-edge vertices"},
                   "expected_revision": REV},
           required=["object", "mode"],
           limitations="Dissolving produces n-gons; triangulate before export if the target needs it.",
           examples=[{"object": "Body", "mode": "limited", "angle_deg": 1.0}])
def dissolve(ctx, p):
    mode = p["mode"]
    if mode != "limited" and "select" not in p:
        raise OperationError("'select' is required unless mode is 'limited'", "invalid_params")
    obj, bm = bm_open(ctx, p)

    def work():
        before = (len(bm.verts), len(bm.edges), len(bm.faces))
        if mode == "limited":
            edges = select(bm, obj, p.get("select") or {"all": True}, "edges")
            verts = list({v for e in edges for v in e.verts})
            bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(p["angle_deg"]), verts=verts, edges=edges,
                                     use_dissolve_boundaries=False)
        elif mode == "verts":
            bmesh.ops.dissolve_verts(bm, verts=select(bm, obj, p["select"], "verts"))
        elif mode == "edges":
            bmesh.ops.dissolve_edges(bm, edges=select(bm, obj, p["select"], "edges"), use_verts=p["dissolve_verts"])
        else:
            bmesh.ops.dissolve_faces(bm, faces=select(bm, obj, p["select"], "faces"), use_verts=p["dissolve_verts"])
        return {"removed_vertices": before[0] - len(bm.verts), "removed_edges": before[1] - len(bm.edges),
                "removed_faces": before[2] - len(bm.faces)}
    m = _guard(bm, work)
    return bm_close(ctx, obj, bm, m)


@operation(name="geometry.weld", category="geometry", side_effects="modifies mesh",
           summary="Merge vertices by distance.",
           params={"object": OBJ_REF, "select": dict(SELECTOR, default={"all": True}),
                   "distance": {"type": "number", "exclusiveMinimum": 0, "default": 1e-4},
                   "expected_revision": REV},
           required=["object"], limitations="Merging can create non-manifold geometry if distinct surfaces touch.",
           examples=[{"object": "Body", "distance": 0.0001}])
def weld(ctx, p):
    obj, bm = bm_open(ctx, p)

    def work():
        verts = select(bm, obj, p["select"], "verts")
        n0 = len(bm.verts)
        bmesh.ops.remove_doubles(bm, verts=verts, dist=p["distance"])
        return n0 - len(bm.verts)
    n = _guard(bm, work)
    return bm_close(ctx, obj, bm, {"merged_vertices": n})


@operation(name="geometry.split", category="geometry", side_effects="modifies mesh",
           summary="Split geometry: detach a face region from its surroundings, or split along edges.",
           params={"object": OBJ_REF, "select": SELECTOR,
                   "mode": {"type": "string", "enum": ["faces", "edges"], "default": "faces"},
                   "expected_revision": REV},
           required=["object", "select"],
           limitations="Split parts stay in the same object with coincident vertices (use geometry.separate to make objects).",
           examples=[{"object": "Body", "select": {"faces_by_normal": {"direction": [0, 0, 1]}}}])
def split(ctx, p):
    obj, bm = bm_open(ctx, p)

    def work():
        n0 = len(bm.verts)
        if p["mode"] == "faces":
            bmesh.ops.split(bm, geom=select(bm, obj, p["select"], "faces"))
        else:
            bmesh.ops.split_edges(bm, edges=select(bm, obj, p["select"], "edges"))
        return len(bm.verts) - n0
    n = _guard(bm, work)
    return bm_close(ctx, obj, bm, {"new_vertices": n})


def _order_closed_loop(edges):
    """Return edges in walk order if they form exactly one closed loop, else None."""
    eset = set(edges)
    adj = {}
    for e in edges:
        for v in e.verts:
            adj.setdefault(v, []).append(e)
    if any(len(es) != 2 for es in adj.values()):
        return None
    order = [edges[0]]
    v = edges[0].verts[1]
    while True:
        nxt = [e for e in adj[v] if e is not order[-1]]
        if not nxt or nxt[0] is order[0]:
            break
        order.append(nxt[0])
        v = nxt[0].other_vert(v)
    return order if len(order) == len(eset) else None


@operation(name="geometry.grid_fill", category="geometry", side_effects="modifies mesh",
           summary="Fill between two edge chains, or a single closed edge loop, with a quad grid.",
           params={"object": OBJ_REF, "select": dict(SELECTOR, description="edges: two open chains of equal length, or one closed loop"),
                   "span": {"type": "integer", "minimum": 1, "description": "closed loop: edges per rail (default loop/4)"},
                   "offset": {"type": "integer", "default": 0, "description": "closed loop: rotate the rail start"},
                   "simple_blend": {"type": "boolean", "default": False},
                   "expected_revision": REV},
           required=["object", "select"],
           limitations="A closed loop needs an even edge count; rails are the 'span' edges starting at 'offset' and the "
                       "opposite 'span' edges. Curvature is interpolated from the boundary only.",
           examples=[{"object": "Cap", "select": {"boundary": True}, "span": 4}])
def grid_fill(ctx, p):
    obj, bm = bm_open(ctx, p)

    def work():
        edges = select(bm, obj, p["select"], "edges")
        loop = _order_closed_loop(edges)
        if loop is not None:
            n = len(loop)
            if n % 2 or n < 4:
                raise OperationError(f"closed loop has {n} edges; grid fill needs an even count >= 4", "invalid_loop")
            span = p.get("span", max(1, n // 4))
            if span >= n // 2:
                raise OperationError(f"span must be < {n // 2}", "invalid_params")
            off = p["offset"] % n
            rails = [loop[(off + i) % n] for i in range(span)] + [loop[(off + n // 2 + i) % n] for i in range(span)]
        else:
            rails = edges
        r = bmesh.ops.grid_fill(bm, edges=rails, use_interp_simple=p["simple_blend"])
        if not r["faces"]:
            raise OperationError("grid fill created no faces (need two edge chains of equal length or one closed loop)",
                                 "no_result")
        return len(r["faces"])
    n = _guard(bm, work)
    return bm_close(ctx, obj, bm, {"fill_faces": n})


@operation(name="geometry.solidify", category="geometry", side_effects="adds a Solidify modifier or modifies mesh",
           summary="Give a surface thickness (Solidify modifier, applied by default).",
           params={"object": OBJ_REF, "thickness": {"type": "number", "exclusiveMinimum": 0},
                   "offset": {"type": "number", "minimum": -1, "maximum": 1, "default": -1.0,
                              "description": "-1 inward, 0 centered, +1 outward (relative to normals)"},
                   "even_thickness": {"type": "boolean", "default": True},
                   "rim": {"type": "boolean", "default": True, "description": "close open boundaries"},
                   "apply": {"type": "boolean", "default": True},
                   "modifier_name": dict(NAME, default="MF_Solidify"),
                   "expected_revision": REV},
           required=["object", "thickness"],
           limitations="Simple-extrude solidify: thickness is exact on flat areas with even_thickness, approximate at sharp "
                       "corners; a closed input gives two nested shells.",
           examples=[{"object": "Panel", "thickness": 0.02}])
def solidify(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    ids.check_revision(obj, p.get("expected_revision"))
    mod = obj.modifiers.get(p["modifier_name"])
    if mod is not None and mod.type != "SOLIDIFY":
        raise OperationError(f"modifier '{mod.name}' exists and is {mod.type}", "modifier_conflict")
    if mod is None:
        mod = obj.modifiers.new(p["modifier_name"], "SOLIDIFY")
    mod.thickness = p["thickness"]
    mod.offset = p["offset"]
    mod.use_even_offset = p["even_thickness"]
    mod.use_rim = p["rim"]
    name = mod.name
    if p["apply"]:
        apply_modifier(obj, mod)
    return _done(ctx, obj, {"applied": p["apply"], "modifier": None if p["apply"] else name})


@operation(name="geometry.boolean", category="geometry", side_effects="modifies mesh or adds a Boolean modifier; may hide/delete the cutter",
           summary="Boolean difference/union/intersect with another managed mesh object (exact solver by default).",
           params={"object": OBJ_REF, "cutter": dict(OBJ_REF, description="managed mesh object used as the operand"),
                   "operation": {"type": "string", "enum": ["difference", "union", "intersect"], "default": "difference"},
                   "solver": {"type": "string", "enum": ["exact", "fast", "manifold"], "default": "exact"},
                   "apply": {"type": "boolean", "default": True},
                   "cutter_action": {"type": "string", "enum": ["keep", "hide", "delete"], "default": "hide",
                                     "description": "'delete' requires apply=true"},
                   "modifier_name": dict(NAME, default="MF_Boolean"),
                   "expected_revision": REV},
           required=["object", "cutter"],
           limitations="Both operands should be closed manifold meshes with outward normals for a reliable result; "
                       "the result is checked for emptiness and non-manifold edges are reported, not repaired. "
                       "Booleans leave n-gons and dense vertices around cuts (clean up before subdivision).",
           examples=[{"object": "Body", "cutter": "Cutter", "operation": "difference", "cutter_action": "delete"}])
def boolean(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    ids.check_revision(obj, p.get("expected_revision"))
    cutter = ctx.resolve(p["cutter"], expect_type="MESH", managed=True)
    if cutter == obj:
        raise OperationError("object and cutter must be different objects", "invalid_params")
    if p["cutter_action"] == "delete" and not p["apply"]:
        raise OperationError("cutter_action='delete' requires apply=true", "invalid_params")
    if not obj.data.polygons or not cutter.data.polygons:
        raise OperationError("both operands need faces", "invalid_params")
    op, solver = p["operation"].upper(), p["solver"].upper()
    extra = {"applied": p["apply"], "operation": p["operation"], "solver": p["solver"]}
    if p["apply"]:
        boolean_apply(obj, cutter, op, solver)
        if not obj.data.polygons:
            raise OperationError("boolean result is empty", "no_result")
    else:
        mod = obj.modifiers.get(p["modifier_name"])
        if mod is not None and mod.type != "BOOLEAN":
            raise OperationError(f"modifier '{mod.name}' exists and is {mod.type}", "modifier_conflict")
        if mod is None:
            mod = obj.modifiers.new(p["modifier_name"], "BOOLEAN")
        mod.operation, mod.solver, mod.object = op, solver, cutter
        extra["modifier"] = mod.name
    if p["cutter_action"] == "delete":
        _delete_object(cutter)
    elif p["cutter_action"] == "hide":
        cutter.hide_render = True
        cutter.display_type = "WIRE"
        if cutter.name in bpy.context.view_layer.objects:
            cutter.hide_set(True)
        ids.bump(cutter)
    res = _done(ctx, obj, extra)
    if res["metrics"]["non_manifold_edges"]:
        ctx.warn(f"boolean result has {res['metrics']['non_manifold_edges']} non-manifold edges")
    return res


# ----------------------------------------------------------------------------- modifier lifecycle
def _n(lo=None, hi=None, xlo=False):
    return ("num", lo, hi, xlo)


def _i(lo, hi):
    return ("int", lo, hi)


_B, _E, _V3, _B3, _O, _S = ("bool",), ("enum",), ("vec3",), ("bool3",), ("obj",), ("str",)
_PI = math.pi
MODIFIER_SETTINGS = {
    "BEVEL": {"width": _n(0, None, True), "segments": _i(1, 100), "profile": _n(0, 1), "limit_method": _E,
              "angle_limit": _n(0, _PI), "harden_normals": _B, "use_clamp_overlap": _B, "offset_type": _E,
              "miter_outer": _E, "miter_inner": _E, "affect": _E, "material": _i(-1, 32767), "loop_slide": _B},
    "SUBSURF": {"levels": _i(0, 6), "render_levels": _i(0, 6), "subdivision_type": _E, "boundary_smooth": _E,
                "use_limit_surface": _B, "quality": _i(1, 10), "uv_smooth": _E, "use_creases": _B},
    "MIRROR": {"use_axis": _B3, "use_bisect_axis": _B3, "use_bisect_flip_axis": _B3, "use_mirror_merge": _B,
               "merge_threshold": _n(0, None), "use_clip": _B, "mirror_object": _O},
    "SOLIDIFY": {"thickness": _n(), "offset": _n(-1, 1), "use_even_offset": _B, "use_rim": _B, "use_rim_only": _B,
                 "solidify_mode": _E, "use_quality_normals": _B, "material_offset": _i(-32768, 32767)},
    "ARRAY": {"count": _i(1, 10000), "fit_type": _E, "fit_length": _n(0, None), "use_relative_offset": _B,
              "relative_offset_displace": _V3, "use_constant_offset": _B, "constant_offset_displace": _V3,
              "use_merge_vertices": _B, "merge_threshold": _n(0, None), "use_object_offset": _B, "offset_object": _O},
    "BOOLEAN": {"operation": _E, "solver": _E, "object": _O, "use_self": _B, "use_hole_tolerant": _B},
    "WEIGHTED_NORMAL": {"mode": _E, "weight": _i(1, 100), "thresh": _n(0, 10), "keep_sharp": _B,
                        "use_face_influence": _B},
    "TRIANGULATE": {"quad_method": _E, "ngon_method": _E, "min_vertices": _i(4, 100000), "keep_custom_normals": _B},
    "DECIMATE": {"decimate_type": _E, "ratio": _n(0, 1), "iterations": _i(0, 100), "angle_limit": _n(0, _PI),
                 "use_collapse_triangulate": _B, "use_symmetry": _B, "symmetry_axis": _E,
                 "use_dissolve_boundaries": _B},
    "REMESH": {"mode": _E, "voxel_size": _n(1e-4, None), "adaptivity": _n(0, None), "octree_depth": _i(1, 10),
               "scale": _n(0, 0.99), "sharpness": _n(0, None), "use_smooth_shade": _B,
               "use_remove_disconnected": _B, "threshold": _n(0, 1)},
    "DISPLACE": {"strength": _n(), "mid_level": _n(0, 1), "direction": _E, "space": _E, "vertex_group": _S},
    "SMOOTH": {"factor": _n(), "iterations": _i(0, 1000), "use_x": _B, "use_y": _B, "use_z": _B, "vertex_group": _S},
}


def _mod_err(msg):
    raise OperationError(msg, "invalid_modifier_setting")


def _check_setting(ctx, mod, key, spec, v):
    kind = spec[0]
    isnum = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    if kind == "num":
        if not isnum:
            _mod_err(f"{mod.type}.{key} must be a number")
        lo, hi, xlo = spec[1], spec[2], spec[3]
        if (lo is not None and (v <= lo if xlo else v < lo)) or (hi is not None and v > hi):
            _mod_err(f"{mod.type}.{key}={v} out of range ({'>' if xlo else '>='} {lo}, <= {hi})")
        return float(v)
    if kind == "int":
        if not isinstance(v, int) or isinstance(v, bool):
            _mod_err(f"{mod.type}.{key} must be an integer")
        if not spec[1] <= v <= spec[2]:
            _mod_err(f"{mod.type}.{key}={v} out of range [{spec[1]}, {spec[2]}]")
        return v
    if kind == "bool":
        if not isinstance(v, bool):
            _mod_err(f"{mod.type}.{key} must be a boolean")
        return v
    if kind == "enum":
        allowed = [e.identifier for e in mod.bl_rna.properties[key].enum_items]
        if not isinstance(v, str) or v not in allowed:
            _mod_err(f"{mod.type}.{key} must be one of {allowed}")
        return v
    if kind == "vec3":
        if not isinstance(v, list) or len(v) != 3 or any(
                isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in v):
            _mod_err(f"{mod.type}.{key} must be [x, y, z]")
        return [float(x) for x in v]
    if kind == "bool3":
        if not isinstance(v, list) or len(v) != 3 or any(not isinstance(x, bool) for x in v):
            _mod_err(f"{mod.type}.{key} must be [bool, bool, bool]")
        return v
    if kind == "obj":
        if v is None:
            return None
        if not isinstance(v, str):
            _mod_err(f"{mod.type}.{key} must be an object reference or null")
        return ctx.resolve(v)
    if not isinstance(v, str) or len(v) > 63:
        _mod_err(f"{mod.type}.{key} must be a string")
    return v


def configure_modifier(ctx, obj, mod, settings: dict):
    table = MODIFIER_SETTINGS[mod.type]
    unknown = [k for k in settings if k not in table]
    if unknown:
        _mod_err(f"unknown setting(s) for {mod.type}: {unknown}; allowed: {sorted(table)}")
    values = {k: _check_setting(ctx, mod, k, table[k], v) for k, v in settings.items()}
    for k, v in values.items():
        if not hasattr(mod, k):
            _mod_err(f"{mod.type}.{k} is not available in Blender {bpy.app.version_string}")
        if table[k][0] == "obj" and v is not None and v == obj:
            _mod_err(f"{mod.type}.{k} cannot reference the modified object itself")
        if table[k][0] in ("vec3", "bool3"):
            for i in range(3):
                getattr(mod, k)[i] = v[i]
        else:
            setattr(mod, k, v)


def describe_modifier(mod) -> dict:
    d = {"name": mod.name, "type": mod.type, "show_viewport": mod.show_viewport, "show_render": mod.show_render}
    st = {}
    for k, spec in MODIFIER_SETTINGS.get(mod.type, {}).items():
        if not hasattr(mod, k):
            continue
        v = getattr(mod, k)
        if spec[0] == "obj":
            v = v.name if v is not None else None
        elif spec[0] in ("vec3", "bool3"):
            v = list(v)
        elif spec[0] == "num":
            v = round(v, 6)
        st[k] = v
    if mod.type in MODIFIER_SETTINGS:
        d["settings"] = st
    else:
        d["note"] = "type not managed by geometry.modifier (list/remove/apply only)"
    return d


@operation(name="geometry.modifier", category="geometry", side_effects="adds/configures/applies/removes modifiers",
           summary="Modifier lifecycle: add, configure, apply, remove, move, list. Types: BEVEL, SUBSURF, MIRROR, SOLIDIFY, "
                   "ARRAY, BOOLEAN, WEIGHTED_NORMAL, TRIANGULATE, DECIMATE, REMESH, DISPLACE, SMOOTH.",
           params={"object": OBJ_REF,
                   "action": {"type": "string", "enum": ["add", "configure", "apply", "remove", "move", "list"]},
                   "type": {"type": "string", "description": "modifier type for action=add (see summary)"},
                   "name": dict(NAME, description="modifier name (add: optional new name; others: required, "
                                                  "except apply/remove with all=true)"),
                   "settings": {"type": "object", "description": "validated per type; e.g. BEVEL {width, segments, limit_method, "
                                                                 "angle_limit(rad), harden_normals}; SUBSURF {levels, render_levels}; "
                                                                 "ARRAY {count, relative_offset_displace}; BOOLEAN {operation, solver, object}; "
                                                                 "DECIMATE {decimate_type, ratio}; object references by name/UUID. "
                                                                 "action=list returns the full allowed set with current values."},
                   "all": {"type": "boolean", "default": False, "description": "apply/remove every modifier (stack order)"},
                   "index": {"type": "integer", "minimum": 0, "description": "action=move: new stack position"},
                   "show_viewport": {"type": "boolean"}, "show_render": {"type": "boolean"},
                   "expected_revision": REV},
           required=["object", "action"],
           limitations="apply with a single name evaluates ONLY that modifier on the base mesh (like Blender when it is not first); "
                       "apply all=true bakes the whole visible stack in order. Applying is refused on meshes with shape keys. "
                       "DISPLACE has no texture support here (strength along direction only). Angles in radians.",
           examples=[{"object": "Body", "action": "add", "type": "BEVEL",
                      "settings": {"width": 0.01, "segments": 2, "limit_method": "ANGLE", "angle_limit": 0.5236}},
                     {"object": "Body", "action": "apply", "all": True}, {"object": "Body", "action": "list"}])
def modifier(ctx, p):
    action = p["action"]
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=(action != "list"))
    ids.check_revision(obj, p.get("expected_revision"))
    if action == "list":
        return {"modifiers": [describe_modifier(m) for m in obj.modifiers], "object": obj.name,
                "revision": int(obj.get(ids.REV_KEY, 0)),
                "supported_types": {t: sorted(s) for t, s in MODIFIER_SETTINGS.items()}}

    def get_named():
        if "name" not in p:
            raise OperationError(f"'name' is required for action={action}", "invalid_params")
        m = obj.modifiers.get(p["name"])
        if m is None:
            raise OperationError(f"modifier '{p['name']}' not found on '{obj.name}'", "modifier_not_found",
                                 {"existing": [x.name for x in obj.modifiers]})
        return m

    def flags(m):
        if "show_viewport" in p:
            m.show_viewport = p["show_viewport"]
        if "show_render" in p:
            m.show_render = p["show_render"]
    extra = {"action": action}
    if action == "add":
        t = p.get("type")
        if t not in MODIFIER_SETTINGS:
            raise OperationError(f"unknown modifier type '{t}'; supported: {sorted(MODIFIER_SETTINGS)}",
                                 "unknown_modifier_type")
        if "name" in p and obj.modifiers.get(p["name"]) is not None:
            raise OperationError(f"modifier '{p['name']}' already exists", "modifier_conflict")
        m = obj.modifiers.new(p.get("name") or f"MF_{t.title()}", t)
        if m is None:
            raise OperationError(f"Blender refused to add a {t} modifier", "modifier_failed")
        configure_modifier(ctx, obj, m, p.get("settings") or {})
        flags(m)
        extra["modifier"] = describe_modifier(m)
    elif action == "configure":
        m = get_named()
        if m.type not in MODIFIER_SETTINGS:
            raise OperationError(f"modifier type {m.type} is not configurable here", "unknown_modifier_type")
        configure_modifier(ctx, obj, m, p.get("settings") or {})
        flags(m)
        extra["modifier"] = describe_modifier(m)
    elif action == "move":
        m = get_named()
        if "index" not in p or p["index"] >= len(obj.modifiers):
            raise OperationError(f"'index' must be in [0, {len(obj.modifiers) - 1}]", "invalid_params")
        obj.modifiers.move(list(obj.modifiers).index(m), p["index"])
    elif action == "remove":
        if p["all"]:
            extra["removed"] = [m.name for m in obj.modifiers]
            obj.modifiers.clear()
        else:
            m = get_named()
            extra["removed"] = [m.name]
            obj.modifiers.remove(m)
    else:  # apply
        if p["all"]:
            if not obj.modifiers:
                raise OperationError("object has no modifiers", "modifier_not_found")
            extra["applied"] = [m.name for m in obj.modifiers if m.show_viewport]
            write_evaluated(obj)
            obj.modifiers.clear()
        else:
            m = get_named()
            extra["applied"] = [m.name]
            apply_modifier(obj, m)
        if not obj.data.vertices:
            raise OperationError("applying produced an empty mesh", "no_result")
    extra["stack"] = [m.name for m in obj.modifiers]
    return _done(ctx, obj, extra)


# ----------------------------------------------------------------------------- object-level ops
@operation(name="geometry.join", category="geometry", side_effects="merges meshes into the first object, deletes the others",
           summary="Join managed mesh objects into the first one (world positions preserved).",
           params={"objects": {"type": "array", "items": OBJ_REF, "minItems": 2, "maxItems": 500},
                   "apply_modifiers": {"type": "boolean", "default": False,
                                       "description": "bake modifiers of the joined (non-target) objects"},
                   "weld_distance": {"type": "number", "minimum": 0, "default": 0.0,
                                     "description": "> 0 merges coincident vertices afterwards"},
                   "expected_revision": REV},
           required=["objects"],
           limitations="Modifiers of the target stay live; modifiers of the joined objects are dropped unless apply_modifiers. "
                       "Joined parts are not booleaned: overlapping volumes stay as intersecting shells.",
           examples=[{"objects": ["Body", "Handle"]}])
def join(ctx, p):
    objs = [ctx.resolve(r, expect_type="MESH", managed=True) for r in p["objects"]]
    if len({o.name for o in objs}) != len(objs):
        raise OperationError("objects must be distinct", "invalid_params")
    tgt = objs[0]
    ids.check_revision(tgt, p.get("expected_revision"))
    bm = bmesh.new()
    bm.from_mesh(tgt.data)
    inv = tgt.matrix_world.inverted()
    mats = list(tgt.data.materials)
    try:
        for o in objs[1:]:
            ctx.check_cancel()
            src = evaluated_mesh(o) if (p["apply_modifiers"] and o.modifiers) else o.data
            nv, nf = len(bm.verts), len(bm.faces)
            bm.from_mesh(src)
            bm.verts.ensure_lookup_table()
            bm.faces.ensure_lookup_table()
            m = inv @ o.matrix_world
            new_verts = bm.verts[nv:]
            new_faces = bm.faces[nf:]
            bmesh.ops.transform(bm, matrix=m, verts=new_verts)
            if m.determinant() < 0:
                bmesh.ops.reverse_faces(bm, faces=new_faces)
            remap = {}
            for i, mat in enumerate(src.materials):
                if mat not in mats:
                    mats.append(mat)
                remap[i] = mats.index(mat)
            for f in new_faces:
                f.material_index = remap.get(f.material_index, 0)
            if src is not o.data:
                bpy.data.meshes.remove(src)
        merged = 0
        if p["weld_distance"] > 0:
            n0 = len(bm.verts)
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=p["weld_distance"])
            merged = n0 - len(bm.verts)
    except BaseException:
        bm.free()
        raise
    if list(tgt.data.materials) != mats:
        tgt.data.materials.clear()
        for mat in mats:
            tgt.data.materials.append(mat)
    names = [o.name for o in objs[1:]]
    res = bm_close(ctx, tgt, bm, {"joined": names, "merged_vertices": merged})
    for o in objs[1:]:
        _delete_object(o)
    refresh(tgt)                      # dimensions must be the union bounds, not the pre-join target
    res["objects"] = [ctx.describe(tgt)]
    return res


@operation(name="geometry.separate", category="geometry", side_effects="splits loose parts into new objects",
           summary="Separate disconnected mesh islands (loose parts) into individual objects.",
           params={"object": OBJ_REF, "max_parts": {"type": "integer", "minimum": 2, "maximum": 1000, "default": 256},
                   "expected_revision": REV},
           required=["object"],
           limitations="Connectivity is by shared vertices. The original keeps the island with the most vertices "
                       "and its modifiers; new parts get no modifiers.",
           examples=[{"object": "Joined"}])
def separate(ctx, p):
    obj, bm = bm_open(ctx, p)
    try:
        comp = {}
        parts = []
        for v in bm.verts:
            if v.index in comp:
                continue
            cid = len(parts)
            stack, members = [v], []
            comp[v.index] = cid
            while stack:
                x = stack.pop()
                members.append(x.index)
                for e in x.link_edges:
                    o = e.other_vert(x)
                    if o.index not in comp:
                        comp[o.index] = cid
                        stack.append(o)
            parts.append(members)
        if len(parts) < 2:
            raise OperationError("mesh has a single connected part", "nothing_to_separate")
        if len(parts) > p["max_parts"]:
            raise OperationError(f"mesh has {len(parts)} loose parts (> max_parts={p['max_parts']})", "too_many_parts")
        order = sorted(range(len(parts)), key=lambda i: -len(parts[i]))
        new_objs = []
        for rank, cid in enumerate(order):
            ctx.check_cancel()
            part = bm.copy()
            part.verts.ensure_lookup_table()
            keep = set(parts[cid])
            bmesh.ops.delete(part, geom=[v for v in part.verts if v.index not in keep], context="VERTS")
            if rank == 0:
                part.to_mesh(obj.data)
                obj.data.update()
                obj.update_tag(refresh={"DATA"})
            else:
                me = bpy.data.meshes.new(f"{obj.name}.part{rank:03d}")
                part.to_mesh(me)
                for mat in obj.data.materials:
                    me.materials.append(mat)
                o = ctx.new_object(me.name, me)
                o.parent = obj.parent
                o.matrix_parent_inverse = obj.matrix_parent_inverse.copy()
                o.matrix_basis = obj.matrix_basis.copy()
                new_objs.append(o)
            part.free()
    finally:
        bm.free()
    ids.bump(obj)
    bpy.context.view_layer.update()
    return {"objects": [ctx.describe(obj)] + [ctx.describe(o) for o in new_objs],
            "metrics": {"parts": len(parts)}}


@operation(name="geometry.transform_elements", category="geometry", side_effects="modifies mesh",
           summary="Translate/rotate/scale selected mesh elements (order: scale, rotate, translate) about a pivot.",
           params={"object": OBJ_REF, "select": SELECTOR, "domain": dict(DOMAIN, default="verts"),
                   "translate": VEC3, "scale": VEC3, "rotate": dict(VEC3, description="XYZ euler radians"),
                   "pivot": {"anyOf": [{"type": "string", "enum": ["centroid", "origin"]}, VEC3], "default": "centroid",
                             "description": "pivot for scale/rotate (object space): selection centroid, object origin, or a point"},
                   "space": {"type": "string", "enum": ["object", "world"], "default": "object",
                             "description": "space of the translate vector"},
                   "expected_revision": REV},
           required=["object", "select"],
           limitations="Rotation/scale axes are object-local. No collision or self-intersection check.",
           examples=[{"object": "Body", "select": {"faces_by_normal": {"direction": [0, 0, 1]}}, "domain": "faces",
                      "translate": [0, 0, 0.1], "scale": [0.8, 0.8, 1]}])
def transform_elements(ctx, p):
    if not any(k in p for k in ("translate", "scale", "rotate")):
        raise OperationError("give at least one of translate/scale/rotate", "invalid_params")
    obj, bm = bm_open(ctx, p)

    def work():
        elems = select(bm, obj, p["select"], p["domain"])
        verts = list({v for el in elems for v in ((el,) if p["domain"] == "verts" else el.verts)})
        piv = p["pivot"]
        if piv == "centroid":
            pv = sum((v.co for v in verts), Vector()) / len(verts)
        elif piv == "origin":
            pv = Vector()
        else:
            pv = Vector(piv)
        m = Matrix.Identity(4)
        if "scale" in p:
            m = Matrix.Diagonal((*p["scale"], 1.0)) @ m
        if "rotate" in p:
            m = Euler(p["rotate"], "XYZ").to_matrix().to_4x4() @ m
        m = Matrix.Translation(pv) @ m @ Matrix.Translation(-pv)
        if "translate" in p:
            t = Vector(p["translate"])
            if p["space"] == "world":
                t = obj.matrix_world.to_3x3().inverted_safe() @ t
            m = Matrix.Translation(t) @ m
        for v in verts:
            v.co = m @ v.co
        return len(verts)
    n = _guard(bm, work)
    return bm_close(ctx, obj, bm, {"moved_vertices": n})


@operation(name="geometry.set_shading", category="geometry", side_effects="modifies face smooth flags and sharp edges",
           summary="Set shading: flat, smooth, or auto (smooth faces + sharp edges where the face angle exceeds a limit).",
           params={"object": OBJ_REF, "mode": {"type": "string", "enum": ["flat", "smooth", "auto"]},
                   "angle_deg": {"type": "number", "minimum": 0, "maximum": 180, "default": 30.0,
                                 "description": "auto: edges sharper than this are marked sharp"},
                   "expected_revision": REV},
           required=["object", "mode"],
           limitations="'auto' is static in Blender 4.5: it marks sharp edges once (Mesh.set_sharp_from_angle); "
                       "re-run after topology edits. It does not add the 'Smooth by Angle' node modifier.",
           examples=[{"object": "Body", "mode": "auto", "angle_deg": 35}])
def set_shading(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    ids.check_revision(obj, p.get("expected_revision"))
    me = obj.data
    if p["mode"] == "flat":
        me.shade_flat()
    else:
        me.shade_smooth()   # also clears sharp edges
        if p["mode"] == "auto":
            me.set_sharp_from_angle(angle=math.radians(p["angle_deg"]))
    me.update()
    sharp = 0
    attr = me.attributes.get("sharp_edge")
    if attr is not None:
        sharp = sum(1 for d in attr.data if d.value)
    smooth = sum(1 for poly in me.polygons if poly.use_smooth)
    return _done(ctx, obj, {"mode": p["mode"], "sharp_edges": sharp, "smooth_faces": smooth})


@operation(name="geometry.apply_transform", category="geometry", side_effects="bakes object transform into mesh data",
           summary="Apply location/rotation/scale of an object to its mesh (world shape unchanged).",
           params={"object": OBJ_REF, "location": {"type": "boolean", "default": False},
                   "rotation": {"type": "boolean", "default": True}, "scale": {"type": "boolean", "default": True},
                   "expected_revision": REV},
           required=["object"],
           limitations="Refused when the mesh data is shared by several objects. Children keep their world transform. "
                       "Applying rotation but not a non-uniform scale bakes a shear into the mesh (exact in world space).",
           examples=[{"object": "Body", "location": False, "rotation": True, "scale": True}])
def apply_transform(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    ids.check_revision(obj, p.get("expected_revision"))
    if not (p["location"] or p["rotation"] or p["scale"]):
        raise OperationError("nothing to apply", "invalid_params")
    if obj.data.users > 1:
        raise OperationError(f"mesh data is shared by {obj.data.users} objects; cannot apply transform", "shared_data")
    loc, rot, scale = obj.matrix_basis.decompose()
    keep = Matrix.LocRotScale(Vector() if p["location"] else loc,
                              None if p["rotation"] else rot,
                              None if p["scale"] else scale)
    old = obj.matrix_basis.copy()
    m = keep.inverted() @ old
    obj.data.transform(m)
    if m.determinant() < 0:
        obj.data.flip_normals()
    obj.data.update()
    obj.matrix_basis = keep
    for ch in obj.children:
        ch.matrix_parent_inverse = m @ ch.matrix_parent_inverse
    bpy.context.view_layer.update()
    return _done(ctx, obj, {"applied": [k for k in ("location", "rotation", "scale") if p[k]]})
