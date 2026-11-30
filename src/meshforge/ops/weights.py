# SPDX-License-Identifier: GPL-3.0-or-later
"""Skin weight editing: set / paint by selector (with optional linear gradient), smooth, mirror, transfer.

All operations work on the base mesh of a MANAGED object in Object Mode, reuse the geometry selector system
(parameter ``select``, vertex domain) and by default re-normalize the edited vertices over the deform groups
and keep at most ``max_influences`` influences. "Deform groups" = vertex groups named like deform bones of the
bound armature (all groups when the mesh has no armature). Checks stay in rig.weights_check, whole-mesh
normalization in rig.normalize_weights."""
from __future__ import annotations

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.interpolate import poly_3d_calc
from mathutils.kdtree import KDTree

from ..core import ids
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF, VEC3
from . import geometry as G
from . import rigging as R

EPS = 1e-6
ARMATURE = {**OBJ_REF, "description": "Default: armature of the object's Armature modifier."}
NORMALIZE = {"type": "boolean", "default": True,
             "description": "Re-normalize the edited vertices over all deform groups (sum 1)."}
MAX_INF = {"type": "integer", "minimum": 0, "maximum": 16, "default": 4,
           "description": "Keep only the N largest influences on edited vertices (0 = no limit)."}
SELECT = dict(G.SELECTOR, default={"all": True})
SELECT["description"] = "Vertices to edit (geometry selector, vertex domain). " + G.SELECTOR["description"]
MIRROR_SUFFIXES = ((".L", ".R"), ("_L", "_R"), (".l", ".r"), ("_l", "_r"), ("Left", "Right"), ("left", "right"))


