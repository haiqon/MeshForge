# SPDX-License-Identifier: GPL-3.0-or-later
"""Non-destructive review renders: single views, labelled contact sheets, reference comparison.

Every call builds a dedicated temporary scene that contains *copies* of the evaluated target
meshes (world transform baked in), temporary camera, lights, world and override materials.
The user's scene, objects, camera, world and render settings are never touched; everything
temporary is removed in ``finally``. Works in ``blender -b``.
"""
from __future__ import annotations

import math
import os
import struct
import time
import zlib

import bpy
import numpy as np
from mathutils import Matrix, Vector

from ..core import ids, paths
from ..core.registry import OperationError, operation
from ..core.schema import OBJ_REF, VEC3

TMP_PREFIX = "MF_tmp_"
SHADINGS = ["clay", "material", "wireframe", "uv_checker", "normals", "backface"]
BACKFACE_FRONT, BACKFACE_BACK = (0.30, 0.45, 0.80), (0.95, 0.03, 0.03)   # front faces blue, back faces red
VIEWS = {  # name -> (azimuth, elevation) radians; azimuth 0 = camera at -Y looking +Y (Blender "front")
    "front": (0.0, 0.0), "back": (math.pi, 0.0), "right": (math.pi / 2, 0.0), "left": (-math.pi / 2, 0.0),
    "side": (math.pi / 2, 0.0), "top": (0.0, math.pi / 2), "bottom": (0.0, -math.pi / 2),
    "three_quarter": (math.radians(35.0), math.radians(25.0)),
    "three_quarter_rear": (math.radians(215.0), math.radians(25.0)),
}


def eevee_engine_id() -> str:
    """EEVEE's engine identifier in the running Blender: 'BLENDER_EEVEE_NEXT' in 4.2-4.5, 'BLENDER_EEVEE' in 5.x.
    Read from the RenderSettings.engine enum; falls back to the version number when the enum is not introspectable."""
    try:
        items = {i.identifier for i in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items}
    except Exception:
        items = set()
    for ident in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        if ident in items:
            return ident
    return "BLENDER_EEVEE" if bpy.app.version >= (5, 0, 0) else "BLENDER_EEVEE_NEXT"


EEVEE_ID = eevee_engine_id()
ENGINE_IDS = {"eevee": EEVEE_ID, "workbench": "BLENDER_WORKBENCH", "cycles": "CYCLES"}
_ENGINE_CACHE: dict[str, str] = {}      # "ok" -> engine id that rendered successfully in this session
_CONVERTIBLE = {"MESH", "CURVE", "SURFACE", "FONT", "META"}

# ----------------------------------------------------------------------------- image io


def write_png(path, rgb: np.ndarray) -> int:
    """Write uint8 array [H, W, 3|4] (row 0 = top) as PNG using zlib only. Returns byte size."""
    a = np.ascontiguousarray(rgb, dtype=np.uint8)
    h, w, c = a.shape
    if c not in (3, 4):
        raise ValueError("write_png expects 3 or 4 channels")
    flt = a.copy()
    flt[:, 1:, :] = a[:, 1:, :] - a[:, :-1, :]          # PNG filter type 1 (Sub), uint8 wrap-around
    raw = np.empty((h, w * c + 1), np.uint8)
    raw[:, 0] = 1
    raw[:, 1:] = flt.reshape(h, w * c)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    blob = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2 if c == 3 else 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw.tobytes(), 6)) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(blob)
    return len(blob)


def read_image(path) -> np.ndarray:
    """Load an image file as float32 [H, W, 4] (row 0 = top), values as stored (display-encoded for 8-bit)."""
    try:
        img = bpy.data.images.load(str(path), check_existing=False)
    except RuntimeError as e:
        raise OperationError(f"cannot load image '{path}': {e}", "image_load_failed")
    try:
        w, h = img.size
        ch = img.channels
        if w == 0 or h == 0:
            raise OperationError(f"image '{path}' has no pixel data", "image_load_failed")
        buf = np.empty(w * h * ch, np.float32)
        img.pixels.foreach_get(buf)
    finally:
        bpy.data.images.remove(img)
    a = buf.reshape(h, w, ch)[::-1]
    out = np.ones((h, w, 4), np.float32)
    if ch >= 3:
        out[..., :3] = a[..., :3]
        if ch >= 4:
            out[..., 3] = a[..., 3]
    else:
        out[..., :3] = a[..., :1]
        if ch == 2:
            out[..., 3] = a[..., 1]
    return out


