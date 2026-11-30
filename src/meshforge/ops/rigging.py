# SPDX-License-Identifier: GPL-3.0-or-later
"""Rigging operations: armatures, rigid/automatic binding, IK, limits, poses, weight QA,
deformation tests. Angles are radians; bone coordinates are in armature local space.

Weight editing (rig.weights_set / smooth / mirror / transfer) lives in ops/weights.py.
rig.deformation_test stores its result as a record file (see deformation_record_path); quality.validate
ingests it while the skin fingerprint (mesh, weights, rig rest pose) is unchanged, otherwise it re-runs."""
from __future__ import annotations

import collections
import contextlib
import hashlib
import json
import math
import os
import time

import bmesh
import bpy
import numpy as np
from mathutils import Euler, Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

from ..core import ids, paths
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF, VEC3

QUAT = {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
        "description": "Quaternion (w, x, y, z)."}
BONE_POSE = {
    "type": "object", "additionalProperties": False, "required": ["bone"],
    "properties": {
        "bone": NAME,
        "rotation_euler": {**VEC3, "description": "Local XYZ euler rotation in radians."},
        "rotation_quaternion": QUAT,
        "location": {**VEC3, "description": "Local pose translation in metres (bone space)."},
    },
}
LIMIT_CON = "MF_LimitRotation"
IK_CON = "MF_IK"


# --------------------------------------------------------------------------- helpers
def _window():
    wm = bpy.context.window_manager
    return bpy.context.window or (wm.windows[0] if wm.windows else None)


@contextlib.contextmanager
def _armature_edit(arm):
    """Enter armature edit mode (works in background); restores active object and mode."""
    if bpy.context.mode != "OBJECT":
        raise OperationError("this operation requires Object Mode", "wrong_mode")
    vl = bpy.context.view_layer
    if arm.name not in vl.objects:
        raise OperationError(f"armature '{arm.name}' is not in the active view layer", "not_in_view_layer")
    prev = vl.objects.active
    vl.objects.active = arm
    win = _window()
    with contextlib.ExitStack() as stack:
        if bpy.context.window is None and win is not None:
            stack.enter_context(bpy.context.temp_override(window=win))
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            if arm.mode != "EDIT":
                raise OperationError("could not enter armature edit mode", "mode_switch_failed")
            yield arm.data.edit_bones
        finally:
            if arm.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
            vl.objects.active = prev


def _pose_bone(arm, name):
    pb = arm.pose.bones.get(name)
    if pb is None:
        raise OperationError(f"bone '{name}' not found in armature '{arm.name}'", "not_found",
                             {"bones": [b.name for b in arm.pose.bones][:64]})
    return pb


def _find_armature(ctx, obj, ref=None):
    if ref:
        return ctx.resolve(ref, expect_type="ARMATURE")
    for m in obj.modifiers:
        if m.type == "ARMATURE" and m.object is not None:
            return m.object
    par = obj.parent
    while par is not None:
        if par.type == "ARMATURE":
            return par
        par = par.parent
    return None


def _euler_limits(pb):
    """Per-axis (lo, hi) or None from the bone's active local-space XYZ LIMIT_ROTATION constraints."""
    lim = [None, None, None]
    for con in pb.constraints:
        if (con.type != "LIMIT_ROTATION" or con.mute or con.influence < 1.0 or con.owner_space != "LOCAL"
                or getattr(con, "euler_order", "XYZ") not in ("AUTO", "XYZ")):
            continue
        for i, ax in enumerate("xyz"):
            if getattr(con, f"use_limit_{ax}"):
                lo, hi = getattr(con, f"min_{ax}"), getattr(con, f"max_{ax}")
                if lim[i] is not None:
                    lo, hi = max(lo, lim[i][0]), min(hi, lim[i][1])
                lim[i] = (lo, hi)
    return lim


def _set_rotation(pb, spec):
    """Set the bone rotation. Returns {"requested", "channel", "clamped"} (None when spec has no rotation).

    XYZ-euler bones with rotation limits get the *requested angle* clamped per axis before it is written:
    the LIMIT_ROTATION constraint only sees the rotation matrix, where 3.5 rad is indistinguishable from
    3.5 - 2*pi, so an out-of-range request would otherwise wrap to the other side instead of stopping at
    the limit.
    """
    if "rotation_euler" in spec and "rotation_quaternion" in spec:
        raise OperationError(f"bone '{pb.name}': give rotation_euler or rotation_quaternion, not both",
                             "invalid_params")
    if "rotation_euler" in spec:
        e = [float(v) for v in spec["rotation_euler"]]
        if pb.rotation_mode == "XYZ":
            out, clamped = list(e), False
            for i, lim in enumerate(_euler_limits(pb)):
                if lim is not None and lim[0] <= lim[1]:
                    c = min(max(e[i], lim[0]), lim[1])
                    clamped = clamped or abs(c - e[i]) > 1e-9
                    out[i] = c
            pb.rotation_euler = out
            return {"requested": e, "channel": out, "clamped": clamped}
        q = Euler(e, "XYZ").to_quaternion()
    elif "rotation_quaternion" in spec:
        q = Quaternion(spec["rotation_quaternion"])
        if q.magnitude < 1e-9:
            raise OperationError(f"bone '{pb.name}': zero quaternion", "invalid_params")
        q.normalize()
    else:
        return None
    requested = spec["rotation_euler"] if "rotation_euler" in spec else list(q.to_euler("XYZ"))
    requested = [float(v) for v in requested]
    if pb.rotation_mode == "XYZ":      # quaternion input on a euler bone: same limit clamp as above
        return _set_rotation(pb, {"rotation_euler": requested})
    if pb.rotation_mode == "QUATERNION":
        pb.rotation_quaternion = q
    elif pb.rotation_mode == "AXIS_ANGLE":
        axis, ang = q.to_axis_angle()
        pb.rotation_axis_angle = (ang, axis.x, axis.y, axis.z)
    else:
        pb.rotation_euler = q.to_euler(pb.rotation_mode)
    return {"requested": requested, "channel": None, "clamped": False}


def _reset_pose(arm):
    for pb in arm.pose.bones:
        pb.matrix_basis = Matrix.Identity(4)


def _apply_pose(arm, specs, reset=False):
    """Apply pose specs; returns {bone name: rotation info from _set_rotation} for bones given a rotation."""
    if reset:
        _reset_pose(arm)
    info = {}
    for s in specs:
        pb = _pose_bone(arm, s["bone"])
        rot = _set_rotation(pb, s)
        if rot is not None:
            info[pb.name] = rot
        if "location" in s:
            if pb.bone.use_connect and pb.bone.parent is not None and any(abs(v) > 0 for v in s["location"]):
                raise OperationError(f"bone '{pb.name}' is connected to its parent; pose location has no "
                                     "effect (create it with connected=false)", "invalid_params")
            pb.location = s["location"]
    return info


def _evaluated_bones(arm, names=None) -> list:
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ae = arm.evaluated_get(dg)
    mw = ae.matrix_world
    out = []
    for pb in ae.pose.bones:
        if names is not None and pb.name not in names:
            continue
        loc = ae.convert_space(pose_bone=pb, matrix=pb.matrix, from_space="POSE", to_space="LOCAL")
        out.append({"bone": pb.name,
                    "head_world": [round(v, 6) for v in mw @ pb.head],
                    "tail_world": [round(v, 6) for v in mw @ pb.tail],
                    "effective_rotation_euler": [round(v, 6) for v in loc.to_euler("XYZ")],
                    "effective_location": [round(v, 6) for v in loc.to_translation()]})
    return out