# --------------------------------------------------------------------------- helpers
def _target(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    if bpy.context.mode != "OBJECT":
        raise OperationError("this operation requires Object Mode", "wrong_mode")
    if len(obj.data.vertices) == 0:
        raise OperationError(f"'{obj.name}' has no vertices", "empty_mesh")
    if obj.data.users > 1:
        ctx.warn(f"mesh data of '{obj.name}' is shared by {obj.data.users} objects; all of them change")
    arm = R._find_armature(ctx, obj, p.get("armature"))
    return obj, arm, R._deform_names(arm)


def _columns(obj, deform) -> list:
    return [g.name for g in obj.vertex_groups if deform is None or g.name in deform]


def _read(obj, names) -> np.ndarray:
    col = {obj.vertex_groups[n].index: i for i, n in enumerate(names)}
    w = np.zeros((len(obj.data.vertices), len(names)), dtype=np.float64)
    for v in obj.data.vertices:
        for g in v.groups:
            c = col.get(g.group)
            if c is not None:
                w[v.index, c] = g.weight
    return w


def _write(obj, names, w0, w) -> int:
    """Write changed entries back (weights <= 1e-6 are removed from the group). Returns changed vertex count."""
    w[w <= EPS] = 0.0
    vgs = [obj.vertex_groups[n] for n in names]
    changed = np.argwhere(np.abs(w - w0) > 1e-9)
    for vi, c in changed.tolist():
        if w[vi, c] <= 0.0:
            vgs[c].remove([vi])
        else:
            vgs[c].add([vi], float(w[vi, c]), "REPLACE")
    obj.data.update()
    return int(len(np.unique(changed[:, 0]))) if len(changed) else 0


def _finalize(w, rows, max_influences: int, normalize: bool, keep=None):
    """Limit influences and normalize the rows *rows* (index array) in place. keep: column indices whose
    values are preserved (their sum capped at 1); the other groups are scaled to fill the remainder. A row
    without other influences gets its kept values scaled up to sum 1."""
    if len(rows) == 0:
        return
    sub = np.clip(w[rows], 0.0, None)
    keep = None if keep is None else np.atleast_1d(np.asarray(keep, dtype=np.int64))
    if max_influences and sub.shape[1] > max_influences:
        rank = sub.copy()
        if keep is not None:
            rank[:, keep] += 2.0 * (rank[:, keep] > 0.0)
        drop = np.argsort(-rank, axis=1, kind="stable")[:, max_influences:]
        np.put_along_axis(sub, drop, 0.0, axis=1)
    if normalize:
        if keep is None or len(keep) == sub.shape[1]:
            s = sub.sum(axis=1)
            nz = s > 1e-12
            sub[nz] /= s[nz][:, None]
        else:
            kept = sub[:, keep]
            ks = kept.sum(axis=1)
            over = ks > 1.0
            kept[over] /= ks[over][:, None]
            ks = np.minimum(ks, 1.0)
            others = sub.copy()
            others[:, keep] = 0.0
            so = others.sum(axis=1)
            has = so > 1e-12
            others *= np.where(has, (1.0 - ks) / np.where(has, so, 1.0), 0.0)[:, None]
            alone = ~has & (ks > 1e-12)
            kept[alone] /= ks[alone][:, None]
            sub = others
            sub[:, keep] = kept
    w[rows] = sub


def _selected(obj, spec) -> np.ndarray:
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bm.normal_update()
        return np.array([v.index for v in G.select(bm, obj, spec, "verts")], dtype=np.int64)
    finally:
        bm.free()


def _ensure_group(obj, arm, deform, name: str):
    if obj.vertex_groups.get(name) is not None:
        return False
    if deform is not None and name not in deform:
        raise OperationError(f"'{name}' is neither a vertex group of '{obj.name}' nor a deform bone of "
                             f"'{arm.name}'", "not_found", {"deform_bones": sorted(deform)[:64]})
    obj.vertex_groups.new(name=name)
    return True


def _result(ctx, obj, deform, max_influences, extra: dict) -> dict:
    ids.bump(obj)
    rep = R._weights_report(obj, deform, max_influences or 16, 1e-4)
    return {"objects": [ctx.describe(obj)], **extra, "weights": rep}


def _object_co(obj) -> np.ndarray:
    co = np.empty(len(obj.data.vertices) * 3, dtype=np.float64)
    obj.data.vertices.foreach_get("co", co)
    return co.reshape(-1, 3)


def _world_co(obj) -> np.ndarray:
    bpy.context.view_layer.update()
    m = np.array(obj.matrix_world, dtype=np.float64)
    return _object_co(obj) @ m[:3, :3].T + m[:3, 3]


# --------------------------------------------------------------------------- set / paint by region
@operation(
    name="rig.weights_set", category="rigging",
    summary="Paint by region: set / add / subtract the weight of one vertex group on the vertices picked by a "
            "geometry selector (constant value or linear gradient between two points), then normalize.",
    params={"object": OBJ_REF, "armature": ARMATURE,
            "group": {**NAME, "description": "Vertex group (deform bone name). Created when it names a deform "
                                             "bone of the bound armature and does not exist yet."},
            "select": SELECT,
            "weight": {"type": "number", "minimum": 0, "maximum": 1,
                       "description": "Constant value. Give exactly one of weight / gradient."},
            "gradient": {"type": "object", "additionalProperties": False, "required": ["start", "end"],
                         "description": "Linear ramp instead of a constant: the value is start_weight at 'start', "
                                        "end_weight at 'end' (by projection of the vertex onto start->end, "
                                        "clamped outside).",
                         "properties": {"start": VEC3, "end": VEC3,
                                        "space": {"type": "string", "enum": ["object", "world"], "default": "object"},
                                        "start_weight": {"type": "number", "minimum": 0, "maximum": 1, "default": 1.0},
                                        "end_weight": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.0},
                                        "smooth": {"type": "boolean", "default": True,
                                                   "description": "Smoothstep instead of a linear ramp."}}},
            "mode": {"type": "string", "enum": ["replace", "add", "subtract"], "default": "replace"},
            "normalize": NORMALIZE, "max_influences": MAX_INF},
    required=["object", "group"], side_effects="modifies vertex group weights of the selected vertices",
    limitations="Base mesh only (modifiers not evaluated), Object Mode. With normalize=true the painted value "
                "of 'group' is kept and the OTHER deform groups of each edited vertex are scaled to fill "
                "1 - value; a vertex with no other influence gets weight 1 (or stays unweighted for value 0). "
                "Vertex-group lock flags are ignored. Selector regions are rest-pose coordinates.",
    examples=[{"object": "Tube", "group": "b2", "weight": 1.0,
               "select": {"region": {"min": [-1, -1, 1.2], "max": [1, 1, 3]}}},
              {"object": "Tube", "group": "b2", "select": {"region": {"min": [-1, -1, 0.7], "max": [1, 1, 1.3]}},
               "gradient": {"start": [0, 0, 0.7], "end": [0, 0, 1.3], "start_weight": 0.0, "end_weight": 1.0}}])
