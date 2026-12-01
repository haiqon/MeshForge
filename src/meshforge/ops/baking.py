# SPDX-License-Identifier: GPL-3.0-or-later
"""Cycles texture baking (CPU by default) and conversion to glTF-friendly image materials.

Baking runs in a temporary scene that links the object(s); the user's scene render settings are
not touched. Material node trees are modified only temporarily (bake target node, emission
routing for base colour / roughness / metallic) and restored in ``finally``.
"""
from __future__ import annotations

import json
import re

import bpy
import numpy as np

from ..core import ids, paths
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF
from . import materials as _materials

MAPS = ["base_color", "roughness", "metallic", "normal", "ao", "emission"]
EMIT_TRICK = {"base_color": "Base Color", "roughness": "Roughness", "metallic": "Metallic"}
BAKE_TYPE = {"normal": "NORMAL", "ao": "AO", "emission": "EMIT", "base_color": "EMIT", "roughness": "EMIT",
             "metallic": "EMIT"}
BAKED_KEY = "mf_baked_maps"
TMP = "MF_tmp_bake_"
NORMAL_BASELINE_BELOW = 0.05    # raw channel std under which the relief is measured against a baseline bake
NORMAL_FLAT_STD = 0.01          # 8-bit tangent normal map: channel std below ~2.5/255 carries no visible relief


def _walk_nodes(nt, seen=None):
    """All nodes of a tree including nested groups."""
    seen = set() if seen is None else seen
    if nt is None or nt.name_full in seen:
        return
    seen.add(nt.name_full)
    for n in nt.nodes:
        yield n
        if n.type == "GROUP" and n.node_tree is not None:
            yield from _walk_nodes(n.node_tree, seen)


def _uses_ao_node(mat) -> bool:
    return any(n.type == "AMBIENT_OCCLUSION" for n in _walk_nodes(mat.node_tree))


def _normal_sources(mat) -> dict:
    """What can put relief into a tangent-space normal bake of this material."""
    bsdf = _materials.principled(mat)
    linked = bool(bsdf is not None and bsdf.inputs["Normal"].is_linked)
    bumps = [n for n in mat.node_tree.nodes if n.type == "BUMP"]
    nmaps = [n for n in mat.node_tree.nodes if n.type == "NORMAL_MAP"]
    energy = [abs(float(n.inputs["Strength"].default_value)) * abs(float(n.inputs["Distance"].default_value))
              for n in bumps if not n.inputs["Strength"].is_linked and not n.inputs["Distance"].is_linked]
    return {"normal_linked": linked, "bump_nodes": len(bumps), "normal_map_nodes": len(nmaps),
            "max_bump_strength_x_distance": max(energy) if energy else None}


def _flat_normal_reason(std: float, mats, s2a: bool) -> str:
    info = {m.name: _normal_sources(m) for m in mats}
    if s2a:
        why = ("the high-poly 'source' adds no relief within reach of the rays: check cage_extrusion / "
               "max_ray_distance and that source and target actually differ")
    elif not any(i["normal_linked"] for i in info.values()):
        why = ("no material on the object drives the Principled 'Normal' input (no Bump / Normal Map node), and a "
               "bake of an object onto itself records shader relief only, never the mesh's own geometry; bake "
               "from a detailed 'source' object or add bump/detail to the material")
    else:
        e = [i["max_bump_strength_x_distance"] for i in info.values() if i["max_bump_strength_x_distance"] is not None]
        why = ("the materials' Bump nodes are too weak to survive an 8-bit map"
               + (f" (largest strength x distance = {max(e):.3g} m)" if e else "")
               + ": procedural material.create detail uses sub-millimetre bump distances; raise bump_strength / "
                 "the Bump 'Distance', or bake from a detailed 'source' object")
    return (f"baked normal map is near-flat (relief RMS {std:.4f} < {NORMAL_FLAT_STD} against a bake without normal input): it will add no visible "
            f"relief in the engine. Reason: {why}. Drop the map or fix the cause before shipping it")


