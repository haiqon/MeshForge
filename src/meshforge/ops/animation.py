# SPDX-License-Identifier: GPL-3.0-or-later
"""Animation operations: keyframes on objects / pose bones, actions, NLA, cyclic curves."""
from __future__ import annotations

import bpy

from ..core import ids
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF, VEC3

QUAT = {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
        "description": "Quaternion (w, x, y, z)."}
_CHANNELS = ("location", "rotation_euler", "rotation_quaternion", "scale")


def _fcurves(action) -> list:
    """All F-Curves of an action (layered actions of Blender 4.4+ and legacy)."""
    out = []
    layers = getattr(action, "layers", None)
    if layers:
        for layer in layers:
            for strip in layer.strips:
                for bag in getattr(strip, "channelbags", []):
                    out.extend(bag.fcurves)
        return out
    return list(getattr(action, "fcurves", []))


def _action_info(act) -> dict:
    fcs = _fcurves(act)
    return {"name": act.name, "frame_range": [float(act.frame_range[0]), float(act.frame_range[1])],
            "fcurves": len(fcs), "keyframes": sum(len(f.keyframe_points) for f in fcs),
            "users": act.users, "fake_user": act.use_fake_user,
            "slots": [s.identifier for s in getattr(act, "slots", [])],
            "cyclic": bool(fcs) and all(any(m.type == "CYCLES" for m in f.modifiers) for f in fcs)}


def _assign(obj, act):
    ad = obj.animation_data or obj.animation_data_create()
    ad.action = act
    if hasattr(ad, "action_slot") and ad.action_slot is None and len(act.slots):
        suitable = list(ad.action_suitable_slots)
        if suitable:
            ad.action_slot = suitable[0]
    return ad


def _get_action(name):
    act = bpy.data.actions.get(name)
    if act is None:
        raise OperationError(f"action '{name}' not found", "not_found",
                             {"actions": [a.name for a in bpy.data.actions][:64]})
    return act


def _anim_state(obj) -> dict:
    ad = obj.animation_data
    if ad is None:
        return {"object": obj.name, "action": None, "nla_tracks": []}
    return {"object": obj.name, "action": ad.action.name if ad.action else None,
            "nla_tracks": [{"name": t.name, "mute": t.mute,
                            "strips": [{"name": s.name, "action": s.action.name if s.action else None,
                                        "frame_start": float(s.frame_start), "frame_end": float(s.frame_end)}
                                       for s in t.strips]} for t in ad.nla_tracks]}


@operation(
    name="anim.keyframe", category="animation",
    summary="Insert keyframes for object or pose-bone location/rotation/scale at given frames.",
    params={
        "object": OBJ_REF,
        "bone": {**NAME, "description": "Pose bone name (object must be an armature). Omit to key the object."},
        "keys": {"type": "array", "minItems": 1, "maxItems": 10000, "items": {
            "type": "object", "additionalProperties": False, "required": ["frame"],
            "properties": {"frame": {"type": "number"}, "location": VEC3,
                           "rotation_euler": {**VEC3, "description": "XYZ euler, radians."},
                           "rotation_quaternion": QUAT, "scale": VEC3}}},
        "interpolation": {"type": "string", "enum": ["BEZIER", "LINEAR", "CONSTANT"], "default": "BEZIER"},
        "action": {**NAME, "description": "Action to key into (created if missing and assigned). Default: the "
                                          "object's current action, or a new one."},
    },
    required=["object", "keys"], side_effects="creates/extends an action; leaves the object at the scene frame",
    limitations="Keys location/rotation/scale channels only. Keying rotation_euler on a quaternion-mode "
                "target (or vice versa) switches its rotation mode. For a bone, values are local pose values.",
    examples=[{"object": "Arm", "bone": "upper", "keys": [{"frame": 1, "rotation_euler": [0, 0, 0]},
                                                         {"frame": 24, "rotation_euler": [0.8, 0, 0]}]}])