def weights_set(ctx, p):
    obj, arm, deform = _target(ctx, p)
    if ("weight" in p) == ("gradient" in p):
        raise OperationError("give exactly one of 'weight' or 'gradient'", "invalid_params")
    sel = _selected(obj, p["select"])
    created = _ensure_group(obj, arm, deform, p["group"])
    names = _columns(obj, deform)
    if p["group"] not in names:           # an existing non-deform group: edit it alone, nothing to normalize against
        names = [p["group"]]
    col = names.index(p["group"])
    w0 = _read(obj, names)
    w = w0.copy()
    if "weight" in p:
        val = np.full(len(sel), float(p["weight"]))
    else:
        g = p["gradient"]
        a, b = Vector(g["start"]), Vector(g["end"])
        if (b - a).length < 1e-9:
            raise OperationError("gradient start and end coincide", "invalid_params")
        co = _world_co(obj) if g.get("space", "object") == "world" else _object_co(obj)
        d = np.array(b - a, dtype=np.float64)
        t = np.clip((co[sel] - np.array(a, dtype=np.float64)) @ d / float(d @ d), 0.0, 1.0)
        if g.get("smooth", True):
            t = t * t * (3.0 - 2.0 * t)
        sw, ew = float(g.get("start_weight", 1.0)), float(g.get("end_weight", 0.0))
        val = sw + (ew - sw) * t
    if p["mode"] == "replace":
        w[sel, col] = val
    elif p["mode"] == "add":
        w[sel, col] = np.clip(w[sel, col] + val, 0.0, 1.0)
    else:
        w[sel, col] = np.clip(w[sel, col] - val, 0.0, 1.0)
    _finalize(w, sel, p["max_influences"], p["normalize"], keep=col)
    changed = _write(obj, names, w0, w)
    return _result(ctx, obj, deform, p["max_influences"], {
        "group": p["group"], "group_created": created, "mode": p["mode"], "vertices_selected": int(len(sel)),
        "vertices_changed": changed,
        "group_weight_min": round(float(w[sel, col].min()), 6), "group_weight_max": round(float(w[sel, col].max()), 6)})


# --------------------------------------------------------------------------- smooth
@operation(
    name="rig.weights_smooth", category="rigging",
    summary="Laplacian smoothing of skin weights along mesh edges for chosen vertex groups, optionally restricted "
            "to the vertices of a selector; normalizes afterwards.",
    params={"object": OBJ_REF, "armature": ARMATURE,
            "groups": {"type": "array", "items": NAME, "minItems": 1, "maxItems": 512,
                       "description": "Vertex groups to smooth. Default: all deform groups."},
            "select": SELECT,
            "iterations": {"type": "integer", "minimum": 1, "maximum": 200, "default": 2},
            "factor": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "default": 0.5,
                       "description": "Blend towards the mean of the edge-connected neighbours per iteration."},
            "normalize": NORMALIZE, "max_influences": MAX_INF},
    required=["object"], side_effects="modifies vertex group weights of the selected vertices",
    limitations="Base mesh only, Object Mode. Neighbours = vertices sharing an edge (uniform weights, not "
                "cotangent); vertices outside the selector are read but never changed, so a region selector "
                "blends into its surroundings. Each iteration widens the transition by about one edge ring: "
                "use more iterations on dense meshes. Weights do not cross between disconnected mesh islands. "
                "Smoothing only some groups changes the others through the final normalization.",
    examples=[{"object": "Tube", "iterations": 4, "factor": 0.5},
              {"object": "Tube", "groups": ["b1", "b2"], "iterations": 8,
               "select": {"region": {"min": [-1, -1, 0.6], "max": [1, 1, 1.4]}}}])