def _uv_coverage(me) -> float:
    """Fraction of the 0..1 UV square covered by the active UV layer's triangles (overlaps counted once at
    most: clamped to 1)."""
    uv = me.uv_layers.active
    if uv is None or not me.polygons:
        return 1.0
    me.calc_loop_triangles()
    n = len(me.loop_triangles)
    if not n:
        return 1.0
    loops = np.empty(n * 3, np.int32)
    me.loop_triangles.foreach_get("loops", loops)
    co = np.empty(len(me.loops) * 2, np.float32)
    uv.data.foreach_get("uv", co)
    t = co.reshape(-1, 2)[loops].reshape(-1, 3, 2).astype(np.float64)
    a, b = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    area = float(np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum() * 0.5)
    return min(1.0, max(area, 1e-6))


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", name)[:60] or "object"


def _pick_device(scene, want: str) -> dict:
    info = {"requested": want, "device": "CPU"}
    scene.cycles.device = "CPU"
    if want == "cpu":
        return info
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        ctype = prefs.compute_device_type
        gpus = [d.name for d in prefs.devices if d.use and d.type != "CPU"]
    except (KeyError, AttributeError) as e:
        info["reason"] = f"Cycles preferences unavailable: {e}"
        return info
    if ctype == "NONE" or not gpus:
        info["reason"] = ("no GPU compute device is enabled in Cycles preferences (enable HIP for AMD in "
                          "Preferences > System); preferences are never changed by MESH FORGE")
        return info
    scene.cycles.device = "GPU"
    info.update(device="GPU", backend=ctype, gpus=gpus)
    return info