def _bone_parent_matrix(arm, pb) -> Matrix:
    return arm.matrix_world @ pb.matrix @ Matrix.Translation((0.0, pb.bone.length, 0.0))


def _parent_keep_world(obj, arm, bone=None):
    bpy.context.view_layer.update()
    mw = obj.matrix_world.copy()
    obj.parent = arm
    if bone:
        obj.parent_type = "BONE"
        obj.parent_bone = bone
        pm = _bone_parent_matrix(arm, arm.pose.bones[bone])
    else:
        obj.parent_type = "OBJECT"
        pm = arm.matrix_world.copy()
    obj.matrix_parent_inverse = pm.inverted() @ mw @ obj.matrix_basis.inverted()


def _ensure_armature_modifier(obj, arm):
    for m in obj.modifiers:
        if m.type == "ARMATURE" and m.object == arm:
            return m
    m = obj.modifiers.new("Armature", "ARMATURE")
    m.object = arm
    return m


def _deform_names(arm):
    return {b.name for b in arm.data.bones if b.use_deform} if arm is not None else None


# --------------------------------------------------------------------------- armature
def _bone_report(arm, world: Matrix) -> list:
    """Per-bone rest data. x/y/z_axis: the bone's local axes as unit vectors in world space (y = head->tail);
    a pose rotation about local X turns the bone around x_axis, etc."""
    rot = world.to_3x3()
    out = []
    for b in arm.data.bones:
        pb = arm.pose.bones[b.name]
        m = rot @ b.matrix_local.to_3x3()
        ax = [[round(v, 6) for v in m.col[i].normalized()] for i in range(3)]
        lim = _euler_limits(pb)
        out.append({"name": b.name, "parent": b.parent.name if b.parent else None,
                    "length": round(b.length, 6), "connected": b.use_connect, "deform": b.use_deform,
                    "head": [round(v, 6) for v in b.head_local], "tail": [round(v, 6) for v in b.tail_local],
                    "head_world": [round(v, 6) for v in world @ b.head_local],
                    "tail_world": [round(v, 6) for v in world @ b.tail_local],
                    "x_axis": ax[0], "y_axis": ax[1], "z_axis": ax[2], "rotation_mode": pb.rotation_mode,
                    "limits": {a: ([round(l[0], 6), round(l[1], 6)] if l else None) for a, l in zip("xyz", lim)}})
    return out


@operation(
    name="rig.armature_create", category="rigging",
    summary="Create an armature object from a list of bones (head/tail/parent/roll/connected/deform).",
    params={
        "name": {**NAME, "default": "Armature"},
        "bones": {"type": "array", "minItems": 1, "maxItems": 512, "items": {
            "type": "object", "additionalProperties": False, "required": ["name", "head", "tail"],
            "properties": {
                "name": NAME, "head": VEC3, "tail": VEC3,
                "parent": {**NAME, "description": "Name of another bone in this list."},
                "roll": {"type": "number", "default": 0.0, "description": "Roll in radians."},
                "connected": {"type": "boolean", "default": False,
                              "description": "Snap head to the parent's tail (use_connect)."},
                "deform": {"type": "boolean", "default": True},
            }}},
        "location": {**VEC3, "default": [0, 0, 0], "description": "World location of the armature object."},
        "rotation_mode": {"type": "string", "enum": ["XYZ", "QUATERNION"], "default": "XYZ",
                          "description": "Pose bone rotation mode (XYZ euler suits mechanical joints and limits)."},
    },
    required=["bones"], side_effects="creates an armature object in the MESHFORGE collection",
    limitations="Bone head/tail are armature-local. Bones shorter than 1e-5 m are rejected. The result lists "
                "each bone's rest-pose local axes in world space (x_axis, y_axis = bone direction, z_axis) and "
                "rotation_mode, so rig.limits axes can be chosen without probing. Creates a new "
                "armature only (no editing of existing armatures).",
    examples=[{"name": "ArmRig", "bones": [
        {"name": "base", "head": [0, 0, 0], "tail": [0, 0, 0.5]},
        {"name": "upper", "head": [0, 0, 0.5], "tail": [0, 0, 1.2], "parent": "base", "connected": True}]}])
def armature_create(ctx, p):
    specs = p["bones"]
    names = [b["name"] for b in specs]
    if len(set(names)) != len(names):
        dup = sorted({n for n in names if names.count(n) > 1})
        raise OperationError(f"duplicate bone names: {dup}", "invalid_params")
    by = {b["name"]: b for b in specs}
    for b in specs:
        par = b.get("parent")
        if par is not None and par not in by:
            raise OperationError(f"bone '{b['name']}': parent '{par}' is not in the bone list", "invalid_params")
        if (Vector(b["tail"]) - Vector(b["head"])).length < 1e-5:
            raise OperationError(f"bone '{b['name']}' has zero length", "invalid_params")
    for b in specs:  # cycle detection
        seen = {b["name"]}
        cur = b.get("parent")
        while cur is not None:
            if cur in seen:
                raise OperationError(f"bone parent cycle involving '{cur}'", "parent_cycle")
            seen.add(cur)
            cur = by[cur].get("parent")
    data = bpy.data.armatures.new(p["name"])
    arm = ctx.new_object(p["name"], data)
    arm.location = p["location"]
    with _armature_edit(arm) as ebs:
        created = {}
        for b in specs:
            eb = ebs.new(b["name"])
            eb.head, eb.tail, eb.roll = b["head"], b["tail"], b["roll"]
            eb.use_deform = b["deform"]
            created[b["name"]] = eb
        for b in specs:
            if b.get("parent"):
                eb = created[b["name"]]
                eb.parent = created[b["parent"]]
                eb.use_connect = b["connected"]
    if len(data.bones) != len(specs):
        raise OperationError("armature creation produced an unexpected bone count", "armature_failed")
    for pb in arm.pose.bones:
        pb.rotation_mode = p["rotation_mode"]
    ids.bump(arm)
    # matrix_world is not evaluated yet for a brand-new object: its basis matrix is its world matrix (no parent)
    return {"objects": [ctx.describe(arm)], "bones": _bone_report(arm, arm.matrix_basis)}


@operation(
    name="rig.inspect", category="rigging", mutates=False,
    summary="List an armature's bones: hierarchy, rest head/tail, world-space local axes, rotation mode, limits.",
    params={"armature": OBJ_REF},
    required=["armature"], side_effects="none",
    limitations="Axes are the REST-pose bone axes in world space (y_axis = bone direction head->tail); the "
                "current pose is not applied. Limits are only the active local-space XYZ Limit Rotation constraints.",
    examples=[{"armature": "ArmRig"}])
def rig_inspect(ctx, p):
    arm = ctx.resolve(p["armature"], expect_type="ARMATURE")
    return {"armature": arm.name, "bones": _bone_report(arm, arm.matrix_world)}


# --------------------------------------------------------------------------- binding
@operation(
    name="rig.bind_rigid", category="rigging",
    summary="Rigid (mechanical) binding: parent each part to a bone, or give each part 100% weight to one bone.",
    params={
        "armature": OBJ_REF,
        "parts": {"type": "array", "minItems": 1, "items": {
            "type": "object", "additionalProperties": False, "required": ["object", "bone"],
            "properties": {"object": OBJ_REF, "bone": NAME}}},
        "mode": {"type": "string", "enum": ["bone_parent", "vertex_groups"], "default": "bone_parent",
                 "description": "bone_parent: object parented to the bone (no skinning). vertex_groups: "
                                "armature modifier + one group with weight 1.0 per part."},
        "join_as": {**NAME, "description": "vertex_groups mode only: build one joined skinned mesh with this "
                                           "name from the parts (parts themselves are left untouched)."},
    },
    required=["armature", "parts"], side_effects="re-parents parts / adds vertex groups and armature modifiers",
    limitations="World transforms of parts are preserved. join_as uses base meshes (modifiers are not applied) "
                "and does not fix normals of negatively scaled parts.",
    examples=[{"armature": "ArmRig", "parts": [{"object": "Base", "bone": "base"}]}])
