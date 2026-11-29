# SPDX-License-Identifier: GPL-3.0-or-later
"""Principled BSDF material library, procedural layers (edge wear, dirt, scratches, decals),
assignment, inspection and numpy procedural PBR texture generation."""
from __future__ import annotations

import json
import math
import struct
import zlib

import bpy
import numpy as np
from mathutils import Vector

from ..core import ids, paths
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF, VEC3

PRESET_KEY, LAYERS_KEY = "mf_preset", "mf_layers"
GROUP_VERSION = "v1"
COLOR = {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1}, "minItems": 3, "maxItems": 4,
         "description": "Linear RGB(A), 0..1."}
UNIT = {"type": "number", "minimum": 0, "maximum": 1}

# Principled inputs per preset (Blender 4.x socket names). "detail" selects a procedural builder.
PRESETS = {
    "painted_metal": {"Base Color": (0.55, 0.08, 0.06), "Metallic": 0.0, "Roughness": 0.42, "Coat Weight": 0.35,
                      "Coat Roughness": 0.15, "detail": "fine_noise"},
    # Mill-finish / galvanised look. Roughness 0.65 (detail noise 0.60-0.70) with a slightly darker base keeps
    # a flat face that mirrors the review key light below white (roughness 0.32 gave ~8x white: backlog #61).
    "bare_metal": {"Base Color": (0.50, 0.51, 0.53), "Metallic": 1.0, "Roughness": 0.65, "detail": "fine_noise"},
    "brushed_metal": {"Base Color": (0.62, 0.62, 0.64), "Metallic": 1.0, "Roughness": 0.38, "Anisotropic": 0.6,
                      "detail": "brushed"},
    "plastic_glossy": {"Base Color": (0.05, 0.22, 0.6), "Metallic": 0.0, "Roughness": 0.12, "IOR": 1.46},
    "plastic_matte": {"Base Color": (0.18, 0.18, 0.19), "Metallic": 0.0, "Roughness": 0.62, "IOR": 1.46,
                      "detail": "fine_noise"},
    "rubber": {"Base Color": (0.025, 0.025, 0.027), "Metallic": 0.0, "Roughness": 0.82, "Specular IOR Level": 0.3,
               "detail": "grain"},
    "glass": {"Base Color": (0.95, 0.98, 1.0), "Metallic": 0.0, "Roughness": 0.03, "IOR": 1.45,
              "Transmission Weight": 1.0},
    "concrete": {"Base Color": (0.42, 0.41, 0.39), "Metallic": 0.0, "Roughness": 0.88, "detail": "concrete"},
    "fabric": {"Base Color": (0.2, 0.24, 0.32), "Metallic": 0.0, "Roughness": 0.9, "Sheen Weight": 0.6,
               "Sheen Roughness": 0.5, "detail": "fabric"},
    "skin": {"Base Color": (0.78, 0.5, 0.39), "Metallic": 0.0, "Roughness": 0.48, "Subsurface Weight": 0.35,
             "Subsurface Radius": (1.0, 0.35, 0.2), "Subsurface Scale": 0.01, "detail": "grain"},
    "wood": {"Base Color": (0.36, 0.2, 0.09), "Metallic": 0.0, "Roughness": 0.55, "detail": "wood"},
    "emissive": {"Base Color": (0.02, 0.02, 0.02), "Metallic": 0.0, "Roughness": 0.5,
                 "Emission Color": (0.1, 0.8, 1.0), "Emission Strength": 6.0},
    "carbon": {"Base Color": (0.03, 0.03, 0.035), "Metallic": 0.0, "Roughness": 0.35, "Coat Weight": 1.0,
               "Coat Roughness": 0.05, "detail": "carbon"},
}
OVERRIDES = {  # op parameter -> Principled socket
    "base_color": "Base Color", "metallic": "Metallic", "roughness": "Roughness", "ior": "IOR", "alpha": "Alpha",
    "emission_color": "Emission Color", "emission_strength": "Emission Strength",
    "transmission": "Transmission Weight", "coat": "Coat Weight", "coat_roughness": "Coat Roughness",
    "sheen": "Sheen Weight", "subsurface": "Subsurface Weight", "anisotropic": "Anisotropic",
    "specular": "Specular IOR Level",
}

# ----------------------------------------------------------------------------- node helpers


def _n(nt, kind, x=0, y=0, **props):
    node = nt.nodes.new(kind)
    node.location = (x, y)
    for k, v in props.items():
        setattr(node, k, v)
    return node


def _set(sock, value):
    if sock.type == "RGBA":
        v = list(value) if isinstance(value, (list, tuple)) else [value] * 3
        sock.default_value = (v[0], v[1], v[2], v[3] if len(v) > 3 else 1.0)
    elif sock.type == "VECTOR":
        sock.default_value = tuple(value)[:3]
    else:
        sock.default_value = float(value)


def principled(mat):
    """Principled BSDF feeding the active material output (or any Principled), else None."""
    if mat is None or not mat.use_nodes or mat.node_tree is None:
        return None
    nt = mat.node_tree
    out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    if out is not None and out.inputs["Surface"].is_linked:
        n = out.inputs["Surface"].links[0].from_node
        if n.type == "BSDF_PRINCIPLED":
            return n
    return next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)


def _source(sock):
    return sock.links[0].from_socket if sock.is_linked else None


def _mix_into(nt, bsdf, input_name, fac, value, x=-300, y=0):
    """Insert Mix(previous, value, fac) in front of a Principled input; returns the mix node."""
    sock = bsdf.inputs[input_name]
    prev = _source(sock)
    if sock.type == "RGBA":
        mix = _n(nt, "ShaderNodeMix", x, y, data_type="RGBA")
        a, b, res = mix.inputs[6], mix.inputs[7], mix.outputs[2]
    else:
        mix = _n(nt, "ShaderNodeMix", x, y, data_type="FLOAT")
        a, b, res = mix.inputs[2], mix.inputs[3], mix.outputs[0]
    mix.label = f"MF layer {input_name}"
    if prev is not None:
        nt.links.new(prev, a)
    else:
        _set(a, list(sock.default_value) if sock.type == "RGBA" else sock.default_value)
    if hasattr(value, "is_output"):
        nt.links.new(value, b)
    else:
        _set(b, value)
    nt.links.new(fac, mix.inputs[0])
    nt.links.new(res, sock)
    return mix