class _MaterialPatch:
    """Temporary, fully reverted edits of material node trees."""

    def __init__(self):
        self.temp_nodes = []        # (node_tree, node)
        self.relink = []            # (node_tree, from_socket, to_socket)
        self.active = []            # (node_tree, previous active node)
        self.values = []            # (socket, previous default_value)
        self.slots = []             # (mesh, slot index, previous material)
        self.appended = []          # meshes that received a temporary slot
        self.temp_mats = []

    def target(self, mat, image):
        nt = mat.node_tree
        self.active.append((nt, nt.nodes.active))
        node = nt.nodes.new("ShaderNodeTexImage")
        node.name = TMP + "target"
        node.image = image
        for n in nt.nodes:
            n.select = False
        node.select = True
        nt.nodes.active = node
        self.temp_nodes.append((nt, node))

    def emit(self, mat, socket_name: str) -> bool:
        """Route the Principled input to an Emission shader on the material output. False if no Principled."""
        nt = mat.node_tree
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
        if out is None:
            out = nt.nodes.new("ShaderNodeOutputMaterial")
            self.temp_nodes.append((nt, out))
        bsdf = _materials.principled(mat)
        em = nt.nodes.new("ShaderNodeEmission")
        em.name = TMP + "emit"
        self.temp_nodes.append((nt, em))
        found = bsdf is not None
        if found:
            sock = bsdf.inputs[socket_name]
            if sock.is_linked:
                nt.links.new(sock.links[0].from_socket, em.inputs["Color"])
            elif sock.type == "RGBA":
                em.inputs["Color"].default_value = tuple(sock.default_value)
            else:
                v = float(sock.default_value)
                em.inputs["Color"].default_value = (v, v, v, 1.0)
        else:
            v = {"Base Color": 0.8, "Roughness": 0.5, "Metallic": 0.0}[socket_name]
            em.inputs["Color"].default_value = (v, v, v, 1.0)
        surf = out.inputs["Surface"]
        if surf.is_linked:
            self.relink.append((nt, surf.links[0].from_socket, surf))
        nt.links.new(em.outputs[0], surf)
        return found

    def unlink_normals(self, mats):
        """Disconnect every Principled 'Normal' input (restored by restore_nodes)."""
        for m in mats:
            bsdf = _materials.principled(m)
            if bsdf is None:
                continue
            sock = bsdf.inputs.get("Normal")
            if sock is not None and sock.is_linked:
                link = sock.links[0]
                self.relink.append((m.node_tree, link.from_socket, sock))
                m.node_tree.links.remove(link)

    def unit_emission(self, mats) -> float | None:
        """Bake emission COLOUR only: temporarily scale every unlinked Principled 'Emission Strength' so the
        strongest becomes 1.0 (8-bit PNG clips above 1). Returns that strongest strength (None: nothing emits)."""
        socks = []
        for m in mats:
            bsdf = _materials.principled(m)
            if bsdf is None:
                continue
            st = bsdf.inputs["Emission Strength"]
            col = bsdf.inputs["Emission Color"]
            lit = col.is_linked or any(float(x) > 0.0 for x in col.default_value[:3])
            if not st.is_linked and float(st.default_value) > 0.0 and lit:
                socks.append(st)
        if not socks:
            return None
        top = max(float(s.default_value) for s in socks)
        for s in socks:
            self.values.append((s, float(s.default_value)))
            s.default_value = float(s.default_value) / top
        return top

    def fill_slots(self, obj):
        """Give every face a node material (bake needs one per slot); returns the materials to bake into."""
        me = obj.data
        if len(me.materials) == 0:
            me.materials.append(self._temp_mat())
            self.appended.append(me)
        for i, m in enumerate(me.materials):
            if m is None:
                self.slots.append((me, i, None))
                me.materials[i] = self._temp_mat()
            elif not m.use_nodes:
                raise OperationError(f"material '{m.name}' does not use nodes; cannot bake", "unsupported_material")
        return [m for i, m in enumerate(me.materials) if m not in me.materials[:i]]

    def _temp_mat(self):
        if not self.temp_mats:
            m = bpy.data.materials.new(TMP + "material")
            m.use_nodes = True
            self.temp_mats.append(m)
        return self.temp_mats[0]

    def restore_nodes(self):
        for nt, node in reversed(self.temp_nodes):
            try:
                nt.nodes.remove(node)
            except (ReferenceError, RuntimeError):
                pass
        for nt, a, b in self.relink:
            nt.links.new(a, b)
        for nt, node in self.active:
            try:
                nt.nodes.active = node
            except (ReferenceError, RuntimeError):
                pass
        for sock, prev in self.values:
            try:
                sock.default_value = prev
            except (ReferenceError, RuntimeError):
                pass
        self.temp_nodes, self.relink, self.active, self.values = [], [], [], []

    def restore_slots(self):
        for me, i, prev in self.slots:
            me.materials[i] = prev
        for me in self.appended:
            me.materials.clear()
        for m in self.temp_mats:
            if m.users == 0:
                bpy.data.materials.remove(m)
        self.slots, self.appended, self.temp_mats = [], [], []


def _image(name: str, w: int, h: int, colorspace: str):
    img = bpy.data.images.get(name)
    if img is not None and not img.has_data and img.source != "GENERATED":
        img.name = name + ".stale"          # file-backed image whose file is gone: do not reuse
        img = None
    if img is None:
        img = bpy.data.images.new(name, w, h, alpha=False, float_buffer=False)
    elif tuple(img.size) != (w, h):
        img.scale(w, h)
    img.colorspace_settings.name = colorspace
    return img