def weights_smooth(ctx, p):
    obj, arm, deform = _target(ctx, p)
    names = _columns(obj, deform)
    if not names:
        raise OperationError(f"'{obj.name}' has no skin weight groups to smooth", "no_weights")
    want = p.get("groups") or names
    missing = [n for n in want if n not in names]
    if missing:
        raise OperationError(f"vertex groups not found among the deform groups: {missing}", "not_found",
                             {"groups": names[:64]})
    cols = np.array(sorted({names.index(n) for n in want}), dtype=np.int64)
    sel = _selected(obj, p["select"])
    me = obj.data
    if len(me.edges) == 0:
        raise OperationError("mesh has no edges", "empty_mesh")
    ed = np.empty(len(me.edges) * 2, dtype=np.int32)
    me.edges.foreach_get("vertices", ed)
    ed = ed.reshape(-1, 2)
    nv = len(me.vertices)
    deg = np.bincount(ed.ravel(), minlength=nv).astype(np.float64)
    rows = sel[deg[sel] > 0]
    w0 = _read(obj, names)
    w = w0.copy()
    f = float(p["factor"])
    for _ in range(p["iterations"]):
        ctx.check_cancel()
        cur = w[:, cols]
        acc = np.zeros_like(cur)
        np.add.at(acc, ed[:, 0], cur[ed[:, 1]])
        np.add.at(acc, ed[:, 1], cur[ed[:, 0]])
        new = cur.copy()
        new[rows] = cur[rows] + f * (acc[rows] / deg[rows][:, None] - cur[rows])
        w[:, cols] = new
    _finalize(w, sel, p["max_influences"], p["normalize"])
    delta = float(np.abs(w - w0).max()) if w.size else 0.0
    changed = _write(obj, names, w0, w)
    return _result(ctx, obj, deform, p["max_influences"], {
        "groups": [names[c] for c in cols.tolist()], "iterations": p["iterations"], "factor": f,
        "vertices_selected": int(len(sel)), "vertices_changed": changed, "max_weight_change": round(delta, 6)})


# --------------------------------------------------------------------------- mirror
def mirror_name(name: str):
    """Left/right counterpart by suffix convention (.L/.R, _L/_R, .l/.r, _l/_r, Left/Right); None = centre."""
    for a, b in MIRROR_SUFFIXES:
        if name.endswith(a):
            return name[: -len(a)] + b
        if name.endswith(b):
            return name[: -len(b)] + a
    return None


@operation(
    name="rig.weights_mirror", category="rigging",
    summary="Mirror skin weights across the object's local X=0 plane: copy one side to the other with left/right "
            "group names swapped (.L/.R, _L/_R, _l/_r ...) and symmetrize the centre line.",
    params={"object": OBJ_REF, "armature": ARMATURE,
            "source_side": {"type": "string", "enum": ["+x", "-x"], "default": "+x",
                            "description": "Side (object-space X sign) whose weights are copied to the other side."},
            "max_distance": {"type": "number", "exclusiveMinimum": 0, "default": 0.001,
                             "description": "Metres (object space). A target vertex is matched to the nearest "
                                            "source vertex of its mirrored position only within this distance; "
                                            "others are left unchanged and reported as unmatched."},
            "center_tolerance": {"type": "number", "minimum": 0, "default": 1e-5,
                                 "description": "|x| up to this value counts as the centre line."},
            "select": dict(SELECT, description="Restrict the vertices that are WRITTEN (target side and centre). "
                                               + G.SELECTOR["description"]),
            "normalize": NORMALIZE, "max_influences": MAX_INF},
    required=["object"], side_effects="modifies vertex group weights on the target side and the centre line",
    limitations="Nearest-vertex mapping on the base mesh in object space, axis X only (no topology mirror): the "
                "mesh must be geometrically symmetric within max_distance where it is mirrored. Group pairs by "
                "suffix .L/.R, _L/_R, .l/.r, _l/_r, Left/Right; groups without such a suffix are centre groups "
                "and are copied to themselves. A missing counterpart group is created when the armature has "
                "that deform bone, otherwise the operation fails (no_mirror_group). Centre vertices get the "
                "average of their own weights and their left/right-swapped weights.",
    examples=[{"object": "Body", "source_side": "+x"}])