def _add_bump(nt, bsdf, height_sock, strength, distance=0.002, x=-300, y=-400):
    bump = _n(nt, "ShaderNodeBump", x, y)
    bump.inputs["Strength"].default_value = strength
    bump.inputs["Distance"].default_value = distance
    prev = _source(bsdf.inputs["Normal"])
    if prev is not None:
        nt.links.new(prev, bump.inputs["Normal"])
    nt.links.new(height_sock, bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return bump


def _coords(nt, scale=1.0, stretch=(1, 1, 1), x=-1100, y=0):
    tc = _n(nt, "ShaderNodeTexCoord", x, y)
    mp = _n(nt, "ShaderNodeMapping", x + 180, y)
    mp.inputs["Scale"].default_value = (scale * stretch[0], scale * stretch[1], scale * stretch[2])
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    return mp.outputs["Vector"]


def _noise(nt, vec, scale, detail=4.0, rough=0.55, x=-700, y=0):
    nz = _n(nt, "ShaderNodeTexNoise", x, y)
    nz.inputs["Scale"].default_value = scale
    nz.inputs["Detail"].default_value = detail
    nz.inputs["Roughness"].default_value = rough
    if vec is not None:
        nt.links.new(vec, nz.inputs["Vector"])
    return nz.outputs["Fac"]


def _remap(nt, val, lo, hi, to_lo=0.0, to_hi=1.0, x=-500, y=0):
    mr = _n(nt, "ShaderNodeMapRange", x, y, interpolation_type="SMOOTHSTEP")
    nt.links.new(val, mr.inputs["Value"])
    for k, v in (("From Min", lo), ("From Max", hi), ("To Min", to_lo), ("To Max", to_hi)):
        if hasattr(v, "is_output"):
            nt.links.new(v, mr.inputs[k])
        else:
            mr.inputs[k].default_value = v
    return mr.outputs["Result"]


def _math(nt, op, a, b=None, c=None, x=0, y=0):
    m = _n(nt, "ShaderNodeMath", x, y, operation=op)
    for i, v in enumerate((a, b, c)):
        if v is None:
            continue
        if hasattr(v, "is_output"):
            nt.links.new(v, m.inputs[i])
        else:
            m.inputs[i].default_value = v
    return m.outputs[0]


# ----------------------------------------------------------------------------- procedural detail per preset


def _detail(nt, bsdf, kind, scale, bump_strength):
    base = list(bsdf.inputs["Base Color"].default_value)
    rough = bsdf.inputs["Roughness"].default_value

    def tone(f):
        return (min(1, base[0] * f), min(1, base[1] * f), min(1, base[2] * f), 1.0)

    if kind == "fine_noise":
        fac = _noise(nt, _coords(nt, scale), 60.0, 3.0)
        r = _remap(nt, fac, 0.3, 0.7, max(0.0, rough - 0.05), min(1.0, rough + 0.05), y=-200)
        nt.links.new(r, bsdf.inputs["Roughness"])
    elif kind == "grain":
        fac = _noise(nt, _coords(nt, scale), 350.0, 2.0)
        _add_bump(nt, bsdf, fac, 0.15 * bump_strength, 0.0005)
    elif kind == "brushed":
        fac = _noise(nt, _coords(nt, scale, (1.0, 1.0, 0.02)), 220.0, 3.0)
        r = _remap(nt, fac, 0.25, 0.75, max(0.0, rough - 0.12), min(1.0, rough + 0.12), y=-200)
        nt.links.new(r, bsdf.inputs["Roughness"])
        _add_bump(nt, bsdf, fac, 0.08 * bump_strength, 0.0003)
    elif kind == "concrete":
        vec = _coords(nt, scale)
        big = _noise(nt, vec, 3.0, 6.0, 0.6)
        small = _noise(nt, vec, 45.0, 4.0, 0.7, y=-250)
        f = _remap(nt, big, 0.3, 0.7)
        mix = _n(nt, "ShaderNodeMix", -300, 100, data_type="RGBA")
        mix.inputs[6].default_value, mix.inputs[7].default_value = tone(0.72), tone(1.18)
        nt.links.new(f, mix.inputs[0])
        nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
        h = _math(nt, "ADD", small, big, x=-500, y=-300)
        _add_bump(nt, bsdf, h, 0.35 * bump_strength, 0.003)
        nt.links.new(_remap(nt, small, 0.3, 0.7, max(0, rough - 0.08), min(1, rough + 0.08), y=-500),
                     bsdf.inputs["Roughness"])
    elif kind == "fabric":
        vec = _coords(nt, scale)
        waves = []
        for i, direction in enumerate(("X", "Y")):
            w = _n(nt, "ShaderNodeTexWave", -700, -200 * i, wave_type="BANDS", bands_direction=direction)
            w.inputs["Scale"].default_value = 260.0
            nt.links.new(vec, w.inputs["Vector"])
            waves.append(w.outputs["Fac"])
        h = _math(nt, "MAXIMUM", waves[0], waves[1], x=-500, y=-100)
        _add_bump(nt, bsdf, h, 0.5 * bump_strength, 0.0006)
        mix = _n(nt, "ShaderNodeMix", -300, 100, data_type="RGBA")
        mix.inputs[6].default_value, mix.inputs[7].default_value = tone(0.7), tone(1.1)
        nt.links.new(h, mix.inputs[0])
        nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
    elif kind == "wood":
        vec = _coords(nt, scale, (1.0, 1.0, 0.08))
        w = _n(nt, "ShaderNodeTexWave", -700, 0, wave_type="RINGS", rings_direction="Z")
        w.inputs["Scale"].default_value = 9.0
        w.inputs["Distortion"].default_value = 5.0
        w.inputs["Detail"].default_value = 3.0
        w.inputs["Detail Scale"].default_value = 1.5
        nt.links.new(vec, w.inputs["Vector"])
        mix = _n(nt, "ShaderNodeMix", -300, 100, data_type="RGBA")
        mix.inputs[6].default_value, mix.inputs[7].default_value = tone(0.55), tone(1.25)
        nt.links.new(w.outputs["Fac"], mix.inputs[0])
        nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
        nt.links.new(_remap(nt, w.outputs["Fac"], 0.0, 1.0, min(1, rough + 0.1), max(0, rough - 0.1), y=-250),
                     bsdf.inputs["Roughness"])
        _add_bump(nt, bsdf, w.outputs["Fac"], 0.12 * bump_strength, 0.0008)
    elif kind == "carbon":
        vec = _coords(nt, scale)
        ch = _n(nt, "ShaderNodeTexChecker", -700, 0)
        ch.inputs["Scale"].default_value = 400.0
        ch.inputs["Color1"].default_value, ch.inputs["Color2"].default_value = tone(0.6), tone(1.9)
        nt.links.new(vec, ch.inputs["Vector"])
        nt.links.new(ch.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(_remap(nt, ch.outputs["Fac"], 0.0, 1.0, max(0, rough - 0.1), min(1, rough + 0.1), y=-250),
                     bsdf.inputs["Roughness"])
        _add_bump(nt, bsdf, ch.outputs["Fac"], 0.1 * bump_strength, 0.0003)


# ----------------------------------------------------------------------------- mask node groups


def _group(name, inputs, builder):
    full = f"MF_{name}.{GROUP_VERSION}"
    ng = bpy.data.node_groups.get(full)
    if ng is not None and ng.bl_idname == "ShaderNodeTree":
        return ng
    ng = bpy.data.node_groups.new(full, "ShaderNodeTree")
    for nm, typ, default in inputs:
        s = ng.interface.new_socket(name=nm, in_out="INPUT", socket_type=typ)
        if default is not None:
            s.default_value = default
    ng.interface.new_socket(name="Mask", in_out="OUTPUT", socket_type="NodeSocketFloat")
    gi, go = _n(ng, "NodeGroupInput", -1200, 0), _n(ng, "NodeGroupOutput", 400, 0)
    ng.links.new(builder(ng, gi), go.inputs["Mask"])
    return ng


def _ao(ng, gi, dist_name, inside):
    ao = _n(ng, "ShaderNodeAmbientOcclusion", -900, 200, inside=inside, only_local=True, samples=16)
    ng.links.new(gi.outputs[dist_name], ao.inputs["Distance"])
    return _math(ng, "SUBTRACT", 1.0, ao.outputs["AO"], x=-700, y=200)


def _build_edge_wear(ng, gi):
    inv = _ao(ng, gi, "Width", True)        # inside AO: convex edges read as occluded (works in EEVEE Next + Cycles)
    tc = _n(ng, "ShaderNodeTexCoord", -1100, -200)
    nz = _n(ng, "ShaderNodeTexNoise", -900, -200)
    nz.inputs["Detail"].default_value = 5.0
    ng.links.new(tc.outputs["Object"], nz.inputs["Vector"])
    ng.links.new(gi.outputs["Noise Scale"], nz.inputs["Scale"])
    brk = _math(ng, "MULTIPLY_ADD", nz.outputs["Fac"], 1.2, 0.4, x=-700, y=-200)
    v = _math(ng, "MULTIPLY", inv, brk, x=-500, y=0)
    lo = _math(ng, "MULTIPLY", _math(ng, "SUBTRACT", 1.0, gi.outputs["Amount"], x=-700, y=-400), 0.5, x=-500, y=-400)
    hi = _math(ng, "ADD", lo, 0.15, x=-300, y=-400)
    return _remap(ng, v, lo, hi, x=0, y=0)


def _build_dirt(ng, gi):
    inv = _ao(ng, gi, "Distance", False)    # regular AO: cavities / contact areas
    tc = _n(ng, "ShaderNodeTexCoord", -1100, -200)
    nz = _n(ng, "ShaderNodeTexNoise", -900, -200)
    nz.inputs["Detail"].default_value = 6.0
    ng.links.new(tc.outputs["Object"], nz.inputs["Vector"])
    ng.links.new(gi.outputs["Noise Scale"], nz.inputs["Scale"])
    v = _math(ng, "MULTIPLY", inv, _math(ng, "ADD", nz.outputs["Fac"], 0.5, x=-700, y=-200), x=-500, y=0)
    lo = _math(ng, "MULTIPLY", _math(ng, "SUBTRACT", 1.0, gi.outputs["Amount"], x=-700, y=-400), 0.4, x=-500, y=-400)
    hi = _math(ng, "ADD", lo, 0.3, x=-300, y=-400)
    return _remap(ng, v, lo, hi, x=0, y=0)


def _build_scratches(ng, gi):
    tc = _n(ng, "ShaderNodeTexCoord", -1300, 0)
    long_ = _math(ng, "MULTIPLY", gi.outputs["Scale"], 0.04, x=-1100, y=-300)
    comb = _n(ng, "ShaderNodeCombineXYZ", -900, -300)
    ng.links.new(long_, comb.inputs[0])
    ng.links.new(gi.outputs["Scale"], comb.inputs[1])
    ng.links.new(gi.outputs["Scale"], comb.inputs[2])
    lo = _math(ng, "SUBTRACT", 0.82, _math(ng, "MULTIPLY", gi.outputs["Density"], 0.14, x=-700, y=-500), x=-500, y=-500)
    hi = _math(ng, "ADD", lo, 0.02, x=-300, y=-500)
    masks = []
    for i, rot in enumerate(((0.0, 0.0, 0.0), (0.4, 0.9, 1.15), (1.2, 0.2, 2.3))):
        mp = _n(ng, "ShaderNodeMapping", -700, 250 - 250 * i)
        mp.inputs["Rotation"].default_value = rot
        mp.inputs["Location"].default_value = (3.1 * i, 1.7 * i, 0.9 * i)
        ng.links.new(tc.outputs["Object"], mp.inputs["Vector"])
        ng.links.new(comb.outputs[0], mp.inputs["Scale"])
        nz = _n(ng, "ShaderNodeTexNoise", -500, 250 - 250 * i)
        nz.inputs["Scale"].default_value = 30.0
        nz.inputs["Detail"].default_value = 1.0
        ng.links.new(mp.outputs["Vector"], nz.inputs["Vector"])
        masks.append(_remap(ng, nz.outputs["Fac"], lo, hi, x=-200, y=250 - 250 * i))
    m = _math(ng, "MAXIMUM", masks[0], masks[1], x=0, y=100)
    return _math(ng, "MAXIMUM", m, masks[2], x=200, y=0)


def _build_stripes(ng, gi):
    dot = _n(ng, "ShaderNodeVectorMath", -500, 0, operation="DOT_PRODUCT")
    ng.links.new(gi.outputs["Vector"], dot.inputs[0])
    ng.links.new(gi.outputs["Direction"], dot.inputs[1])
    fr = _math(ng, "FRACT", _math(ng, "MULTIPLY", dot.outputs["Value"], gi.outputs["Scale"], x=-300, y=0), x=-100, y=0)
    return _math(ng, "LESS_THAN", fr, gi.outputs["Width"], x=100, y=0)


def _build_box(ng, gi):
    a = _n(ng, "ShaderNodeVectorMath", -900, 100, operation="SUBTRACT")
    ng.links.new(gi.outputs["Vector"], a.inputs[0])
    ng.links.new(gi.outputs["Min"], a.inputs[1])
    b = _n(ng, "ShaderNodeVectorMath", -900, -100, operation="SUBTRACT")
    ng.links.new(gi.outputs["Max"], b.inputs[0])
    ng.links.new(gi.outputs["Vector"], b.inputs[1])
    mn = _n(ng, "ShaderNodeVectorMath", -700, 0, operation="MINIMUM")
    ng.links.new(a.outputs[0], mn.inputs[0])
    ng.links.new(b.outputs[0], mn.inputs[1])
    sep = _n(ng, "ShaderNodeSeparateXYZ", -500, 0)
    ng.links.new(mn.outputs[0], sep.inputs[0])
    m = _math(ng, "MINIMUM", _math(ng, "MINIMUM", sep.outputs[0], sep.outputs[1], x=-300, y=0), sep.outputs[2], x=-100)
    return _math(ng, "GREATER_THAN", m, 0.0, x=100, y=0)


F, V = "NodeSocketFloat", "NodeSocketVector"
GROUPS = {
    "EdgeWearMask": ([("Width", F, 0.02), ("Amount", F, 0.5), ("Noise Scale", F, 25.0)], _build_edge_wear),
    "DirtMask": ([("Distance", F, 0.15), ("Amount", F, 0.5), ("Noise Scale", F, 6.0)], _build_dirt),
    "ScratchMask": ([("Scale", F, 1.0), ("Density", F, 0.5)], _build_scratches),
    "StripeMask": ([("Vector", V, None), ("Direction", V, (0.707107, 0.707107, 0.707107)), ("Scale", F, 4.0),
                    ("Width", F, 0.5)], _build_stripes),
    "BoxMask": ([("Vector", V, None), ("Min", V, None), ("Max", V, None)], _build_box),
}


def _group_node(nt, name, x=-600, y=0, **values):
    ng = _group(name, *GROUPS[name])
    node = _n(nt, "ShaderNodeGroup", x, y)
    node.node_tree = ng
    node.label = f"MF {name}"
    for k, v in values.items():
        _set(node.inputs[k], v) if not hasattr(v, "is_output") else nt.links.new(v, node.inputs[k])
    return node


# ----------------------------------------------------------------------------- layers

HAZARD_YELLOW, HAZARD_BLACK = (0.9, 0.62, 0.02), (0.02, 0.02, 0.02)


def hazard_colors(color=None, color2=None):
    """Stripe colour pair of a hazard decal. A missing colour defaults to whichever of hazard yellow / near-black
    contrasts with the given one, so a decal with only one (possibly dark) colour never renders solid."""
    lum = lambda c: 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]  # noqa: E731
    pick = lambda other: HAZARD_YELLOW if lum(other) < 0.2 else HAZARD_BLACK  # noqa: E731
    if color is None and color2 is None:
        return HAZARD_YELLOW, HAZARD_BLACK
    if color2 is None:
        return tuple(color[:3]), pick(color)
    if color is None:
        return pick(color2), tuple(color2[:3])
    return tuple(color[:3]), tuple(color2[:3])


LAYER_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["type"],
    "properties": {
        "type": {"type": "string", "enum": ["edge_wear", "dirt", "scratches", "decal"]},
        "color": COLOR,
        "color2": {**COLOR, "description": "decal hazard: second stripe colour. Default contrasts with 'color': "
                                           "near-black for a light colour, hazard yellow for a dark one (a "
                                           "hazard decal with only 'color' never renders solid)."},
        "roughness": UNIT, "metallic": UNIT,
        "amount": {**UNIT, "description": "Coverage/intensity 0..1."},
        "width": {"type": "number", "exclusiveMinimum": 0, "maximum": 10,
                  "description": "edge_wear: edge band width; dirt: AO distance (meters)."},
        "scale": {"type": "number", "exclusiveMinimum": 0, "maximum": 10000,
                  "description": "Noise/pattern frequency (per meter of object space, or per UV unit)."},
        "bump": {"type": "number", "minimum": -2, "maximum": 2, "description": "scratches: bump strength."},
        "pattern": {"type": "string", "enum": ["stripe", "hazard", "image"], "default": "hazard",
                    "description": "decal pattern."},
        "image": {"type": "string", "maxLength": 400, "description": "decal image path (allowed roots); alpha = mask."},
        "angle": {"type": "number", "description": "decal stripe angle, radians (uv: stripe normal = (cos, sin); object "
                                                   "space: (cos, cos, sin), i.e. pi/4 gives diagonals on axis-aligned faces)."},
        "stripe_width": {**UNIT, "description": "Fraction of the stripe period that is 'color'."},
        "coords": {"type": "string", "enum": ["object", "uv"], "default": "object"},
        "region_min": VEC3, "region_max": VEC3,
        "opacity": UNIT,
    }}