@operation(name="baking.bake_maps", category="baking", requires=("cycles",),
           summary="Bake PBR maps (base_color, roughness, metallic, normal, ao, emission) with Cycles to PNG files.",
           params={"object": OBJ_REF,
                   "maps": {"type": "array", "minItems": 1, "maxItems": 6, "items": {"type": "string", "enum": MAPS},
                            "default": ["base_color", "roughness", "metallic", "normal", "ao"]},
                   "resolution": {"type": "integer", "minimum": 16, "maximum": 4096, "default": 1024},
                   "margin": {"type": "integer", "minimum": 0, "maximum": 64, "default": 8,
                              "description": "Island padding in pixels."},
                   "uv_layer": {"type": "string", "maxLength": 63, "description": "UV layer to bake into (default: active)."},
                   "samples": {"type": "integer", "minimum": 1, "maximum": 1024, "default": 32},
                   "source": {"type": "array", "items": OBJ_REF, "maxItems": 50,
                              "description": "High-poly source object(s): bake selected-to-active onto 'object'."},
                   "cage_extrusion": {"type": "number", "minimum": 0, "maximum": 10, "default": 0.02,
                                      "description": "Selected-to-active ray origin offset along normals (meters)."},
                   "max_ray_distance": {"type": "number", "minimum": 0, "maximum": 100, "default": 0.0,
                                        "description": "Selected-to-active ray length limit (0 = unlimited)."},
                   "device": {"type": "string", "enum": ["cpu", "auto", "gpu"], "default": "cpu",
                              "description": "auto/gpu use the GPU only if one is already enabled in Cycles preferences."},
                   "asset_dir": {"type": "string", "maxLength": 400,
                                 "description": "Write to <asset_dir>/textures (default outputs/bakes/<object>/)."},
                   "prefix": {"type": "string", "pattern": r"[A-Za-z0-9_\-]{1,40}"}},
           required=["object"],
           side_effects="writes PNG files and creates image datablocks; material nodes are changed only temporarily",
           units="pixels, meters",
           limitations="Needs a non-overlapping UV layer on the target. 8-bit PNG. Tangent-space OpenGL normals. "
                       "base_color/roughness/metallic are baked through an emission pass (lighting-free); AO ignores "
                       "other objects unless they are passed as 'source'. GPU (HIP) is used only when already enabled "
                       "in the user's Cycles preferences. Blocks Blender while baking; cancellation is checked between maps. "
                       "NORMAL: without 'source' only shader relief (Bump / Normal Map nodes) is recorded, never the "
                       "mesh's own geometry; a near-flat result (relief_std < 0.01, measured against an extra bake without the materials' normal input when the raw channel std is under 0.05) is reported with the reason "
                       "(maps.normal.flat / flat_reason + warning). EMISSION: the map stores emission COLOUR only - "
                       "Principled 'Emission Strength' is normalised to 1.0 for the bake (strongest material = 1, "
                       "weaker ones proportionally darker) and returned as maps.emission.emission_strength; "
                       "baking.make_baked_material re-applies it, so the look is preserved and never applied twice. "
                       "AO-BASED MASKS: material edge_wear / dirt layers use the AO shader node, which Cycles ray-traces "
                       "(the bake) while EEVEE approximates it in screen space, so the baked base_color/roughness/"
                       "metallic are usually visibly dirtier / more worn than an EEVEE preview; this is warned about "
                       "(ao_mask_materials) - approve the look from an engine='cycles' render or the baked material.",
           examples=[{"object": "Body", "maps": ["base_color", "roughness", "normal", "ao"], "resolution": 1024},
                     {"object": "Body_low", "source": ["Body_high"], "maps": ["normal", "ao"], "cage_extrusion": 0.03}])
