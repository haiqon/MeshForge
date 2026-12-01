# SPDX-License-Identifier: GPL-3.0-or-later
"""Animation operations: keyframes on objects / pose bones, actions, NLA, cyclic curves."""
from __future__ import annotations

import math
import re

import bpy
from mathutils import Matrix, Quaternion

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


# ----------------------------------------------------------------------------- humanoid retarget
# Own humanoid slot definition and name rules (no third-party skeleton data). A slot key is the base
# name for centre bones ("hips") and "<base>.L" / "<base>.R" for sided ones ("upper_arm.L").

CENTER_SLOTS = ("hips", "spine", "chest", "upper_chest", "neck", "head")
SIDED_SLOTS = ("shoulder", "upper_arm", "lower_arm", "hand", "upper_leg", "lower_leg", "foot", "toes")
HUMANOID_SLOTS = CENTER_SLOTS + tuple(f"{s}.{side}" for s in SIDED_SLOTS for side in "LR")
_SPINE_FAMILY = ("spine", "chest", "upper_chest")
_ALIASES = {
    "hips": "hips", "hip": "hips", "pelvis": "hips",
    "chest": "chest", "upperchest": "upper_chest", "abdomen": "spine", "waist": "spine", "torso": "spine",
    "neck": "neck", "head": "head",
    "shoulder": "shoulder", "clavicle": "shoulder", "collar": "shoulder", "collarbone": "shoulder",
    "upperarm": "upper_arm", "arm": "upper_arm", "uparm": "upper_arm", "armupper": "upper_arm", "bicep": "upper_arm",
    "lowerarm": "lower_arm", "forearm": "lower_arm", "lowarm": "lower_arm", "armlower": "lower_arm",
    "elbow": "lower_arm",
    "hand": "hand", "wrist": "hand",
    "upperleg": "upper_leg", "upleg": "upper_leg", "thigh": "upper_leg", "legupper": "upper_leg",
    "lowerleg": "lower_leg", "leg": "lower_leg", "lowleg": "lower_leg", "leglower": "lower_leg", "calf": "lower_leg",
    "shin": "lower_leg", "knee": "lower_leg",
    "foot": "foot", "ankle": "foot",
    "toes": "toes", "toe": "toes", "toebase": "toes", "ball": "toes",
}
_HELPER_PREFIXES = ("org-", "mch-", "wgt-", "vis-", "tgt-", "ik-", "ik_", "ctrl-", "ctrl_")
_SIDE = {"l": "L", "left": "L", "r": "R", "right": "R"}
_RE_SIDE_SUFFIX = re.compile(r"[._\- ](l|r|left|right)(?:[._\- ]?\d+)?$", re.I)
_RE_SIDE_PREFIX = re.compile(r"^(l|r|left|right)[._\- ]", re.I)
_RE_SIDE_CAMEL_PREFIX = re.compile(r"^(Left|Right|L|R)(?=[A-Z])")
_RE_SIDE_CAMEL_SUFFIX = re.compile(r"(?<=[a-z])(Left|Right|L|R)$")
_RE_SIDE_EMBEDDED = re.compile(r"(left|right)", re.I)


def classify_bone(name: str):
    """Bone name -> (slot base, side) by meaning. side is "L"/"R"/None; slot base is one of CENTER_SLOTS /
    SIDED_SLOTS, or "spine#<n>" for a numbered spine bone (resolved against the chain later), or None.

    Understands: namespaces ("mixamorig:LeftArm"), ".L/.R", "_l/_r", "-left", "Left"/"Right" prefixes and
    suffixes in any case, camel-case "LThigh"/"armL", numeric tails ("neck_01", "upper_arm.L.001"), Unreal-like
    ("upperarm_l", "calf_r", "ball_l"), 3ds Max biped ("Bip01 L UpperArm") and "DEF-" deform prefixes."""
    n = name.strip().rsplit(":", 1)[-1]
    low = n.lower()
    if low.startswith(_HELPER_PREFIXES):
        return None, None
    for pre in (r"^def[-_]", r"^mixamorig[._\- ]?", r"^bip\d*[._\- ]"):
        m = re.match(pre, n, re.I)
        if m:
            n = n[m.end():]
    side = None
    for rx in (_RE_SIDE_SUFFIX, _RE_SIDE_PREFIX, _RE_SIDE_CAMEL_PREFIX, _RE_SIDE_CAMEL_SUFFIX, _RE_SIDE_EMBEDDED):
        m = rx.search(n)
        if m:
            side = _SIDE[m.group(1).lower()]
            n = n[:m.start()] + n[m.end():]
            break
    key = re.sub(r"[._\- ]", "", n).lower()
    m = re.fullmatch(r"spine(\d*)", key)
    if m:
        return (f"spine#{int(m.group(1) or 0)}", None) if side is None else (None, None)
    base = _ALIASES.get(key) or _ALIASES.get(key.rstrip("0123456789"))
    if base is None or (base in SIDED_SLOTS) != (side is not None):
        return None, None
    return base, side