def add_layer(mat, spec: dict) -> dict:
    """Append one procedural layer to a Principled material. Returns a summary dict."""
    bsdf = principled(mat)
    if bsdf is None:
        raise OperationError(f"material '{mat.name}' has no Principled BSDF", "no_principled")
    nt = mat.node_tree
    n_layers = len(json.loads(mat.get(LAYERS_KEY, "[]")))
    y = -700 - 600 * n_layers
    t = spec["type"]
    info = {"type": t}
    if t == "edge_wear":
        g = _group_node(nt, "EdgeWearMask", -800, y, **{"Width": spec.get("width", 0.02),
                                                         "Amount": spec.get("amount", 0.5),
                                                         "Noise Scale": spec.get("scale", 25.0)})
        fac = g.outputs["Mask"]
        _mix_into(nt, bsdf, "Base Color", fac, spec.get("color", (0.62, 0.62, 0.64)), -400, y)
        _mix_into(nt, bsdf, "Metallic", fac, spec.get("metallic", 1.0), -400, y - 200)
        _mix_into(nt, bsdf, "Roughness", fac, spec.get("roughness", 0.3), -400, y - 400)
        info["mask"] = ("inside-AO (convex edges) x object-space noise; EEVEE Next (screen-space, weaker) and "
                        "Cycles / bakes (ray-traced, stronger)")
    elif t == "dirt":
        g = _group_node(nt, "DirtMask", -800, y, **{"Distance": spec.get("width", 0.15),
                                                     "Amount": spec.get("amount", 0.5),
                                                     "Noise Scale": spec.get("scale", 6.0)})
        fac = g.outputs["Mask"]
        _mix_into(nt, bsdf, "Base Color", fac, spec.get("color", (0.07, 0.05, 0.035)), -400, y)
        _mix_into(nt, bsdf, "Metallic", fac, spec.get("metallic", 0.0), -400, y - 200)
        _mix_into(nt, bsdf, "Roughness", fac, spec.get("roughness", 0.92), -400, y - 400)
        info["mask"] = ("AO (cavities) x object-space noise; EEVEE Next (screen-space, weaker) and Cycles / bakes "
                        "(ray-traced, stronger)")
    elif t == "scratches":
        g = _group_node(nt, "ScratchMask", -800, y, **{"Scale": spec.get("scale", 1.0),
                                                        "Density": spec.get("amount", 0.5)})
        fac = g.outputs["Mask"]
        base = list(bsdf.inputs["Base Color"].default_value)
        _mix_into(nt, bsdf, "Base Color", fac, spec.get("color", [min(1.0, c * 1.6 + 0.1) for c in base[:3]]), -400, y)
        _mix_into(nt, bsdf, "Roughness", fac, spec.get("roughness", 0.22), -400, y - 400)
        if "metallic" in spec:
            _mix_into(nt, bsdf, "Metallic", fac, spec["metallic"], -400, y - 200)
        if spec.get("bump", 0.3):
            _add_bump(nt, bsdf, _math(nt, "MULTIPLY", fac, -1.0, x=-600, y=y - 550), abs(spec.get("bump", 0.3)),
                      0.0004, -400, y - 550)
        info["mask"] = "three rotated stretched object-space noise bands"
    else:
        pattern = spec.get("pattern", "hazard")
        tc = _n(nt, "ShaderNodeTexCoord", -1300, y)
        vec = tc.outputs["UV" if spec.get("coords", "object") == "uv" else "Object"]
        region = None
        if spec.get("region_min") is not None or spec.get("region_max") is not None:
            if spec.get("region_min") is None or spec.get("region_max") is None:
                raise OperationError("decal region needs both region_min and region_max", "invalid_params")
            if any(b <= a for a, b in zip(spec["region_min"], spec["region_max"])):
                raise OperationError("decal region_max must exceed region_min", "invalid_params")
            region = _group_node(nt, "BoxMask", -800, y - 300, Vector=vec, Min=spec["region_min"],
                                 Max=spec["region_max"]).outputs["Mask"]
        opacity = spec.get("opacity", 1.0)
        if pattern == "image":
            if not spec.get("image"):
                raise OperationError("decal pattern 'image' needs 'image' path", "invalid_params")
            f = paths.check_output_path(spec["image"], must_exist_parent=False)
            if not f.is_file():
                raise OperationError(f"decal image not found: {f}", "not_found")
            img = bpy.data.images.load(str(f), check_existing=True)
            tex = _n(nt, "ShaderNodeTexImage", -800, y, extension="CLIP")
            tex.image = img
            mp = _n(nt, "ShaderNodeMapping", -1050, y)
            s = spec.get("scale", 1.0)
            mp.inputs["Scale"].default_value = (s, s, s)
            nt.links.new(vec, mp.inputs["Vector"])
            nt.links.new(mp.outputs["Vector"], tex.inputs["Vector"])
            fac = _math(nt, "MULTIPLY", tex.outputs["Alpha"], opacity, x=-600, y=y - 150)
            color = tex.outputs["Color"]
            info["image"] = img.name
        else:
            ang = spec.get("angle", math.pi / 4)
            direction = ((math.cos(ang), math.sin(ang), 0.0) if spec.get("coords", "object") == "uv"
                         else (math.cos(ang), math.cos(ang), math.sin(ang)))
            g = _group_node(nt, "StripeMask", -800, y, Vector=vec, Direction=direction,
                            Scale=spec.get("scale", 4.0), Width=spec.get("stripe_width", 0.5))
            if pattern == "hazard":
                cm = _n(nt, "ShaderNodeMix", -600, y, data_type="RGBA")
                c1, c2 = hazard_colors(spec.get("color"), spec.get("color2"))
                _set(cm.inputs[6], c2)
                _set(cm.inputs[7], c1)
                info["colors"] = [list(c1), list(c2)]
                nt.links.new(g.outputs["Mask"], cm.inputs[0])
                color = cm.outputs[2]
                fac = _n(nt, "ShaderNodeValue", -600, y - 200).outputs[0]
                fac.default_value = opacity
            else:
                color = spec.get("color", (0.9, 0.9, 0.9))
                fac = _math(nt, "MULTIPLY", g.outputs["Mask"], opacity, x=-600, y=y - 150)
        if region is not None:
            fac = _math(nt, "MULTIPLY", fac, region, x=-500, y=y - 300)
        _mix_into(nt, bsdf, "Base Color", fac, color, -400, y)
        _mix_into(nt, bsdf, "Roughness", fac, spec.get("roughness", 0.5), -400, y - 400)
        _mix_into(nt, bsdf, "Metallic", fac, spec.get("metallic", 0.0), -400, y - 200)
        info["pattern"] = pattern
    layers = json.loads(mat.get(LAYERS_KEY, "[]"))
    layers.append(spec)
    mat[LAYERS_KEY] = json.dumps(layers)
    return info