def bake_maps(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    me = obj.data
    if len(me.polygons) == 0:
        raise OperationError("mesh has no faces", "invalid_geometry")
    if len(me.uv_layers) == 0:
        raise OperationError(f"'{obj.name}' has no UV layer; unwrap before baking", "no_uv")
    if p.get("uv_layer") and p["uv_layer"] not in me.uv_layers:
        raise OperationError(f"UV layer '{p['uv_layer']}' not found", "not_found",
                             {"available": [u.name for u in me.uv_layers]})
    sources = [ctx.resolve(r, expect_type="MESH") for r in p.get("source") or []]
    if obj in sources:
        raise OperationError("source must differ from the bake target", "invalid_params")
    hidden = [o.name for o in [obj] + sources if o.hide_render]
    if hidden:
        raise OperationError(f"objects are disabled for rendering: {hidden}", "hidden_object")
    if "cycles" not in bpy.context.preferences.addons:
        raise OperationError("Cycles render engine add-on is not enabled", "cycles_unavailable")
    maps = [m for i, m in enumerate(p["maps"]) if m not in p["maps"][:i]]
    if p.get("asset_dir"):
        out = paths.check_output_path(p["asset_dir"], must_exist_parent=False) / "textures"
    else:
        out = paths.outputs() / "bakes" / _safe(obj.name)
    out.mkdir(parents=True, exist_ok=True)
    prefix = p.get("prefix") or _safe(obj.name)
    res, s2a = p["resolution"], bool(sources)

    scene = bpy.data.scenes.new(TMP + "scene")
    patch = _MaterialPatch()
    prev_uv = (me.uv_layers.active_index, next((i for i, u in enumerate(me.uv_layers) if u.active_render), 0))
    results, warnings_const = {}, []
    emission_strength, ao_mask_mats = None, []
    try:
        scene.render.engine = "CYCLES"
        scene.cycles.samples = p["samples"]
        scene.cycles.use_denoising = False
        scene.cycles.use_adaptive_sampling = False
        device = _pick_device(scene, p["device"])
        for o in [obj] + sources:
            scene.collection.objects.link(o)
        if p.get("uv_layer"):
            i = me.uv_layers.find(p["uv_layer"])
            me.uv_layers.active_index = i
            me.uv_layers[i].active_render = True
        uv_name = me.uv_layers.active.name
        target_mats = patch.fill_slots(obj)
        src_mats = []
        for s in sources:
            src_mats += [m for m in patch.fill_slots(s) if m not in src_mats]
        if any(k in EMIT_TRICK for k in maps):
            ao_mask_mats = sorted(m.name for m in (src_mats if s2a else target_mats) if _uses_ao_node(m))
        override = {"scene": scene, "view_layer": scene.view_layers[0], "active_object": obj, "object": obj,
                    "selected_objects": sources + [obj], "selected_editable_objects": sources + [obj]}
        for i, kind in enumerate(maps):
            ctx.check_cancel()
            ctx.progress(i / len(maps), f"bake {kind}")
            img = _image(f"{prefix}_{kind}", res, res, _materials.MAP_COLORSPACE[kind])
            try:
                for m in target_mats:
                    patch.target(m, img)
                if kind in EMIT_TRICK:
                    for m in (src_mats if s2a else target_mats):
                        if not patch.emit(m, EMIT_TRICK[kind]):
                            ctx.warn(f"material '{m.name}' has no Principled BSDF; default {kind} used")
                if kind == "emission":
                    emission_strength = patch.unit_emission(src_mats if s2a else target_mats)
                with bpy.context.temp_override(**override):
                    r = bpy.ops.object.bake(type=BAKE_TYPE[kind], margin=p["margin"], use_clear=True,
                                            use_selected_to_active=s2a, cage_extrusion=p["cage_extrusion"],
                                            max_ray_distance=p["max_ray_distance"], normal_space="TANGENT",
                                            target="IMAGE_TEXTURES", save_mode="INTERNAL")
                if "FINISHED" not in r:
                    raise OperationError(f"bake of '{kind}' did not finish: {r}", "bake_failed")
            except RuntimeError as e:
                raise OperationError(f"bake of '{kind}' failed: {str(e).strip()[:400]}", "bake_failed")
            finally:
                patch.restore_nodes()
            buf = np.empty(res * res * 4, np.float32)
            img.pixels.foreach_get(buf)
            rgb = buf.reshape(-1, 4)[:, :3]
            std = float(rgb.std(axis=0).max())
            relief = None
            if kind == "normal" and std < NORMAL_BASELINE_BELOW:
                # A tangent normal bake is not exactly (0.5, 0.5, 1) even without any relief on some Blender
                # versions (5.x: up to ~0.09 on smooth-shaded low-poly geometry). Measure the relief against a
                # bake of the same target with every material's Normal input disconnected instead of against
                # a constant, so "flat" means "no relief" on every version. The difference is zero on texels
                # outside the UV islands, so its RMS is taken over the covered part of the atlas only.
                base_img = _image(TMP + "normal_baseline", res, res, _materials.MAP_COLORSPACE[kind])
                try:
                    for m in target_mats:
                        patch.target(m, base_img)
                    patch.unlink_normals(target_mats)
                    self_override = dict(override, selected_objects=[obj], selected_editable_objects=[obj])
                    with bpy.context.temp_override(**self_override):
                        r = bpy.ops.object.bake(type=BAKE_TYPE[kind], margin=p["margin"], use_clear=True,
                                                use_selected_to_active=False, normal_space="TANGENT",
                                                target="IMAGE_TEXTURES", save_mode="INTERNAL")
                    if "FINISHED" not in r:
                        raise OperationError(f"baseline normal bake did not finish: {r}", "bake_failed")
                    base = np.empty(res * res * 4, np.float32)
                    base_img.pixels.foreach_get(base)
                    diff = rgb - base.reshape(-1, 4)[:, :3]
                    coverage = _uv_coverage(me)
                    relief = float(np.sqrt((diff.astype(np.float64) ** 2).mean(axis=0).max() / coverage))
                except RuntimeError as e:
                    raise OperationError(f"baseline normal bake failed: {str(e).strip()[:400]}", "bake_failed")
                finally:
                    patch.restore_nodes()
                    bpy.data.images.remove(base_img)
            path = str(out / f"{prefix}_{kind}.png")
            img.filepath_raw = path
            img.file_format = "PNG"
            img.save()
            ctx.artifact(path)
            results[kind] = {"path": path, "image": img.name, "colorspace": img.colorspace_settings.name,
                             "size": [res, res], "mean": [round(float(v), 4) for v in rgb.mean(axis=0)],
                             "std": round(std, 5)}
            if kind == "normal":
                flat = relief is not None and relief < NORMAL_FLAT_STD
                results[kind]["flat"] = flat
                if relief is not None:
                    results[kind]["relief_std"] = round(relief, 5)
                    results[kind]["uv_coverage"] = round(coverage, 4)
                    results[kind]["relief_basis"] = ("RMS difference, over the UV-covered texels, to a bake of the "
                                                     "target with the materials' Normal inputs disconnected")
                if flat:
                    results[kind]["flat_reason"] = _flat_normal_reason(relief, src_mats if s2a else target_mats, s2a)
                    ctx.warn(results[kind]["flat_reason"])
            elif std < 1e-4:
                warnings_const.append(kind)
            if kind == "emission":
                results[kind]["emission_strength"] = emission_strength if emission_strength is not None else 1.0
                results[kind]["strength_normalized"] = emission_strength is not None
    finally:
        patch.restore_nodes()
        patch.restore_slots()
        me.uv_layers.active_index = prev_uv[0]
        me.uv_layers[prev_uv[1]].active_render = True
        bpy.data.scenes.remove(scene)
    if warnings_const:
        ctx.warn(f"baked maps are constant (expected for uniform inputs): {warnings_const}")
    if ao_mask_mats:
        ctx.warn(f"materials {ao_mask_mats} use AO-based masks (edge_wear / dirt layers): Cycles ray-traces the AO "
                 "node during the bake while EEVEE only approximates it in screen space, so the baked "
                 "base_color/roughness/metallic are usually visibly dirtier / more worn than an EEVEE preview. "
                 "The EEVEE look is NOT what was baked: review a render of the baked material (or engine='cycles') "
                 "and lower the layer 'amount' / 'width' and re-bake if it is too strong")
    record = {"uv_layer": uv_name, "maps": {k: v["path"] for k, v in results.items()}}
    if "emission" in results:
        record["emission_strength"] = results["emission"]["emission_strength"]
    obj[BAKED_KEY] = json.dumps(record)
    ids.bump(obj)
    return {"maps": results, "device": device, "samples": p["samples"], "uv_layer": uv_name,
            "ao_mask_materials": ao_mask_mats,
            "selected_to_active": s2a, "margin": p["margin"], "objects": [ctx.describe(obj)]}


@operation(name="baking.make_baked_material", category="baking",
           summary="Create an image-texture Principled material from baked maps and assign it (glTF/FBX friendly).",
           params={"object": OBJ_REF, "name": NAME,
                   "maps": {"type": "object", "additionalProperties": False,
                            "properties": {k: {"type": "string", "maxLength": 400} for k in MAPS},
                            "description": "map -> PNG path (default: maps recorded by the last baking.bake_maps on this object)."},
                   "uv_layer": {"type": "string", "maxLength": 63},
                   "normal_strength": {"type": "number", "minimum": 0, "maximum": 10, "default": 1.0},
                   "emission_strength": {"type": "number", "minimum": 0, "maximum": 1000,
                                         "description": "Principled Emission Strength of the new material. Default: "
                                                        "the strength baking.bake_maps recorded for this object "
                                                        "(the emission map holds colour only, normalised to "
                                                        "strength 1), else 1.0. Do NOT multiply by the original "
                                                        "strength yourself - the default already restores it."},
                   "assign": {"type": "boolean", "default": True,
                              "description": "Replace all material slots of the object with the baked material."}},
           required=["object"], side_effects="creates a material and images; replaces the object's material slots",
           limitations="Emission: the baked map is colour at strength 1; emission_strength (default = recorded "
                       "original strength) is the only place the strength is applied. Maps given explicitly from "
                       "another bake carry no record: pass emission_strength then. "
                       "AO is wired to the glTF exporter's 'glTF Material Output' group (not visible in Blender shading). "
                       "Original procedural materials stay in the file but are unassigned when assign=true.",
           examples=[{"object": "Body"}])
def make_baked_material(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    rec = json.loads(obj.get(BAKED_KEY, "{}"))
    maps = p.get("maps") or rec.get("maps") or {}
    if not maps:
        raise OperationError("no maps given and no bake recorded on this object", "no_maps")
    uv_layer = p.get("uv_layer") or rec.get("uv_layer")
    if uv_layer and uv_layer not in obj.data.uv_layers:
        raise OperationError(f"UV layer '{uv_layer}' not found on '{obj.name}'", "not_found")
    files = {}
    for kind, path in maps.items():
        f = paths.check_output_path(path, must_exist_parent=False)
        if not f.is_file():
            raise OperationError(f"{kind} map not found: {f}", "not_found")
        files[kind] = f
    images = {}
    for kind, f in files.items():
        img = next((i for i in bpy.data.images if i.filepath_raw and bpy.path.abspath(i.filepath_raw) == str(f)), None)
        if img is None:
            img = bpy.data.images.load(str(f), check_existing=False)
        img.colorspace_settings.name = _materials.MAP_COLORSPACE[kind]
        images[kind] = img
    name = p.get("name") or f"{obj.name}_baked"
    if "emission_strength" in p:
        em_strength, em_source = p["emission_strength"], "parameter"
    elif not p.get("maps") and "emission_strength" in rec:
        em_strength, em_source = float(rec["emission_strength"]), "recorded by baking.bake_maps"
    else:
        em_strength, em_source = 1.0, "default 1.0 (no bake record for these maps)"
    mat = _materials.build_image_material(name, images, uv_layer=uv_layer, normal_strength=p["normal_strength"],
                                          emission_strength=em_strength)
    if p["assign"]:
        me = obj.data
        me.materials.clear()
        me.materials.append(mat)
        me.polygons.foreach_set("material_index", np.zeros(len(me.polygons), np.int32))
        me.update()
    ok, issues = _materials.gltf_friendly(mat)
    ids.bump(obj)
    return {"material": {"name": mat.name, "images": {k: i.name for k, i in images.items()},
                         **({"emission_strength": em_strength, "emission_strength_source": em_source}
                            if "emission" in images else {})},
            "gltf_friendly": ok, "gltf_issues": issues, "assigned": p["assign"], "objects": [ctx.describe(obj)]}