def _bones_parent_first(arm) -> list:
    out, queue = [], [b for b in arm.data.bones if b.parent is None]
    while queue:
        b = queue.pop(0)
        out.append(b)
        queue.extend(b.children)
    return out


def humanoid_slots(arm) -> dict:
    """slot key -> bone name for one armature. Hierarchy walk from the roots, the first claimant of a slot
    wins; numbered spine bones fill the free spine / chest / upper_chest slots in chain order."""
    slots: dict[str, str] = {}
    spine_chain = []
    for b in _bones_parent_first(arm):
        base, side = classify_bone(b.name)
        if base is None:
            continue
        if base.startswith("spine#"):
            spine_chain.append(b.name)
            continue
        slots.setdefault(base if side is None else f"{base}.{side}", b.name)
    free = [s for s in _SPINE_FAMILY if s not in slots]
    if spine_chain and free:
        if len(spine_chain) <= len(free):
            picks = spine_chain
        else:                               # long spine: first, middle, last
            idx = [0, len(spine_chain) // 2, len(spine_chain) - 1] if len(free) == 3 else \
                  ([0, len(spine_chain) - 1] if len(free) == 2 else [0])
            picks = [spine_chain[i] for i in idx]
        for s, bname in zip(free, picks):
            slots[s] = bname
    return slots


def _lookup_any(ref: str):
    """Object by mf UUID or name, without tagging it (the retarget source may be a user object: read-only)."""
    obj = ids.find_by_uuid(ref) if len(ref) == 32 else None
    return obj if obj is not None else bpy.data.objects.get(ref)


def _rest_world(obj_world: Matrix, bone):
    m = obj_world @ bone.matrix_local
    return m.to_quaternion().normalized(), m.translation.copy()


def _yaw(world: Matrix, arm, slots: dict):
    """Heading of a rig from the horizontal left->right vector of the first available limb pair, or None."""
    for base in ("upper_leg", "shoulder", "upper_arm"):
        l, r = slots.get(f"{base}.L"), slots.get(f"{base}.R")
        if l and r:
            v = (world @ arm.data.bones[r].head_local) - (world @ arm.data.bones[l].head_local)
            if math.hypot(v.x, v.y) > 1e-6:
                return math.atan2(v.y, v.x)
    return None


def _leg_length(world: Matrix, arm, slots: dict, side: str):
    names = [slots.get(f"{b}.{side}") for b in ("upper_leg", "lower_leg", "foot")]
    if not all(names):
        return None
    pts = [world @ arm.data.bones[n].head_local for n in names]
    length = (pts[1] - pts[0]).length + (pts[2] - pts[1]).length
    return length if length > 1e-6 else None


def _new_baked_action(name: str, target, curves: dict, frames: list):
    """Create an action from {(data_path, index, group): [values per frame]} with LINEAR keys written straight
    into F-Curves (no keyframe_insert: the user's keyframe preferences are neither used nor changed)."""
    act = bpy.data.actions.new(name)
    if hasattr(act, "layers"):          # layered actions (Blender 4.4+)
        slot = act.slots.new(id_type="OBJECT", name=target.name)
        strip = act.layers.new("Layer").strips.new(type="KEYFRAME")
        bag = strip.channelbag(slot, ensure=True)

        def new_curve(path, index, group):
            return bag.fcurves.new(path, index=index, group_name=group)
    else:
        slot = None

        def new_curve(path, index, group):
            return act.fcurves.new(path, index=index, action_group=group)
    n = len(frames)
    for (path, index, group), values in curves.items():
        fc = new_curve(path, index, group)
        fc.keyframe_points.add(n)
        co = [0.0] * (2 * n)
        co[0::2] = [float(f) for f in frames]
        co[1::2] = [float(v) for v in values]
        fc.keyframe_points.foreach_set("co", co)
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"
        fc.update()
    ad = target.animation_data or target.animation_data_create()
    ad.action = act
    if slot is not None:
        ad.action_slot = slot
    return act


@operation(
    name="anim.retarget", category="animation",
    summary="Retarget a humanoid animation from any armature onto a managed armature: bones are matched by "
            "meaning (humanoid slots), rotations transfer as world-space deltas from each rest pose, hips carry "
            "scaled root motion; bakes a new action on the target.",
    params={
        "source": {"type": "string", "minLength": 1, "maxLength": 128,
                   "description": "Animated source armature (any object, managed or not; only read)."},
        "target": {**OBJ_REF, "description": "Managed armature that receives the baked action."},
        "bone_map": {"type": "object", "additionalProperties": {"type": "string", "minLength": 1, "maxLength": 63},
                     "description": "Explicit overrides {source bone: target bone}. A pair replaces any automatic "
                                    "match that involves either bone; pairs the name rules cannot classify are "
                                    "transferred as extra slots 'custom:<source bone>'."},
        "frame_start": {"type": "integer", "minimum": -100000, "maximum": 100000,
                        "description": "Default: first frame of the source's action."},
        "frame_end": {"type": "integer", "minimum": -100000, "maximum": 100000,
                      "description": "Default: last frame of the source's action."},
        "frame_step": {"type": "integer", "minimum": 1, "maximum": 100, "default": 1},
        "root_motion": {"type": "boolean", "default": True,
                        "description": "Key hips location: source hips travel from its rest position, rotated by the "
                                       "facing alignment and scaled by root_scale. false = rotations only."},
        "root_scale": {"type": "number", "exclusiveMinimum": 0, "maximum": 1000,
                       "description": "Root-motion scale. Default: target leg length / source leg length (upper leg "
                                      "head -> lower leg head -> foot head, world rest pose), 1.0 if not measurable."},
        "align_facing": {"type": "boolean", "default": True,
                         "description": "Rotate the motion about world Z so that a source rig facing another way "
                                        "(e.g. -Y vs +Y) drives the target in the target's own facing."},
        "action": {**NAME, "description": "Name of the new action (default '<target>_from_<source action>')."},
        "verify_samples": {"type": "integer", "minimum": 1, "maximum": 50, "default": 5,
                           "description": "Number of evenly spaced frames at which the baked result is evaluated "
                                          "and compared with the intended world rotations."},
    },
    required=["source", "target"],
    side_effects="creates a new action and assigns it to the target (its previous action stays in the file with a "
                 "fake user); sets rotation mode QUATERNION on the mapped target bones; scene frame is restored; "
                 "user preferences are not touched; the source is only read",
    units="radians (errors also in degrees), meters, frames",
    limitations="FK transfer only: no A-pose/T-pose correction (a target with a different rest POSE keeps that "
                "offset), no foot locking / IK, fingers are not matched automatically (use bone_map). Object-level "
                "animation of either armature is not transferred, and the target's previous action (including "
                "object channels) is replaced by the baked one. Constraints or drivers on target bones can override "
                "the keys - the per-slot error report shows it. Bones are matched by name rules; unusual names need "
                "bone_map. Max 20000 baked frames. Keys are LINEAR, one per sampled frame.",
    examples=[{"source": "MocapRig", "target": "HeroRig"},
              {"source": "MocapRig", "target": "HeroRig", "root_motion": False, "frame_start": 1, "frame_end": 40,
               "bone_map": {"Bip_Jaw": "jaw"}}])
def anim_retarget(ctx, p):
    tgt = ctx.resolve(p["target"], expect_type="ARMATURE", managed=True)
    src = _lookup_any(p["source"])
    if src is None:
        raise OperationError(f"source '{p['source']}' not found", "not_found")
    if src.type != "ARMATURE":
        raise OperationError(f"source '{src.name}' is {src.type}, expected ARMATURE", "wrong_type")
    if src == tgt:
        raise OperationError("source and target must be different armatures", "invalid_params")
    if tgt.mode != "OBJECT" or src.mode != "OBJECT":
        raise OperationError("both armatures must be in Object Mode", "wrong_mode")
    sc = bpy.context.scene
    src_act = src.animation_data.action if src.animation_data else None
    if "frame_start" in p and "frame_end" in p:
        f0, f1 = p["frame_start"], p["frame_end"]
    elif src_act is not None:
        f0 = p.get("frame_start", int(math.floor(src_act.frame_range[0])))
        f1 = p.get("frame_end", int(math.ceil(src_act.frame_range[1])))
    else:
        raise OperationError(f"source '{src.name}' has no action; give frame_start and frame_end to sample "
                             "another animation source (NLA, constraints)", "no_action")
    if f1 < f0:
        raise OperationError("frame_end must be >= frame_start", "invalid_params")
    frames = list(range(f0, f1 + 1, p["frame_step"]))
    if frames[-1] != f1:
        frames.append(f1)
    if len(frames) > 20000:
        raise OperationError(f"{len(frames)} frames to bake (max 20000): raise frame_step or narrow the range",
                             "too_many_frames")

    # ---- mapping
    s_slots, t_slots = humanoid_slots(src), humanoid_slots(tgt)
    for sb, tb in (p.get("bone_map") or {}).items():
        if sb not in src.data.bones:
            raise OperationError(f"bone_map: source bone '{sb}' not found", "not_found")
        if tb not in tgt.data.bones:
            raise OperationError(f"bone_map: target bone '{tb}' not found", "not_found")
        s_key = next((k for k, v in s_slots.items() if v == sb), None)
        t_key = next((k for k, v in t_slots.items() if v == tb), None)
        for d, k in ((s_slots, s_key), (t_slots, t_key)):
            if k is not None:
                del d[k]
        key = s_key or t_key or f"custom:{sb}"
        s_slots[key], t_slots[key] = sb, tb
    pairs = {k: (s_slots[k], t_slots[k]) for k in s_slots if k in t_slots}
    used_t = {}
    for k, (sb, tb) in list(pairs.items()):       # one target bone can be driven by one slot only
        if tb in used_t:
            del pairs[k]
        else:
            used_t[tb] = k
    if not pairs:
        raise OperationError("no matching humanoid bones between source and target (names not recognised; "
                             "pass bone_map)", "no_mapping",
                             {"source_slots": s_slots, "target_slots": t_slots})
    by_target = {tb: (k, sb) for k, (sb, tb) in pairs.items()}
    t_bones = _bones_parent_first(tgt)
    order = [by_target[b.name][0] for b in t_bones if b.name in by_target]      # target hierarchy order

    # ---- rest data (world space)
    dg = bpy.context.evaluated_depsgraph_get()
    frame_orig, sub_orig = sc.frame_current, sc.frame_subframe
    sw_rest = src.evaluated_get(dg).matrix_world.copy()
    tw = tgt.evaluated_get(dg).matrix_world.copy()
    tw_rot = tw.to_quaternion().normalized()
    tw_inv = tw.inverted_safe()
    s_rest = {k: _rest_world(sw_rest, src.data.bones[sb]) for k, (sb, _tb) in pairs.items()}
    t_rest = {k: _rest_world(tw, tgt.data.bones[tb]) for k, (_sb, tb) in pairs.items()}
    yaw_s, yaw_t = _yaw(sw_rest, src, s_slots), _yaw(tw, tgt, t_slots)
    yaw = (yaw_t - yaw_s) if (p["align_facing"] and yaw_s is not None and yaw_t is not None) else 0.0
    if p["align_facing"] and (yaw_s is None or yaw_t is None):
        ctx.warn("facing alignment skipped: no left/right limb pair found on both rigs")
    align = Quaternion((0.0, 0.0, 1.0), yaw)
    align_inv = align.inverted()
    hips = "hips" if "hips" in pairs else None
    root_motion = bool(p["root_motion"] and hips)
    if p["root_motion"] and not hips:
        ctx.warn("root motion skipped: no hips bone mapped on both rigs")
    scale, scale_basis = 1.0, "fallback_1.0"
    if "root_scale" in p:
        scale, scale_basis = float(p["root_scale"]), "explicit"
    else:
        for side in "LR":
            ls, lt = _leg_length(sw_rest, src, s_slots, side), _leg_length(tw, tgt, t_slots, side)
            if ls and lt:
                scale, scale_basis = lt / ls, f"leg_length_ratio.{side}"
                break
        else:
            if root_motion:
                ctx.warn("leg length not measurable on both rigs: root motion scale 1.0")

    # ---- pass 1: sample the source (one frame_set per frame, source only read)
    samples = []            # per frame: {slot: desired target world rotation}, hips travel (world)
    try:
        for i, f in enumerate(frames):
            if i % 16 == 0:
                ctx.check_cancel()
                ctx.progress(0.6 * i / len(frames), f"sampling source frame {f}")
            sc.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            se = src.evaluated_get(dg)
            sw = se.matrix_world
            sw_q = sw.to_quaternion().normalized()
            rot = {}
            for k, (sb, _tb) in pairs.items():
                pose_w = (sw_q @ se.pose.bones[sb].matrix.to_quaternion()).normalized()
                rest_w = (sw_q @ src.data.bones[sb].matrix_local.to_quaternion()).normalized()
                delta = align @ (pose_w @ rest_w.inverted()) @ align_inv
                rot[k] = (delta @ t_rest[k][0]).normalized()
            travel = None
            if root_motion:
                sb = pairs[hips][0]
                travel = align @ ((sw @ se.pose.bones[sb].matrix.translation)
                                  - (sw @ src.data.bones[sb].matrix_local.translation)) * scale
            samples.append((rot, travel))
    finally:
        sc.frame_set(frame_orig, subframe=sub_orig)

    # ---- pass 2: solve target local rotations mathematically, parents first (no depsgraph update per bone)
    static = {}
    for b in t_bones:
        pb = tgt.pose.bones[b.name]
        if b.name in by_target and pb.rotation_mode != "QUATERNION":
            pb.rotation_mode = "QUATERNION"
        static[b.name] = pb.matrix_basis.copy()
    curves: dict = {}
    prev_q: dict = {}
    for b in t_bones:
        if b.name in by_target:
            esc = bpy.utils.escape_identifier(b.name)
            for i in range(4):
                curves[(f'pose.bones["{esc}"].rotation_quaternion', i, b.name)] = []
            if root_motion and by_target[b.name][0] == hips:
                for i in range(3):
                    curves[(f'pose.bones["{esc}"].location', i, b.name)] = []
    for fi, (rot, travel) in enumerate(samples):
        if fi % 64 == 0:
            ctx.check_cancel()
            ctx.progress(0.6 + 0.3 * fi / len(samples), "solving target pose")
        pose: dict[str, Matrix] = {}
        for b in t_bones:
            kw = {} if b.parent is None else {"parent_matrix": pose[b.parent.name],
                                              "parent_matrix_local": b.parent.matrix_local}
            basis = static[b.name]
            if b.name not in by_target:
                pose[b.name] = b.convert_local_to_pose(basis, b.matrix_local, **kw)
                continue
            k = by_target[b.name][0]
            loc, _q, scl = basis.decompose()
            fk = b.convert_local_to_pose(Matrix.LocRotScale(loc, Quaternion(), scl), b.matrix_local, **kw)
            pos = fk.translation
            is_root = root_motion and k == hips
            if is_root:
                pos = tw_inv @ (t_rest[k][1] + travel)
            want = Matrix.LocRotScale(pos, (tw_rot.inverted() @ rot[k]).normalized(), fk.to_scale())
            new_loc, q, _s = b.convert_local_to_pose(want, b.matrix_local, invert=True, **kw).decompose()
            q.normalize()
            last = prev_q.get(b.name)
            if last is not None and last.dot(q) < 0.0:
                q.negate()                                     # keep the shortest arc between neighbouring keys
            prev_q[b.name] = q.copy()
            if not is_root:
                new_loc = loc
            pose[b.name] = b.convert_local_to_pose(Matrix.LocRotScale(new_loc, q, scl), b.matrix_local, **kw)
            esc = bpy.utils.escape_identifier(b.name)
            for i in range(4):
                curves[(f'pose.bones["{esc}"].rotation_quaternion', i, b.name)].append(q[i])
            if is_root:
                for i in range(3):
                    curves[(f'pose.bones["{esc}"].location', i, b.name)].append(new_loc[i])

    # ---- bake
    old = tgt.animation_data.action if tgt.animation_data else None
    if old is not None:
        old.use_fake_user = True
        ctx.warn(f"target action '{old.name}' was replaced by the baked action (kept in the file with a fake user)")
    name = p.get("action") or f"{tgt.name}_from_{src_act.name if src_act else src.name}"[:63]
    act = _new_baked_action(name, tgt, curves, frames)

    # ---- verify on the evaluated result
    n = min(p["verify_samples"], len(frames))
    idx = sorted({round(i * (len(frames) - 1) / max(1, n - 1)) for i in range(n)}) if n > 1 else [0]
    err = {k: 0.0 for k in pairs}
    try:
        for i in idx:
            sc.frame_set(frames[i])
            dg = bpy.context.evaluated_depsgraph_get()
            te = tgt.evaluated_get(dg)
            te_q = te.matrix_world.to_quaternion().normalized()
            for k, (_sb, tb) in pairs.items():
                got = (te_q @ te.pose.bones[tb].matrix.to_quaternion()).normalized()
                err[k] = max(err[k], 2.0 * math.acos(min(1.0, abs(samples[i][0][k].dot(got)))))   # q and -q are equal
    finally:
        sc.frame_set(frame_orig, subframe=sub_orig)
    ids.bump(tgt)
    worst = max(err.values())
    if worst > math.radians(2.0):
        bad = sorted((k for k in err if err[k] > math.radians(2.0)), key=lambda k: -err[k])[:6]
        ctx.warn(f"baked pose deviates from the intended rotations by up to {math.degrees(worst):.1f} deg on {bad} "
                 "(constraints, drivers or non-inherited rotation on the target?)")
    mapped_s = {sb for sb, _tb in pairs.values()}
    mapped_t = set(by_target)
    return {
        "objects": [ctx.describe(tgt)], "source": src.name, "target": tgt.name, "action": _action_info(act),
        "frames": {"start": frames[0], "end": frames[-1], "step": p["frame_step"], "count": len(frames)},
        "mapped_slots": [{"slot": k, "source": pairs[k][0], "target": pairs[k][1]} for k in order],
        "mapped_count": len(pairs),
        "unmapped_slots": [s for s in HUMANOID_SLOTS if s not in pairs],
        "unmapped_source_bones": [b.name for b in _bones_parent_first(src) if b.name not in mapped_s][:200],
        "unmapped_target_bones": [b.name for b in t_bones if b.name not in mapped_t][:200],
        "facing": {"aligned": bool(p["align_facing"] and yaw_s is not None and yaw_t is not None),
                   "yaw": round(yaw, 6), "yaw_degrees": round(math.degrees(yaw), 4)},
        "root_motion": {"enabled": root_motion, "bone": pairs[hips][1] if root_motion else None,
                        "scale": round(scale, 6), "scale_basis": scale_basis,
                        "max_travel": round(max((t.length for _r, t in samples), default=0.0), 6)
                        if root_motion else 0.0},
        "verify": {"sample_frames": [frames[i] for i in idx],
                   "max_error": round(worst, 6), "max_error_degrees": round(math.degrees(worst), 4),
                   "per_slot": {k: {"max_error": round(err[k], 6), "max_error_degrees": round(math.degrees(err[k]), 4)}
                                for k in order}},
        "rotation_mode_set": "QUATERNION",
    }