def weights_mirror(ctx, p):
    obj, arm, deform = _target(ctx, p)
    names = _columns(obj, deform)
    if not names:
        raise OperationError(f"'{obj.name}' has no skin weight groups to mirror", "no_weights")
    created = []
    for n in list(names):
        m = mirror_name(n)
        if m is not None and m not in names:
            if obj.vertex_groups.get(m) is not None or (deform is not None and m not in deform):
                raise OperationError(f"group '{n}' has no usable mirror counterpart '{m}' (not a deform bone "
                                     "of the armature)", "no_mirror_group")
            obj.vertex_groups.new(name=m)
            created.append(m)
    names = _columns(obj, deform)
    perm = np.array([names.index(mirror_name(n) or n) for n in names], dtype=np.int64)
    co = _object_co(obj)
    ctol = float(p["center_tolerance"])
    sign = 1.0 if p["source_side"] == "+x" else -1.0
    sx = co[:, 0] * sign
    src = np.nonzero(sx > ctol)[0]
    writable = np.zeros(len(co), dtype=bool)
    writable[_selected(obj, p["select"])] = True
    tgt = np.nonzero((sx < -ctol) & writable)[0]
    center = np.nonzero((np.abs(sx) <= ctol) & writable)[0]
    w0 = _read(obj, names)
    w = w0.copy()
    matched_t, matched_s, unmatched = [], [], []
    if len(tgt) and len(src):
        kd = KDTree(len(src))
        for i, vi in enumerate(src.tolist()):
            kd.insert(co[vi], i)
        kd.balance()
        for vi in tgt.tolist():
            _, i, dist = kd.find((-co[vi, 0], co[vi, 1], co[vi, 2]))
            if dist <= p["max_distance"]:
                matched_t.append(vi)
                matched_s.append(int(src[i]))
            else:
                unmatched.append(vi)
    else:
        unmatched = tgt.tolist()
    if not matched_t and not len(center):
        raise OperationError("no vertex could be mirrored: the mesh has no symmetric counterpart vertices "
                             f"within max_distance={p['max_distance']} of the X=0 plane mirror", "no_symmetry",
                             {"source_vertices": int(len(src)), "target_vertices": int(len(tgt))})
    mt = np.array(matched_t, dtype=np.int64)
    if len(mt):
        row = np.zeros((len(mt), len(names)))
        row[:, perm] = w0[np.array(matched_s, dtype=np.int64)]
        w[mt] = row
    if len(center):
        sw = np.zeros((len(center), len(names)))
        sw[:, perm] = w0[center]
        w[center] = 0.5 * (w0[center] + sw)
    edited = np.concatenate([mt, center]).astype(np.int64)
    _finalize(w, edited, p["max_influences"], p["normalize"])
    changed = _write(obj, names, w0, w)
    if unmatched:
        ctx.warn(f"{len(unmatched)} target-side vertices have no mirrored source vertex within "
                 f"{p['max_distance']} m and were left unchanged")
    pairs = sorted({tuple(sorted((n, mirror_name(n)))) for n in names if mirror_name(n)})
    return _result(ctx, obj, deform, p["max_influences"], {
        "source_side": p["source_side"], "mapping": "nearest_vertex", "vertices_mirrored": int(len(mt)),
        "center_vertices": int(len(center)), "unmatched_vertices": len(unmatched),
        "unmatched_sample": unmatched[:20], "vertices_changed": changed,
        "group_pairs": [list(x) for x in pairs], "groups_created": created})


# --------------------------------------------------------------------------- transfer
@operation(
    name="rig.weights_transfer", category="rigging",
    summary="Transfer skin weights from a source mesh to a target mesh: each target vertex takes the weights "
            "interpolated on the nearest source face (e.g. body -> clothing shell, old mesh -> retopo).",
    params={"object": {**OBJ_REF, "description": "Target mesh (managed)."},
            "source": {**OBJ_REF, "description": "Mesh to read weights from (not modified; may be unmanaged)."},
            "groups": {"type": "array", "items": NAME, "minItems": 1, "maxItems": 512,
                       "description": "Source groups to transfer. Default: all deform groups of the source."},
            "select": SELECT,
            "max_distance": {"type": "number", "exclusiveMinimum": 0,
                             "description": "Metres (world). Target vertices farther from the source surface are "
                                            "left unchanged and reported. Default: no limit."},
            "bind": {"type": "boolean", "default": True,
                     "description": "When the target has no armature yet: add an Armature modifier for the "
                                    "source's armature and parent the target to it (world transform kept)."},
            "normalize": NORMALIZE, "max_influences": MAX_INF},
    required=["object", "source"],
    side_effects="creates missing vertex groups on the target, replaces the weights of the selected vertices; "
                 "bind=true may add an Armature modifier and parent the target",
    limitations="Base meshes in their rest shape, world space (modifiers and pose are not evaluated); own "
                "BVH nearest-surface lookup + barycentric interpolation on the source triangles, no Data "
                "Transfer modifier. Without 'groups' ALL deform weights of the edited target vertices are "
                "replaced; with 'groups' only those groups are replaced and the vertex's other deform "
                "groups are scaled to fill the remainder (a vertex with no other influence gets the "
                "transferred groups scaled up to sum 1). The nearest surface is purely geometric: where two source parts are close "
                "(fingers, inner thighs) weights can come from the wrong part - check with rig.deformation_test.",
    examples=[{"object": "Jacket", "source": "Body"}])