def bind_rigid(ctx, p):
    arm = ctx.resolve(p["armature"], expect_type="ARMATURE", managed=True)
    pairs = []
    for part in p["parts"]:
        o = ctx.resolve(part["object"], expect_type="MESH", managed=True)
        _pose_bone(arm, part["bone"])
        pairs.append((o, part["bone"]))
    if len({o.name for o, _ in pairs}) != len(pairs):
        raise OperationError("an object is listed more than once in 'parts'", "invalid_params")
    if p.get("join_as") and p["mode"] != "vertex_groups":
        raise OperationError("join_as requires mode='vertex_groups'", "invalid_params")
    out = []
    if p["mode"] == "bone_parent":
        for o, bone in pairs:
            _parent_keep_world(o, arm, bone)
            ids.bump(o)
            out.append(o)
    elif p.get("join_as"):
        bpy.context.view_layer.update()
        bm = bmesh.new()
        dl = bm.verts.layers.deform.verify()
        me = bpy.data.meshes.new(p["join_as"])
        groups, mats = [], []
        for o, bone in pairs:
            if bone not in groups:
                groups.append(bone)
            gi = groups.index(bone)
            nv, nf = len(bm.verts), len(bm.faces)
            bm.from_mesh(o.data)
            bm.verts.ensure_lookup_table()
            bm.faces.ensure_lookup_table()
            mw = o.matrix_world
            for v in bm.verts[nv:]:
                v.co = mw @ v.co
                v[dl].clear()
                v[dl][gi] = 1.0
            src = list(o.data.materials)
            for f in bm.faces[nf:]:
                m = src[f.material_index] if f.material_index < len(src) else None
                if m not in mats:
                    mats.append(m)
                f.material_index = mats.index(m)
        bm.normal_update()
        bm.to_mesh(me)
        bm.free()
        for m in mats:
            me.materials.append(m)
        j = ctx.new_object(p["join_as"], me)
        for g in groups:
            j.vertex_groups.new(name=g)
        _ensure_armature_modifier(j, arm)
        _parent_keep_world(j, arm)
        out.append(j)
    else:
        deform = _deform_names(arm)
        for o, bone in pairs:
            for vg in [g for g in o.vertex_groups if g.name in deform]:
                o.vertex_groups.remove(vg)
            vg = o.vertex_groups.new(name=bone)
            vg.add(list(range(len(o.data.vertices))), 1.0, "REPLACE")
            _ensure_armature_modifier(o, arm)
            _parent_keep_world(o, arm)
            ids.bump(o)
            out.append(o)
    ids.bump(arm)
    return {"objects": [ctx.describe(o) for o in out], "mode": p["mode"],
            "bindings": [{"object": o.name, "bone": b} for o, b in pairs]}


@operation(
    name="rig.bind_auto", category="rigging",
    summary="Bind a mesh to an armature with automatic (bone heat) or envelope weights, then normalize.",
    params={"object": OBJ_REF, "armature": OBJ_REF,
            "method": {"type": "string", "enum": ["auto", "envelope"], "default": "auto"},
            "max_influences": {"type": "integer", "minimum": 0, "maximum": 16, "default": 4,
                               "description": "Limit of bone influences per vertex after binding (0 = no limit)."}},
    required=["object", "armature"], side_effects="adds vertex groups, armature modifier, parents mesh to armature",
    limitations="Uses Blender's bone-heat solver (bpy.ops.object.parent_set); it fails on meshes with "
                "disconnected/non-manifold parts or bones outside the mesh — then the operation fails with "
                "code 'auto_weights_failed' and nothing is changed. Existing deform groups are replaced.",
    examples=[{"object": "Tube", "armature": "TubeRig"}])