def anim_keyframe(ctx, p):
    obj = ctx.resolve(p["object"], managed=True)
    target = obj
    prefix = ""
    if "bone" in p:
        if obj.type != "ARMATURE":
            raise OperationError("'bone' requires an armature object", "wrong_type")
        target = obj.pose.bones.get(p["bone"])
        if target is None:
            raise OperationError(f"bone '{p['bone']}' not found", "not_found")
        prefix = target.path_from_id() + "."
    for k in p["keys"]:
        if not any(c in k for c in _CHANNELS):
            raise OperationError(f"key at frame {k['frame']} has no channel values", "invalid_params")
        if "rotation_euler" in k and "rotation_quaternion" in k:
            raise OperationError("a key cannot set both rotation_euler and rotation_quaternion", "invalid_params")
    if "action" in p:
        act = bpy.data.actions.get(p["action"]) or bpy.data.actions.new(p["action"])
        _assign(obj, act)
    paths_used, frames = set(), set()
    for k in p["keys"]:
        ctx.check_cancel()
        if "rotation_euler" in k and target.rotation_mode in ("QUATERNION", "AXIS_ANGLE"):
            ctx.warn(f"rotation mode of '{target.name}' switched to XYZ")
            target.rotation_mode = "XYZ"
        if "rotation_quaternion" in k and target.rotation_mode != "QUATERNION":
            ctx.warn(f"rotation mode of '{target.name}' switched to QUATERNION")
            target.rotation_mode = "QUATERNION"
        for ch in _CHANNELS:
            if ch not in k:
                continue
            setattr(target, ch, k[ch])
            if not target.keyframe_insert(ch, frame=k["frame"]):
                raise OperationError(f"could not insert keyframe for {ch} at frame {k['frame']}", "keyframe_failed")
            paths_used.add(prefix + ch)
        frames.add(float(k["frame"]))
    act = obj.animation_data.action
    for fc in _fcurves(act):
        if fc.data_path in paths_used:
            for kp in fc.keyframe_points:
                if float(kp.co[0]) in frames:
                    kp.interpolation = p["interpolation"]
            fc.update()
    sc = bpy.context.scene
    sc.frame_set(sc.frame_current)
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "action": _action_info(act), "keys_inserted": len(p["keys"]),
            "channels": sorted(paths_used)}


@operation(
    name="anim.action", category="animation",
    summary="Create, assign, unassign, rename, delete actions or push an action to an NLA track for export.",
    params={
        "action": {"type": "string", "enum": ["create", "assign", "unassign", "rename", "push_nla", "delete"]},
        "name": {**NAME, "description": "Action name (create/assign/rename/delete; push_nla default: active action)."},
        "new_name": NAME,
        "object": {**OBJ_REF, "description": "Target object (assign/unassign/push_nla; optional for create)."},
        "track": {**NAME, "description": "push_nla: NLA track name (default: action name)."},
        "start_frame": {"type": "integer", "default": 1, "description": "push_nla: strip start frame."},
    },
    required=["action"], side_effects="creates/modifies action datablocks and object animation data",
    limitations="push_nla clears the object's active action (the strip keeps playing it). delete refuses "
                "actions still used by objects outside the MESHFORGE collection.",
    examples=[{"action": "push_nla", "object": "Arm", "track": "Wave"}])
def anim_action(ctx, p):
    kind = p["action"]

    def need(*keys):
        for k in keys:
            if k not in p:
                raise OperationError(f"action '{kind}' requires '{k}'", "invalid_params")

    obj = ctx.resolve(p["object"], managed=True) if "object" in p else None
    if kind == "create":
        need("name")
        if bpy.data.actions.get(p["name"]) is not None:
            raise OperationError(f"action '{p['name']}' already exists", "already_exists")
        act = bpy.data.actions.new(p["name"])
        act.use_fake_user = True
        if obj is not None:
            _assign(obj, act)
            ids.bump(obj)
        return {"action": _action_info(act), "object": _anim_state(obj) if obj else None}
    if kind == "rename":
        need("name", "new_name")
        act = _get_action(p["name"])
        if bpy.data.actions.get(p["new_name"]) is not None:
            raise OperationError(f"action '{p['new_name']}' already exists", "already_exists")
        act.name = p["new_name"]
        ids.scene_bump()
        return {"action": _action_info(act)}
    if kind == "delete":
        need("name")
        act = _get_action(p["name"])
        foreign = [o.name for o in bpy.data.objects if not ids.is_managed(o) and o.animation_data and (
            o.animation_data.action == act or any(s.action == act for t in o.animation_data.nla_tracks
                                                  for s in t.strips))]
        if foreign:
            raise OperationError(f"action is used by non-managed objects: {foreign}", "not_managed")
        bpy.data.actions.remove(act)
        ids.scene_bump()
        return {"deleted": p["name"]}
    need("object")
    if kind == "assign":
        need("name")
        act = _get_action(p["name"])
        _assign(obj, act)
        ids.bump(obj)
        return {"action": _action_info(act), "object": _anim_state(obj)}
    if kind == "unassign":
        if obj.animation_data is not None:
            obj.animation_data.action = None
        ids.bump(obj)
        return {"object": _anim_state(obj)}
    # push_nla
    ad = obj.animation_data
    act = _get_action(p["name"]) if "name" in p else (ad.action if ad else None)
    if act is None:
        raise OperationError(f"'{obj.name}' has no active action to push", "no_action")
    ad = ad or obj.animation_data_create()
    slot = ad.action_slot if (hasattr(ad, "action_slot") and ad.action == act) else None
    track = ad.nla_tracks.new()
    track.name = p.get("track", act.name)
    strip = track.strips.new(act.name, p["start_frame"], act)
    if slot is not None and hasattr(strip, "action_slot") and strip.action_slot is None:
        strip.action_slot = slot
    act.use_fake_user = True
    ad.action = None
    ids.bump(obj)
    return {"action": _action_info(act), "object": _anim_state(obj), "track": track.name,
            "strip": {"name": strip.name, "frame_start": float(strip.frame_start),
                      "frame_end": float(strip.frame_end)}}