def _to_u8(rgb: np.ndarray) -> np.ndarray:
    return (np.clip(rgb, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def _resize_nearest(a: np.ndarray, w: int, h: int) -> np.ndarray:
    ys = np.minimum((np.arange(h) + 0.5) * a.shape[0] / h, a.shape[0] - 1).astype(np.int64)
    xs = np.minimum((np.arange(w) + 0.5) * a.shape[1] / w, a.shape[1] - 1).astype(np.int64)
    return a[ys][:, xs]


def _fit_into(a: np.ndarray, w: int, h: int, fill) -> np.ndarray:
    """Aspect-preserving nearest resize of uint8 [H, W, 3] into a w x h canvas."""
    s = min(w / a.shape[1], h / a.shape[0])
    nw, nh = max(1, int(round(a.shape[1] * s))), max(1, int(round(a.shape[0] * s)))
    r = _resize_nearest(a, nw, nh)
    out = np.empty((h, w, 3), np.uint8)
    out[:] = fill
    y0, x0 = (h - nh) // 2, (w - nw) // 2
    out[y0:y0 + nh, x0:x0 + nw] = r[..., :3]
    return out


# ----------------------------------------------------------------------------- tiny 5x7 bitmap font (own work)

_FONT_SRC = {
    "A": "01110 10001 10001 11111 10001 10001 10001", "B": "11110 10001 10001 11110 10001 10001 11110",
    "C": "01110 10001 10000 10000 10000 10001 01110", "D": "11110 10001 10001 10001 10001 10001 11110",
    "E": "11111 10000 10000 11110 10000 10000 11111", "F": "11111 10000 10000 11110 10000 10000 10000",
    "G": "01110 10001 10000 10111 10001 10001 01111", "H": "10001 10001 10001 11111 10001 10001 10001",
    "I": "01110 00100 00100 00100 00100 00100 01110", "J": "00111 00010 00010 00010 00010 10010 01100",
    "K": "10001 10010 10100 11000 10100 10010 10001", "L": "10000 10000 10000 10000 10000 10000 11111",
    "M": "10001 11011 10101 10101 10001 10001 10001", "N": "10001 11001 10101 10011 10001 10001 10001",
    "O": "01110 10001 10001 10001 10001 10001 01110", "P": "11110 10001 10001 11110 10000 10000 10000",
    "Q": "01110 10001 10001 10001 10101 10010 01101", "R": "11110 10001 10001 11110 10100 10010 10001",
    "S": "01111 10000 10000 01110 00001 00001 11110", "T": "11111 00100 00100 00100 00100 00100 00100",
    "U": "10001 10001 10001 10001 10001 10001 01110", "V": "10001 10001 10001 10001 10001 01010 00100",
    "W": "10001 10001 10001 10101 10101 11011 10001", "X": "10001 10001 01010 00100 01010 10001 10001",
    "Y": "10001 10001 01010 00100 00100 00100 00100", "Z": "11111 00001 00010 00100 01000 10000 11111",
    "0": "01110 10001 10011 10101 11001 10001 01110", "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00010 00100 01000 11111", "3": "11110 00001 00001 01110 00001 00001 11110",
    "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "00110 01000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00010 01100",
    "-": "00000 00000 00000 11111 00000 00000 00000", "_": "00000 00000 00000 00000 00000 00000 11111",
    ".": "00000 00000 00000 00000 00000 01100 01100", ":": "00000 01100 01100 00000 01100 01100 00000",
    "/": "00001 00001 00010 00100 01000 10000 10000", "(": "00010 00100 01000 01000 01000 00100 00010",
    ")": "01000 00100 00010 00010 00010 00100 01000", "+": "00000 00100 00100 11111 00100 00100 00000",
    "%": "11001 11010 00010 00100 01000 01011 10011", "=": "00000 00000 11111 00000 11111 00000 00000",
    ",": "00000 00000 00000 00000 01100 00100 01000", "?": "01110 10001 00001 00010 00100 00000 00100",
    " ": "00000 00000 00000 00000 00000 00000 00000",
}
_FONT = {k: np.array([[c == "1" for c in row] for row in v.split()], bool) for k, v in _FONT_SRC.items()}


def text_mask(text: str, scale: int = 2) -> np.ndarray:
    """Boolean [7*scale, n*6*scale] mask for *text* (upper-cased; unknown glyphs become '?')."""
    glyphs = []
    for ch in text.upper():
        g = _FONT.get(ch, _FONT["?"])
        glyphs.append(np.pad(g, ((0, 0), (0, 1))))
    if not glyphs:
        return np.zeros((7 * scale, 1), bool)
    m = np.concatenate(glyphs, axis=1)
    return np.repeat(np.repeat(m, scale, axis=0), scale, axis=1)


def draw_text(canvas: np.ndarray, x: int, y: int, text: str, color=(20, 20, 20), scale: int = 2):
    m = text_mask(text, scale)
    h = min(m.shape[0], canvas.shape[0] - y)
    w = min(m.shape[1], canvas.shape[1] - x)
    if h <= 0 or w <= 0:
        return
    region = canvas[y:y + h, x:x + w]
    region[m[:h, :w]] = color


# ----------------------------------------------------------------------------- camera maths (deterministic)


def _view_basis(azimuth: float, elevation: float):
    ce = math.cos(elevation)
    pos_dir = Vector((math.sin(azimuth) * ce, -math.cos(azimuth) * ce, math.sin(elevation)))
    fwd = (-pos_dir).normalized()
    if abs(fwd.z) > 0.9999:      # looking straight down/up: screen-up = +Y rotated by azimuth
        up_hint = Vector((-math.sin(azimuth), math.cos(azimuth), 0.0)) * (1.0 if fwd.z < 0 else -1.0)
    else:
        up_hint = Vector((0.0, 0.0, 1.0))
    right = fwd.cross(up_hint).normalized()
    up = right.cross(fwd).normalized()
    return right, up, fwd


def compute_camera(bmin, bmax, azimuth: float, elevation: float, projection: str, aspect: float,
                   margin: float = 1.12, lens: float = 50.0) -> dict:
    """Pure function: bounds + view parameters -> camera description (matrix rounded to 1e-6)."""
    bmin, bmax = Vector(bmin), Vector(bmax)
    center = (bmin + bmax) * 0.5
    half = (bmax - bmin) * 0.5
    radius = max(half.length, 1e-6)
    right, up, fwd = _view_basis(azimuth, elevation)
    corners = [Vector((sx * half.x, sy * half.y, sz * half.z)) for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
    xs = [abs(c.dot(right)) for c in corners]
    ys = [abs(c.dot(up)) for c in corners]
    zs = [c.dot(fwd) for c in corners]
    sensor = 36.0
    cam = {"projection": projection, "azimuth": round(azimuth, 6), "elevation": round(elevation, 6),
           "aspect": round(aspect, 6), "sensor_width": sensor}
    if projection == "orthographic":
        scale = max(2 * max(xs), 2 * max(ys) * aspect, 1e-6) * margin
        dist = radius * 3.0 + 1.0
        cam["ortho_scale"] = round(scale, 6)
        cam["pixel_world"] = scale
    else:
        tx = sensor / (2.0 * lens)
        ty = tx / aspect
        dist = max(max(x * margin / tx, y * margin / ty) - z for x, y, z in zip(xs, ys, zs))
        dist = max(dist, max(-z for z in zs) + radius * 0.05 + 1e-4)
        cam["lens"] = round(lens, 6)
        cam["pixel_world"] = dist * 2.0 * tx
    loc = center - fwd * dist
    m = Matrix(((right.x, up.x, -fwd.x, loc.x), (right.y, up.y, -fwd.y, loc.y),
                (right.z, up.z, -fwd.z, loc.z), (0.0, 0.0, 0.0, 1.0)))
    cam["matrix_world"] = [[round(v, 6) for v in row] for row in m]
    cam["distance"] = round(dist, 6)
    cam["clip_start"] = round(max(1e-3, (dist - radius) * 0.5), 6)
    cam["clip_end"] = round(dist + radius * 3.0 + 1.0, 6)
    cam["pixel_world"] = round(cam["pixel_world"], 9)   # world width of the frame (divide by x resolution)
    return cam


CAMERA_SCHEMA = {
    "type": "object", "description": "Exact camera from a previous render result ('camera'); overrides view/azimuth/"
                                     "elevation/projection so before/after renders share one camera.",
    "properties": {
        "matrix_world": {"type": "array", "minItems": 4, "maxItems": 4,
                         "items": {"type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "number"}}},
        "projection": {"type": "string", "enum": ["orthographic", "perspective"]},
        "ortho_scale": {"type": "number", "exclusiveMinimum": 0}, "lens": {"type": "number", "exclusiveMinimum": 0},
        "sensor_width": {"type": "number", "exclusiveMinimum": 0},
        "clip_start": {"type": "number", "exclusiveMinimum": 0}, "clip_end": {"type": "number", "exclusiveMinimum": 0},
        "pixel_world": {"type": "number"}, "distance": {"type": "number"}, "azimuth": {"type": "number"},
        "elevation": {"type": "number"}, "aspect": {"type": "number"}, "view": {"type": "string"}},
    "required": ["matrix_world", "projection", "clip_start", "clip_end"], "additionalProperties": False}


def _apply_camera(cam_obj, cam: dict):
    d = cam_obj.data
    d.sensor_fit = "HORIZONTAL"
    d.sensor_width = cam.get("sensor_width", 36.0)
    if cam["projection"] == "orthographic":
        if "ortho_scale" not in cam:
            raise OperationError("orthographic camera needs ortho_scale", "invalid_params")
        d.type = "ORTHO"
        d.ortho_scale = cam["ortho_scale"]
    else:
        if "lens" not in cam:
            raise OperationError("perspective camera needs lens", "invalid_params")
        d.type = "PERSP"
        d.lens = cam["lens"]
    d.clip_start, d.clip_end = cam["clip_start"], cam["clip_end"]
    cam_obj.matrix_world = Matrix(cam["matrix_world"])


# ----------------------------------------------------------------------------- temp scene


def _targets(ctx, refs, include_aux: bool = False, skipped: list | None = None):
    """Objects to render. Without explicit refs: active asset (or all managed) geometry, minus LOD/collision
    helpers (mf_role) unless include_aux; names of skipped helpers are appended to `skipped`."""
    if refs:
        objs = [ctx.resolve(r) for r in refs]
    else:
        asset = bpy.context.scene.get(ids.ASSET_KEY)
        col = ids.active_asset_collection() if asset else bpy.data.collections.get(ids.COLLECTION)
        objs = [o for o in (col.all_objects if col else []) if o.type in _CONVERTIBLE and not o.hide_render]
        if not include_aux:
            aux = [o for o in objs if ids.is_auxiliary(o)]
            if skipped is not None:
                skipped.extend(o.name for o in aux)
            objs = [o for o in objs if o not in aux]
        if asset and not objs:
            raise OperationError(f"nothing to render: active asset '{asset}' has no geometry (pass objects explicitly "
                                 "or deactivate the asset to render all managed objects)", "nothing_to_render")
    objs = [o for i, o in enumerate(objs) if o not in objs[:i]]
    bad = [o.name for o in objs if o.type not in _CONVERTIBLE]
    if bad:
        raise OperationError(f"objects are not renderable geometry: {bad}", "wrong_type")
    if not objs:
        raise OperationError("nothing to render: no objects given and the MESHFORGE collection has no geometry",
                             "nothing_to_render")
    return objs


class _Stage:
    """Temporary scene with baked copies of the targets. Use as a context manager."""

    def __init__(self, ctx, objs, background, samples):
        self.ctx, self.src, self.samples = ctx, objs, samples
        self.background = np.array(background, np.float32)
        self.created: list[tuple[str, object]] = []   # (bpy.data collection name, datablock)
        self.copies = []          # dicts: obj, mesh, orig_mats, orig_idx, has_uv, source
        self.mats: dict[str, object] = {}
        self.fallbacks: list[dict] = []
        self.engine = None
        self.mode = None
        self.scene = None
        self._had_render_result = "Render Result" in bpy.data.images
        self._tmp_files: list[str] = []

    # -- lifecycle
    def _track(self, kind, idb):
        self.created.append((kind, idb))
        return idb

    def __enter__(self):
        try:
            self._build()
        except BaseException:
            self._cleanup()
            raise
        return self

    def __exit__(self, *exc):
        self._cleanup()
        return False

    def _cleanup(self):
        if self.scene is not None:
            try:
                bpy.data.scenes.remove(self.scene)
            except (ReferenceError, RuntimeError):
                pass
            self.scene = None
        order = {"objects": 0, "meshes": 1, "cameras": 1, "lights": 1, "materials": 2, "images": 3, "worlds": 3}
        for kind, idb in sorted(self.created, key=lambda t: order.get(t[0], 9)):
            try:
                getattr(bpy.data, kind).remove(idb)
            except (ReferenceError, RuntimeError):
                pass
        self.created.clear()
        if not self._had_render_result:
            rr = bpy.data.images.get("Render Result")
            if rr is not None:
                try:
                    bpy.data.images.remove(rr)
                except RuntimeError:
                    pass
        for f in self._tmp_files:
            try:
                os.remove(f)
            except OSError:
                pass

    def _build(self):
        sc = self.scene = bpy.data.scenes.new(TMP_PREFIX + "render_scene")
        r = sc.render
        r.resolution_percentage = 100
        r.film_transparent = True
        r.image_settings.file_format = "PNG"
        r.image_settings.color_mode = "RGBA"
        r.image_settings.color_depth = "8"
        r.use_file_extension = True
        r.filter_size = 1.0
        sc.view_settings.view_transform = "Standard"
        sc.view_settings.look = "None"
        world = self._track("worlds", bpy.data.worlds.new(TMP_PREFIX + "world"))
        world.use_nodes = True
        bg = world.node_tree.nodes.get("Background")
        bg.inputs["Color"].default_value = (0.55, 0.57, 0.6, 1.0)
        bg.inputs["Strength"].default_value = 0.4
        sc.world = world
        dg = bpy.context.evaluated_depsgraph_get()
        lo = np.full(3, np.inf)
        hi = np.full(3, -np.inf)
        for src in self.src:
            self.ctx.check_cancel()
            try:
                me = bpy.data.meshes.new_from_object(src.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
            except RuntimeError as e:
                raise OperationError(f"cannot evaluate '{src.name}' to a mesh: {e}", "evaluation_failed")
            self._track("meshes", me)
            me.name = TMP_PREFIX + src.name
            mw = src.matrix_world.copy()
            me.transform(mw)
            if mw.determinant() < 0:
                me.flip_normals()
            me.update()
            nv = len(me.vertices)
            if nv and len(me.polygons):
                co = np.empty(nv * 3, np.float32)
                me.vertices.foreach_get("co", co)
                co = co.reshape(-1, 3)
                if not np.isfinite(co).all():
                    raise OperationError(f"'{src.name}' has NaN/Inf vertex coordinates", "invalid_geometry")
                lo, hi = np.minimum(lo, co.min(0)), np.maximum(hi, co.max(0))
            ob = self._track("objects", bpy.data.objects.new(TMP_PREFIX + src.name, me))
            sc.collection.objects.link(ob)
            idx = np.zeros(len(me.polygons), np.int32)
            me.polygons.foreach_get("material_index", idx)
            self.copies.append({"obj": ob, "mesh": me, "orig_mats": list(me.materials), "orig_idx": idx,
                                "has_uv": len(me.uv_layers) > 0, "source": src.name, "matrix": mw})
        if not np.isfinite(lo).all():
            raise OperationError("targets contain no faces to render", "nothing_to_render")
        self.bmin, self.bmax = lo.astype(float), hi.astype(float)
        self.tris = sum(sum(len(p.vertices) - 2 for p in c["mesh"].polygons) for c in self.copies)
        cam = self._track("cameras", bpy.data.cameras.new(TMP_PREFIX + "camera"))
        self.cam = self._track("objects", bpy.data.objects.new(TMP_PREFIX + "camera", cam))
        sc.collection.objects.link(self.cam)
        sc.camera = self.cam
        self.lights = []
        for name, energy, angle in (("key", 2.3, 0.25), ("fill", 0.7, 0.6), ("rim", 1.0, 0.3)):
            ld = self._track("lights", bpy.data.lights.new(TMP_PREFIX + name, "SUN"))
            ld.energy, ld.angle = energy, angle
            lo_ = self._track("objects", bpy.data.objects.new(TMP_PREFIX + name, ld))
            sc.collection.objects.link(lo_)
            self.lights.append(lo_)

    # -- materials
    def _mat(self, key):
        if key in self.mats:
            return self.mats[key]
        m = self._track("materials", bpy.data.materials.new(TMP_PREFIX + key))
        m.use_nodes = True
        nt = m.node_tree
        out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        if key in ("clay", "clay_light", "default"):
            v = {"clay": 0.58, "clay_light": 0.74, "default": 0.7}[key]
            bsdf.inputs["Base Color"].default_value = (v, v, v, 1)
            bsdf.inputs["Roughness"].default_value = 0.85
            bsdf.inputs["Metallic"].default_value = 0.0
            m.diffuse_color = (v, v, v, 1)
            m.roughness = 0.85
        elif key == "wire":
            em = nt.nodes.new("ShaderNodeEmission")
            em.inputs["Color"].default_value = (0.01, 0.012, 0.02, 1)
            nt.links.new(em.outputs[0], out.inputs["Surface"])
            m.diffuse_color = (0.0, 0.0, 0.0, 1)
        elif key == "uv_checker":
            img = self._track("images", bpy.data.images.new(TMP_PREFIX + "uv_grid", 1024, 1024, alpha=False))
            img.generated_type = "COLOR_GRID"
            tex = nt.nodes.new("ShaderNodeTexImage")
            tex.image = img
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = 0.35
            bsdf.inputs["Roughness"].default_value = 0.8
            nt.nodes.active = tex           # Workbench TEXTURE colour mode uses the active image node
        elif key == "normals":
            geo = nt.nodes.new("ShaderNodeNewGeometry")
            vt = nt.nodes.new("ShaderNodeVectorTransform")
            vt.vector_type, vt.convert_from, vt.convert_to = "NORMAL", "WORLD", "CAMERA"
            ma = nt.nodes.new("ShaderNodeVectorMath")
            ma.operation = "MULTIPLY_ADD"
            ma.inputs[1].default_value = (0.5, 0.5, -0.5)   # shader camera space looks along +Z
            ma.inputs[2].default_value = (0.5, 0.5, 0.5)
            em = nt.nodes.new("ShaderNodeEmission")
            nt.links.new(geo.outputs["Normal"], vt.inputs[0])
            nt.links.new(vt.outputs[0], ma.inputs[0])
            nt.links.new(ma.outputs[0], em.inputs["Color"])
            nt.links.new(em.outputs[0], out.inputs["Surface"])
        elif key == "backface":
            # front faces blue, back-facing (flipped / inside-out) faces red; culling off so both sides render
            geo = nt.nodes.new("ShaderNodeNewGeometry")
            mix = nt.nodes.new("ShaderNodeMix")
            mix.data_type = "RGBA"
            mix.inputs["A"].default_value = (*BACKFACE_FRONT, 1)
            mix.inputs["B"].default_value = (*BACKFACE_BACK, 1)
            nt.links.new(geo.outputs["Backfacing"], mix.inputs["Factor"])
            col = mix.outputs["Result"]
            nt.links.new(col, bsdf.inputs["Base Color"])
            nt.links.new(col, bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = 0.6
            bsdf.inputs["Roughness"].default_value = 0.9
            bsdf.inputs["Metallic"].default_value = 0.0
            m.use_backface_culling = False
        self.mats[key] = m
        return m

    def _auto_uv(self, me):
        """Box-projection UVs on a TEMP mesh copy (dominant normal axis per face, uniform world scale)."""
        nl, npoly = len(me.loops), len(me.polygons)
        vi = np.empty(nl, np.int32)
        me.loops.foreach_get("vertex_index", vi)
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)[vi]
        nrm = np.empty(npoly * 3, np.float32)
        me.polygons.foreach_get("normal", nrm)
        tot = np.empty(npoly, np.int32)
        me.polygons.foreach_get("loop_total", tot)
        start = np.empty(npoly, np.int32)
        me.polygons.foreach_get("loop_start", start)
        axis = np.empty(nl, np.int64)
        axis[np.repeat(start, tot) + (np.arange(int(tot.sum())) - np.repeat(np.cumsum(tot) - tot, tot))] = \
            np.repeat(np.abs(nrm.reshape(-1, 3)).argmax(axis=1), tot)
        ext = float(max(self.bmax - self.bmin)) or 1.0
        rel = (co - self.bmin.astype(np.float32)) / ext
        u = np.where(axis == 0, rel[:, 1], rel[:, 0])
        v = np.where(axis == 2, rel[:, 1], rel[:, 2])
        layer = me.uv_layers.new(name=TMP_PREFIX + "auto_uv")
        layer.data.foreach_set("uv", np.stack([u, v], axis=1).astype(np.float32).ravel())
        return layer.name

    def set_mode(self, mode: str, cam: dict, width: int, wire_px: float):
        for c in self.copies:
            ob, me = c["obj"], c["mesh"]
            if mode == "uv_checker" and not c["has_uv"] and not c.get("auto_uv") and len(me.polygons):
                c["auto_uv"] = self._auto_uv(me)
            elif mode != "uv_checker" and c.get("auto_uv"):
                me.uv_layers.remove(me.uv_layers[c.pop("auto_uv")])
            for mod in list(ob.modifiers):
                ob.modifiers.remove(mod)
            me.materials.clear()
            if mode == "material":
                mats = c["orig_mats"] or [None]
                for m in mats:
                    me.materials.append(m if m is not None else self._mat("default"))
                me.polygons.foreach_set("material_index", c["orig_idx"])
            else:
                me.polygons.foreach_set("material_index", np.zeros(len(me.polygons), np.int32))
                if mode == "wireframe":
                    me.materials.append(self._mat("clay_light"))
                    me.materials.append(self._mat("wire"))
                    mod = ob.modifiers.new("MF_wire", "WIREFRAME")
                    mod.thickness = max(cam["pixel_world"] / width * wire_px, 1e-7)
                    mod.use_replace = False
                    mod.use_boundary = True
                    mod.use_even_offset = False
                    mod.use_relative_offset = False
                    mod.offset = 0.0
                    mod.material_offset = 1
                else:
                    me.materials.append(self._mat({"clay": "clay", "uv_checker": "uv_checker",
                                                   "normals": "normals", "backface": "backface"}[mode]))
            me.update()
        self.mode = mode

    def _configure_engine(self, eng: str, mode: str):
        sc = self.scene
        sc.render.engine = eng
        if eng == EEVEE_ID:
            sc.eevee.taa_render_samples = self.samples
        elif eng == "CYCLES":
            sc.cycles.device = "CPU"
            sc.cycles.samples = self.samples
            sc.cycles.use_denoising = False
            sc.cycles.use_adaptive_sampling = False
        else:
            sh = sc.display.shading
            sc.display.render_aa = "8"
            sh.show_object_outline = False
            sh.show_shadows = False
            sh.show_specular_highlight = mode == "material"
            sh.show_cavity = False
            if mode == "normals":
                sh.light = "MATCAP"
                sh.studio_light = "check_normal+y.exr"
                sh.color_type = "SINGLE"
                sh.single_color = (1, 1, 1)
            else:
                sh.light = "STUDIO"
                sh.color_type = "TEXTURE" if mode == "uv_checker" else "MATERIAL"

    def render(self, mode: str, cam: dict, width: int, height: int, engine_pref: str, wire_px: float = 2.0):
        """Render one image; returns (rgb float [H,W,3] composited over background, alpha [H,W])."""
        sc = self.scene
        sc.render.resolution_x, sc.render.resolution_y = width, height
        _apply_camera(self.cam, cam)
        m = Matrix(cam["matrix_world"])
        right, up, fwd = m.col[0].xyz, m.col[1].xyz, -m.col[2].xyz
        for lo_, d in zip(self.lights, ((fwd * 0.75 - up * 0.65 + right * 0.55), (fwd * 0.6 - right * 0.8 + up * 0.15),
                                        (-fwd * 0.8 - up * 0.45 - right * 0.4))):
            lo_.rotation_euler = d.normalized().to_track_quat("-Z", "Y").to_euler()
        self.set_mode(mode, cam, width, wire_px)
        if engine_pref != "auto":
            order = [ENGINE_IDS[engine_pref]]
        else:
            first = _ENGINE_CACHE.get("ok", EEVEE_ID)
            order = [first] + [e for e in (EEVEE_ID, "BLENDER_WORKBENCH", "CYCLES") if e != first]
        if self.engine in order:
            order = [self.engine] + [e for e in order if e != self.engine]
        if mode == "backface":       # needs the Geometry.Backfacing shader node: Workbench cannot show it
            order = [e for e in order if e != "BLENDER_WORKBENCH"]
            if not order:
                raise OperationError("shading 'backface' needs EEVEE or Cycles (Workbench cannot colour back faces)",
                                     "unsupported_engine")
        sticky = mode != "backface" or self.engine is None    # a backface cell must not switch the sheet's engine
        tmp = str(paths.sub("tmp") / f"mf_render_{os.getpid()}_{time.perf_counter_ns()}.png")
        self._tmp_files.append(tmp)
        last = None
        for eng in order:
            try:
                self._configure_engine(eng, mode)
                sc.render.filepath = tmp
                bpy.ops.render.render(scene=sc.name, write_still=True)
                if not os.path.isfile(tmp):
                    raise RuntimeError("engine produced no image file")
                px = read_image(tmp)
                if px.shape[0] != height or px.shape[1] != width:
                    raise RuntimeError(f"unexpected render size {px.shape[1]}x{px.shape[0]}")
                if sticky or eng == self.engine:
                    self.engine = eng
                    if engine_pref == "auto":
                        _ENGINE_CACHE["ok"] = eng
                a = px[..., 3]
                rgb = px[..., :3] * a[..., None] + self.background[None, None, :] * (1.0 - a[..., None])
                return rgb, a
            except (RuntimeError, TypeError, AttributeError) as e:
                last = f"{eng}: {type(e).__name__}: {e}"
                self.fallbacks.append({"engine": eng, "reason": str(e)[:300]})
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        raise OperationError(f"no render engine could render ({last})", "render_failed", self.fallbacks)

    def uv_missing(self):
        return [c["source"] for c in self.copies if not c["has_uv"]]


def _resolve_view(p: dict) -> tuple[float, float]:
    view = p.get("view", "three_quarter")
    if view == "custom":
        return float(p.get("azimuth", VIEWS["three_quarter"][0])), float(p.get("elevation", VIEWS["three_quarter"][1]))
    return VIEWS[view]


def _camera_for(stage: _Stage, spec: dict, aspect: float) -> dict:
    if spec.get("camera"):
        cam = dict(spec["camera"])
        if "pixel_world" not in cam:
            if cam["projection"] == "orthographic":
                cam["pixel_world"] = cam.get("ortho_scale", 1.0)
            else:
                d = (Vector(Matrix(cam["matrix_world"]).col[3].xyz) - Vector((stage.bmin + stage.bmax) / 2)).length
                cam["pixel_world"] = d * cam.get("sensor_width", 36.0) / cam.get("lens", 50.0)
        return cam
    az, el = _resolve_view(spec)
    bmin = spec.get("frame_min") or stage.bmin
    bmax = spec.get("frame_max") or stage.bmax
    if any(b <= a for a, b in zip(bmin, bmax)) and spec.get("frame_min"):
        raise OperationError("frame_max must be greater than frame_min on every axis", "invalid_params")
    cam = compute_camera(bmin, bmax, az, el, spec.get("projection", "orthographic"), aspect,
                         spec.get("margin", 1.12), spec.get("lens", 50.0))
    cam["view"] = spec.get("view", "three_quarter")
    return cam


_RUN_SEQ = [0]


def _run_id() -> str:
    _RUN_SEQ[0] += 1
    return time.strftime("%Y%m%d-%H%M%S") + f"-{_RUN_SEQ[0]:03d}"


def _out_dir(p, label: str = "") -> str:
    """Fresh, never reused folder for one render call: <asset_dir>/renders/<label>_<run id>/ (or
    outputs/renders/<label>_<run id>/). Earlier passes are therefore never overwritten."""
    base = (paths.check_output_path(p["asset_dir"], must_exist_parent=False) if p.get("asset_dir")
            else paths.outputs()) / "renders"
    while True:
        d = base / ((label + "_" if label else "") + _run_id())
        try:
            d.mkdir(parents=True, exist_ok=False)
            return str(d)
        except FileExistsError:
            continue


TARGET_PROPS = {
    "object": {**OBJ_REF, "description": "Object to aim at (must be among the rendered objects)."},
    "normal": {**VEC3, "description": "Object-LOCAL face normal to aim at, e.g. [-1,0,0] = the -X end face. The camera "
                                      "looks at the faces whose normal is within normal_tolerance of it and frames them."},
    "point": {**VEC3, "description": "Object-LOCAL point of interest; frames a cube of edge 'size' around it. Without "
                                     "'normal' the normal of the nearest face is used."},
    "size": {"type": "number", "exclusiveMinimum": 0,
             "description": "Edge of the framed cube around 'point' in meters (default 0.3 x largest object dimension)."},
    "normal_tolerance": {"type": "number", "minimum": 0.01, "maximum": 1.5, "default": 0.5,
                         "description": "Max angle (radians) between a face normal and 'normal'."},
    "oblique": {"type": "number", "minimum": 0, "maximum": 1.2, "default": 0.3,
                "description": "Camera tilt away from the face normal (radians) so depth reads; 0 = head-on."},
}


def aim_target(stage: _Stage, t: dict) -> dict:
    """Resolve an 'aim at this object / face / point' target into a world frame box and a view direction.
    Returns {frame_min, frame_max, azimuth, elevation (absent when no face is aimed at), normal_world, faces}."""
    obj = stage.ctx.resolve(t["object"])
    c = next((c for c in stage.copies if c["source"] == obj.name), None)
    if c is None:
        raise OperationError(f"aim target '{obj.name}' is not among the rendered objects", "invalid_params")
    me, mw = c["mesh"], c["matrix"]
    npoly = len(me.polygons)
    if not npoly:
        raise OperationError(f"aim target '{obj.name}' has no faces", "invalid_geometry")
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3).astype(np.float64)                       # world space (matrix baked into the copy)
    lo, hi = co.min(0), co.max(0)
    out = {"object": obj.name, "faces": npoly}
    n_w = None
    tol = t.get("normal_tolerance", 0.5)
    if t.get("normal") is not None or t.get("point") is not None:
        nrm = np.empty(npoly * 3, np.float32)
        me.polygons.foreach_get("normal", nrm)
        nrm = nrm.reshape(-1, 3).astype(np.float64)
        cen = np.empty(npoly * 3, np.float32)
        me.polygons.foreach_get("center", cen)
        cen = cen.reshape(-1, 3).astype(np.float64)
        sel = np.ones(npoly, bool)
        if t.get("normal") is not None:
            nl = Vector(t["normal"])
            if nl.length < 1e-9:
                raise OperationError("target normal must be non-zero", "invalid_params")
            n_w = (mw.to_3x3().inverted_safe().transposed() @ nl).normalized()
            sel = nrm @ np.array(n_w) >= math.cos(tol)
            if not sel.any():
                raise OperationError(f"'{obj.name}' has no face with local normal ~{[round(v, 3) for v in nl]} "
                                     f"(tolerance {tol} rad)", "no_matching_face")
        if t.get("point") is not None:
            pw = np.array(mw @ Vector(t["point"]))
            idx = np.where(sel)[0]
            near = idx[np.argmin(np.linalg.norm(cen[idx] - pw, axis=1))]
            if n_w is None:
                n_w = Vector(nrm[near]).normalized()
            half = 0.5 * float(t.get("size") or 0.3 * max(hi - lo))
            lo, hi = pw - half, pw + half
            out["faces"] = 1
        else:
            tot = np.empty(npoly, np.int32)
            me.polygons.foreach_get("loop_total", tot)
            vi = np.empty(len(me.loops), np.int32)
            me.loops.foreach_get("vertex_index", vi)
            pts = co[vi[np.repeat(sel, tot)]]
            lo, hi = pts.min(0), pts.max(0)
            out["faces"] = int(sel.sum())
    pad = max(float(max(hi - lo)) * 0.02, 1e-6)                     # a flat face has zero thickness: pad the box
    out["frame_min"] = [float(v) for v in lo - pad]
    out["frame_max"] = [float(v) for v in hi + pad]
    if n_w is not None:
        def az_el(d, az0=0.0):
            return (math.atan2(d.x, -d.y) if abs(d.z) < 0.9999 else az0), math.asin(max(-1.0, min(1.0, d.z)))
        az, el = az_el(n_w)
        ob = t.get("oblique", 0.3)
        if ob > 0:
            right, up, _ = _view_basis(az, el)
            az, el = az_el((n_w + math.tan(ob) * (right + up).normalized()).normalized(), az)
        out.update(azimuth=az, elevation=el, normal_world=[float(v) for v in n_w])
    return out


def _apply_target(stage: _Stage, spec: dict, t: dict) -> dict:
    """Mutates a view spec so that _camera_for frames the aimed feature. Returns the aim report."""
    a = aim_target(stage, t)
    spec["frame_min"], spec["frame_max"] = a["frame_min"], a["frame_max"]
    if "azimuth" in a:
        spec["view"], spec["azimuth"], spec["elevation"] = "custom", a["azimuth"], a["elevation"]
    return {k: ([round(float(x), 6) for x in v] if isinstance(v, list) else (round(v, 6) if isinstance(v, float) else v))
            for k, v in a.items()}


def _mask_stats(alpha: np.ndarray) -> dict:
    m = alpha > 0.5
    out = {"coverage": round(float(m.mean()), 5)}
    if m.any():
        ys, xs = np.where(m)
        out["bbox_px"] = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
    return out


_COMMON = {
    "objects": {"type": "array", "items": OBJ_REF, "maxItems": 500,
                "description": "Objects to render. Default: the geometry of the ACTIVE ASSET (asset.create / "
                               "asset.activate) when one is active, otherwise all geometry in the MESHFORGE "
                               "collection. LOD / collision helper objects (mf_role) are left out of this default."},
    "include_auxiliary": {"type": "boolean", "default": False,
                          "description": "Default object list only: also render LOD objects (optimization.lod). "
                                         "Collision objects are hide_render; name them in 'objects' to see them."},
    "engine": {"type": "string", "enum": ["auto", "eevee", "workbench", "cycles"], "default": "auto",
               "description": "auto = EEVEE, falling back to Workbench then Cycles CPU (fallback reason reported)."},
    "samples": {"type": "integer", "minimum": 1, "maximum": 256, "default": 16},
    "background": {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1}, "minItems": 3,
                   "maxItems": 3, "default": [0.86, 0.87, 0.89], "description": "Display-space RGB behind the object."},
    "wire_px": {"type": "number", "minimum": 0.5, "maximum": 8, "default": 2.0,
                "description": "Approximate wireframe line width in pixels."},
}
_VIEW_PROPS = {
    "view": {"type": "string", "enum": sorted(VIEWS) + ["custom"], "default": "three_quarter"},
    "azimuth": {"type": "number", "description": "custom view: radians around +Z; 0 = front (camera at -Y), pi/2 = right."},
    "elevation": {"type": "number", "minimum": -math.pi / 2, "maximum": math.pi / 2,
                  "description": "custom view: radians above the horizon."},
    "projection": {"type": "string", "enum": ["orthographic", "perspective"], "default": "orthographic"},
    "lens": {"type": "number", "minimum": 10, "maximum": 300, "default": 50, "description": "Perspective focal length, mm."},
    "margin": {"type": "number", "minimum": 1.0, "maximum": 3.0, "default": 1.12, "description": "Framing margin factor."},
    "camera": CAMERA_SCHEMA,
    "frame_min": VEC3, "frame_max": VEC3,
    "target": {"type": "object", "additionalProperties": False, "required": ["object"], "properties": TARGET_PROPS,
               "description": "Aim the camera: frame this object, or with 'normal' (local space) look at that face, or "
                              "with 'point' (local space) frame a cube around it. Overrides frame_min/frame_max and, "
                              "when a face is aimed at, view/azimuth/elevation. Ignored when 'camera' is given."},
}


@operation(name="render.view", category="render", mutates=False,
           summary="Render one auto-framed review image (clay/material/wireframe/uv_checker/normals/backface) from a named or custom view.",
           params={**_COMMON, **_VIEW_PROPS,
                   "shading": {"type": "string", "enum": SHADINGS, "default": "clay",
                               "description": "wireframe = real mesh edges (Wireframe modifier on a temp copy of the "
                                              "evaluated mesh) over clay; normals = camera-space shading normals; "
                                              "backface = culling off, front faces blue / back-facing (flipped) faces "
                                              "red (EEVEE or Cycles only)."},
                   "resolution": {"type": "integer", "minimum": 64, "maximum": 2048, "default": 768,
                                  "description": "Image width in pixels."},
                   "aspect": {"type": "number", "minimum": 0.25, "maximum": 4.0, "default": 1.0,
                              "description": "width / height."},
                   "path": {"type": "string", "maxLength": 400,
                            "description": "Explicit output PNG (inside allowed roots). An existing file is NOT "
                                           "overwritten unless overwrite=true."},
                   "overwrite": {"type": "boolean", "default": False,
                                 "description": "Allow replacing an existing file at 'path'."},
                   "asset_dir": {"type": "string", "maxLength": 400,
                                 "description": "Without 'path' the image goes to a fresh folder "
                                                "<asset_dir>/renders/view_<run id>/ (never reused)."}},
           side_effects="writes one PNG into a new unique folder (or to 'path'); scene is not modified (temporary "
                        "scene is created and deleted)",
           limitations="Renders copies of evaluated meshes (modifiers applied, instances/particles/volumes not included). "
                       "Wireframe on very dense meshes (>~500k edges) is slow. Workbench fallback shows viewport colours "
                       "instead of node materials. frame_min/frame_max frame a world-space box (detail crop); "
                       "target aims at an object / local-space face normal / point. target face selection is by "
                       "normal direction only (all faces within normal_tolerance), not by connectivity.",
           examples=[{"view": "front", "shading": "wireframe", "resolution": 512},
                     {"view": "custom", "azimuth": 0.6, "elevation": 0.4, "projection": "perspective", "shading": "material"}])
def render_view(ctx, p):
    skipped_aux = []
    objs = _targets(ctx, p.get("objects"), p["include_auxiliary"], skipped_aux)
    w = p["resolution"]
    h = max(16, int(round(w / p["aspect"])))
    if h > 2048:
        raise OperationError("resulting height exceeds 2048 px", "invalid_params")
    if p.get("path"):
        if not p["path"].lower().endswith(".png"):
            raise OperationError("path must end with .png", "invalid_params")
        path = str(paths.check_output_path(p["path"]))
        if os.path.exists(path) and not p["overwrite"]:
            raise OperationError(f"'{path}' already exists; choose another path or pass overwrite=true", "file_exists")
    else:
        path = os.path.join(_out_dir(p, "view"), f"{p['view']}_{p['shading']}.png")
    aim = None
    with _Stage(ctx, objs, p["background"], p["samples"]) as st:
        spec = dict(p)
        if p.get("target") and not p.get("camera"):
            aim = _apply_target(st, spec, p["target"])
        cam = _camera_for(st, spec, w / h)
        rgb, alpha = st.render(p["shading"], cam, w, h, p["engine"], p["wire_px"])
        auto_uv = st.uv_missing() if p["shading"] == "uv_checker" else []
        if auto_uv:
            ctx.warn(f"no UV layer on: {auto_uv}; checker shows a temporary box-projection AUTO UV on the render "
                     "copy only (the object itself still has no UVs)")
        size = write_png(path, _to_u8(rgb))
        engine, fallbacks, tris = st.engine, st.fallbacks, st.tris
        bounds = {"min": [round(float(v), 6) for v in st.bmin], "max": [round(float(v), 6) for v in st.bmax]}
    for f in fallbacks:
        ctx.warn(f"engine {f['engine']} failed: {f['reason']}")
    ctx.artifact(path)
    return {"images": [path], "path": path, "camera": cam, "engine": engine, "engine_fallbacks": fallbacks,
            "shading": p["shading"], "bounds": bounds, "auto_uv": auto_uv, "target": aim,
            "output_dir": os.path.dirname(path), "objects": [o.name for o in objs], "excluded_auxiliary": skipped_aux,
            "metrics": {**_mask_stats(alpha), "resolution": [w, h], "png_bytes": size, "triangles": tris}}


# ----------------------------------------------------------------------------- contact sheet

SHEET_VIEWS = [  # name, view, shading, projection
    ("front", "front", "clay", "orthographic"), ("back", "back", "clay", "orthographic"),
    ("side", "right", "clay", "orthographic"), ("top", "top", "clay", "orthographic"),
    ("three_quarter", "three_quarter", "clay", "perspective"),
    ("clay", "three_quarter_rear", "clay", "perspective"),
    ("wireframe", "three_quarter", "wireframe", "perspective"),
    ("material", "three_quarter", "material", "perspective"),
    ("uv_checker", "three_quarter", "uv_checker", "perspective"),
]
_LABELS = {"front": "FRONT (CLAY, ORTHO)", "back": "BACK (CLAY, ORTHO)", "side": "SIDE/RIGHT (CLAY, ORTHO)",
           "top": "TOP (CLAY, ORTHO)", "three_quarter": "3/4 FRONT (CLAY)", "clay": "CLAY 3/4 REAR",
           "wireframe": "WIREFRAME (REAL EDGES)", "material": "MATERIAL", "uv_checker": "UV CHECKER",
           "normals": "NORMALS/BACKFACE (RED=FLIPPED)"}


def backface_fraction(rgb: np.ndarray, alpha: np.ndarray) -> float:
    """Fraction of the covered pixels of a 'backface' render that show the red back-face colour."""
    cov = alpha > 0.9
    n = int(cov.sum())
    if not n:
        return 0.0
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    red = cov & (r > 0.3) & (r > 2.0 * g) & (r > 2.0 * b)
    return round(float(red.sum()) / n, 5)


def compose_sheet(cells: list[tuple[str, np.ndarray]], cols: int, cell: int, title: str) -> tuple[np.ndarray, dict]:
    """cells: (label, uint8 [cell, cell, 3]). Returns (uint8 sheet, legend name->[col,row,x,y,w,h])."""
    pad, lab, head = 6, 20, 26
    rows = (len(cells) + cols - 1) // cols
    W = cols * cell + (cols + 1) * pad
    H = head + rows * (cell + lab) + (rows + 1) * pad
    sheet = np.empty((H, W, 3), np.uint8)
    sheet[:] = (36, 38, 42)
    draw_text(sheet, pad, 6, title[: max(1, (W - 2 * pad) // 12)], (235, 235, 235), 2)
    legend = {}
    for i, (label, img) in enumerate(cells):
        cx, cy = i % cols, i // cols
        x = pad + cx * (cell + pad)
        y = head + pad + cy * (cell + lab + pad)
        sheet[y:y + lab, x:x + cell] = (58, 61, 66)
        draw_text(sheet, x + 4, y + 3, label[: max(1, (cell - 8) // 12)], (240, 240, 240), 2)
        sheet[y + lab:y + lab + cell, x:x + cell] = img
        legend[label] = {"col": cx, "row": cy, "rect": [x, y + lab, cell, cell]}
    return sheet, legend


@operation(name="render.contact_sheet", category="render", mutates=False,
           summary="Render the required QA set (front, back, side, top, 3/4, clay, wireframe, material, UV checker "
                   "+ optional detail crops / before images) and compose one labelled grid PNG.",
           params={**_COMMON,
                   "asset_dir": {"type": "string", "maxLength": 400,
                                 "description": "Asset folder; every call writes into its own new folder "
                                                "<asset_dir>/renders/<name>_<run id>/ (default outputs/renders/<name>_<run id>/), "
                                                "so earlier passes are never overwritten and stay valid as before_views."},
                   "cell_resolution": {"type": "integer", "minimum": 128, "maximum": 1024, "default": 512,
                                       "description": "Per-view size; reduced automatically so the sheet is <= 2048 px wide."},
                   "title": {"type": "string", "maxLength": 80},
                   "detail_crops": {"type": "array", "maxItems": 6, "items": {
                       "type": "object", "additionalProperties": False, "required": ["name"],
                       "properties": {"name": {"type": "string", "pattern": r"[A-Za-z0-9_\-]{1,24}"},
                                      "min": VEC3, "max": VEC3, **TARGET_PROPS,
                                      "view": {"type": "string", "enum": sorted(VIEWS),
                                               "description": "Default three_quarter; when a face is aimed at "
                                                              "(normal/point) the default is the aimed camera and an "
                                                              "explicit view overrides it."},
                                      "shading": {"type": "string", "enum": SHADINGS, "default": "clay"}}},
                                    "description": "Extra detail cells. Either a world-space box (min + max), or a "
                                                   "target: object (+ local-space normal = 'aim at this face', and/or "
                                                   "local-space point) which is auto-framed; the resolved frame is "
                                                   "returned under 'crops'."},
                   "cameras": {"type": "object", "additionalProperties": CAMERA_SCHEMA,
                               "description": "Reuse cameras from a previous sheet result ('cameras') for same-camera before/after."},
                   "before_views": {"type": "object", "additionalProperties": {"type": "string", "maxLength": 400},
                                    "description": "name -> PNG path from a previous sheet ('views'); shown as BEFORE cells "
                                                   "next to the new renders (max 6)."},
                   "consistent_scale": {"type": "boolean", "default": True,
                                        "description": "One ortho_scale for front/back/side/top (fits the largest extent) so "
                                                       "all orthographic cells share the same scale; false = frame each view."},
                   "include_normals_cell": {"type": "boolean", "default": True,
                                            "description": "Add the NORMALS/BACKFACE cell: backface culling off, front "
                                                           "faces blue, back-facing (flipped) faces red; left half = 3/4 "
                                                           "front-right, right half = 3/4 rear-left. Makes the grid 4 columns."},
                   "name": {"type": "string", "pattern": r"[A-Za-z0-9_\-]{1,40}", "default": "contact_sheet"}},
           side_effects="writes PNG files (result 'sheet' = 'path' = images[0]: absolute path of the composed sheet); scene is not modified",
           limitations="Standard cells: front/back/side(right)/top are orthographic clay; three_quarter (front-right) and "
                       "clay (rear-left) are perspective clay; wireframe/material/uv_checker are perspective front-right. "
                       "Objects without UVs get a temporary box-projection UV on the render copy for the checker "
                       "cell (labelled AUTO UV; it says nothing about real UV quality). The NORMALS/BACKFACE cell is two "
                       "half-size perspective renders (front-right, rear-left), so faces seen only from below can be "
                       "missed; red also appears legitimately on open/single-sided surfaces seen from behind; it is "
                       "rendered with EEVEE or Cycles even when engine='workbench'. Labels use a built-in 5x7 bitmap font (ASCII upper case). Deformation poses are not rendered here.",
           examples=[{"objects": ["Body"], "cell_resolution": 512}])
def render_contact_sheet(ctx, p):
    skipped_aux = []
    objs = _targets(ctx, p.get("objects"), p["include_auxiliary"], skipped_aux)
    before = {}
    for name, bp in list((p.get("before_views") or {}).items())[:6]:
        f = paths.check_output_path(bp, must_exist_parent=False)
        if not f.is_file():
            raise OperationError(f"before image not found: {f}", "not_found")
        before[name] = f
    specs = [{"name": n, "view": v, "shading": s, "projection": pr} for n, v, s, pr in SHEET_VIEWS]
    if p["include_normals_cell"]:
        specs.append({"name": "normals", "view": "three_quarter", "shading": "backface", "projection": "perspective",
                      "dual": True})
    for c in p.get("detail_crops") or []:
        s = {"name": "detail_" + c["name"], "view": c.get("view", "three_quarter"), "shading": c.get("shading", "clay"),
             "projection": "perspective", "margin": 1.05}
        if c.get("object"):
            if c.get("min") or c.get("max"):
                raise OperationError(f"detail crop '{c['name']}': give either min/max or object, not both", "invalid_params")
            s["target"] = {k: c[k] for k in TARGET_PROPS if k in c}
            s["explicit_view"] = c.get("view")
        elif c.get("min") and c.get("max"):
            if any(k in c for k in ("normal", "point", "size")):
                raise OperationError(f"detail crop '{c['name']}': normal/point/size need 'object'", "invalid_params")
            s["frame_min"], s["frame_max"] = c["min"], c["max"]
        else:
            raise OperationError(f"detail crop '{c['name']}' needs min + max (world box) or object (aim target)",
                                 "invalid_params")
        if any(x["name"] == s["name"] for x in specs):
            raise OperationError(f"duplicate detail crop name '{c['name']}'", "invalid_params")
        specs.append(s)
    ncell = len(specs) + len(before)
    cols = 3 if ncell <= 9 else 4
    cell = min(p["cell_resolution"], (2048 - (cols + 1) * 6) // cols)
    views, cameras, cells, metrics, crops, backface = {}, {}, [], {}, {}, None
    with _Stage(ctx, objs, p["background"], p["samples"]) as st:
        for s in specs:                      # resolve aim targets before anything is written
            if s.get("target") and s["name"] not in (p.get("cameras") or {}):
                ev = s.pop("explicit_view", None)
                crops[s["name"]] = _apply_target(st, s, s["target"])
                if ev:
                    s["view"] = ev
        out = _out_dir(p, p["name"])
        bgc = tuple(int(v) for v in _to_u8(st.background))
        given = p.get("cameras") or {}
        std_ortho = [s for s in specs if s["projection"] == "orthographic" and not s["name"].startswith("detail_")]
        shared = None
        if p["consistent_scale"]:
            fixed = [given[s["name"]]["ortho_scale"] for s in std_ortho
                     if s["name"] in given and given[s["name"]].get("ortho_scale")]
            # reused cameras (before/after) dictate the scale; otherwise fit the largest extent of all ortho views
            shared = max(fixed) if fixed else max(_camera_for(st, s, 1.0)["ortho_scale"] for s in std_ortho)
        for i, s in enumerate(specs):
            ctx.check_cancel()
            ctx.progress(i / len(specs), s["name"])
            if s["name"] in given:
                s["camera"] = given[s["name"]]
            cam = _camera_for(st, s, 1.0)
            if shared is not None and s in std_ortho and "camera" not in s:
                cam["ortho_scale"] = round(shared, 6)
                cam["pixel_world"] = round(shared, 9)
            if s.get("dual"):                # front-right + rear-left halves in one cell
                half, eng = cell // 2, ("auto" if p["engine"] == "workbench" else p["engine"])
                rear = _camera_for(st, {**s, "view": "three_quarter_rear", "camera": None}, 1.0)
                rgb = np.empty((cell, cell, 3), np.float32)
                rgb[:] = st.background
                alpha = np.zeros((cell, cell), np.float32)
                y0 = (cell - half) // 2
                for x0, c2 in ((0, cam), (cell - half, rear)):
                    a_rgb, a_al = st.render(s["shading"], c2, half, half, eng, p["wire_px"])
                    rgb[y0:y0 + half, x0:x0 + half], alpha[y0:y0 + half, x0:x0 + half] = a_rgb, a_al
                backface = backface_fraction(rgb, alpha)
                if backface > 0.002:
                    ctx.warn(f"{backface * 100:.1f}% of the visible surface in the NORMALS/BACKFACE cell is back-facing "
                             "(red): flipped normals, or an open/single-sided surface seen from behind")
            else:
                rgb, alpha = st.render(s["shading"], cam, cell, cell, p["engine"], p["wire_px"])
            u8 = _to_u8(rgb)
            path = os.path.join(out, f"{s['name']}.png")
            write_png(path, u8)
            ctx.artifact(path)
            views[s["name"]], cameras[s["name"]] = path, cam
            metrics[s["name"]] = _mask_stats(alpha)["coverage"]
            label = _LABELS.get(s["name"], s["name"].upper().replace("_", " "))
            if s["shading"] == "uv_checker" and st.uv_missing():
                label = "UV CHECKER (AUTO UV - OBJECT HAS NONE)" if s["name"] == "uv_checker" else label + " (AUTO UV)"
            cells.append((label, u8))
            if s["name"] in before:
                b = _to_u8(read_image(before[s["name"]])[..., :3])
                cells.append(("BEFORE " + s["name"].upper().replace("_", " "), _fit_into(b, cell, cell, bgc)))
        for name, f in before.items():
            if name not in views:
                b = _to_u8(read_image(f)[..., :3])
                cells.append(("BEFORE " + name.upper().replace("_", " "), _fit_into(b, cell, cell, bgc)))
        auto_uv = st.uv_missing()
        if auto_uv:
            ctx.warn(f"no UV layer on: {auto_uv}; the UV checker cell shows a temporary box-projection AUTO UV on the "
                     "render copy only (the objects themselves still have no UVs)")
        engine, fallbacks, tris = st.engine, st.fallbacks, st.tris
        bounds = {"min": [round(float(v), 6) for v in st.bmin], "max": [round(float(v), 6) for v in st.bmax]}
    title = p.get("title") or (", ".join(o.name for o in objs[:3]) + (" ..." if len(objs) > 3 else ""))
    dims = [bounds["max"][i] - bounds["min"][i] for i in range(3)]
    title = f"{title}  {tris} TRIS  {dims[0]:.3f} X {dims[1]:.3f} X {dims[2]:.3f} M  {engine.replace('BLENDER_', '')}"
    sheet, legend = compose_sheet(cells, cols, cell, title)
    sheet_path = os.path.join(out, p["name"] + ".png")
    size = write_png(sheet_path, sheet)
    downscaled = False
    while size > 4_000_000 and sheet.shape[1] > 512:   # keep the MCP image payload reasonable
        hh, ww = sheet.shape[0] // 2 * 2, sheet.shape[1] // 2 * 2
        sheet = sheet[:hh, :ww].reshape(hh // 2, 2, ww // 2, 2, 3).mean(axis=(1, 3)).astype(np.uint8)
        size = write_png(sheet_path, sheet)
        downscaled = True
        legend = {k: {**v, "rect": [x // 2 for x in v["rect"]]} for k, v in legend.items()}
    if downscaled:
        ctx.warn("contact sheet was downscaled to stay under 4 MB")
    for f in fallbacks:
        ctx.warn(f"engine {f['engine']} failed: {f['reason']}")
    ctx.artifact(sheet_path)
    return {"images": [sheet_path], "sheet": sheet_path, "path": sheet_path, "views": views, "cameras": cameras, "camera": cameras["three_quarter"],
            "legend": legend, "engine": engine, "engine_fallbacks": fallbacks, "bounds": bounds, "auto_uv": auto_uv,
            "output_dir": out, "crops": crops, "objects": [o.name for o in objs], "excluded_auxiliary": skipped_aux,
            "ortho_scale": round(shared, 6) if shared is not None else None,
            "grid": {"cols": cols, "rows": (len(cells) + cols - 1) // cols, "cell": cell, "cells": len(cells),
                     "size": [int(sheet.shape[1]), int(sheet.shape[0])]},
            "metrics": {"coverage": metrics, "png_bytes": size, "triangles": tris, "backface_fraction": backface}}


# ----------------------------------------------------------------------------- reference comparison


def _reference_mask(px: np.ndarray, mode: str, threshold: float) -> tuple[np.ndarray, str]:
    a = px[..., 3]
    if mode == "alpha" or (mode == "auto" and float(a.min()) < 0.5 < float(a.max())):
        return a > 0.5, "alpha"
    rgb = px[..., :3]
    k = max(2, min(px.shape[0], px.shape[1]) // 32)
    corners = np.concatenate([rgb[:k, :k].reshape(-1, 3), rgb[:k, -k:].reshape(-1, 3),
                              rgb[-k:, :k].reshape(-1, 3), rgb[-k:, -k:].reshape(-1, 3)])
    bg = np.median(corners, axis=0)
    return np.abs(rgb - bg[None, None, :]).max(axis=2) > threshold, "background_difference"


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    u = np.logical_or(a, b).sum()
    return float(np.logical_and(a, b).sum() / u) if u else 0.0


def _bbox(m: np.ndarray):
    ys, xs = np.where(m)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _normalized(m: np.ndarray, n: int = 256) -> np.ndarray:
    """Crop mask to its bbox and paste centred, uniformly scaled, into an n x n canvas."""
    x0, y0, x1, y1 = _bbox(m)
    crop = m[y0:y1, x0:x1]
    s = n / max(crop.shape)
    w, h = max(1, int(round(crop.shape[1] * s))), max(1, int(round(crop.shape[0] * s)))
    r = _resize_nearest(crop, w, h)
    out = np.zeros((n, n), bool)
    oy, ox = (n - h) // 2, (n - w) // 2
    out[oy:oy + h, ox:ox + w] = r
    return out


def _edges(m: np.ndarray) -> np.ndarray:
    e = np.zeros_like(m)
    e[1:, :] |= m[1:, :] != m[:-1, :]
    e[:, 1:] |= m[:, 1:] != m[:, :-1]
    return e


@operation(name="render.compare_reference", category="render", mutates=False,
           summary="Render the same view at a reference image's aspect, compute silhouette IoU and write an overlay PNG.",
           params={**_COMMON, **_VIEW_PROPS,
                   "reference": {"type": "string", "minLength": 1, "maxLength": 400,
                                 "description": "Reference image path (PNG/JPG) inside allowed roots."},
                   "shading": {"type": "string", "enum": SHADINGS, "default": "clay"},
                   "resolution": {"type": "integer", "minimum": 64, "maximum": 2048, "default": 768,
                                  "description": "Longest side of the comparison image."},
                   "mask_mode": {"type": "string", "enum": ["auto", "alpha", "background"], "default": "auto",
                                 "description": "Reference silhouette: alpha channel, or difference from the corner "
                                                "background colour (auto picks alpha when it varies)."},
                   "threshold": {"type": "number", "minimum": 0.005, "maximum": 0.9, "default": 0.08,
                                 "description": "Background-difference threshold (0..1)."},
                   "path": {"type": "string", "maxLength": 400,
                            "description": "Overlay PNG output path (default: a fresh folder renders/compare_<run id>/). "
                                           "Existing files are not overwritten unless overwrite=true."},
                   "overwrite": {"type": "boolean", "default": False},
                   "asset_dir": {"type": "string", "maxLength": 400}},
           required=["reference"], side_effects="writes overlay and render PNGs; scene is not modified",
           limitations="Silhouette comparison only (no pose/camera estimation): iou_raw depends on the reference framing; "
                       "iou_aligned compares bbox-normalised silhouettes (ignores position and uniform scale). "
                       "Background mode needs a fairly uniform reference background.",
           examples=[{"reference": "refs/front.png", "view": "front"}])
def render_compare_reference(ctx, p):
    ref_path = paths.check_output_path(p["reference"], must_exist_parent=False)
    if not ref_path.is_file():
        raise OperationError(f"reference image not found: {ref_path}", "not_found")
    if p.get("path") and not p["path"].lower().endswith(".png"):
        raise OperationError("path must end with .png", "invalid_params")
    skipped_aux = []
    objs = _targets(ctx, p.get("objects"), p["include_auxiliary"], skipped_aux)
    ref = read_image(ref_path)
    rh, rw = ref.shape[:2]
    s = p["resolution"] / max(rw, rh)
    w, h = max(16, int(round(rw * s))), max(16, int(round(rh * s)))
    ref_s = _resize_nearest(ref, w, h)
    ref_mask, mode_used = _reference_mask(ref_s, p["mask_mode"], p["threshold"])
    if not ref_mask.any() or ref_mask.all():
        raise OperationError("could not extract a silhouette from the reference (mask empty or full); "
                             "try mask_mode/threshold", "reference_mask_failed", {"mask_mode": mode_used})
    overlay_path = str(paths.check_output_path(p["path"])) if p.get("path") else None
    if overlay_path:
        for f in (overlay_path, os.path.splitext(overlay_path)[0] + "_render.png"):
            if os.path.exists(f) and not p["overwrite"]:
                raise OperationError(f"'{f}' already exists; choose another path or pass overwrite=true", "file_exists")
    out = os.path.dirname(overlay_path) if overlay_path else _out_dir(p, "compare")
    overlay_path = overlay_path or os.path.join(out, "compare_overlay.png")
    with _Stage(ctx, objs, p["background"], p["samples"]) as st:
        spec = dict(p)
        if p.get("target") and not p.get("camera"):
            _apply_target(st, spec, p["target"])
        cam = _camera_for(st, spec, w / h)
        rgb, alpha = st.render(p["shading"], cam, w, h, p["engine"], p["wire_px"])
        engine, fallbacks = st.engine, st.fallbacks
    mask = alpha > 0.5
    if not mask.any():
        raise OperationError("render silhouette is empty", "render_failed")
    render_path = os.path.splitext(overlay_path)[0] + "_render.png"
    write_png(render_path, _to_u8(rgb))
    blend = 0.5 * rgb + 0.5 * (ref_s[..., :3] * ref_s[..., 3:4] + st.background[None, None, :] * (1 - ref_s[..., 3:4]))
    only_r, only_ref = mask & ~ref_mask, ref_mask & ~mask
    blend[only_r] = blend[only_r] * 0.45 + np.array([0.95, 0.15, 0.1], np.float32) * 0.55     # render only: red
    blend[only_ref] = blend[only_ref] * 0.45 + np.array([0.1, 0.3, 0.95], np.float32) * 0.55  # reference only: blue
    blend[_edges(mask)] = (1.0, 0.9, 0.0)
    blend[_edges(ref_mask)] = (0.0, 0.9, 0.9)
    write_png(overlay_path, _to_u8(blend))
    bx, bref = _bbox(mask), _bbox(ref_mask)
    ar = lambda b: (b[2] - b[0]) / max(1, b[3] - b[1])  # noqa: E731
    cen = lambda m: [float(v) for v in np.argwhere(m).mean(0)[::-1]]  # noqa: E731
    cr, cf = cen(mask), cen(ref_mask)
    for f in fallbacks:
        ctx.warn(f"engine {f['engine']} failed: {f['reason']}")
    ctx.artifact(overlay_path)
    ctx.artifact(render_path)
    return {"images": [overlay_path], "path": overlay_path, "render": render_path, "camera": cam, "engine": engine,
            "legend": {"red": "render only", "blue": "reference only", "yellow": "render outline",
                       "cyan": "reference outline"},
            "metrics": {"iou_raw": round(_iou(mask, ref_mask), 5),
                        "iou_aligned": round(_iou(_normalized(mask), _normalized(ref_mask)), 5),
                        "render_coverage": round(float(mask.mean()), 5),
                        "reference_coverage": round(float(ref_mask.mean()), 5),
                        "render_bbox_aspect": round(ar(bx), 4), "reference_bbox_aspect": round(ar(bref), 4),
                        "centroid_offset_px": [round(cr[0] - cf[0], 2), round(cr[1] - cf[1], 2)],
                        "reference_mask_mode": mode_used, "resolution": [w, h]}}


# ----------------------------------------------------------------------------- whole-scene snapshot

_FP_KINDS = ("objects", "meshes", "curves", "cameras", "lights", "materials", "images", "worlds", "scenes",
             "collections", "actions", "node_groups")


def scene_fingerprint() -> dict:
    """State that a read-only render must leave identical: every object's transform, visibility, selection,
    data link and custom-property keys; active object, scene camera/world/frame, render settings, datablock counts."""
    sc = bpy.context.scene
    vl = bpy.context.view_layer
    objs = {}
    for o in bpy.data.objects:
        try:
            sel = o.select_get(view_layer=vl)
        except RuntimeError:        # not in this view layer
            sel = None
        objs[o.name] = (tuple(round(v, 7) for row in o.matrix_world for v in row), tuple(o.location),
                        tuple(o.scale), sel, o.hide_render, o.hide_viewport, o.hide_select,
                        o.data.name if o.data else None, o.parent.name if o.parent else None,
                        tuple(sorted(o.keys())), tuple(c.name for c in o.users_collection))
    r = sc.render
    return {"objects": objs, "active": vl.objects.active.name if vl.objects.active else None,
            "scene": sc.name, "camera": sc.camera.name if sc.camera else None,
            "world": sc.world.name if sc.world else None, "frame": (sc.frame_current, sc.frame_subframe),
            "render": (r.engine, r.resolution_x, r.resolution_y, r.resolution_percentage, r.filepath,
                       r.film_transparent, r.image_settings.file_format),
            "counts": {k: len(getattr(bpy.data, k)) for k in _FP_KINDS},
            "window_scene": bpy.context.window.scene.name if bpy.context.window else None}


def fingerprint_diff(a: dict, b: dict) -> list[str]:
    out = [k for k in a if k != "objects" and a[k] != b[k]]
    names = set(a["objects"]) | set(b["objects"])
    out += [f"object:{n}" for n in sorted(names) if a["objects"].get(n) != b["objects"].get(n)]
    return out


def _camera_from_object(ctx, cam_obj, aspect: float, center) -> dict:
    """Camera description (see compute_camera) equal to an existing camera object; the object is only read."""
    d = cam_obj.data
    if d.type == "PANO":
        raise OperationError(f"camera '{cam_obj.name}' is panoramic: not supported by the preview", "unsupported_camera")
    loc, rot, _scale = cam_obj.matrix_world.decompose()
    mw = Matrix.LocRotScale(loc, rot, None)
    horizontal = d.sensor_fit == "HORIZONTAL" or (d.sensor_fit == "AUTO" and aspect >= 1.0)
    cam = {"matrix_world": [[round(v, 6) for v in row] for row in mw], "aspect": round(aspect, 6),
           "clip_start": d.clip_start, "clip_end": d.clip_end, "source_camera": cam_obj.name}
    if d.type == "ORTHO":
        scale = d.ortho_scale if horizontal else d.ortho_scale * aspect
        cam.update(projection="orthographic", ortho_scale=round(scale, 6), pixel_world=round(scale, 9),
                   sensor_width=36.0)
    else:
        sensor = d.sensor_height if d.sensor_fit == "VERTICAL" else d.sensor_width
        sw = sensor if horizontal else sensor * aspect      # equivalent horizontal-fit sensor width
        dist = (Vector(loc) - Vector(center)).length
        cam.update(projection="perspective", lens=round(d.lens, 6), sensor_width=round(sw, 6),
                   pixel_world=round(dist * sw / d.lens, 9))
    if abs(d.shift_x) > 1e-9 or abs(d.shift_y) > 1e-9:
        ctx.warn(f"camera '{cam_obj.name}' has lens shift, which the preview ignores")
    return cam


@operation(name="render.snapshot", category="render", mutates=False,
           summary="Read-only preview PNG of the WHOLE scene (all visible geometry, including user objects outside the "
                   "MESHFORGE collection), auto-framed or through a named camera.",
           params={"camera": {"type": "string", "minLength": 1, "maxLength": 128,
                              "description": "Name of a camera object to look through (any camera, only read). "
                                             "Without it the camera auto-frames all visible objects."},
                   "use_scene_camera": {"type": "boolean", "default": False,
                                        "description": "Look through the scene's active camera (error when none)."},
                   "view": _VIEW_PROPS["view"], "azimuth": _VIEW_PROPS["azimuth"], "elevation": _VIEW_PROPS["elevation"],
                   "projection": {"type": "string", "enum": ["orthographic", "perspective"], "default": "perspective"},
                   "lens": _VIEW_PROPS["lens"], "margin": _VIEW_PROPS["margin"],
                   "shading": {"type": "string", "enum": ["material", "clay"], "default": "material"},
                   "include_hidden": {"type": "boolean", "default": False,
                                      "description": "Also render objects hidden in the viewport / disabled for render."},
                   "resolution": {"type": "integer", "minimum": 64, "maximum": 2048, "default": 1024,
                                  "description": "Image width in pixels."},
                   "aspect": {"type": "number", "minimum": 0.25, "maximum": 4.0,
                              "description": "width / height. Default: 1.0 when auto-framing, the scene's render "
                                             "aspect when looking through a camera."},
                   "engine": _COMMON["engine"], "samples": _COMMON["samples"], "background": _COMMON["background"],
                   "path": {"type": "string", "maxLength": 400,
                            "description": "Explicit output PNG (inside allowed roots; not overwritten unless "
                                           "overwrite=true). Default: outputs/renders/snapshot_<run id>/snapshot.png."},
                   "overwrite": {"type": "boolean", "default": False}},
           side_effects="writes one PNG; the scene is not modified (copies of the evaluated meshes are rendered in a "
                        "temporary scene with a temporary camera, lights and world, all removed afterwards; the "
                        "scene state is fingerprinted before and after and the operation fails if it differs)",
           limitations="A neutral preview, not the user's final render: the user's lights, world, render settings and "
                       "compositor are not used (temporary three-sun rig + grey world). Geometry = evaluated mesh / "
                       "curve / surface / text / metaball objects of the current view layer; collection instances, "
                       "particles, hair, volumes, grease pencil and image empties are not drawn (instancers are listed "
                       "in 'not_rendered'). Camera lens shift, panoramic cameras and depth of field are not "
                       "reproduced. Height is limited to 2048 px.",
           examples=[{}, {"camera": "Camera", "resolution": 1280}, {"view": "top", "projection": "orthographic"}])
def render_snapshot(ctx, p):
    sc = bpy.context.scene
    vl = bpy.context.view_layer
    before = scene_fingerprint()
    cam_obj = None
    if p.get("camera"):
        cam_obj = bpy.data.objects.get(p["camera"])
        if cam_obj is None:
            raise OperationError(f"camera '{p['camera']}' not found", "not_found",
                                 {"cameras": [o.name for o in bpy.data.objects if o.type == "CAMERA"][:32]})
        if cam_obj.type != "CAMERA":
            raise OperationError(f"'{cam_obj.name}' is {cam_obj.type}, expected CAMERA", "wrong_type")
    elif p["use_scene_camera"]:
        cam_obj = sc.camera
        if cam_obj is None or cam_obj.type != "CAMERA":
            raise OperationError("the scene has no active camera", "not_found")
    objs, not_rendered = [], []
    for o in vl.objects:
        if o.name.startswith(TMP_PREFIX):
            continue
        shown = p["include_hidden"] or (o.visible_get(view_layer=vl) and not o.hide_render)
        if not shown:
            continue
        if o.type in _CONVERTIBLE:
            objs.append(o)
        elif o.instance_type != "NONE" or o.type in ("VOLUME", "POINTCLOUD", "CURVES", "GREASEPENCIL", "GPENCIL"):
            not_rendered.append(o.name)
    if not objs:
        raise OperationError("nothing to render: the scene has no visible geometry objects", "nothing_to_render")
    w = p["resolution"]
    aspect = p.get("aspect") or (sc.render.resolution_x * sc.render.pixel_aspect_x
                                 / max(1.0, sc.render.resolution_y * sc.render.pixel_aspect_y) if cam_obj else 1.0)
    aspect = min(4.0, max(0.25, aspect))
    h = max(16, int(round(w / aspect)))
    if h > 2048:
        raise OperationError("resulting height exceeds 2048 px (lower resolution or raise aspect)", "invalid_params")
    if p.get("path"):
        if not p["path"].lower().endswith(".png"):
            raise OperationError("path must end with .png", "invalid_params")
        path = str(paths.check_output_path(p["path"]))
        if os.path.exists(path) and not p["overwrite"]:
            raise OperationError(f"'{path}' already exists; choose another path or pass overwrite=true", "file_exists")
    else:
        path = os.path.join(_out_dir({}, "snapshot"), "snapshot.png")
    if not_rendered:
        ctx.warn(f"{len(not_rendered)} instancer/volume/curves objects are not drawn in the preview: {not_rendered[:8]}")
    try:
        with _Stage(ctx, objs, p["background"], p["samples"]) as st:
            if cam_obj is not None:
                cam = _camera_from_object(ctx, cam_obj, w / h, (st.bmin + st.bmax) / 2)
            else:
                cam = _camera_for(st, {k: p[k] for k in ("view", "azimuth", "elevation", "projection", "lens", "margin")
                                       if k in p}, w / h)
            rgb, alpha = st.render(p["shading"], cam, w, h, p["engine"])
            size = write_png(path, _to_u8(rgb))
            engine, fallbacks, tris = st.engine, st.fallbacks, st.tris
            bounds = {"min": [round(float(v), 6) for v in st.bmin], "max": [round(float(v), 6) for v in st.bmax]}
    finally:
        changed = fingerprint_diff(before, scene_fingerprint())
    if changed:
        raise OperationError(f"scene state changed during the read-only snapshot: {changed[:10]}", "scene_modified",
                             {"changed": changed[:100], "image": path})
    for f in fallbacks:
        ctx.warn(f"engine {f['engine']} failed: {f['reason']}")
    ctx.artifact(path)
    managed = [o.name for o in objs if ids.is_managed(o)]
    return {"images": [path], "path": path, "camera": cam, "camera_source": cam_obj.name if cam_obj else "auto",
            "engine": engine, "engine_fallbacks": fallbacks, "shading": p["shading"], "bounds": bounds,
            "output_dir": os.path.dirname(path), "objects": [o.name for o in objs][:500],
            "object_count": len(objs), "managed_count": len(managed), "user_count": len(objs) - len(managed),
            "not_rendered": not_rendered[:100], "scene_unchanged": True,
            "metrics": {**_mask_stats(alpha), "resolution": [w, h], "png_bytes": size, "triangles": tris}}