def bind_auto(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    arm = ctx.resolve(p["armature"], expect_type="ARMATURE", managed=True)
    if bpy.context.mode != "OBJECT":
        raise OperationError("this operation requires Object Mode", "wrong_mode")
    vl = bpy.context.view_layer
    for o in (obj, arm):
        if o.name not in vl.objects:
            raise OperationError(f"'{o.name}' is not in the active view layer", "not_in_view_layer")
    deform = _deform_names(arm)
    if not deform:
        raise OperationError("armature has no deform bones", "no_deform_bones")
    for vg in [g for g in obj.vertex_groups if g.name in deform]:
        obj.vertex_groups.remove(vg)
    for m in [m for m in obj.modifiers if m.type == "ARMATURE" and m.object == arm]:
        obj.modifiers.remove(m)
    win = _window()
    kw = dict(active_object=arm, object=arm, selected_objects=[obj, arm],
              selected_editable_objects=[obj, arm])
    if win is not None:
        kw["window"] = win
    ptype = "ARMATURE_AUTO" if p["method"] == "auto" else "ARMATURE_ENVELOPE"
    try:
        with bpy.context.temp_override(**kw):
            res = bpy.ops.object.parent_set(type=ptype, keep_transform=True)
    except RuntimeError as e:
        raise OperationError(f"automatic weights unavailable: {e}", "auto_weights_failed")
    if "FINISHED" not in res:
        raise OperationError(f"automatic weights returned {res}", "auto_weights_failed")
    names = {g.index: g.name for g in obj.vertex_groups}
    weighted = sum(1 for v in obj.data.vertices
                   if any(names.get(g.group) in deform and g.weight > 0 for g in v.groups))
    if weighted == 0:
        raise OperationError("bone heat weighting failed: no vertex received a weight "
                             "(check that bones are inside a connected, manifold mesh)", "auto_weights_failed")
    stats = _normalize(obj, deform, p["max_influences"])
    ids.bump(obj)
    ids.bump(arm)
    rep = _weights_report(obj, deform, 4 if p["max_influences"] == 0 else p["max_influences"], 1e-4)
    return {"objects": [ctx.describe(obj)], "method": p["method"], "normalize": stats, "weights": rep}


# --------------------------------------------------------------------------- IK / limits / pose
@operation(
    name="rig.ik", category="rigging",
    summary="Add an IK constraint to a bone with a target (and optional pole) empty or existing object.",
    params={"armature": OBJ_REF, "bone": NAME,
            "chain_length": {"type": "integer", "minimum": 0, "maximum": 255, "default": 2,
                             "description": "Number of bones in the chain (0 = up to the root)."},
            "target": {**VEC3, "description": "World position; an empty is created there."},
            "target_object": {**OBJ_REF, "description": "Use this existing object as target instead."},
            "pole": {**VEC3, "description": "World position of a pole empty to create."},
            "pole_angle": {"type": "number", "default": 0.0},
            "iterations": {"type": "integer", "minimum": 1, "maximum": 5000, "default": 500},
            "use_tail": {"type": "boolean", "default": True, "description": "Effector is the bone tail."}},
    required=["armature", "bone"], side_effects="adds an IK constraint; may create target/pole empties",
    limitations="Standard (iTaSC-free) Blender IK solver; reachability is not guaranteed — check "
                "'distance_to_target' in the result. Replaces a previous MESH FORGE IK constraint on the bone.",
    examples=[{"armature": "ArmRig", "bone": "fore", "chain_length": 2, "target": [0.8, 0, 1.0]}])
def rig_ik(ctx, p):
    arm = ctx.resolve(p["armature"], expect_type="ARMATURE", managed=True)
    pb = _pose_bone(arm, p["bone"])
    if ("target" in p) == ("target_object" in p):
        raise OperationError("give exactly one of 'target' (position) or 'target_object'", "invalid_params")
    created = []
    if "target" in p:
        tgt = ctx.new_object(f"{arm.name}_{pb.name}_IK", None)
        tgt.empty_display_size = 0.1
        tgt.location = p["target"]
        created.append(tgt)
    else:
        tgt = ctx.resolve(p["target_object"])
    old = pb.constraints.get(IK_CON)
    if old is not None:
        pb.constraints.remove(old)
    con = pb.constraints.new("IK")
    con.name = IK_CON
    con.target = tgt
    con.chain_count = p["chain_length"]
    con.iterations = p["iterations"]
    con.use_tail = p["use_tail"]
    if "pole" in p:
        pole = ctx.new_object(f"{arm.name}_{pb.name}_pole", None)
        pole.empty_display_size = 0.1
        pole.location = p["pole"]
        con.pole_target = pole
        con.pole_angle = p["pole_angle"]
        created.append(pole)
    ids.bump(arm)
    info = _evaluated_bones(arm, {pb.name})[0]
    eff = Vector(info["tail_world"] if p["use_tail"] else info["head_world"])
    dist = (eff - tgt.matrix_world.translation).length
    return {"objects": [ctx.describe(arm)] + [ctx.describe(o) for o in created],
            "constraint": con.name, "target": tgt.name, "effector_world": [round(v, 6) for v in eff],
            "distance_to_target": round(dist, 6)}


@operation(
    name="rig.limits", category="rigging",
    summary="Set per-bone rotation limits (LIMIT_ROTATION constraint in local space + matching IK limits).",
    params={"armature": OBJ_REF,
            "limits": {"type": "array", "minItems": 1, "items": {
                "type": "object", "additionalProperties": False, "required": ["bone", "min", "max"],
                "properties": {"bone": NAME,
                               "min": {**VEC3, "description": "Minimum local XYZ euler angles (radians)."},
                               "max": {**VEC3, "description": "Maximum local XYZ euler angles (radians)."}}}}},
    required=["armature", "limits"], side_effects="adds/replaces constraints; sets pose bone IK limits",
    limitations="Limits are XYZ euler; bones in quaternion/axis-angle mode are switched to XYZ euler. "
                "IK limits are clamped to Blender's range (min in [-pi,0], max in [0,pi]); an axis with "
                "min=max=0 is locked for IK.",
    examples=[{"armature": "ArmRig", "limits": [{"bone": "upper", "min": [-1.57, 0, 0], "max": [1.57, 0, 0]}]}])
def rig_limits(ctx, p):
    arm = ctx.resolve(p["armature"], expect_type="ARMATURE", managed=True)
    todo = []
    for lim in p["limits"]:
        pb = _pose_bone(arm, lim["bone"])
        if any(a > b for a, b in zip(lim["min"], lim["max"])):
            raise OperationError(f"bone '{pb.name}': min must be <= max on every axis", "invalid_params")
        todo.append((pb, lim))
    out = []
    for pb, lim in todo:
        if pb.rotation_mode != "XYZ":
            ctx.warn(f"bone '{pb.name}': rotation mode {pb.rotation_mode} switched to XYZ for limits")
            pb.rotation_mode = "XYZ"
        old = pb.constraints.get(LIMIT_CON)
        if old is not None:
            pb.constraints.remove(old)
        con = pb.constraints.new("LIMIT_ROTATION")
        con.name = LIMIT_CON
        con.owner_space = "LOCAL"
        if hasattr(con, "euler_order"):
            con.euler_order = "XYZ"
        for i, ax in enumerate("xyz"):
            lo, hi = float(lim["min"][i]), float(lim["max"][i])
            setattr(con, f"use_limit_{ax}", True)
            setattr(con, f"min_{ax}", lo)
            setattr(con, f"max_{ax}", hi)
            setattr(pb, f"use_ik_limit_{ax}", True)
            setattr(pb, f"ik_min_{ax}", max(-math.pi, min(0.0, lo)))
            setattr(pb, f"ik_max_{ax}", min(math.pi, max(0.0, hi)))
            setattr(pb, f"lock_ik_{ax}", lo == 0.0 and hi == 0.0)
        out.append({"bone": pb.name, "min": list(lim["min"]), "max": list(lim["max"]),
                    "constraint": con.name})
    ids.bump(arm)
    return {"objects": [ctx.describe(arm)], "limits": out}


@operation(
    name="rig.pose", category="rigging",
    summary="Set pose bone rotations/locations; returns evaluated (constraint-clamped) bone transforms.",
    params={"armature": OBJ_REF,
            "bones": {"type": "array", "items": BONE_POSE, "default": []},
            "reset": {"type": "boolean", "default": False,
                      "description": "Reset every pose bone to rest before applying."}},
    required=["armature"], side_effects="changes the armature pose",
    limitations="rotation_euler is XYZ order; for bones in another rotation mode it is converted. Returned "
                "effective values come from the evaluated pose (after constraints such as limits and IK). "
                "On XYZ-euler bones with rotation limits (rig.limits) an out-of-range euler is clamped per axis "
                "to the limit before it is written (never wrapped by 2*pi); each bone reports requested / "
                "applied (evaluated with constraints) / clamped. 'clamped' only reflects rotation limits, not "
                "IK or other constraints (compare requested and applied for those).",
    examples=[{"armature": "ArmRig", "bones": [{"bone": "upper", "rotation_euler": [0.6, 0, 0]}]}])
def rig_pose(ctx, p):
    arm = ctx.resolve(p["armature"], expect_type="ARMATURE", managed=True)
    info = _apply_pose(arm, p["bones"], p["reset"])
    ids.bump(arm)
    bones = _evaluated_bones(arm)
    bpy.context.view_layer.update()
    ae = arm.evaluated_get(bpy.context.evaluated_depsgraph_get())
    for b in bones:
        rot = info.get(b["bone"])
        if rot is None:
            b.update({"requested": None, "applied": b["effective_rotation_euler"], "clamped": False})
            continue
        pb = ae.pose.bones[b["bone"]]
        loc = ae.convert_space(pose_bone=pb, matrix=pb.matrix, from_space="POSE", to_space="LOCAL")
        # same evaluated rotation as effective_rotation_euler, but expressed on the euler branch closest to
        # the written channel value, so an in-range request beyond +-pi is not reported as wrapped
        ref = Euler(rot["channel"] if rot["channel"] is not None else rot["requested"], "XYZ")
        applied = [round(v, 6) for v in loc.to_euler("XYZ", ref)]
        b.update({"requested": [round(v, 6) for v in rot["requested"]], "applied": applied,
                  "clamped": rot["clamped"]})
        if rot["clamped"]:
            ctx.warn(f"bone '{b['bone']}': requested rotation {b['requested']} is outside its limits; "
                     f"clamped to {applied}")
    return {"objects": [ctx.describe(arm)], "bones": bones}


# --------------------------------------------------------------------------- weights
def _vertex_weights(obj, deform):
    """Yield (vertex, [(group_index, weight)]) for deform groups with weight > 0."""
    names = {g.index: g.name for g in obj.vertex_groups}
    for v in obj.data.vertices:
        ws = [(g.group, g.weight) for g in v.groups
              if g.weight > 0.0 and (deform is None or names.get(g.group) in deform)]
        yield v, ws


def _weights_report(obj, deform, max_influences, tolerance) -> dict:
    max_err, unweighted, over, err_count = 0.0, 0, 0, 0
    for v, ws in _vertex_weights(obj, deform):
        if not ws:
            unweighted += 1
            continue
        e = abs(sum(w for _, w in ws) - 1.0)
        max_err = max(max_err, e)
        if e > tolerance:
            err_count += 1
        if len(ws) > max_influences:
            over += 1
    gnames = [g.name for g in obj.vertex_groups]
    without_bones = sorted(n for n in gnames if deform is not None and n not in deform)
    without_groups = sorted(n for n in (deform or ()) if n not in gnames)
    ok = max_err <= tolerance and unweighted == 0 and over == 0
    return {"vertices": len(obj.data.vertices), "max_normalization_error": max_err,
            "vertices_not_normalized": err_count, "unweighted_vertices": unweighted,
            "vertices_over_influence_limit": over, "max_influences": max_influences,
            "tolerance": tolerance, "groups_without_bones": without_bones,
            "deform_bones_without_groups": without_groups, "status": "PASS" if ok else "FAIL"}


def _normalize(obj, deform, max_influences) -> dict:
    vgs = {g.index: g for g in obj.vertex_groups}
    changed = removed = 0
    for vi, ws in [(v.index, ws) for v, ws in _vertex_weights(obj, deform)]:
        if not ws:
            continue
        ws.sort(key=lambda t: -t[1])
        cut = bool(max_influences) and len(ws) > max_influences
        if cut:
            for gi, _ in ws[max_influences:]:
                vgs[gi].remove([vi])
                removed += 1
            ws = ws[:max_influences]
        total = sum(w for _, w in ws)
        if cut or abs(total - 1.0) > 1e-7:
            for gi, w in ws:
                vgs[gi].add([vi], w / total, "REPLACE")
            changed += 1
    return {"vertices_changed": changed, "influences_removed": removed}


@operation(
    name="rig.weights_check", category="rigging", mutates=False,
    summary="Check skin weights: normalization error, unweighted vertices, >N influences, groups without bones.",
    params={"object": OBJ_REF,
            "armature": {**OBJ_REF, "description": "Default: armature of the object's Armature modifier."},
            "max_influences": {"type": "integer", "minimum": 1, "maximum": 16, "default": 4},
            "tolerance": {"type": "number", "exclusiveMinimum": 0, "default": 1e-4}},
    required=["object"], side_effects="none",
    limitations="Only vertex groups named like deform bones count as skin weights (all groups if the mesh "
                "has no armature). Pure Python loop: slow above ~500k vertices.",
    examples=[{"object": "Tube"}])
def weights_check(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH")
    arm = _find_armature(ctx, obj, p.get("armature"))
    rep = _weights_report(obj, _deform_names(arm), p["max_influences"], p["tolerance"])
    rep["armature"] = arm.name if arm else None
    return {"object": obj.name, "weights": rep, "status": rep["status"]}


@operation(
    name="rig.normalize_weights", category="rigging",
    summary="Normalize deform weights to sum 1 per vertex and limit the number of influences.",
    params={"object": OBJ_REF, "armature": OBJ_REF,
            "max_influences": {"type": "integer", "minimum": 0, "maximum": 16, "default": 4,
                               "description": "Keep only the N largest influences (0 = keep all)."}},
    required=["object"], side_effects="modifies vertex group weights",
    limitations="Unweighted vertices stay unweighted (reported). Vertex-group lock flags are ignored.",
    examples=[{"object": "Tube", "max_influences": 4}])
def normalize_weights(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    arm = _find_armature(ctx, obj, p.get("armature"))
    deform = _deform_names(arm)
    stats = _normalize(obj, deform, p["max_influences"])
    ids.bump(obj)
    rep = _weights_report(obj, deform, p["max_influences"] or 16, 1e-4)
    return {"objects": [ctx.describe(obj)], "normalize": stats, "weights": rep}


# --------------------------------------------------------------------------- deformation test
DEFORM_DEFAULTS = {"max_stretch": 0.5, "collapse_ratio": 0.1, "tear_ratio": 3.0, "max_volume_change": 0.2,
                   "max_self_intersections": 0}
DEFORM_THRESHOLD_PARAMS = {
    "max_stretch": {"type": "number", "exclusiveMinimum": 0, "default": DEFORM_DEFAULTS["max_stretch"],
                    "description": "Allowed max relative edge length change (|L/L0 - 1|)."},
    "collapse_ratio": {"type": "number", "exclusiveMinimum": 0, "default": DEFORM_DEFAULTS["collapse_ratio"],
                       "description": "Edges shorter than this fraction of rest length count as collapsed."},
    "tear_ratio": {"type": "number", "exclusiveMinimum": 1, "default": DEFORM_DEFAULTS["tear_ratio"],
                   "description": "Edges longer than this multiple of rest length count as torn."},
    "max_volume_change": {"type": "number", "exclusiveMinimum": 0, "default": DEFORM_DEFAULTS["max_volume_change"],
                          "description": "Allowed relative volume change (closed meshes only)."},
    "max_self_intersections": {"type": "integer", "minimum": 0, "default": DEFORM_DEFAULTS["max_self_intersections"],
                               "description": "Allowed number of intersecting face pairs that appear in a pose "
                                              "and are not present at rest."},
}
DEFORM_POSES = {"type": "array", "minItems": 1, "maxItems": 64, "items": {
    "type": "object", "additionalProperties": False, "required": ["bones"],
    "properties": {"name": NAME, "bones": {"type": "array", "items": BONE_POSE, "minItems": 1}}}}
DEFORM_RECORD_VERSION = 1
MAX_SI_TRIS = 400_000
UNWEIGHTED = "(unweighted)"


def _measure(obj, deform=None, groups: bool = False) -> dict:
    """Evaluated (deformed) mesh in world space: co, edges, tris (+ polygon index), signed volume, closed.
    groups=True adds 'names' (deform vertex group names) and 'dominant' (per vertex index into names, -1 = none)."""
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        nv, ne = len(me.vertices), len(me.edges)
        co = np.empty(nv * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        m = np.array(ev.matrix_world, dtype=np.float64)
        co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
        ed = np.empty(ne * 2, dtype=np.int32)
        me.edges.foreach_get("vertices", ed)
        ed = ed.reshape(-1, 2)
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        tri = np.empty(nt * 3, dtype=np.int32)
        me.loop_triangles.foreach_get("vertices", tri)
        tri = tri.reshape(-1, 3)
        poly = np.empty(nt, dtype=np.int32)
        me.loop_triangles.foreach_get("polygon_index", poly)
        vol = 0.0
        if nt:
            a, b, c = co[tri[:, 0]], co[tri[:, 1]], co[tri[:, 2]]
            vol = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)
        closed = False
        if ne and len(me.loops):
            le = np.empty(len(me.loops), dtype=np.int32)
            me.loops.foreach_get("edge_index", le)
            closed = bool((np.bincount(le, minlength=ne) == 2).all())
        out = {"co": co, "edges": ed, "tris": tri, "tri_poly": poly, "volume": vol, "closed": closed}
        if groups:
            gn = {g.index: g.name for g in obj.vertex_groups}
            names = sorted(n for n in gn.values() if deform is None or n in deform)
            col = {n: i for i, n in enumerate(names)}
            dom = np.full(nv, -1, dtype=np.int32)
            for v in me.vertices:
                best, bw = -1, 0.0
                for g in v.groups:
                    i = col.get(gn.get(g.group))
                    if i is not None and g.weight > bw:
                        best, bw = i, g.weight
                dom[v.index] = best
            out["names"], out["dominant"] = names, dom
        return out
    finally:
        ev.to_mesh_clear()


def _poly_vert_sets(tri, tri_poly) -> dict:
    sets: dict = {}
    for t, f in zip(tri.tolist(), tri_poly.tolist()):
        sets.setdefault(f, set()).update(t)
    return sets


def _si_pairs(co, tri, tri_poly, poly_sets) -> set:
    """Intersecting polygon pairs (BVH triangle overlap); faces sharing a vertex touch by design and are skipped."""
    if len(tri) == 0:
        return set()
    tree = BVHTree.FromPolygons([tuple(p) for p in co.tolist()], [tuple(t) for t in tri.tolist()],
                                all_triangles=True, epsilon=0.0)
    raw = tree.overlap(tree)
    if not raw:
        return set()
    pr = np.sort(np.asarray(raw, dtype=np.int64), axis=1)
    pr = np.unique(pr[pr[:, 0] != pr[:, 1]], axis=0)
    if len(pr) == 0:
        return set()
    a, b = tri[pr[:, 0]], tri[pr[:, 1]]
    pr = pr[~(a[:, :, None] == b[:, None, :]).any(axis=(1, 2))]
    out = set()
    for i, j in pr.tolist():
        fa, fb = int(tri_poly[i]), int(tri_poly[j])
        if fa == fb or (poly_sets[fa] & poly_sets[fb]):
            continue
        out.add((fa, fb) if fa < fb else (fb, fa))
    return out


def _bone_segments(arm, deform=None) -> list:
    """(name, head, tail) of the evaluated (posed) bones in world space."""
    bpy.context.view_layer.update()
    ae = arm.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mw = ae.matrix_world
    return [(pb.name, mw @ pb.head, mw @ pb.tail) for pb in ae.pose.bones
            if deform is None or pb.name in deform]


def _nearest_bone(point, segs):
    best, bd = None, float("inf")
    p = Vector(point)
    for name, h, t in segs:
        d = t - h
        u = max(0.0, min(1.0, (p - h).dot(d) / d.length_squared)) if d.length_squared > 1e-18 else 0.0
        dist = (p - (h + d * u)).length
        if dist < bd:
            best, bd = name, dist
    return best


def _region_name(ia: int, ib: int, names) -> str:
    """Region of an element by the dominant bones of its vertices: 'bone' or the joint 'boneA|boneB'."""
    ks = sorted({names[i] if i >= 0 else UNWEIGHTED for i in (ia, ib)})
    return "|".join(ks)


def _r6(v) -> list:
    return [round(float(x), 6) for x in v]


def deformation_thresholds(src: dict | None) -> dict:
    return {k: (src or {}).get(k, d) for k, d in DEFORM_DEFAULTS.items()}


def run_deformation(obj, arm, poses, thresholds, *, self_intersection: bool = True, max_locations: int = 8,
                    max_regions: int = 12, check_cancel=None, warn=None) -> dict:
    """Core of rig.deformation_test (also used by quality.validate). Pose is restored afterwards."""
    th = deformation_thresholds(thresholds)
    deform = _deform_names(arm)
    for pose in poses:
        for s in pose["bones"]:
            _pose_bone(arm, s["bone"])
    saved = [(pb, pb.matrix_basis.copy()) for pb in arm.pose.bones]
    saved_pp = arm.data.pose_position
    results = []
    try:
        arm.data.pose_position = "POSE"
        _reset_pose(arm)
        rest = _measure(obj, deform, groups=True)
        co0, ed, vol0, closed = rest["co"], rest["edges"], rest["volume"], rest["closed"]
        names, dom = rest["names"], rest["dominant"]
        if len(ed) == 0:
            raise OperationError("mesh has no edges", "empty_mesh")
        l0 = np.linalg.norm(co0[ed[:, 0]] - co0[ed[:, 1]], axis=1)
        valid = l0 > 1e-9
        vidx = np.nonzero(valid)[0]
        if len(vidx) == 0:
            raise OperationError("mesh has no edges of non-zero length", "empty_mesh")
        tri, tri_poly = rest["tris"], rest["tri_poly"]
        si_run = bool(self_intersection) and 0 < len(tri) <= MAX_SI_TRIS
        if self_intersection and len(tri) > MAX_SI_TRIS and warn:
            warn(f"self-intersection not tested: {len(tri)} triangles > {MAX_SI_TRIS}")
        poly_sets = _poly_vert_sets(tri, tri_poly) if si_run else {}
        rest_pairs = _si_pairs(co0, tri, tri_poly, poly_sets) if si_run else set()
        # region of every valid edge = dominant bone(s) of its two vertices
        base = len(names) + 2
        d0, d1 = dom[ed[vidx, 0]], dom[ed[vidx, 1]]
        lo, hi = np.minimum(d0, d1) + 1, np.maximum(d0, d1) + 1
        code = lo.astype(np.int64) * base + hi
        ucode, inv = np.unique(code, return_inverse=True)
        rnames = [_region_name(int(c // base) - 1, int(c % base) - 1, names) for c in ucode]
        rcount = np.bincount(inv, minlength=len(ucode))

        def edge_rows(order, ratio, co, segs):
            rows = []
            for k in order[:max_locations]:
                e = int(vidx[k])
                a, b = int(ed[e, 0]), int(ed[e, 1])
                mid = (co[a] + co[b]) * 0.5
                rows.append({"edge": e, "verts": [a, b], "ratio": round(float(ratio[k]), 6),
                             "position": _r6(mid), "rest_position": _r6((co0[a] + co0[b]) * 0.5),
                             "bone": rnames[int(inv[k])], "nearest_bone": _nearest_bone(mid, segs)})
            return rows

        for i, pose in enumerate(poses):
            if check_cancel:
                check_cancel()
            _apply_pose(arm, pose["bones"], reset=True)
            cur = _measure(obj)
            co, vol = cur["co"], cur["volume"]
            if len(co) != len(co0):
                raise OperationError("vertex count changes between rest and pose (a modifier depends on the pose)",
                                     "topology_changed")
            ratio = np.linalg.norm(co[ed[:, 0]] - co[ed[:, 1]], axis=1)[valid] / l0[valid]
            stretch = np.abs(ratio - 1.0)
            c_mask, t_mask = ratio < th["collapse_ratio"], ratio > th["tear_ratio"]
            s_mask = stretch > th["max_stretch"]
            collapsed, torn = int(c_mask.sum()), int(t_mask.sum())
            vchange = (vol - vol0) / vol0 if (closed and abs(vol0) > 1e-12) else None
            pairs = _si_pairs(co, tri, tri_poly, poly_sets) if si_run else set()
            new_pairs = sorted(pairs - rest_pairs)
            flags = []
            if collapsed:
                flags.append("collapse")
            if torn:
                flags.append("tearing")
            if s_mask.any():
                flags.append("stretch")
            if vchange is not None and abs(vchange) > th["max_volume_change"]:
                flags.append("volume")
            if len(new_pairs) > th["max_self_intersections"]:
                flags.append("self_intersection")
            segs = _bone_segments(arm, deform)
            locations = {}
            if max_locations:
                if "stretch" in flags:
                    locations["stretch"] = edge_rows(np.argsort(-stretch)[: int(s_mask.sum())], ratio, co, segs)
                if collapsed:
                    locations["collapse"] = edge_rows(np.argsort(ratio)[:collapsed], ratio, co, segs)
                if torn:
                    locations["tearing"] = edge_rows(np.argsort(-ratio)[:torn], ratio, co, segs)
            si_region = collections.Counter()
            si_rows = []
            for fa, fb in new_pairs:
                vs = sorted(poly_sets[fa] | poly_sets[fb])
                top = [k for k, _ in collections.Counter(int(dom[v]) for v in vs).most_common(2)]
                reg = _region_name(top[0], top[-1], names)
                si_region[reg] += 1
                if "self_intersection" in flags and len(si_rows) < max_locations:
                    mid = co[vs].mean(axis=0)
                    si_rows.append({"faces": [int(fa), int(fb)], "position": _r6(mid), "bone": reg,
                                    "nearest_bone": _nearest_bone(mid, segs)})
            if si_rows:
                locations["self_intersection"] = si_rows
            # per-region summary (edges grouped by the dominant bone(s) of their vertices)
            smax = np.zeros(len(ucode))
            np.maximum.at(smax, inv, stretch)
            smean = np.bincount(inv, weights=stretch, minlength=len(ucode)) / np.maximum(rcount, 1)
            rc = np.bincount(inv, weights=c_mask.astype(float), minlength=len(ucode))
            rt = np.bincount(inv, weights=t_mask.astype(float), minlength=len(ucode))
            regions = {}
            for k, n in enumerate(rnames):
                regions[n] = {"region": n, "edges": int(rcount[k]), "edge_stretch_max": round(float(smax[k]), 6),
                              "edge_stretch_mean": round(float(smean[k]), 6), "collapsed_edges": int(rc[k]),
                              "torn_edges": int(rt[k]), "self_intersecting_pairs": 0}
            for n, c in si_region.items():
                regions.setdefault(n, {"region": n, "edges": 0, "edge_stretch_max": 0.0, "edge_stretch_mean": 0.0,
                                       "collapsed_edges": 0, "torn_edges": 0,
                                       "self_intersecting_pairs": 0})["self_intersecting_pairs"] = int(c)
            for r in regions.values():
                bad = (r["edge_stretch_max"] > th["max_stretch"] or r["collapsed_edges"] or r["torn_edges"]
                       or ("self_intersection" in flags and r["self_intersecting_pairs"]))
                r["status"] = "FAIL" if bad else "PASS"
            rlist = sorted(regions.values(), key=lambda r: (r["status"] != "FAIL", -r["edge_stretch_max"],
                                                            -r["self_intersecting_pairs"], r["region"]))
            results.append({
                "pose": pose.get("name", f"pose_{i}"),
                "edge_stretch_max": float(stretch.max()), "edge_stretch_mean": float(stretch.mean()),
                "edge_ratio_min": float(ratio.min()), "edge_ratio_max": float(ratio.max()),
                "collapsed_edges": collapsed, "torn_edges": torn,
                "stretched_edges": int(s_mask.sum()),
                "volume": vol if closed else None, "volume_change": vchange,
                "max_displacement": float(np.linalg.norm(co - co0, axis=1).max()),
                "self_intersecting_face_pairs": len(pairs) if si_run else None,
                "new_self_intersecting_face_pairs": len(new_pairs) if si_run else None,
                "flags": flags, "status": "FAIL" if flags else "PASS",
                "locations": locations,
                "regions": rlist[:max_regions], "regions_total": len(rlist),
                "failing_regions": [r["region"] for r in rlist if r["status"] == "FAIL"]})
    finally:
        for pb, mb in saved:
            pb.matrix_basis = mb
        arm.data.pose_position = saved_pp
        bpy.context.view_layer.update()
    if not closed and warn:
        warn("mesh is not a closed manifold: volume change not evaluated")
    return {"object": obj.name, "armature": arm.name, "edges": int(len(ed)),
            "rest_volume": vol0 if closed else None, "closed": closed,
            "self_intersection_checked": si_run,
            "rest_self_intersecting_face_pairs": len(rest_pairs) if si_run else None,
            "thresholds": th, "poses": results,
            "status": "PASS" if all(r["status"] == "PASS" for r in results) else "FAIL"}


# ---- record (ingested by quality.validate)
def skin_fingerprint(obj, arm) -> str:
    """Hash of everything the deformation result depends on: base mesh vertices/edges, deform weights, deform
    bone rest pose + hierarchy, mesh-to-armature transform, armature modifier settings. Pose, materials, UVs
    and revision counters are NOT part of it."""
    h = hashlib.sha1()
    me = obj.data
    co = np.empty(len(me.vertices) * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    h.update(np.round(co, 7).tobytes())
    ed = np.empty(len(me.edges) * 2, dtype=np.int32)
    me.edges.foreach_get("vertices", ed)
    h.update(ed.tobytes())
    deform = _deform_names(arm)
    gn = {g.index: g.name for g in obj.vertex_groups}
    for v in me.vertices:
        ws = sorted((gn[g.group], round(g.weight, 6)) for g in v.groups
                    if g.weight > 0.0 and gn.get(g.group) in deform)
        h.update(repr(ws).encode())
    for b in arm.data.bones:
        h.update(repr((b.name, b.parent.name if b.parent else None, b.use_deform, b.use_connect,
                       [round(x, 6) for row in b.matrix_local for x in row], round(b.length, 6))).encode())
    bpy.context.view_layer.update()
    rel = arm.matrix_world.inverted() @ obj.matrix_world
    h.update(repr([round(x, 6) for row in rel for x in row]).encode())
    for m in obj.modifiers:
        h.update(repr((m.type, m.show_viewport)).encode())
        if m.type == "ARMATURE":
            h.update(repr((m.object.name if m.object else None, m.use_vertex_groups, m.use_bone_envelopes,
                           m.use_deform_preserve_volume, m.vertex_group, m.invert_vertex_group)).encode())
    return h.hexdigest()


def deformation_record_path(obj):
    """Where the last deformation test of *obj* is stored: outputs/<asset>/deformation_<object>.json for an
    object of the active asset with a workspace, else outputs/qa/_deformation/<object uuid>.json."""
    safe = "".join(c if (c.isalnum() or c in "_.-") else "_" for c in obj.name)
    asset = bpy.context.scene.get(ids.ASSET_KEY)
    if asset and (paths.outputs() / asset).is_dir():
        col = ids.active_asset_collection()
        if col is not None and obj.name in col.all_objects:
            return paths.check_output_path(os.path.join(asset, f"deformation_{safe}.json"))
    return paths.check_output_path(os.path.join("qa", "_deformation", f"{ids.ensure_uuid(obj)}.json"))


def store_deformation_record(obj, arm, result: dict, pose_specs: list, source: str) -> str:
    rec = {"version": DEFORM_RECORD_VERSION, "object_uuid": ids.ensure_uuid(obj), "source": source,
           "fingerprint": skin_fingerprint(obj, arm), "recorded": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "pose_specs": pose_specs, "result": result}
    path = deformation_record_path(obj)
    path.write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    return str(path)


def load_deformation_record(obj, arm):
    """Returns (record | None, fresh: bool, reason). fresh=False: the mesh / weights / rig changed since."""
    path = deformation_record_path(obj)
    if not path.is_file():
        return None, False, "no rig.deformation_test record for this object"
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, False, f"unreadable deformation record {path}: {e}"
    if (not isinstance(rec, dict) or rec.get("version") != DEFORM_RECORD_VERSION
            or rec.get("object_uuid") != obj.get(ids.UUID_KEY) or not isinstance(rec.get("result"), dict)
            or rec["result"].get("armature") != arm.name or not isinstance(rec.get("pose_specs"), list)):
        return None, False, f"deformation record {path} belongs to another object / armature / version"
    rec["path"] = str(path)
    if rec.get("fingerprint") != skin_fingerprint(obj, arm):
        return rec, False, "recorded test is stale: mesh, weights or rig changed since it ran"
    return rec, True, "recorded result, fingerprint of mesh, weights and rig unchanged"


def is_rigid_skin(obj, deform) -> bool:
    """True when the skin cannot deform: every vertex follows exactly one deform bone with weight 1 and no
    edge joins vertices of different bones (rig.bind_rigid vertex_groups / join_as)."""
    me = obj.data
    gn = {g.index: g.name for g in obj.vertex_groups}
    owner = np.full(len(me.vertices), -1, dtype=np.int64)
    for v in me.vertices:
        ws = [(g.group, g.weight) for g in v.groups if g.weight > 0.0 and gn.get(g.group) in deform]
        if len(ws) != 1 or abs(ws[0][1] - 1.0) > 1e-4:
            return False
        owner[v.index] = ws[0][0]
    if not len(me.edges):
        return True
    ed = np.empty(len(me.edges) * 2, dtype=np.int32)
    me.edges.foreach_get("vertices", ed)
    ed = ed.reshape(-1, 2)
    return bool((owner[ed[:, 0]] == owner[ed[:, 1]]).all())


def standard_poses(obj, arm, angle: float = math.radians(45.0)) -> list:
    """One pose per weighted deform bone and local axis (X, Z): the bone alone rotated by *angle* (the sign
    and magnitude that its rotation limits allow; skipped when the limits leave less than 0.1 rad)."""
    used = {g.index: g.name for g in obj.vertex_groups}
    weighted = set()
    for v in obj.data.vertices:
        for g in v.groups:
            if g.weight > 0.0:
                weighted.add(used.get(g.group))
    poses = []
    for b in arm.data.bones:
        if not b.use_deform or b.name not in weighted:
            continue
        pb = arm.pose.bones[b.name]
        lim = _euler_limits(pb) if pb.rotation_mode == "XYZ" else [None, None, None]
        for ax in (0, 2):
            pick = None
            for a in (angle, -angle):
                c = a if lim[ax] is None or lim[ax][0] > lim[ax][1] else min(max(a, lim[ax][0]), lim[ax][1])
                if abs(c) >= 0.1 and (pick is None or abs(c) > abs(pick)):
                    pick = c
            if pick is None:
                continue
            e = [0.0, 0.0, 0.0]
            e[ax] = round(pick, 6)
            poses.append({"name": f"{b.name}_{'xyz'[ax]}{'+' if pick > 0 else '-'}{round(abs(math.degrees(pick)))}",
                          "bones": [{"bone": b.name, "rotation_euler": e}]})
    return poses


def slim_deformation(result: dict) -> dict:
    """Result without the per-pose location / region lists (for qa.json 'observed')."""
    worst = {"edge_stretch_max": 0.0, "edge_ratio_min": None, "collapsed_edges": 0, "torn_edges": 0,
             "volume_change": None, "new_self_intersecting_face_pairs": None}
    failed = {}
    for r in result["poses"]:
        worst["edge_stretch_max"] = max(worst["edge_stretch_max"], r["edge_stretch_max"])
        worst["edge_ratio_min"] = r["edge_ratio_min"] if worst["edge_ratio_min"] is None \
            else min(worst["edge_ratio_min"], r["edge_ratio_min"])
        worst["collapsed_edges"] = max(worst["collapsed_edges"], r["collapsed_edges"])
        worst["torn_edges"] = max(worst["torn_edges"], r["torn_edges"])
        if r.get("volume_change") is not None and (worst["volume_change"] is None
                                                   or abs(r["volume_change"]) > abs(worst["volume_change"])):
            worst["volume_change"] = r["volume_change"]
        n = r.get("new_self_intersecting_face_pairs")
        if n is not None:
            worst["new_self_intersecting_face_pairs"] = max(worst["new_self_intersecting_face_pairs"] or 0, n)
        if r["status"] == "FAIL":
            failed[r["pose"]] = {"flags": r["flags"], "failing_regions": r.get("failing_regions", [])[:8]}
    return {"status": result["status"], "poses": len(result["poses"]), "failed_poses": failed, "worst": worst,
            "thresholds": result.get("thresholds")}


@operation(
    name="rig.deformation_test", category="rigging", mutates=False,
    summary="Apply test poses; measure edge stretch, volume change and posed self-intersections vs rest, with "
            "locations of the worst edges and per-bone region summaries. The result is recorded for quality.validate.",
    params={"object": OBJ_REF,
            "armature": {**OBJ_REF, "description": "Default: armature bound to the object."},
            "poses": DEFORM_POSES,
            **DEFORM_THRESHOLD_PARAMS,
            "self_intersection": {"type": "boolean", "default": True,
                                  "description": "BVH overlap test of the posed mesh against itself."},
            "max_locations": {"type": "integer", "minimum": 0, "maximum": 64, "default": 8,
                              "description": "Worst N edges / intersecting face pairs listed per failing metric."},
            "max_regions": {"type": "integer", "minimum": 0, "maximum": 256, "default": 12,
                            "description": "Region rows returned per pose (failing and most stretched first)."},
            "record": {"type": "boolean", "default": True,
                       "description": "Store the result as the object's deformation record (see limitations)."}},
    required=["object", "poses"],
    side_effects="none in the scene (pose is changed temporarily and restored); writes the deformation record file",
    limitations="Numeric test only (no render). Rest state = all pose bones at identity (constraints stay "
                "active). Volume is evaluated only for closed manifold meshes. Skinning cannot literally "
                "tear a mesh; 'tearing' flags edges stretched beyond tear_ratio. Per pose: 'locations' lists, for "
                "each FAILING metric (stretch / collapse / tearing / self_intersection), the worst edges or "
                "intersecting face pairs with posed world position, rest position, 'bone' (dominant vertex "
                "group of the vertices, 'a|b' = the joint between two bones) and 'nearest_bone' (posed bone "
                "segment closest to the location); 'regions' summarises all edges grouped the same way. Edge / "
                "vertex / face indices are those of the evaluated mesh (= base mesh unless a modifier changes "
                "topology). Self-intersection: face pairs sharing a vertex are ignored, pairs already "
                "intersecting at rest do not count as new, skipped above 400k triangles "
                "(self_intersection_checked=false). Deep joint flexion normally produces some interpenetration: "
                "raise max_self_intersections deliberately, it is recorded. The record is written to "
                "outputs/<active asset>/deformation_<object>.json (object of the active asset) or "
                "outputs/qa/_deformation/<uuid>.json together with a fingerprint of mesh, weights and rig; "
                "quality.validate ingests it as the 'deformation' check while the fingerprint matches and "
                "re-runs the recorded poses when it does not.",
    examples=[{"object": "Tube", "poses": [{"name": "bend", "bones": [{"bone": "b2", "rotation_euler": [1.2, 0, 0]}]}]}])
def deformation_test(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH")
    arm = _find_armature(ctx, obj, p.get("armature"))
    if arm is None:
        raise OperationError(f"'{obj.name}' is not bound to an armature", "no_armature")
    out = run_deformation(obj, arm, p["poses"], p, self_intersection=p["self_intersection"],
                          max_locations=p["max_locations"], max_regions=p["max_regions"],
                          check_cancel=ctx.check_cancel, warn=ctx.warn)
    out["record"] = None
    if p["record"]:
        out["record"] = store_deformation_record(obj, arm, out, p["poses"], "rig.deformation_test")
        ctx.artifact(out["record"])
    return out