# ----------------------------------------------------------------------------- operations


def _get_material(name):
    m = bpy.data.materials.get(name)
    if m is None:
        raise OperationError(f"material '{name}' not found", "not_found",
                             {"available": [x.name for x in bpy.data.materials][:50]})
    return m


def _viewport_props(mat, bsdf):
    c = bsdf.inputs["Base Color"].default_value
    mat.diffuse_color = (c[0], c[1], c[2], 1.0)
    mat.metallic = bsdf.inputs["Metallic"].default_value
    mat.roughness = bsdf.inputs["Roughness"].default_value


@operation(name="material.create", category="materials",
           summary="Create a Principled BSDF material from a preset with overrides and optional procedural layers.",
           params={"name": NAME, "preset": {"type": "string", "enum": sorted(PRESETS)},
                   "base_color": COLOR, "metallic": UNIT, "roughness": UNIT,
                   "ior": {"type": "number", "minimum": 1.0, "maximum": 4.0}, "alpha": UNIT,
                   "emission_color": COLOR, "emission_strength": {"type": "number", "minimum": 0, "maximum": 1000},
                   "transmission": UNIT, "coat": UNIT, "coat_roughness": UNIT, "sheen": UNIT, "subsurface": UNIT,
                   "anisotropic": UNIT, "specular": UNIT,
                   "detail": {"type": "boolean", "default": True,
                              "description": "Add the preset's procedural variation (object-space noise/bump)."},
                   "detail_scale": {"type": "number", "exclusiveMinimum": 0, "maximum": 1000, "default": 1.0,
                                    "description": "Frequency multiplier of procedural detail."},
                   "bump_strength": {"type": "number", "minimum": 0, "maximum": 5, "default": 1.0},
                   "layers": {"type": "array", "maxItems": 8, "items": LAYER_SCHEMA},
                   "replace": {"type": "boolean", "default": False,
                               "description": "Rebuild an existing material of the same name in place."}},
           required=["name", "preset"],
           side_effects="creates (or rebuilds) a material datablock. Returns {material: <name>, created: bool "
                        "(false = an existing material was rebuilt because replace=true), replaced: bool, preset, "
                        "values: {base_color, metallic, roughness, users, layers...}, layers}",
           units="linear RGB 0..1, meters",
           limitations="Procedural detail/layers are shader nodes: they render in EEVEE Next and Cycles but are NOT "
                       "exported by glTF/FBX until baked (baking.bake_maps + baking.make_baked_material). "
                       "Anisotropy shows in Cycles only. Edge wear/dirt masks use the AO node: screen-space in EEVEE, "
                       "ray-traced in Cycles - so a Cycles render and every baking.bake_maps result show clearly MORE "
                       "dirt/wear than the EEVEE preview (bake_maps warns; judge the look from engine='cycles' or the "
                       "baked material). Review renders use sun lights and the Standard view transform (no tone "
                       "mapping): a FLAT face that mirrors the key light into the camera clips to white when a "
                       "metallic or glossy material has roughness below about 0.6 (bare_metal is tuned to stay "
                       "below white; brushed_metal, plastic_glossy, carbon and low roughness overrides can still "
                       "clip on such a face - bevel/break up large flat faces or raise roughness).",
           examples=[{"name": "HullPaint", "preset": "painted_metal", "base_color": [0.1, 0.25, 0.12],
                      "layers": [{"type": "edge_wear", "amount": 0.6}, {"type": "dirt", "amount": 0.4}]}])
