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
        self.temp_nodes, self.relink, self.active = [], [], []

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
                       "in the user's Cycles preferences. Blocks Blender while baking; cancellation is checked between maps.",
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
            path = str(out / f"{prefix}_{kind}.png")
            img.filepath_raw = path
            img.file_format = "PNG"
            img.save()
            ctx.artifact(path)
            if std < 1e-4:
                warnings_const.append(kind)
            results[kind] = {"path": path, "image": img.name, "colorspace": img.colorspace_settings.name,
                             "size": [res, res], "mean": [round(float(v), 4) for v in rgb.mean(axis=0)],
                             "std": round(std, 5)}
    finally:
        patch.restore_nodes()
        patch.restore_slots()
        me.uv_layers.active_index = prev_uv[0]
        me.uv_layers[prev_uv[1]].active_render = True
        bpy.data.scenes.remove(scene)
    if warnings_const:
        ctx.warn(f"baked maps are constant (expected for uniform inputs / flat-shaded normals): {warnings_const}")
    obj[BAKED_KEY] = json.dumps({"uv_layer": uv_name, "maps": {k: v["path"] for k, v in results.items()}})
    ids.bump(obj)
    return {"maps": results, "device": device, "samples": p["samples"], "uv_layer": uv_name,
            "selected_to_active": s2a, "margin": p["margin"], "objects": [ctx.describe(obj)]}


@operation(name="baking.make_baked_material", category="baking",
           summary="Create an image-texture Principled material from baked maps and assign it (glTF/FBX friendly).",
           params={"object": OBJ_REF, "name": NAME,
                   "maps": {"type": "object", "additionalProperties": False,
                            "properties": {k: {"type": "string", "maxLength": 400} for k in MAPS},
                            "description": "map -> PNG path (default: maps recorded by the last baking.bake_maps on this object)."},
                   "uv_layer": {"type": "string", "maxLength": 63},
                   "normal_strength": {"type": "number", "minimum": 0, "maximum": 10, "default": 1.0},
                   "emission_strength": {"type": "number", "minimum": 0, "maximum": 1000, "default": 1.0},
                   "assign": {"type": "boolean", "default": True,
                              "description": "Replace all material slots of the object with the baked material."}},
           required=["object"], side_effects="creates a material and images; replaces the object's material slots",
           limitations="AO is wired to the glTF exporter's 'glTF Material Output' group (not visible in Blender shading). "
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
    mat = _materials.build_image_material(name, images, uv_layer=uv_layer, normal_strength=p["normal_strength"],
                                          emission_strength=p["emission_strength"])
    if p["assign"]:
        me = obj.data
        me.materials.clear()
        me.materials.append(mat)
        me.polygons.foreach_set("material_index", np.zeros(len(me.polygons), np.int32))
        me.update()
    ok, issues = _materials.gltf_friendly(mat)
    ids.bump(obj)
    return {"material": {"name": mat.name, "images": {k: i.name for k, i in images.items()}},
            "gltf_friendly": ok, "gltf_issues": issues, "assigned": p["assign"], "objects": [ctx.describe(obj)]}