def weights_transfer(ctx, p):
    src = ctx.resolve(p["source"], expect_type="MESH")
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    if src == obj or src.data == obj.data:
        raise OperationError("source and target are the same mesh", "invalid_params")
    if bpy.context.mode != "OBJECT":
        raise OperationError("this operation requires Object Mode", "wrong_mode")
    if len(obj.data.vertices) == 0 or len(src.data.polygons) == 0:
        raise OperationError("target has no vertices or source has no faces", "empty_mesh")
    s_arm = R._find_armature(ctx, src)
    s_deform = R._deform_names(s_arm)
    s_names = _columns(src, s_deform)
    if p.get("groups"):
        missing = [n for n in p["groups"] if n not in s_names]
        if missing:
            raise OperationError(f"source groups not found among its deform groups: {missing}", "not_found",
                                 {"groups": s_names[:64]})
        s_names = [n for n in s_names if n in set(p["groups"])]
    if not s_names:
        raise OperationError(f"source '{src.name}' has no skin weight groups", "no_weights")
    sel = _selected(obj, p["select"])
    arm = R._find_armature(ctx, obj)
    bound = False
    if arm is None and s_arm is not None and p["bind"]:
        R._ensure_armature_modifier(obj, s_arm)
        R._parent_keep_world(obj, s_arm)
        arm, bound = s_arm, True
    deform = R._deform_names(arm)
    created = []
    for n in s_names:
        if obj.vertex_groups.get(n) is None:
            obj.vertex_groups.new(name=n)
            created.append(n)
    names = _columns(obj, deform)
    extra_cols = [n for n in s_names if n not in names]      # source groups that are not deform bones of the target rig
    if extra_cols:
        ctx.warn(f"transferred groups {extra_cols[:8]} are not deform bones of the target's armature")
        names += extra_cols
    ws = _read(src, s_names)
    sco = _world_co(src)
    sme = src.data
    sme.calc_loop_triangles()
    tris = np.empty(len(sme.loop_triangles) * 3, dtype=np.int32)
    sme.loop_triangles.foreach_get("vertices", tris)
    tris = tris.reshape(-1, 3)
    pts = [Vector(c) for c in sco.tolist()]
    tree = BVHTree.FromPolygons(pts, [tuple(t) for t in tris.tolist()], all_triangles=True)
    tco = _world_co(obj)
    w0 = _read(obj, names)
    w = w0.copy()
    tcols = np.array([names.index(n) for n in s_names], dtype=np.int64)
    clear = tcols if p.get("groups") else np.arange(len(names))
    limit = p.get("max_distance")
    done, far, dmax = [], [], 0.0
    for k, vi in enumerate(sel.tolist()):
        if k % 4096 == 0:
            ctx.check_cancel()
        loc, _, ti, dist = tree.find_nearest(Vector(tco[vi]))
        if loc is None or (limit is not None and dist > limit):
            far.append(vi)
            continue
        a, b, c = (int(x) for x in tris[ti])
        bw = poly_3d_calc([pts[a], pts[b], pts[c]], loc)
        w[vi, clear] = 0.0
        w[vi, tcols] = bw[0] * ws[a] + bw[1] * ws[b] + bw[2] * ws[c]
        dmax = max(dmax, dist)
        done.append(vi)
    if not done:
        raise OperationError("no target vertex is within max_distance of the source surface", "out_of_range",
                             {"vertices_selected": int(len(sel))})
    _finalize(w, np.array(done, dtype=np.int64), p["max_influences"], p["normalize"],
              keep=tcols if p.get("groups") else None)
    changed = _write(obj, names, w0, w)
    if far:
        ctx.warn(f"{len(far)} selected vertices are farther than max_distance from the source and were left unchanged")
    return _result(ctx, obj, deform, p["max_influences"], {
        "source": src.name, "armature": arm.name if arm else None, "bound": bound, "method": "nearest_face_interpolated",
        "groups": s_names, "groups_created": created, "vertices_selected": int(len(sel)),
        "vertices_transferred": len(done), "vertices_out_of_range": len(far), "out_of_range_sample": far[:20],
        "vertices_changed": changed, "max_distance_used": round(dmax, 6)})