def material_create(ctx, p):
    mat = bpy.data.materials.get(p["name"])
    if mat is not None and not p["replace"]:
        raise OperationError(f"material '{p['name']}' already exists (pass replace=true to rebuild)", "already_exists")
    created = mat is None
    if mat is None:
        mat = bpy.data.materials.new(p["name"])
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = _n(nt, "ShaderNodeOutputMaterial", 300, 0)
    bsdf = _n(nt, "ShaderNodeBsdfPrincipled", 0, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    preset = PRESETS[p["preset"]]
    for k, v in preset.items():
        if k != "detail":
            _set(bsdf.inputs[k], v)
    for param, sock in OVERRIDES.items():
        if param in p:
            _set(bsdf.inputs[sock], p[param])
    if p["preset"] == "emissive" and "base_color" in p and "emission_color" not in p:
        _set(bsdf.inputs["Emission Color"], p["base_color"])
    if LAYERS_KEY in mat:
        del mat[LAYERS_KEY]
    if p["detail"] and preset.get("detail"):
        _detail(nt, bsdf, preset["detail"], p["detail_scale"], p["bump_strength"])
    if bsdf.inputs["Transmission Weight"].default_value > 0 and hasattr(mat, "use_raytrace_refraction"):
        mat.use_raytrace_refraction = True
    if bsdf.inputs["Alpha"].default_value < 1.0 and hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    _viewport_props(mat, bsdf)
    mat[PRESET_KEY] = p["preset"]
    layers = [add_layer(mat, spec) for spec in p.get("layers") or []]
    ids.scene_bump()
    # flat, always-present confirmation: name, created (false = existing material rebuilt in place), preset
    return {"material": mat.name, "created": created, "replaced": not created, "preset": p["preset"],
            "values": _summary(mat), "layers": layers}


@operation(name="material.add_layer", category="materials",
           summary="Add a procedural layer (edge_wear, dirt, scratches, decal) on top of a Principled material.",
           params={"material": NAME, "layer": LAYER_SCHEMA}, required=["material", "layer"],
           side_effects="modifies the material node tree",
           limitations="Layers stack in call order by inserting Mix nodes before Base Color/Roughness/Metallic. "
                       "Masks are procedural (not exported until baked). Image decals need UVs when coords='uv'.",
           examples=[{"material": "HullPaint", "layer": {"type": "decal", "pattern": "hazard", "scale": 6,
                                                         "region_min": [-1, -1, 0.2], "region_max": [1, 1, 0.3]}}])
def material_add_layer(ctx, p):
    mat = _get_material(p["material"])
    info = add_layer(mat, p["layer"])
    ids.scene_bump()
    return {"material": _summary(mat), "layer": info}


SELECTOR = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "mode": {"type": "string", "enum": ["all", "material_index", "normal", "bbox"], "default": "all"},
        "material_index": {"type": "integer", "minimum": 0, "description": "Faces currently using this slot."},
        "normal": {**VEC3, "description": "Direction (object space unless space='world')."},
        "angle": {"type": "number", "exclusiveMinimum": 0, "maximum": math.pi, "default": 0.5,
                  "description": "Max angle (radians) between face normal and 'normal'."},
        "min": VEC3, "max": VEC3,
        "space": {"type": "string", "enum": ["local", "world"], "default": "local"}}}