@operation(
    name="anim.cycle", category="animation",
    summary="Make an object's (or one bone's) animation curves cyclic with a Cycles F-Curve modifier.",
    params={
        "object": OBJ_REF,
        "action": {**NAME, "description": "Action to modify (default: the object's active action)."},
        "bone": {**NAME, "description": "Only curves of this pose bone."},
        "mode": {"type": "string", "enum": ["REPEAT", "REPEAT_OFFSET", "MIRROR"], "default": "REPEAT"},
        "match_ends": {"type": "boolean", "default": False,
                       "description": "Set the last key of each curve to the first key's value (seamless loop)."},
        "remove": {"type": "boolean", "default": False, "description": "Remove Cycles modifiers instead."},
    },
    required=["object"], side_effects="adds/removes F-Curve modifiers; optionally edits last keys",
    limitations="Cycles modifiers affect playback in Blender; exporters bake only the action's frame range, "
                "so looping in an engine is set there. match_ends overwrites the last key value.",
    examples=[{"object": "Arm", "mode": "REPEAT", "match_ends": True}])
def anim_cycle(ctx, p):
    obj = ctx.resolve(p["object"], managed=True)
    ad = obj.animation_data
    act = _get_action(p["action"]) if "action" in p else (ad.action if ad else None)
    if act is None:
        raise OperationError(f"'{obj.name}' has no active action", "no_action")
    fcs = _fcurves(act)
    if "bone" in p:
        pre = f'pose.bones["{p["bone"]}"].'
        fcs = [f for f in fcs if f.data_path.startswith(pre)]
    if not fcs:
        raise OperationError("no matching F-Curves", "no_fcurves")
    touched = 0
    for fc in fcs:
        for m in [m for m in fc.modifiers if m.type == "CYCLES"]:
            fc.modifiers.remove(m)
        if not p["remove"]:
            if p["match_ends"] and len(fc.keyframe_points) >= 2:
                pts = sorted(fc.keyframe_points, key=lambda k: k.co[0])
                dv = pts[0].co[1] - pts[-1].co[1]
                pts[-1].co[1] += dv
                pts[-1].handle_left[1] += dv
                pts[-1].handle_right[1] += dv
            m = fc.modifiers.new("CYCLES")
            m.mode_before = m.mode_after = p["mode"]
        fc.update()
        touched += 1
    ids.bump(obj)
    return {"action": _action_info(act), "fcurves_modified": touched, "removed": p["remove"]}


@operation(name="anim.list", category="animation", mutates=False, side_effects="none",
           summary="List actions and the animation state (active action, NLA tracks) of managed objects.",
           params={}, examples=[{}])
def anim_list(ctx, p):
    col = bpy.data.collections.get(ids.COLLECTION)
    objs = [o for o in (col.all_objects if col else []) if o.animation_data is not None]
    sc = bpy.context.scene
    return {"actions": [_action_info(a) for a in bpy.data.actions],
            "objects": [_anim_state(o) for o in objs],
            "scene": {"frame_start": sc.frame_start, "frame_end": sc.frame_end,
                      "frame_current": sc.frame_current, "fps": sc.render.fps / sc.render.fps_base}}