@operation(name="material.assign", category="materials",
           summary="Assign a material to a whole object or to faces selected by slot index, normal direction or bbox.",
           params={"object": OBJ_REF, "material": NAME, "selector": SELECTOR,
                   "expected_revision": {"type": "integer"}},
           required=["object", "material"], side_effects="modifies material slots / face material indices",
           limitations="mode=all replaces every slot with the one material. bbox selects faces whose centre lies in the box.",
           examples=[{"object": "Body", "material": "HullPaint"},
                     {"object": "Body", "material": "Rubber", "selector": {"mode": "normal", "normal": [0, 0, -1], "angle": 0.3}}])
def material_assign(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    ids.check_revision(obj, p.get("expected_revision"))
    mat = _get_material(p["material"])
    me = obj.data
    sel = p.get("selector") or {"mode": "all"}
    mode = sel.get("mode", "all")
    npoly = len(me.polygons)
    if npoly == 0:
        raise OperationError("mesh has no faces", "invalid_geometry")
    if mode == "all":
        me.materials.clear()
        me.materials.append(mat)
        me.polygons.foreach_set("material_index", np.zeros(npoly, np.int32))
        count, slot = npoly, 0
    else:
        idx = np.zeros(npoly, np.int32)
        me.polygons.foreach_get("material_index", idx)
        world = sel.get("space", "local") == "world"
        if mode == "material_index":
            if "material_index" not in sel:
                raise OperationError("selector.material_index required", "invalid_params")
            mask = idx == sel["material_index"]
        elif mode == "normal":
            if "normal" not in sel or Vector(sel["normal"]).length < 1e-9:
                raise OperationError("selector.normal must be a non-zero vector", "invalid_params")
            d = Vector(sel["normal"]).normalized()
            if world:
                d = (obj.matrix_world.to_3x3().transposed() @ d).normalized()   # world dir -> local normal space
            nrm = np.empty(npoly * 3, np.float32)
            me.polygons.foreach_get("normal", nrm)
            mask = nrm.reshape(-1, 3) @ np.array(d, np.float32) >= math.cos(sel.get("angle", 0.5)) - 1e-6
        else:
            if "min" not in sel or "max" not in sel:
                raise OperationError("selector.min and selector.max required for bbox", "invalid_params")
            cen = np.empty(npoly * 3, np.float32)
            me.polygons.foreach_get("center", cen)
            cen = cen.reshape(-1, 3)
            if world:
                mw = np.array(obj.matrix_world, np.float32)
                cen = cen @ mw[:3, :3].T + mw[:3, 3]
            mask = np.all((cen >= np.array(sel["min"], np.float32) - 1e-6)
                          & (cen <= np.array(sel["max"], np.float32) + 1e-6), axis=1)
        count = int(mask.sum())
        if count == 0:
            raise OperationError("selector matched no faces", "empty_selection")
        if len(me.materials) == 0:
            me.materials.append(None)          # keep unselected faces on an empty slot 0
        slot = next((i for i, m in enumerate(me.materials) if m == mat), -1)
        if slot < 0:
            me.materials.append(mat)
            slot = len(me.materials) - 1
        idx[mask] = slot
        me.polygons.foreach_set("material_index", idx)
    me.update()
    ids.bump(obj)
    return {"objects": [ctx.describe(obj)], "metrics": {"faces_assigned": count, "faces_total": npoly, "slot": slot}}


def _summary(mat) -> dict:
    bsdf = principled(mat)
    d = {"name": mat.name, "users": mat.users, "preset": mat.get(PRESET_KEY), "principled": bsdf is not None,
         "layers": [l["type"] for l in json.loads(mat.get(LAYERS_KEY, "[]"))]}
    if bsdf is not None:
        for key, sock in (("base_color", "Base Color"), ("metallic", "Metallic"), ("roughness", "Roughness")):
            s = bsdf.inputs[sock]
            d[key] = "linked" if s.is_linked else (
                [round(v, 4) for v in s.default_value] if s.type == "RGBA" else round(s.default_value, 4))
    return d


@operation(name="material.list", category="materials", mutates=False, summary="List materials with preset, users and key values.",
           params={"only_meshforge": {"type": "boolean", "default": False,
                                      "description": "Only materials created by material.create / baking."},
                   "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 200}},
           examples=[{}])
def material_list(ctx, p):
    mats = [m for m in bpy.data.materials if not p["only_meshforge"] or PRESET_KEY in m]
    return {"materials": [_summary(m) for m in mats[: p["limit"]]], "count": len(mats),
            "presets": sorted(PRESETS)}


def gltf_friendly(mat) -> tuple[bool, list[str]]:
    """True when every linked Principled input comes straight from an Image Texture (normal via Normal Map)."""
    bsdf = principled(mat)
    if bsdf is None:
        return False, ["no Principled BSDF"]
    issues = []
    for s in bsdf.inputs:
        if not s.is_linked:
            continue
        n = s.links[0].from_node
        if s.name == "Normal" and n.type == "NORMAL_MAP":
            src = n.inputs["Color"].links[0].from_node if n.inputs["Color"].is_linked else None
            if src is None or src.type != "TEX_IMAGE" or src.image is None:
                issues.append("Normal: Normal Map is not fed by an image texture")
        elif n.type != "TEX_IMAGE" or n.image is None:
            issues.append(f"{s.name}: procedural source '{n.bl_idname}' is not exportable (bake first)")
    return not issues, issues


@operation(name="material.describe", category="materials", mutates=False,
           summary="Node tree summary of a material: nodes, links, Principled inputs, images, glTF readiness.",
           params={"material": NAME}, required=["material"], examples=[{"material": "HullPaint"}])
def material_describe(ctx, p):
    mat = _get_material(p["material"])
    d = _summary(mat)
    if mat.node_tree is None:
        return {"material": d, "nodes": [], "links": []}
    nt = mat.node_tree
    nodes = []
    for n in nt.nodes:
        nd = {"name": n.name, "type": n.bl_idname}
        if n.label:
            nd["label"] = n.label
        if n.type == "GROUP" and n.node_tree:
            nd["group"] = n.node_tree.name
        if n.type == "TEX_IMAGE" and n.image:
            nd["image"] = n.image.name
        nodes.append(nd)
    links = [{"from": f"{l.from_node.name}.{l.from_socket.name}", "to": f"{l.to_node.name}.{l.to_socket.name}"}
             for l in nt.links]
    bsdf = principled(mat)
    inputs = {}
    if bsdf is not None:
        for s in bsdf.inputs:
            if s.is_linked:
                inputs[s.name] = {"linked_from": f"{s.links[0].from_node.name}.{s.links[0].from_socket.name}"}
            elif hasattr(s, "default_value"):
                v = s.default_value
                inputs[s.name] = [round(x, 5) for x in v] if hasattr(v, "__len__") else round(float(v), 5)
    images = [{"name": n.image.name, "filepath": bpy.path.abspath(n.image.filepath), "size": list(n.image.size),
               "colorspace": n.image.colorspace_settings.name}
              for n in nt.nodes if n.type == "TEX_IMAGE" and n.image]
    ok, issues = gltf_friendly(mat)
    return {"material": d, "nodes": nodes, "links": links, "principled_inputs": inputs, "images": images,
            "gltf_friendly": ok, "gltf_issues": issues, "node_count": len(nodes), "link_count": len(links)}


# ----------------------------------------------------------------------------- image-texture material (glTF friendly)

MAP_COLORSPACE = {"base_color": "sRGB", "emission": "sRGB", "roughness": "Non-Color", "metallic": "Non-Color",
                  "normal": "Non-Color", "ao": "Non-Color", "height": "Non-Color"}


def _gltf_output_group():
    ng = bpy.data.node_groups.get("glTF Material Output")
    if ng is None:
        ng = bpy.data.node_groups.new("glTF Material Output", "ShaderNodeTree")
        ng.interface.new_socket(name="Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
        _n(ng, "NodeGroupInput", -200, 0)
    return ng


def build_image_material(name: str, images: dict, uv_layer: str | None = None, normal_strength: float = 1.0,
                         emission_strength: float = 1.0, base: dict | None = None):
    """Principled material with image textures wired directly (what glTF/FBX exporters understand).
    images: map type -> bpy.types.Image. AO goes to the exporter's 'glTF Material Output' group."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = _n(nt, "ShaderNodeOutputMaterial", 300, 0)
    bsdf = _n(nt, "ShaderNodeBsdfPrincipled", 0, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    for k, v in (base or {}).items():
        _set(bsdf.inputs[k], v)
    uv = None
    if uv_layer:
        uv = _n(nt, "ShaderNodeUVMap", -900, 0)
        uv.uv_map = uv_layer
    y = 300
    for kind in ("base_color", "metallic", "roughness", "emission", "normal", "ao"):
        img = images.get(kind)
        if img is None:
            continue
        tex = _n(nt, "ShaderNodeTexImage", -600, y)
        tex.image = img
        tex.label = kind
        y -= 300
        if uv is not None:
            nt.links.new(uv.outputs["UV"], tex.inputs["Vector"])
        if kind == "base_color":
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        elif kind == "metallic":
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Metallic"])
        elif kind == "roughness":
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Roughness"])
        elif kind == "emission":
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = emission_strength
        elif kind == "normal":
            nm = _n(nt, "ShaderNodeNormalMap", -300, y + 300)
            nm.inputs["Strength"].default_value = normal_strength
            if uv_layer:
                nm.uv_map = uv_layer
            nt.links.new(tex.outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
        elif kind == "ao":
            g = _n(nt, "ShaderNodeGroup", 0, -500)
            g.node_tree = _gltf_output_group()
            g.label = "glTF Material Output"
            nt.links.new(tex.outputs["Color"], g.inputs["Occlusion"])
    if LAYERS_KEY in mat:
        del mat[LAYERS_KEY]
    mat[PRESET_KEY] = "image_textures"
    return mat


# ----------------------------------------------------------------------------- procedural textures (numpy)


def _write_png(path, a: np.ndarray):
    a = np.ascontiguousarray(a, dtype=np.uint8)
    if a.ndim == 2:
        a = np.repeat(a[..., None], 3, axis=2)
    h, w, c = a.shape
    flt = a.copy()
    flt[:, 1:, :] = a[:, 1:, :] - a[:, :-1, :]
    raw = np.empty((h, w * c + 1), np.uint8)
    raw[:, 0] = 1
    raw[:, 1:] = flt.reshape(h, w * c)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2 if c == 3 else 6, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw.tobytes(), 6)) + chunk(b"IEND", b""))


def _norm01(a):
    lo, hi = float(a.min()), float(a.max())
    return (a - lo) / (hi - lo) if hi > lo else np.zeros_like(a)


def _spectral(rng, n, beta=1.6, aniso=(1.0, 1.0), fmin=1.0):
    """Tileable noise by spectral synthesis: amplitude ~ 1/f^beta, optional anisotropy (ax, ay)."""
    fx = np.fft.fftfreq(n)[None, :] * n * aniso[0]
    fy = np.fft.fftfreq(n)[:, None] * n * aniso[1]
    f = np.sqrt(fx * fx + fy * fy)
    amp = np.where(f >= fmin, 1.0 / np.maximum(f, 1e-6) ** beta, 0.0)
    spec = (rng.standard_normal((n, n)) + 1j * rng.standard_normal((n, n))) * amp
    return _norm01(np.fft.ifft2(spec).real).astype(np.float32)


def _srgb(lin):
    lin = np.clip(lin, 0.0, 1.0)
    return np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1 / 2.4) - 0.055)


def height_to_normal(h: np.ndarray, strength: float) -> np.ndarray:
    """Tileable tangent-space normal map (OpenGL convention, +Y up) from a height field [rows top->bottom]."""
    n = h.shape[0]
    s = strength * n / 64.0
    dx = (np.roll(h, -1, axis=1) - np.roll(h, 1, axis=1)) * 0.5 * s
    dy = (np.roll(h, 1, axis=0) - np.roll(h, -1, axis=0)) * 0.5 * s     # +v is up = decreasing row
    nz = 1.0 / np.sqrt(dx * dx + dy * dy + 1.0)
    return np.stack([-dx * nz * 0.5 + 0.5, -dy * nz * 0.5 + 0.5, nz * 0.5 + 0.5], axis=2)


def generate_maps(pattern: str, n: int, seed: int, base, color2, color_var, rough, rough_var, scale: float):
    """Return dict of float arrays in [0,1]: height [n,n], base_color (linear) [n,n,3], roughness [n,n]."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32) / n
    k = max(1, int(round(scale)))
    tone = _spectral(rng, n, 2.0, fmin=1.0)
    blend = None
    if pattern == "noise":
        h = _spectral(rng, n, 1.7, fmin=float(k))
    elif pattern == "brushed":
        h = _spectral(rng, n, 1.1, aniso=(24.0, 1.0), fmin=float(k) * 6)
    elif pattern == "concrete":
        h = _spectral(rng, n, 1.8, fmin=float(k))
        pits = _spectral(rng, n, 0.9, fmin=float(k) * 10)
        h = _norm01(h - 0.35 * np.clip((pits - 0.7) / 0.1, 0, 1))
    elif pattern == "fabric":
        t = 16 * k
        cx, cy = np.floor(xx * t), np.floor(yy * t)
        warp = np.abs(np.sin(np.pi * xx * t)) * (0.6 + 0.4 * np.abs(np.sin(np.pi * yy * t * 0.5)))
        weft = np.abs(np.sin(np.pi * yy * t)) * (0.6 + 0.4 * np.abs(np.sin(np.pi * xx * t * 0.5)))
        par = ((cx + cy) % 2) < 1
        h = _norm01(np.where(par, warp, weft) + 0.08 * _spectral(rng, n, 1.0, fmin=8.0))
        blend = par.astype(np.float32)
    elif pattern == "wood":
        warp = _spectral(rng, n, 2.2, aniso=(1.0, 6.0), fmin=1.0)
        rings = 0.5 + 0.5 * np.sin(2 * np.pi * (xx * 6 * k + 2.5 * warp))
        grain = _spectral(rng, n, 1.0, aniso=(1.0, 40.0), fmin=6.0)
        h = _norm01(0.7 * rings + 0.3 * grain)
        blend = rings.astype(np.float32)
    else:  # scratches
        h = 0.85 + 0.15 * _spectral(rng, n, 1.5, fmin=4.0)
        cnt = int(120 * k)
        t = np.linspace(0.0, 1.0, max(8, n // 2), dtype=np.float32)[None, :]
        x0, y0 = rng.random((cnt, 1)), rng.random((cnt, 1))
        ang = rng.normal(0.3, 0.5, (cnt, 1))
        length = rng.uniform(0.03, 0.35, (cnt, 1))
        depth = rng.uniform(0.3, 1.0, (cnt, 1)) * np.ones_like(t)
        px = ((x0 + np.cos(ang) * length * t) * n).astype(np.int64) % n
        py = ((y0 + np.sin(ang) * length * t) * n).astype(np.int64) % n
        sc = np.zeros((n, n), np.float32)
        np.maximum.at(sc, (py.ravel(), px.ravel()), depth.ravel().astype(np.float32))
        h = _norm01(h - 0.8 * sc)
        blend = 1.0 - sc
    h = h.astype(np.float32)
    base = np.array(base[:3], np.float32)
    var = (0.6 * tone + 0.4 * h - 0.5) * 2.0 * color_var
    if color2 is not None and blend is not None:
        col = base[None, None, :] * blend[..., None] + np.array(color2[:3], np.float32)[None, None, :] * (1 - blend[..., None])
    elif color2 is not None:
        col = base[None, None, :] * h[..., None] + np.array(color2[:3], np.float32)[None, None, :] * (1 - h[..., None])
    else:
        col = np.broadcast_to(base[None, None, :], (n, n, 3))
    col = np.clip(col * (1.0 + var[..., None]), 0.0, 1.0)
    r = np.clip(rough + (0.5 - h) * 2.0 * rough_var, 0.0, 1.0)     # cavities rougher, peaks polished
    return {"height": h, "base_color": col.astype(np.float32), "roughness": r.astype(np.float32)}


PATTERNS = ["noise", "brushed", "concrete", "fabric", "wood", "scratches"]


@operation(name="material.texture_generate", category="materials",
           summary="Generate tileable procedural PBR texture PNGs (base color, roughness, metallic, normal, height) with numpy.",
           params={"name": {"type": "string", "pattern": r"[A-Za-z0-9_\-]{1,40}"},
                   "pattern": {"type": "string", "enum": PATTERNS, "default": "noise"},
                   "resolution": {"type": "integer", "enum": [256, 512, 1024, 2048], "default": 1024},
                   "maps": {"type": "array", "minItems": 1, "maxItems": 5, "items": {
                       "type": "string", "enum": ["base_color", "roughness", "metallic", "normal", "height"]},
                            "default": ["base_color", "roughness", "normal"]},
                   "base_color": {**COLOR, "default": [0.5, 0.5, 0.5]},
                   "color2": {**COLOR, "description": "Secondary colour (weave/rings/scratch/valley colour)."},
                   "color_variation": {**UNIT, "default": 0.15},
                   "roughness": {**UNIT, "default": 0.6}, "roughness_variation": {**UNIT, "default": 0.15},
                   "metallic": {**UNIT, "default": 0.0},
                   "normal_strength": {"type": "number", "minimum": 0, "maximum": 10, "default": 1.0},
                   "scale": {"type": "number", "minimum": 1, "maximum": 64, "default": 2,
                             "description": "Pattern repetitions / base frequency across the tile (rounded to integer)."},
                   "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647, "default": 0},
                   "asset_dir": {"type": "string", "maxLength": 400,
                                 "description": "Write to <asset_dir>/textures (default outputs/textures/<name>/)."},
                   "material": {**NAME, "description": "Also create a glTF-friendly image-texture material with this name."}},
           required=["name"], side_effects="writes PNG files, loads them as images, optionally creates a material",
           units="linear RGB in, sRGB-encoded base colour PNG out",
           limitations="8-bit PNG; normal map is OpenGL (+Y) tangent space derived from the height field; textures are "
                       "square and tileable; patterns are simple procedural approximations, not scanned materials.",
           examples=[{"name": "concrete_a", "pattern": "concrete", "resolution": 1024, "material": "ConcreteTex"}])
def material_texture_generate(ctx, p):
    n = p["resolution"]
    if p.get("asset_dir"):
        out = paths.check_output_path(p["asset_dir"], must_exist_parent=False) / "textures"
    else:
        out = paths.outputs() / "textures" / p["name"]
    out.mkdir(parents=True, exist_ok=True)
    seed = (int(ctx.seed) * 1000003 + p["seed"]) % (2 ** 32)
    ctx.progress(0.1, "generating")
    m = generate_maps(p["pattern"], n, seed, p["base_color"], p.get("color2"), p["color_variation"],
                      p["roughness"], p["roughness_variation"], p["scale"])
    ctx.check_cancel()
    arrays = {"base_color": _srgb(m["base_color"]), "roughness": m["roughness"], "height": m["height"],
              "metallic": np.full((n, n), p["metallic"], np.float32),
              "normal": height_to_normal(m["height"], p["normal_strength"])}
    textures, images, stats = {}, {}, {}
    for i, kind in enumerate(p["maps"]):
        ctx.progress(0.3 + 0.6 * i / len(p["maps"]), kind)
        path = str(out / f"{p['name']}_{kind}.png")
        u8 = (np.clip(arrays[kind], 0, 1) * 255.0 + 0.5).astype(np.uint8)
        _write_png(path, u8)
        ctx.artifact(path)
        img = bpy.data.images.load(path, check_existing=False)
        img.name = f"{p['name']}_{kind}"
        img.colorspace_settings.name = MAP_COLORSPACE[kind]
        images[kind] = img
        textures[kind] = {"path": path, "image": img.name, "colorspace": img.colorspace_settings.name,
                          "size": [n, n]}
        stats[kind] = {"mean": round(float(u8.mean()) / 255, 4), "std": round(float(u8.std()) / 255, 4)}
    result = {"textures": textures, "metrics": stats, "seed": seed, "pattern": p["pattern"]}
    if p.get("material"):
        mat = build_image_material(p["material"], images, base={"Metallic": p["metallic"], "Roughness": p["roughness"],
                                                                "Base Color": p["base_color"]})
        _viewport_props(mat, principled(mat))
        result["material"] = _summary(mat)
        ok, issues = gltf_friendly(mat)
        result["gltf_friendly"] = ok
    ids.scene_bump()
    return result
