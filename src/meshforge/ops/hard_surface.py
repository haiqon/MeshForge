# SPDX-License-Identifier: GPL-3.0-or-later
"""Hard-surface operations: functional, parametric detail placed on real surfaces.

Surface edits (panel lines, recess, vent, support loops, armor plate) work on a face
*region* of a managed mesh. Mechanical builders (fastener, gear, hinge, ball joint, piston,
cable, housing, mount socket) create new objects from real cross-sections and dimensions.
No random greebles: every op is deterministic and reports measured metrics.

REGION spec (object-local space), criteria are intersected:
  {"faces": [indices]} | {"normal": [x,y,z], "angle": tol_rad} | {"box_min": [..], "box_max": [..]}
  | {"attribute": "bool face attribute name"} (e.g. written by geometry.store_selection)
"""
from __future__ import annotations

import contextlib
import math

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

from ..core import ids
from ..core.registry import OperationError, operation
from ..core.schema import NAME, OBJ_REF, VEC3
from . import _profiles as P

PLACE = {"location": dict(VEC3, default=[0, 0, 0]),
         "rotation": dict(VEC3, default=[0, 0, 0], description="XYZ euler, radians")}
REGION = {"type": "object", "additionalProperties": False,
          "description": "Face region (object space), criteria intersected: faces=[indices], normal+angle, "
                         "box_min/box_max (face centers), attribute (bool face attribute).",
          "properties": {"faces": {"type": "array", "items": {"type": "integer", "minimum": 0}, "minItems": 1},
                         "normal": dict(VEC3, description="Direction (object space) the face normals are "
                                                          "compared with."),
                         "angle": {"type": "number", "minimum": 0, "maximum": math.pi, "default": 0.1,
                                   "description": "Max angle between a face normal and 'normal', in RADIANS "
                                                  "(0..pi; default 0.1 rad = 5.73 deg; 10 deg = 0.1745)."},
                         "box_min": VEC3, "box_max": VEC3,
                         "attribute": {"type": "string", "minLength": 1, "maxLength": 64}}}
SEGMENTS = {"type": "integer", "minimum": 6, "maximum": 256, "default": 32, "description": "radial segments"}


# ----------------------------------------------------------------------------- shared helpers
def _place(obj, p):
    obj.location = p.get("location", (0, 0, 0))
    obj.rotation_euler = p.get("rotation", (0, 0, 0))


def _new(ctx, name, geo: P.Geo, opname, p, parent=None, sharp=P.DEFAULT_SHARP):
    me = P.build_mesh(name, geo.verts, geo.faces, sharp)
    obj = ctx.new_object(name, me)
    P.stamp(obj, opname, p, ctx.seed)
    if parent is not None:
        obj.parent = parent
    return obj


def _solid_metrics(obj, what="part") -> dict:
    m = P.mesh_metrics(obj.data)
    if not m["manifold"] or m["inconsistent_normal_edges"] or m["zero_area_faces"]:
        raise OperationError(f"generated {what} '{obj.name}' is not a clean closed solid; check parameters",
                             "invalid_geometry", m)
    return m


def _lift(pts2d, z):
    return [Vector((x, y, z)) for x, y in pts2d]


def _loft_solid(geo: P.Geo, rings, closed_loop=False, cap_start="ngon", cap_end="ngon", matrix=None):
    v, f = P.rings_to_mesh(rings, closed_loop, cap_start, cap_end)
    geo.add_solid(v, f, matrix)


def _tube(geo: P.Geo, outer2d, inner2d, z0, z1, matrix=None):
    """Annular solid between two matched 2D rings."""
    _loft_solid(geo, [_lift(outer2d, z0), _lift(outer2d, z1), _lift(inner2d, z1), _lift(inner2d, z0)],
                closed_loop=True, matrix=matrix)


def _revolve_solid(geo: P.Geo, profile, segments, matrix=None, closed_profile=False):
    v, f, _ = P.revolve_data(profile, segments, closed_profile=closed_profile)
    geo.add_solid(v, f, matrix)


@contextlib.contextmanager
def _edit(ctx, ref):
    """bmesh edit session on a managed mesh; writes back and bumps the revision on success."""
    obj = ctx.resolve(ref, expect_type="MESH", managed=True)
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bm.verts.ensure_lookup_table(); bm.edges.ensure_lookup_table(); bm.faces.ensure_lookup_table()
        bm.normal_update()
        P.track_edges(bm)
        yield obj, bm
        P.finish_edit_shading(bm)
        bm.to_mesh(obj.data)
    finally:
        bm.free()
    P.refresh_normals(obj.data)
    obj.data.update()
    ids.bump(obj)


def _region_faces(bm, region: dict) -> list:
    bm.faces.ensure_lookup_table()
    keys = [k for k in ("faces", "normal", "box_min", "attribute") if k in region]
    if not keys:
        raise OperationError("region needs at least one of: faces, normal, box_min/box_max, attribute",
                             "invalid_params")
    if ("box_min" in region) != ("box_max" in region):
        raise OperationError("region box needs both box_min and box_max", "invalid_params")
    faces = list(bm.faces)
    if "faces" in region:
        idx = sorted(set(region["faces"]))
        if idx[-1] >= len(bm.faces):
            raise OperationError(f"region face index {idx[-1]} out of range ({len(bm.faces)} faces)", "bad_region")
        faces = [bm.faces[i] for i in idx]
    if "attribute" in region:
        lay = bm.faces.layers.bool.get(region["attribute"])
        if lay is None:
            raise OperationError(f"no boolean face attribute '{region['attribute']}'", "bad_region")
        faces = [f for f in faces if f[lay]]
    if "normal" in region:
        n = Vector(region["normal"])
        if n.length < 1e-9:
            raise OperationError("region normal must be non-zero", "invalid_params")
        n.normalize()
        tol = region.get("angle", 0.1)
        faces = [f for f in faces if f.normal.length > 0 and f.normal.angle(n) <= tol]
    if "box_min" in region:
        lo, hi = region["box_min"], region["box_max"]
        faces = [f for f in faces
                 if all(lo[i] - 1e-9 <= f.calc_center_median()[i] <= hi[i] + 1e-9 for i in range(3))]
    if not faces:
        raise OperationError("region selects no faces", "bad_region")
    return faces


def _check_edit(bm, what: str):
    zero = sum(1 for f in bm.faces if f.calc_area() < 1e-12)
    if zero:
        raise OperationError(f"{what} produced {zero} zero-area faces: sizes too large for the region",
                             "invalid_geometry")


def _inset(bm, faces, thickness, depth=0.0, what="inset"):
    """inset_region that refuses to collapse/invert the region (edge directions must survive)."""
    before = [[(lp.link_loop_next.vert.co - lp.vert.co) for lp in f.loops] for f in faces]
    ring = bmesh.ops.inset_region(bm, faces=faces, thickness=thickness, depth=depth, use_boundary=True,
                                  use_even_offset=True)["faces"]
    for f, vecs in zip(faces, before):
        for lp, d0 in zip(f.loops, vecs):
            d1 = lp.link_loop_next.vert.co - lp.vert.co
            if d1.dot(d0) <= 1e-9 * d0.length_squared:
                raise OperationError(f"{what} of {thickness:g} is too large for the region (faces collapse or "
                                     "invert)", "invalid_geometry")
    return ring


def _closed_volume(bm):
    if bm.faces and all(len(e.link_faces) == 2 and e.is_contiguous for e in bm.edges):
        return bm.calc_volume(signed=True)
    return None


def _edit_metrics(bm, vol_before) -> dict:
    m = P.bm_metrics(bm)
    if vol_before is not None:
        m["volume_before"] = round(vol_before, 9)
        if "volume" in m:
            m["volume_delta"] = round(m["volume"] - vol_before, 9)
    return m


# ----------------------------------------------------------------------------- panel lines / recess
@operation(name="hard.panel_lines", category="hard_surface", side_effects="modifies mesh",
           summary="Cut a panel seam: a shallow trapezoid groove along the boundary loop of a face region, or a "
                   "V-groove along the intersection with a plane.",
           params={"object": OBJ_REF, "region": REGION,
                   "mode": {"type": "string", "enum": ["loop", "plane"], "default": "loop"},
                   "width": {"type": "number", "exclusiveMinimum": 0, "default": 0.004, "description": "groove width at the surface"},
                   "depth": {"type": "number", "exclusiveMinimum": 0, "default": 0.002},
                   "inset": {"type": "number", "minimum": 0, "default": 0.0,
                             "description": "loop mode: distance of the seam from the region border"},
                   "bottom_ratio": {"type": "number", "minimum": 0.1, "maximum": 0.95, "default": 0.4,
                                    "description": "loop mode: groove floor width / top width"},
                   "plane_point": VEC3, "plane_normal": VEC3},
           required=["object"],
           limitations="Loop mode needs a region with a boundary (not the whole closed surface); inset+width must "
                       "be smaller than the region's narrowest part (zero-area results are rejected). Plane mode "
                       "bisects the region (or whole mesh) and bevels the cut; groove ends taper where the cut "
                       "stops inside the mesh. No UV correction.",
           examples=[{"object": "Hull", "region": {"normal": [0, 0, 1]}, "width": 0.004, "depth": 0.002, "inset": 0.02},
                     {"object": "Hull", "mode": "plane", "plane_point": [0, 0, 0], "plane_normal": [1, 0, 0]}])
def panel_lines(ctx, p):
    with _edit(ctx, p["object"]) as (obj, bm):
        vol0 = _closed_volume(bm)
        if p["mode"] == "loop":
            if "region" not in p:
                raise OperationError("loop mode requires 'region'", "invalid_params")
            faces = _region_faces(bm, p["region"])
            loops = P.boundary_loops_of_faces(faces)
            if not loops:
                raise OperationError("region has no boundary (covers a whole closed surface)", "bad_region")
            length = sum((lp[i].co - lp[(i + 1) % len(lp)].co).length for lp in loops for i in range(len(lp)))
            if p["inset"] > 0:
                _inset(bm, faces, p["inset"], what="inset")
            ring = _inset(bm, faces, p["width"], what="groove width")
            slope = p["width"] * (1.0 - p["bottom_ratio"]) / 2.0
            walls = bmesh.ops.inset_region(bm, faces=ring, thickness=slope, depth=-p["depth"], use_boundary=True,
                                           use_even_offset=True)["faces"]
            extra = {"seam_loops": len(loops), "seam_length": round(length, 6), "groove_faces": len(ring) + len(walls)}
        else:
            if "plane_point" not in p or "plane_normal" not in p:
                raise OperationError("plane mode requires plane_point and plane_normal", "invalid_params")
            co, no = Vector(p["plane_point"]), Vector(p["plane_normal"])
            if no.length < 1e-9:
                raise OperationError("plane_normal must be non-zero", "invalid_params")
            no.normalize()
            if "region" in p:
                fs = _region_faces(bm, p["region"])
                geom = list({v for f in fs for v in f.verts}) + list({e for f in fs for e in f.edges}) + fs
            else:
                geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
            r = bmesh.ops.bisect_plane(bm, geom=geom, dist=1e-7, plane_co=co, plane_no=no)
            cut = [g for g in r["geom_cut"] if isinstance(g, bmesh.types.BMEdge)]
            if not cut:
                raise OperationError("plane does not intersect the selected faces", "bad_region")
            length = sum(e.calc_length() for e in cut)
            rb = bmesh.ops.bevel(bm, geom=cut, offset=p["width"] / 2.0, offset_type="OFFSET", segments=2,
                                 profile=0.5, affect="EDGES", clamp_overlap=True)
            bm.normal_update()
            center = [v for v in rb["verts"] if abs((v.co - co).dot(no)) < p["width"] * 0.2]
            if not center:
                raise OperationError("bevel produced no groove center line", "invalid_geometry")
            for v, n in [(v, v.normal.copy()) for v in center]:
                v.co -= n * p["depth"]
            extra = {"seam_length": round(length, 6), "groove_center_vertices": len(center),
                     "groove_faces": len(rb["faces"])}
        _check_edit(bm, "panel line")
        m = _edit_metrics(bm, vol0)
    m.update(extra)
    return {"objects": [ctx.describe(obj)], "metrics": m}


@operation(name="hard.recess", category="hard_surface", side_effects="modifies mesh",
           summary="Recess a face region: inset by a margin, then push the inner faces inward with a vertical or "
                   "chamfered (sloped) wall.",
           params={"object": OBJ_REF, "region": REGION,
                   "margin": {"type": "number", "minimum": 0, "default": 0.01, "description": "border left around the recess"},
                   "depth": {"type": "number", "exclusiveMinimum": 0, "default": 0.005},
                   "wall_chamfer": {"type": "number", "minimum": 0, "default": 0.0,
                                    "description": "horizontal run of the sloped wall (0 = vertical wall)"}},
           required=["object", "region"],
           limitations="Depth follows vertex normals (even offset); on curved regions the floor is an offset "
                       "surface. No collision test against the opposite side of thin walls. Region islands too "
                       "small for margin + wall_chamfer (e.g. vent slot / groove walls on another face that a "
                       "normal filter also catches) are skipped with a warning (metrics.islands_skipped); it "
                       "fails only when no island survives.",
           examples=[{"object": "Body", "region": {"normal": [0, 0, 1]}, "margin": 0.02, "depth": 0.01, "wall_chamfer": 0.004}])
def recess(ctx, p):
    with _edit(ctx, p["object"]) as (obj, bm):
        vol0 = _closed_volume(bm)
        faces = _region_faces(bm, p["region"])
        if not P.boundary_loops_of_faces(faces):
            raise OperationError("region has no boundary (covers a whole closed surface)", "bad_region")
        # a normal/box filter also catches unrelated small faces that happen to match (slot walls of a vent cut
        # into another face, groove walls): they cannot hold the margin and must not fail the whole recess
        islands = _face_islands(faces)
        need = p["margin"] + p["wall_chamfer"]
        kept = [isl for isl in islands if _margin_survives(isl, need)] if len(islands) > 1 else islands
        skipped = len(islands) - len(kept)
        if not kept:
            raise OperationError(f"margin of {p['margin']:g} (+ wall_chamfer {p['wall_chamfer']:g}) is too large "
                                 f"for the region: nothing left of {len(islands)} island(s)", "invalid_geometry")
        if skipped:
            ctx.warn(f"recess: {skipped} of {len(islands)} region island(s) are smaller than margin + wall_chamfer "
                     f"and were skipped (typically walls of an earlier vent/recess/groove caught by the region "
                     f"filter); recessed {len(kept)} island(s). Narrow the region (box_min/box_max or faces) to "
                     "silence this")
        faces = [f for isl in kept for f in isl]
        normals = [f.normal.copy() for f in faces]
        if p["margin"] > 0:
            _inset(bm, faces, p["margin"], what="margin")
        walls = _inset(bm, faces, p["wall_chamfer"], -p["depth"], what="wall_chamfer")
        bm.normal_update()
        _check_edit(bm, "recess")
        if any(f.normal.dot(n) <= 0 for f, n in zip(faces, normals)):
            raise OperationError("recess inverted the floor: margin/wall_chamfer too large for the region",
                                 "invalid_geometry")
        area = sum(f.calc_area() for f in faces)
        m = _edit_metrics(bm, vol0)
    m.update({"floor_faces": len(faces), "wall_faces": len(walls), "floor_area": round(area, 9),
              "region_islands": len(islands), "islands_skipped": skipped})
    return {"objects": [ctx.describe(obj)], "metrics": m}


# ----------------------------------------------------------------------------- vent
def _point_in_poly(pt, poly) -> bool:
    x, y = pt
    inside = False
    for i in range(len(poly)):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % len(poly)]
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
            inside = not inside
    return inside


def _seg_dist(pt, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((pt[0] - ax) * dx + (pt[1] - ay) * dy) / L2))
    return math.hypot(pt[0] - ax - t * dx, pt[1] - ay - t * dy)


def vent_bm(bm, faces, p) -> dict:
    """Cut a framed slot array into a planar face region of bm. Returns metrics."""
    n = sum((f.normal * f.calc_area() for f in faces), Vector((0, 0, 0)))
    if n.length < 1e-12:
        raise OperationError("region has no area", "bad_region")
    n.normalize()
    if any(f.normal.angle(n) > 0.01 for f in faces):
        raise OperationError("vent needs a planar face region (normals differ by more than 0.01 rad)", "bad_region")
    loops = P.boundary_loops_of_faces(faces)
    if len(loops) != 1:
        raise OperationError(f"vent needs a region with exactly one boundary loop (found {len(loops)})", "bad_region")
    loop = loops[0]
    o = loop[0].co.copy()
    if any(abs((v.co - o).dot(n)) > 1e-5 * max(1.0, (v.co - o).length) for f in faces for v in f.verts):
        raise OperationError("vent region is not planar", "bad_region")
    if "direction" in p:
        u = Vector(p["direction"])
        u = u - n * u.dot(n)
        if u.length < 1e-9:
            raise OperationError("direction is parallel to the region normal", "invalid_params")
        dir_src = "given 'direction' projected onto the region plane"
    else:
        u = max(((loop[(i + 1) % len(loop)].co - loop[i].co) for i in range(len(loop))), key=lambda e: e.length)
        dir_src = "default = longest boundary edge of the region"
    u.normalize()
    v = n.cross(u).normalized()
    poly = [((q.co - o).dot(u), (q.co - o).dot(v)) for q in loop]
    us, vs = [q[0] for q in poly], [q[1] for q in poly]
    eu, ev = max(us) - min(us), max(vs) - min(vs)
    u_txt = "[" + ", ".join(f"{x:.4g}" for x in u) + "]"
    # appended to every size error: which way the slots run decides what width/height/count mean
    layout = (f" Slot direction used: {u_txt} ({dir_src}); the region measures {eu:.6g} m along it ('width', slot "
              f"length) and {ev:.6g} m across it ('height', where the {p['count']} slots are stacked)."
              + ("" if "direction" in p else " Pass 'direction' (object space) to run the slots the other way."))
    layout_details = {"slot_direction": [round(x, 9) for x in u], "direction_source": dir_src,
                      "region_extent_along": eu, "region_extent_across": ev}
    if "center" in p:
        c = Vector(p["center"]) - o
        cu, cv = c.dot(u), c.dot(v)
    else:
        cu, cv = (max(us) + min(us)) / 2, (max(vs) + min(vs)) / 2
    W = p.get("width", 0.7 * eu)
    H = p.get("height", 0.7 * ev)
    count = p["count"]
    fr = p.get("frame", 0.1 * min(W, H))
    if "bar" in p:
        bar = p["bar"]
        slot = (H - 2 * fr - (count - 1) * bar) / count
    else:
        slot = (H - 2 * fr) / (count + 0.6 * (count - 1))
        bar = 0.6 * slot
    slot_len = W - 2 * fr
    if slot <= 1e-9 or slot_len <= 1e-9:
        raise OperationError("vent frame/bars leave no room for the slots; reduce frame, bar or count." + layout,
                             "invalid_params", {"slot_height": slot, "slot_length": slot_len, **layout_details})
    depth = p.get("depth", slot)
    taper = p.get("taper", 0.0)
    if 2 * taper >= min(slot, slot_len):
        raise OperationError(f"taper too large for the slot size ({slot_len:.6g} x {slot:.6g} m)." + layout,
                             "invalid_params", {"slot_height": slot, "slot_length": slot_len, **layout_details})
    xs = [-W / 2, -W / 2 + fr, W / 2 - fr, W / 2]
    ys = [-H / 2, -H / 2 + fr]
    for k in range(count):
        ys.append(ys[-1] + slot)
        if k < count - 1:
            ys.append(ys[-1] + bar)
    ys.append(H / 2)
    rows = len(ys) - 1
    for x in (xs[0], xs[-1]):
        for y in (ys[0], ys[-1]):
            q = (cu + x, cv + y)
            if not _point_in_poly(q, poly) or min(_seg_dist(q, poly[i], poly[(i + 1) % len(poly)])
                                                  for i in range(len(poly))) < 1e-6:
                raise OperationError("vent rectangle does not fit strictly inside the region; reduce width/height "
                                     "or move center." + layout, "bad_region",
                                     {"region_extent": [eu, ev], "vent": [W, H], **layout_details})
    ref = faces[0]
    mat, smooth = ref.material_index, ref.smooth
    bedges = []
    region_edges = {e for f in faces for e in f.edges}
    loop_pairs = {(loop[i], loop[(i + 1) % len(loop)]) for i in range(len(loop))}
    boundary_edges = {e for e in region_edges if (e.verts[0], e.verts[1]) in loop_pairs
                      or (e.verts[1], e.verts[0]) in loop_pairs}
    interior = list(region_edges - boundary_edges)
    bmesh.ops.delete(bm, geom=list(faces), context="FACES_ONLY")
    if interior:
        bmesh.ops.delete(bm, geom=interior, context="EDGES")
    for i in range(len(loop)):
        a, b = loop[i], loop[(i + 1) % len(loop)]
        bedges.append(bm.edges.get((a, b)) or bm.edges.new((a, b)))

    def P3(x, y, z=0.0):
        return o + u * (cu + x) + v * (cv + y) - n * z

    G = [[bm.verts.new(P3(x, y)) for x in xs] for y in ys]
    per = [G[0][i] for i in range(4)] + [G[j][3] for j in range(1, rows + 1)] \
        + [G[rows][i] for i in (2, 1, 0)] + [G[j][0] for j in range(rows - 1, 0, -1)]
    pedges = [bm.edges.new((per[i], per[(i + 1) % len(per)])) for i in range(len(per))]
    fill = bmesh.ops.triangle_fill(bm, edges=bedges + pedges, use_beauty=True, normal=n)
    outer = [g for g in fill["geom"] if isinstance(g, bmesh.types.BMFace)]
    if not outer:
        raise OperationError("could not fill the surface around the vent", "invalid_geometry")
    bm.normal_update()
    for f in outer:
        if f.normal.dot(n) < 0:
            f.normal_flip()
        f.material_index, f.smooth = mat, smooth
    bmesh.ops.join_triangles(bm, faces=outer, angle_face_threshold=math.pi, angle_shape_threshold=math.pi)
    frame_faces, floors, made = [], 0, []

    def face(vs_, is_frame=False):
        f = bm.faces.new(vs_)
        f.material_index, f.smooth = mat, smooth
        made.append(f)
        if is_frame:
            frame_faces.append(f)
        return f

    for j in range(rows):
        for i in range(3):
            cell = [G[j][i], G[j][i + 1], G[j + 1][i + 1], G[j + 1][i]]
            is_slot = i == 1 and j % 2 == 1
            if not is_slot:
                face(cell, is_frame=(i != 1 or j == 0 or j == rows - 1))
                continue
            x0, x1, y0, y1 = xs[1] + taper, xs[2] - taper, ys[j] + taper, ys[j + 1] - taper
            low = [bm.verts.new(P3(x, y, depth)) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
            for k in range(4):
                k2 = (k + 1) % 4
                face([cell[k], cell[k2], low[k2], low[k]])
            if not p.get("through", False):
                face(low)
                floors += 1
    fh = p.get("frame_height", 0.0)
    if fh > 0:
        # zero-thickness inset with depth = straight walls along the outer and inner frame borders
        bm.normal_update()
        bmesh.ops.inset_region(bm, faces=frame_faces, thickness=0.0, depth=fh, use_boundary=True,
                               use_even_offset=True)
    bm.normal_update()
    return {"slots": count, "slot_length": round(slot_len, 9), "slot_height": round(slot, 9),
            "bar": round(bar, 9), "frame": round(fr, 9), "depth": round(depth, 9), "floors": floors,
            "vent_width": round(W, 9), "vent_height": round(H, 9),
            "open_area": round(count * slot_len * slot, 9), "through": bool(p.get("through", False)),
            "slot_direction": [round(x, 9) for x in u], "direction_source": dir_src}


@operation(name="hard.vent", category="hard_surface", side_effects="modifies mesh",
           summary="Cut a framed array of rectangular vent slots into a planar face region (recessed wells with "
                   "floors, or open through-slots), optional raised frame.",
           params={"object": OBJ_REF, "region": REGION,
                   "count": {"type": "integer", "minimum": 1, "maximum": 200, "default": 6, "description": "number of slots"},
                   "width": {"type": "number", "exclusiveMinimum": 0, "description": "vent size along the slot direction (default 70% of region)"},
                   "height": {"type": "number", "exclusiveMinimum": 0, "description": "vent size across the slots (default 70% of region)"},
                   "frame": {"type": "number", "exclusiveMinimum": 0, "description": "frame border width (default 10% of the smaller vent side)"},
                   "bar": {"type": "number", "exclusiveMinimum": 0, "description": "bar width between slots (default 0.6 x slot height)"},
                   "depth": {"type": "number", "exclusiveMinimum": 0, "description": "slot depth (default = slot height)"},
                   "taper": {"type": "number", "minimum": 0, "default": 0.0, "description": "inward slope of slot walls"},
                   "frame_height": {"type": "number", "minimum": 0, "default": 0.0, "description": "raise the frame ring by this amount"},
                   "through": {"type": "boolean", "default": False,
                               "description": "leave slots open at the bottom (declared open boundary; for shells)"},
                   "direction": dict(VEC3, description="slot long axis, object space (default: the longest boundary edge of "
                                                        "the region; the direction actually used is returned in "
                                                        "metrics.slot_direction and named in every size error)"),
                   "center": dict(VEC3, description="vent center in object space (default: region center)")},
           required=["object", "region"],
           limitations="When the region filter selects several separate islands, only one is used (nearest to "
                       "'center' if given, else the largest; warning + metrics.islands_skipped). "
                       "Region must be planar with a single boundary loop and no holes; slots are rectangular and "
                       "parallel. The surrounding surface is re-triangulated and re-joined into quads/tris "
                       "(planar, so shading is unaffected). Depth is not checked against the opposite wall.",
           examples=[{"object": "Housing", "region": {"normal": [0, 1, 0]}, "count": 8, "depth": 0.004}])
def vent(ctx, p):
    with _edit(ctx, p["object"]) as (obj, bm):
        vol0 = _closed_volume(bm)
        faces = _region_faces(bm, p["region"])
        # a normal/box filter can also catch unrelated faces that look the same way (walls of a recess or of
        # another vent on a different face): the vent goes into ONE island - the one nearest to 'center' when
        # given, else the largest
        islands = _face_islands(faces)
        if len(islands) > 1:
            if "center" in p:
                c = Vector(p["center"])
                islands.sort(key=lambda isl: min((f.calc_center_median() - c).length for f in isl))
            faces = islands[0]
            ctx.warn(f"vent: region has {len(islands)} separate islands; using the "
                     f"{'one nearest to center' if 'center' in p else 'largest'} ({len(faces)} faces, "
                     f"{sum(f.calc_area() for f in faces):.6g} m^2) and ignoring {len(islands) - 1} other(s) "
                     "(typically walls of an earlier recess/vent caught by the region filter). Narrow the region "
                     "(box_min/box_max or faces) to silence this")
        extra = vent_bm(bm, faces, p)
        _check_edit(bm, "vent")
        m = _edit_metrics(bm, vol0)
    m.update(extra)
    m.update({"region_islands": len(islands), "islands_skipped": len(islands) - 1})
    return {"objects": [ctx.describe(obj)], "metrics": m}


# ----------------------------------------------------------------------------- support loops
def _subsurf_volume(obj, levels: int):
    mod = obj.modifiers.new("mf_tmp_subsurf", "SUBSURF")
    try:
        mod.levels = levels
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        eo = obj.evaluated_get(dg)
        me = eo.to_mesh()
        bm = bmesh.new()
        try:
            bm.from_mesh(me)
            vol = bm.calc_volume(signed=True)
        finally:
            bm.free()
            eo.to_mesh_clear()
    finally:
        obj.modifiers.remove(mod)
    return vol


@operation(name="hard.support_loops", category="hard_surface", side_effects="modifies mesh; optionally adds a Subdivision modifier",
           summary="Add holding edge loops next to sharp edges (bevel, 2 segments, flat profile) so the shape "
                   "survives subdivision; reports the measured subdivided volume before/after.",
           params={"object": OBJ_REF,
                   "angle": {"type": "number", "exclusiveMinimum": 0, "maximum": math.pi, "default": 0.5236,
                             "description": "edges whose face angle exceeds this get support loops (radians)"},
                   "width": {"type": "number", "exclusiveMinimum": 0, "default": 0.01,
                             "description": "distance of the holding loops from the sharp edge"},
                   "levels": {"type": "integer", "minimum": 1, "maximum": 4, "default": 2,
                              "description": "subdivision level used for verification (and the modifier)"},
                   "add_modifier": {"type": "boolean", "default": False}},
           required=["object"],
           limitations="Uses a bevel with profile 1.0 (original corner kept, loops at 'width' on both faces); width "
                       "is clamped by Blender where faces are too small. Volume verification only for closed "
                       "manifold meshes without existing modifiers changing topology.",
           examples=[{"object": "Body", "angle": 0.5236, "width": 0.005, "add_modifier": True}])
def support_loops(ctx, p):
    obj = ctx.resolve(p["object"], expect_type="MESH", managed=True)
    closed = P.mesh_metrics(obj.data)["manifold"]
    sub_before = _subsurf_volume(obj, p["levels"]) if closed else None
    with _edit(ctx, p["object"]) as (obj, bm):
        vol0 = _closed_volume(bm)
        sharp = [e for e in bm.edges if len(e.link_faces) == 2 and e.calc_face_angle(0.0) > p["angle"]]
        if not sharp:
            raise OperationError("no edges sharper than the angle threshold", "nothing_to_do")
        shortest = min(e.calc_length() for e in bm.edges)
        if p["width"] * 2 >= shortest:
            ctx.warn(f"width {p['width']} is not smaller than half the shortest edge ({shortest:.5f}); "
                     "bevel overlap is clamped")
        n_sharp = len(sharp)
        rb = bmesh.ops.bevel(bm, geom=sharp, offset=p["width"], offset_type="OFFSET", segments=2, profile=1.0,
                             affect="EDGES", clamp_overlap=True)
        _check_edit(bm, "support loops")
        m = _edit_metrics(bm, vol0)
        m.update({"sharp_edges": n_sharp, "support_faces": len(rb["faces"])})
    if closed:
        sub_after = _subsurf_volume(obj, p["levels"])
        base = m.get("volume")
        m.update({"subdiv_levels": p["levels"], "subdiv_volume_before": round(sub_before, 9),
                  "subdiv_volume_after": round(sub_after, 9)})
        if base:
            m["subdiv_volume_ratio_before"] = round(sub_before / base, 6)
            m["subdiv_volume_ratio_after"] = round(sub_after / base, 6)
    if p["add_modifier"]:
        mod = obj.modifiers.new("Subdivision", "SUBSURF")
        mod.levels = mod.render_levels = p["levels"]
    return {"objects": [ctx.describe(obj)], "metrics": m}


def _face_islands(faces) -> list:
    """Edge-connected components of a face selection, largest area first."""
    todo = set(faces)
    out = []
    while todo:
        seed = todo.pop()
        isl, stack = [seed], [seed]
        while stack:
            for e in stack.pop().edges:
                for lf in e.link_faces:
                    if lf in todo:
                        todo.discard(lf)
                        isl.append(lf)
                        stack.append(lf)
        out.append(isl)
    out.sort(key=lambda i: -sum(f.calc_area() for f in i))
    return out


def _copy_faces(bm, faces):
    vmap = {}
    for f in faces:
        for v in f.verts:
            if v not in vmap:
                vmap[v] = bm.verts.new(v.co)
    for f in faces:
        bm.faces.new([vmap[v] for v in f.verts])


def _margin_survives(faces, margin: float) -> bool:
    """True when the island still has area after being inset by margin (tested on a scratch copy)."""
    if margin <= 0:
        return True
    tmp = bmesh.new()
    try:
        _copy_faces(tmp, faces)
        tmp.normal_update()
        try:
            ring = _inset(tmp, list(tmp.faces), margin, what="margin")
        except OperationError:
            return False
        bmesh.ops.delete(tmp, geom=ring, context="FACES")
        return bool(tmp.faces) and all(f.calc_area() >= 1e-12 for f in tmp.faces)
    finally:
        tmp.free()


# ----------------------------------------------------------------------------- armor plate
@operation(name="hard.armor_plate", category="hard_surface", side_effects="creates object",
           summary="Build a separate armor plate from a face region: shrunk by a margin, floated at a gap, given "
                   "thickness and chamfered outer edges; follows curved regions.",
           params={"object": OBJ_REF, "region": REGION,
                   "thickness": {"type": "number", "exclusiveMinimum": 0, "default": 0.01},
                   "margin": {"type": "number", "minimum": 0, "default": 0.01, "description": "plate edge pulled in from the region border"},
                   "gap": {"type": "number", "minimum": 0, "default": 0.0, "description": "stand-off between surface and plate underside"},
                   "chamfer": {"type": "number", "minimum": 0, "default": 0.002, "description": "chamfer of the outer top edge"},
                   "parent": {"type": "boolean", "default": True, "description": "parent the plate to the source object"},
                   "name": dict(NAME, default="ArmorPlate")},
           required=["object", "region"],
           limitations="The source mesh is not modified. Region must have a boundary. Chamfer must be smaller "
                       "than thickness and margin geometry; no fasteners are added (use hard.fastener). Region "
                       "islands too small for the margin (e.g. recess/groove walls caught by a normal filter) are "
                       "skipped with a warning (metrics.islands_skipped); it fails only when no island survives.",
           examples=[{"object": "Hull", "region": {"normal": [0, 0, 1]}, "thickness": 0.012, "margin": 0.02, "gap": 0.002}])
def armor_plate(ctx, p):
    if p["chamfer"] >= p["thickness"]:
        raise OperationError("chamfer must be smaller than thickness", "invalid_params")
    src = ctx.resolve(p["object"], expect_type="MESH")
    sbm = bmesh.new()
    bm = bmesh.new()
    try:
        sbm.from_mesh(src.data)
        sbm.normal_update()
        faces = _region_faces(sbm, p["region"])
        if not P.boundary_loops_of_faces(faces):
            raise OperationError("region has no boundary (covers a whole closed surface)", "bad_region")
        islands = _face_islands(faces)
        kept, dropped = [], []
        for isl in islands:
            (kept if _margin_survives(isl, p["margin"]) else dropped).append(isl)
        if not kept:
            raise OperationError(f"margin of {p['margin']:g} is too large for the region: nothing left of "
                                 f"{len(islands)} island(s)", "invalid_geometry")
        if dropped:
            # e.g. region {normal} also catching small recess/vent/groove walls that face the same way
            ctx.warn(f"armor plate: {len(dropped)} region island(s) ({sum(len(i) for i in dropped)} faces) are "
                     f"smaller than the margin and were skipped; plate built from {len(kept)} island(s)")
        _copy_faces(bm, [f for isl in kept for f in isl])
        bm.normal_update()
        if p["margin"] > 0:
            ring = _inset(bm, list(bm.faces), p["margin"], what="margin")
            bmesh.ops.delete(bm, geom=ring, context="FACES")
            bm.normal_update()
        if not bm.faces or any(f.calc_area() < 1e-12 for f in bm.faces):
            raise OperationError("margin too large: nothing left of the region", "invalid_geometry")
        if p["gap"] > 0:
            for v in bm.verts:
                v.co += v.normal * (p["gap"] * min(v.calc_shell_factor(), 4.0))
        sh = P.shell_bm(bm, p["thickness"], "outward", True)
        if p["chamfer"] > 0:
            top = set(sh["top"])
            edges = list({e for f in sh["rim"] for e in f.edges if any(lf in top for lf in e.link_faces)})
            bmesh.ops.bevel(bm, geom=edges, offset=p["chamfer"], offset_type="OFFSET", segments=1, profile=0.5,
                            affect="EDGES", clamp_overlap=True)
        bm.normal_update()
        _check_edit(bm, "armor plate")
        m = P.bm_metrics(bm)
        if not m["manifold"]:
            raise OperationError("armor plate is not a closed solid", "invalid_geometry", m)
        me = bpy.data.meshes.new(p["name"])
        bm.to_mesh(me)
    finally:
        sbm.free()
        bm.free()
    P.shade(me)
    me.update()
    obj = ctx.new_object(p["name"], me)
    P.stamp(obj, "hard.armor_plate", p, ctx.seed)
    if p["parent"]:
        obj.parent = src
    else:
        obj.matrix_world = src.matrix_world.copy()
    m.update({"source": src.name, "thickness": p["thickness"], "gap": p["gap"],
              "region_islands": len(islands), "islands_skipped": len(dropped)})
    return {"objects": [ctx.describe(obj)], "metrics": m}


# ----------------------------------------------------------------------------- fasteners
# ISO metric dimensions in mm: thread d -> (hex across flats s [ISO 4017/4032], hex head height k [ISO 4017],
# nut height m [ISO 4032], socket cap head diameter dk [ISO 4762], hex socket size)
FASTENER_DIMS = {
    "M3": (3, 5.5, 2.0, 2.4, 5.5, 2.5), "M4": (4, 7.0, 2.8, 3.2, 7.0, 3.0), "M5": (5, 8.0, 3.5, 4.7, 8.5, 4.0),
    "M6": (6, 10.0, 4.0, 5.2, 10.0, 5.0), "M8": (8, 13.0, 5.3, 6.8, 13.0, 6.0), "M10": (10, 16.0, 6.4, 8.4, 16.0, 8.0),
    "M12": (12, 18.0, 7.5, 10.8, 18.0, 10.0), "M14": (14, 21.0, 8.8, 12.8, 21.0, 12.0),
    "M16": (16, 24.0, 10.0, 14.8, 24.0, 14.0), "M20": (20, 30.0, 12.5, 18.0, 30.0, 17.0),
    "M24": (24, 36.0, 15.0, 21.5, 36.0, 19.0),
}
FASTENER_TYPES = ["hex_bolt", "socket_cap", "hex_nut", "rivet"]


def fastener_geo(kind: str, size: str, scale: float = 1.0, segments: int = 24, shank: float = 0.0):
    """One fastener, seat plane z=0, head towards +Z, shank towards -Z. Returns (Geo, dims in meters)."""
    d, s, k, mnut, dk, ss = (v * 0.001 * scale for v in FASTENER_DIMS[size])
    n = segments
    ph = math.pi / 6
    hexr = P.resample_closed(P.hexagon_pts(s), n, "corners")
    circ = P.circle_pts(d / 2, n, ph)
    geo = P.Geo()
    dims = {"nominal_diameter": d}

    def clamp(pts, rc):
        return [(x * min(1.0, rc / math.hypot(x, y)), y * min(1.0, rc / math.hypot(x, y))) for x, y in pts]

    rc = 0.5 * s * 1.04                      # chamfer circle slightly larger than across flats
    ch = (s / math.sqrt(3.0) - rc) * math.tan(math.radians(30))
    rings = []
    if kind == "hex_bolt":
        if shank > 0:
            rings += [_lift(circ, -shank), _lift(circ, 0.0)]
        rings += [_lift(hexr, 0.0), _lift(hexr, k - ch), _lift(clamp(hexr, rc), k)]
        _loft_solid(geo, rings)
        dims.update({"across_flats": s, "across_corners": 2 * s / math.sqrt(3.0), "head_height": k})
    elif kind == "socket_cap":
        hk, c = d, 0.08 * dk
        outer = P.circle_pts(dk / 2, n, ph)
        sock = P.resample_closed(P.hexagon_pts(ss), n, "corners")
        if shank > 0:
            rings += [_lift(circ, -shank), _lift(circ, 0.0)]
        rings += [_lift(outer, 0.0), _lift(outer, hk - c), _lift(P.circle_pts(dk / 2 - c, n, ph), hk),
                  _lift(sock, hk), _lift(sock, hk - 0.5 * d)]
        _loft_solid(geo, rings)
        dims.update({"head_diameter": dk, "head_height": hk, "socket_across_flats": ss, "socket_depth": 0.5 * d})
    elif kind == "hex_nut":
        cl = clamp(hexr, rc)
        _loft_solid(geo, [_lift(cl, 0.0), _lift(hexr, ch), _lift(hexr, mnut - ch), _lift(cl, mnut),
                          _lift(circ, mnut), _lift(circ, 0.0)], closed_loop=True)
        dims.update({"across_flats": s, "across_corners": 2 * s / math.sqrt(3.0), "height": mnut, "hole_diameter": d})
    elif kind == "rivet":
        hr, hh = 0.875 * d, 0.6 * d            # snap head: dia 1.75 d, height 0.6 d
        if shank > 0:
            rings += [_lift(circ, -shank), _lift(circ, 0.0)]
        for a in (0.0, 20.0, 40.0, 58.0, 74.0):
            a = math.radians(a)
            rings.append(_lift(P.circle_pts(hr * math.cos(a), n, ph), hh * math.sin(a)))
        v, f = P.rings_to_mesh(rings, False, "ngon", "fan")
        v[-1] = Vector((0.0, 0.0, hh))       # fan apex = dome top
        geo.add_solid(v, f)
        dims.update({"head_diameter": 2 * hr, "head_height": hh})
    else:
        raise OperationError(f"unknown fastener type '{kind}'", "invalid_params")
    if shank > 0:
        dims["shank_length"] = shank
    return geo, dims


def _surface_snap(target):
    mw = target.matrix_world
    me = target.data
    if not len(me.polygons):
        raise OperationError(f"target '{target.name}' has no faces", "empty_mesh")
    tree = BVHTree.FromPolygons([mw @ v.co for v in me.vertices], [tuple(pl.vertices) for pl in me.polygons])

    def snap(pt):
        loc, nrm, _idx, _dist = tree.find_nearest(pt)
        if loc is None:
            raise OperationError("could not find target surface near point", "snap_failed")
        return loc, nrm.normalized()
    return snap


@operation(name="hard.fastener", category="hard_surface", side_effects="creates object",
           summary="Place ISO-proportioned fasteners (hex bolt, socket cap screw, hex nut, rivet; M3-M24, "
                   "thread-less) at points, aligned to a given normal or to the nearest surface of a target mesh.",
           params={"type": {"type": "string", "enum": FASTENER_TYPES, "default": "hex_bolt"},
                   "size": {"type": "string", "enum": list(FASTENER_DIMS), "default": "M8"},
                   "points": {"type": "array", "items": VEC3, "minItems": 1, "maxItems": 5000,
                              "description": "world-space seat positions"},
                   "normal": dict(VEC3, description="seat normal for all points (default +Z, or target surface normal)"),
                   "target": dict(OBJ_REF, description="mesh to snap points onto (nearest surface point + its normal)"),
                   "spin": {"type": "number", "default": 0.0, "description": "rotation about the fastener axis, radians"},
                   "shank": {"type": "number", "minimum": 0, "default": 0.0,
                             "description": "plain shank length below the seat (meters, after scale); 0 = head only"},
                   "scale": {"type": "number", "exclusiveMinimum": 0, "default": 1.0,
                             "description": "uniform scale of the real ISO size (1 = true millimetres in meters)"},
                   "segments": {"type": "integer", "enum": [6, 12, 24, 48], "default": 24},
                   "parent": {"type": "boolean", "default": True, "description": "parent to target (when given)"},
                   "origin": {"type": "string", "enum": ["center", "first"], "default": "center",
                              "description": "Object origin: center = centroid of all (snapped) seat points; "
                                             "first = the first seat point."},
                   "name": dict(NAME, default="Fasteners")},
           required=["points"],
           limitations="No thread geometry (smooth shank, plain nut bore = nominal diameter). Hex chamfer is a "
                       "corner clip, not a true 30-degree cone. All fasteners are joined in one object whose origin "
                       "is the centroid of the seat points (origin='first': the first seat). metrics.bounds_min/max "
                       "are WORLD space (like the seat list); metrics.local_bounds_min/max are relative to the "
                       "origin (metrics.origin). No holes are cut into the target.",
           examples=[{"type": "hex_bolt", "size": "M8", "points": [[0.05, 0.05, 0.02]], "normal": [0, 0, 1]},
                     {"type": "rivet", "size": "M4", "points": [[0, 0, 1], [0.1, 0, 1]], "target": "Hull"}])
def fastener(ctx, p):
    pts = [Vector(q) for q in p["points"]]
    target = ctx.resolve(p["target"], expect_type="MESH") if "target" in p else None
    snap = _surface_snap(target) if target is not None else None
    base, dims = fastener_geo(p["type"], p["size"], p["scale"], p["segments"], p["shank"])
    seats = []
    for pt in pts:
        nrm = Vector(p["normal"]) if "normal" in p else Vector((0, 0, 1))
        if snap is not None:
            loc, sn = snap(pt)
            pt = loc
            if "normal" not in p:
                nrm = sn
        seats.append((pt, nrm))
    if p["origin"] == "first":
        origin = seats[0][0].copy()
    else:
        origin = sum((pt for pt, _ in seats), Vector((0.0, 0.0, 0.0))) / len(seats)
    geo = P.Geo()
    spin = Matrix.Rotation(p["spin"], 4, "Z")
    for i, (pt, nrm) in enumerate(seats):
        geo.add(base.verts, base.faces, Matrix.Translation(pt - origin) @ P.z_to(nrm) @ spin)
        if i % 200 == 0:
            ctx.check_cancel()
    obj = _new(ctx, p["name"], geo, "hard.fastener", p)
    obj.location = origin
    m = _solid_metrics(obj, "fastener")
    if target is not None and p["parent"]:
        obj.parent = target
        obj.matrix_parent_inverse = target.matrix_world.inverted()
    bpy.context.view_layer.update()
    if "bounds_min" in m:             # mesh_metrics bounds are local to the origin: report world ones too
        m["local_bounds_min"], m["local_bounds_max"] = m["bounds_min"], m["bounds_max"]
        ws = [obj.matrix_world @ v.co for v in obj.data.vertices]
        m["bounds_min"] = [round(min(v[i] for v in ws), 6) for i in range(3)]
        m["bounds_max"] = [round(max(v[i] for v in ws), 6) for i in range(3)]
        m["bounds_space"] = "world"
    m["origin"] = [round(c, 6) for c in obj.matrix_world.translation]
    m["origin_mode"] = p["origin"]
    m.update({k: round(v, 9) for k, v in dims.items()})
    m.update({"count": len(seats), "type": p["type"], "size": p["size"],
              "seats": [{"point": [round(c, 6) for c in pt], "normal": [round(c, 6) for c in n]}
                        for pt, n in seats[:50]]})
    return {"objects": [ctx.describe(obj)], "metrics": m}


# ----------------------------------------------------------------------------- gear
def gear_outline(module: float, teeth: int, pressure_angle: float, steps: int, backlash: float = 0.0):
    """Spur gear outline (CCW) as polar samples [(angle, radius)], sampled involute flanks."""
    r = module * teeth / 2.0
    rb = r * math.cos(pressure_angle)
    ra = r + module
    rf = r - 1.25 * module
    if rf <= 0:
        raise OperationError("gear root radius <= 0: use more teeth", "invalid_params")

    def inv(a):
        return math.tan(a) - a

    half = math.pi / (2 * teeth) - backlash / (2 * r)

    def phi(rr):                       # half tooth angle at radius rr (involute)
        return half + inv(pressure_angle) - inv(math.acos(min(1.0, rb / rr)))

    r0 = max(rb, rf)
    phi0 = phi(r0)
    if phi(ra) <= 0.02 * math.pi / teeth:
        raise OperationError("gear teeth become pointed at the tip: use more teeth, smaller pressure angle or "
                             "less backlash", "invalid_params")
    gap = math.pi / teeth - phi0
    if gap <= 1e-6:
        raise OperationError("no root space between teeth with these parameters", "invalid_params")
    fillet = 0.35 * gap                # angular run of the root transition (approximates the trochoid fillet)
    out = []
    radii = [r0 + (ra - r0) * j / steps for j in range(steps + 1)]
    for k in range(teeth):
        th = 2 * math.pi * k / teeth
        out.append((th - phi0 - fillet, rf))
        out.extend((th - phi(rr), rr) for rr in radii)
        out.extend((th + phi(rr), rr) for rr in reversed(radii))
        out.append((th + phi0 + fillet, rf))
    return out, {"pitch_diameter": 2 * r, "base_diameter": 2 * rb, "outer_diameter": 2 * ra, "root_diameter": 2 * rf,
                 "tooth_thickness_at_pitch": 2 * half * r, "tip_land": 2 * phi(ra) * ra}


@operation(name="hard.gear", category="hard_surface", side_effects="creates object",
           summary="Spur gear from real parameters: module, tooth count, pressure angle, sampled involute flanks, "
                   "face width and bore.",
           params={"module": {"type": "number", "exclusiveMinimum": 0, "default": 0.002, "description": "pitch diameter / teeth (meters)"},
                   "teeth": {"type": "integer", "minimum": 6, "maximum": 400, "default": 20},
                   "pressure_angle": {"type": "number", "minimum": 0.2, "maximum": 0.5, "default": 0.349066,
                                      "description": "radians (20 deg default)"},
                   "width": {"type": "number", "exclusiveMinimum": 0, "default": 0.01, "description": "face width along Z"},
                   "bore": {"type": "number", "minimum": 0, "default": 0.0, "description": "bore diameter (0 = solid)"},
                   "flank_steps": {"type": "integer", "minimum": 1, "maximum": 16, "default": 4,
                                   "description": "segments per involute flank"},
                   "backlash": {"type": "number", "minimum": 0, "default": 0.0, "description": "tooth thinning at the pitch circle (meters)"},
                   "name": dict(NAME, default="Gear"), **PLACE},
           limitations="Involute is sampled (flank_steps segments); root fillet is a straight transition, undercut "
                       "of low tooth counts is not modeled; no profile shift, helix or keyway. Addendum = module, "
                       "dedendum = 1.25 module. End faces are quads from outline to bore (or to a hub n-gon).",
           examples=[{"module": 0.002, "teeth": 24, "width": 0.008, "bore": 0.008}])
def gear(ctx, p):
    polar, dims = gear_outline(p["module"], p["teeth"], p["pressure_angle"], p["flank_steps"], p["backlash"])
    rf = dims["root_diameter"] / 2
    if p["bore"] / 2 >= rf - 0.5 * p["module"]:
        raise OperationError("bore too large for the root diameter", "invalid_params",
                             {"root_diameter": dims["root_diameter"]})
    outer = [(rr * math.cos(a), rr * math.sin(a)) for a, rr in polar]
    geo = P.Geo()
    w = p["width"]
    if p["bore"] > 0:
        inner = [(p["bore"] / 2 * math.cos(a), p["bore"] / 2 * math.sin(a)) for a, _ in polar]
        _tube(geo, outer, inner, 0.0, w)
    else:
        hub = [(0.5 * rf * math.cos(a), 0.5 * rf * math.sin(a)) for a, _ in polar]
        _loft_solid(geo, [_lift(hub, 0.0), _lift(outer, 0.0), _lift(outer, w), _lift(hub, w)])
    obj = _new(ctx, p["name"], geo, "hard.gear", p)
    _place(obj, p)
    m = _solid_metrics(obj, "gear")
    m.update({k: round(v, 9) for k, v in dims.items()})
    m.update({"teeth": p["teeth"], "module": p["module"], "outline_points": len(outer)})
    return {"objects": [ctx.describe(obj)], "metrics": m}


# ----------------------------------------------------------------------------- hinge
def _comb_plate(geo, w, L, t, xp, x_in, n, clearance, parity):
    """Leaf plate (XZ outline extruded along Y) with fingers reaching into this leaf's knuckles."""
    pts = [(w, 0.0), (w, L), (xp, L)]
    for i in range(n - 1, -1, -1):
        if i % 2 == parity:
            z1, z0 = (i + 1) * L / n - clearance / 2, i * L / n + clearance / 2
            pts += [(xp, z1), (x_in, z1), (x_in, z0), (xp, z0)]
    pts.append((xp, 0.0))
    clean = []
    for q in pts:
        if not clean or math.dist(q, clean[-1]) > 1e-12:
            clean.append(q)
    rings = [[Vector((x, y, z)) for x, z in clean] for y in (-t / 2, t / 2)]
    _loft_solid(geo, rings)


@operation(name="hard.hinge", category="hard_surface", side_effects="creates objects",
           summary="Pin hinge: two leaves with interleaved knuckles and a headed pin, real radial and axial "
                   "clearance; leaf B is a child rotated by the opening angle about the pin axis.",
           params={"length": {"type": "number", "exclusiveMinimum": 0, "default": 0.08, "description": "hinge length along the pin (local Z)"},
                   "pin_diameter": {"type": "number", "exclusiveMinimum": 0, "default": 0.004},
                   "knuckle_diameter": {"type": "number", "exclusiveMinimum": 0, "description": "outer knuckle diameter (default 2.2 x pin)"},
                   "knuckles": {"type": "integer", "minimum": 2, "maximum": 31, "default": 5},
                   "clearance": {"type": "number", "exclusiveMinimum": 0, "default": 0.0003,
                                 "description": "radial pin/bore clearance and axial gap between knuckles"},
                   "leaf_width": {"type": "number", "exclusiveMinimum": 0, "default": 0.03, "description": "pin axis to leaf edge"},
                   "leaf_thickness": {"type": "number", "exclusiveMinimum": 0, "default": 0.002},
                   "angle": {"type": "number", "minimum": 0, "maximum": 6.2831854, "default": math.pi,
                             "description": "angle of leaf B about the pin relative to leaf A (pi = flat open)"},
                   "segments": dict(SEGMENTS, default=24),
                   "name": dict(NAME, default="Hinge"), **PLACE},
           limitations="Each leaf is a plate with fingers penetrating its knuckle tubes (intended overlap inside "
                       "the tube wall, separate closed shells; not booleaned). No screw holes. Collision between "
                       "leaves at small angles is not checked.",
           examples=[{"length": 0.08, "pin_diameter": 0.004, "knuckles": 5, "angle": 1.5708}])
def hinge(ctx, p):
    L, dp, c, n, t, w = p["length"], p["pin_diameter"], p["clearance"], p["knuckles"], p["leaf_thickness"], p["leaf_width"]
    dk = p.get("knuckle_diameter", 2.2 * dp)
    rb, ro = dp / 2 + c, dk / 2
    if ro - rb < 0.1 * dp:
        raise OperationError("knuckle wall too thin: increase knuckle_diameter", "invalid_params")
    x_in, xp = (rb + ro) / 2, ro + c
    if math.hypot(x_in, t / 2) >= ro * 0.98:
        raise OperationError("leaf_thickness too large for the knuckle diameter", "invalid_params")
    if w <= xp + t:
        raise OperationError("leaf_width must exceed the knuckle radius plus clearance", "invalid_params")
    if L / n <= 2 * c:
        raise OperationError("knuckles too short for the clearance", "invalid_params")
    seg = p["segments"]
    outer, inner = P.circle_pts(ro, seg), P.circle_pts(rb, seg)
    objs = []
    for parity, suffix in ((0, "A"), (1, "B")):
        geo = P.Geo()
        _comb_plate(geo, w, L, t, xp, x_in, n, c, parity)
        for i in range(parity, n, 2):
            _tube(geo, outer, inner, i * L / n + c / 2, (i + 1) * L / n - c / 2)
        o = _new(ctx, f"{p['name']}_{suffix}", geo, "hard.hinge", p, parent=objs[0] if objs else None)
        objs.append(o)
    objs[1].rotation_euler = (0, 0, p["angle"])
    hh, rh = 0.5 * dp, min(ro, 0.9 * dp)
    geo = P.Geo()
    rp = dp / 2
    _revolve_solid(geo, [(0, -hh), (rh, -hh), (rh, 0), (rp, 0), (rp, L), (rh, L), (rh, L + hh), (0, L + hh)], seg)
    pin = _new(ctx, f"{p['name']}_Pin", geo, "hard.hinge", p, parent=objs[0])
    objs.append(pin)
    _place(objs[0], p)
    metrics = {"knuckles_a": len(range(0, n, 2)), "knuckles_b": len(range(1, n, 2)),
               "bore_diameter": round(2 * rb, 9), "pin_diameter": dp, "radial_clearance": c, "axial_gap": c,
               "knuckle_outer_diameter": round(dk, 9), "leaf_inner_edge": round(xp, 9),
               "intended_overlaps": ["leaf plate fingers inside own knuckle tube walls"],
               "parts": {o.name: _solid_metrics(o, "hinge part") for o in objs}}
    return {"objects": [ctx.describe(o) for o in objs], "metrics": metrics}


# ----------------------------------------------------------------------------- ball joint
@operation(name="hard.joint", category="hard_surface", side_effects="creates objects",
           summary="Ball joint: socket cup (revolved, retaining past the equator) plus ball stud child with "
                   "radial clearance; reports the maximum tilt before the stud touches the rim.",
           params={"ball_diameter": {"type": "number", "exclusiveMinimum": 0, "default": 0.02},
                   "stud_diameter": {"type": "number", "exclusiveMinimum": 0, "description": "default 0.45 x ball"},
                   "stud_length": {"type": "number", "exclusiveMinimum": 0, "description": "above the ball top (default = ball diameter)"},
                   "clearance": {"type": "number", "exclusiveMinimum": 0, "default": 0.0002},
                   "wall": {"type": "number", "exclusiveMinimum": 0, "description": "socket wall thickness (default 0.15 x ball)"},
                   "opening_angle": {"type": "number", "minimum": 0.35, "maximum": 1.5, "default": 0.9,
                                     "description": "half-angle of the socket opening measured from +Z (radians, < pi/2 retains the ball)"},
                   "tilt": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2, "default": [0, 0],
                            "description": "stud tilt about X and Y, radians"},
                   "segments": SEGMENTS, "name": dict(NAME, default="BallJoint"), **PLACE},
           limitations="Socket is one rigid revolved cup (no split/retainer ring, so real assembly is not "
                       "modeled). Ball center is the object origin; socket has a flat seat at its bottom.",
           examples=[{"ball_diameter": 0.02, "tilt": [0.2, 0]}])
def joint(ctx, p):
    R = p["ball_diameter"] / 2
    rs = p.get("stud_diameter", 0.9 * R) / 2
    ls = p.get("stud_length", 2 * R)
    c, tw = p["clearance"], p.get("wall", 0.3 * R)
    op = p["opening_angle"]
    Ri, Ro = R + c, R + c + tw
    if rs >= 0.9 * R * math.sin(op):
        raise OperationError("stud_diameter too large for the socket opening", "invalid_params")
    seg = p["segments"]
    arc = max(6, seg // 2)
    phi_n = math.asin(rs / R)
    max_tilt = op - math.asin(min(1.0, rs / (Ri * 1.0)))
    tilt = math.hypot(*p["tilt"])
    if tilt > max_tilt + 1e-9:
        raise OperationError(f"tilt {tilt:.4f} rad exceeds the joint limit {max_tilt:.4f} rad", "invalid_params",
                             {"max_tilt": max_tilt})
    # socket: flat seat, outer sphere up to the opening rim, inner sphere back to the bottom pole
    rseat = 0.6 * Ro
    a_seat = math.pi - math.asin(0.6)
    prof = [(0.0, -Ro), (rseat, -Ro)]
    prof += [(Ro * math.sin(a), Ro * math.cos(a)) for a in (a_seat + (op - a_seat) * i / arc for i in range(arc + 1))]
    prof += [(Ri * math.sin(a), Ri * math.cos(a)) for a in (op + (math.pi - op) * i / arc for i in range(arc + 1))]
    prof[-1] = (0.0, -Ri)
    geo = P.Geo()
    _revolve_solid(geo, prof, seg)
    socket = _new(ctx, f"{p['name']}_Socket", geo, "hard.joint", p)
    # ball + stud
    bp = [(R * math.sin(a), R * math.cos(a)) for a in (math.pi + (phi_n - math.pi) * i / arc for i in range(arc + 1))]
    bp[0] = (0.0, -R)
    bp += [(rs, R + ls), (0.0, R + ls)]
    geo = P.Geo()
    _revolve_solid(geo, bp, seg)
    ball = _new(ctx, f"{p['name']}_Ball", geo, "hard.joint", p, parent=socket)
    ball.rotation_euler = (p["tilt"][0], p["tilt"][1], 0.0)
    _place(socket, p)
    metrics = {"ball_diameter": 2 * R, "socket_inner_diameter": round(2 * Ri, 9), "socket_outer_diameter": round(2 * Ro, 9),
               "clearance": c, "max_tilt": round(max_tilt, 6), "tilt": round(tilt, 6), "retains_ball": op < math.pi / 2,
               "seat_z": round(-Ro, 9), "stud_top_z": round(R + ls, 9),
               "parts": {o.name: _solid_metrics(o, "joint part") for o in (socket, ball)}}
    return {"objects": [ctx.describe(socket), ctx.describe(ball)], "metrics": metrics}


# ----------------------------------------------------------------------------- piston
@operation(name="hard.piston", category="hard_surface", side_effects="creates objects",
           summary="Linear actuator: hollow barrel with gland, piston head + rod child positioned by "
                   "extension x stroke, clevis eyes at both ends.",
           params={"bore": {"type": "number", "exclusiveMinimum": 0, "default": 0.04, "description": "cylinder bore diameter"},
                   "wall": {"type": "number", "exclusiveMinimum": 0, "description": "barrel wall thickness (default 0.12 x bore)"},
                   "rod_diameter": {"type": "number", "exclusiveMinimum": 0, "description": "default 0.45 x bore"},
                   "stroke": {"type": "number", "exclusiveMinimum": 0, "default": 0.1},
                   "extension": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.0,
                                 "description": "0 = retracted, 1 = fully extended"},
                   "clearance": {"type": "number", "exclusiveMinimum": 0, "default": 0.0003},
                   "mount_hole": {"type": "number", "exclusiveMinimum": 0, "description": "clevis eye hole diameter (default 0.5 x rod)"},
                   "segments": SEGMENTS, "name": dict(NAME, default="Piston"), **PLACE},
           limitations="Axis is local +Z, rear eye center at the origin, eye axes along X. Eyes overlap barrel "
                       "end / rod end as separate closed shells (not booleaned). No seals, ports or hoses.",
           examples=[{"bore": 0.04, "stroke": 0.12, "extension": 0.5}])
def piston(ctx, p):
    Db, S, c = p["bore"], p["stroke"], p["clearance"]
    wall = p.get("wall", 0.12 * Db)
    dr = p.get("rod_diameter", 0.45 * Db)
    Ri, Ro, rr = Db / 2, Db / 2 + wall, dr / 2
    if rr + c >= Ri - c:
        raise OperationError("rod_diameter must be smaller than the bore", "invalid_params")
    dh = p.get("mount_hole", 0.5 * dr)
    re_o = max(1.0 * dr, dh * 0.9)                # eye outer radius
    if dh / 2 >= re_o * 0.8:
        raise OperationError("mount_hole too large for the eye", "invalid_params")
    te = dr * 1.2                                 # eye thickness along X
    seg = p["segments"]
    hp = 0.5 * Db                                 # piston head height
    gland = 1.5 * wall
    z0 = 0.8 * re_o                               # barrel rear face
    Lb = wall + hp + S + 3 * c + gland
    zt = z0 + Lb
    to_x = Matrix.Rotation(math.pi / 2, 4, "Y")   # eye axis Z -> X
    eye_o, eye_i = P.circle_pts(re_o, seg), P.circle_pts(dh / 2, seg)
    geo = P.Geo()
    _revolve_solid(geo, [(0, z0), (Ro, z0), (Ro, zt), (rr + c, zt), (rr + c, zt - gland), (Ri, zt - gland),
                         (Ri, z0 + wall), (0, z0 + wall)], seg)
    _tube(geo, eye_o, eye_i, -te / 2, te / 2, to_x)
    barrel = _new(ctx, f"{p['name']}_Barrel", geo, "hard.piston", p)
    zh = z0 + wall + c
    z_end = zt + 1.2 * re_o
    z_eye = z_end + 0.8 * re_o
    geo = P.Geo()
    _revolve_solid(geo, [(0, zh), (Ri - c, zh), (Ri - c, zh + hp), (rr, zh + hp), (rr, z_end), (0, z_end)], seg)
    _tube(geo, eye_o, eye_i, -te / 2, te / 2, Matrix.Translation((0, 0, z_eye)) @ to_x)
    rod = _new(ctx, f"{p['name']}_Rod", geo, "hard.piston", p, parent=barrel)
    rod.location = (0, 0, p["extension"] * S)
    _place(barrel, p)
    metrics = {"bore": Db, "barrel_outer_diameter": round(2 * Ro, 9), "rod_diameter": round(dr, 9), "stroke": S,
               "extension": p["extension"], "length_retracted": round(z_eye, 9),
               "length_extended": round(z_eye + S, 9), "length_current": round(z_eye + p["extension"] * S, 9),
               "rod_eye_z_retracted": round(z_eye, 9), "eye_hole_diameter": round(dh, 9),
               "head_travel_free": round((zt - gland) - (zh + hp + S), 9),
               "intended_overlaps": ["rear eye into barrel end cap", "rod eye into rod end"],
               "parts": {o.name: _solid_metrics(o, "piston part") for o in (barrel, rod)}}
    return {"objects": [ctx.describe(barrel), ctx.describe(rod)], "metrics": metrics}


# ----------------------------------------------------------------------------- cable
def cable_path(points, sag: float, gravity, per_span: int) -> list:
    g = Vector(gravity)
    if g.length < 1e-9:
        raise OperationError("gravity direction must be non-zero", "invalid_params")
    g.normalize()
    pts = P.clean_path(points)
    out = []
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        for j in range(per_span):
            t = j / per_span
            out.append(a.lerp(b, t) + g * (sag * 4.0 * t * (1.0 - t)))
    out.append(pts[-1])
    return out


@operation(name="hard.cable", category="hard_surface", side_effects="creates object",
           summary="Cable/hose: round tube swept between two or more anchor points with a parabolic sag per span "
                   "(rotation-minimizing frames, capped ends).",
           params={"points": {"type": "array", "items": VEC3, "minItems": 2, "maxItems": 256,
                              "description": "anchor/clamp points in world space"},
                   "sag": {"type": "number", "minimum": 0, "default": 0.05, "description": "maximum drop at the middle of each span"},
                   "gravity": dict(VEC3, default=[0, 0, -1]),
                   "radius": {"type": "number", "exclusiveMinimum": 0, "default": 0.005},
                   "sides": {"type": "integer", "minimum": 3, "maximum": 64, "default": 12},
                   "span_segments": {"type": "integer", "minimum": 2, "maximum": 256, "default": 16},
                   "name": dict(NAME, default="Cable")},
           required=["points"],
           limitations="Sag is a parabola (close to a catenary for small sag), identical for every span; cable "
                       "kinks at intermediate anchors (clamped). No collision avoidance with other geometry.",
           examples=[{"points": [[0, 0, 1], [1, 0, 1]], "sag": 0.1, "radius": 0.006}])
def cable(ctx, p):
    path = cable_path(p["points"], p["sag"], p["gravity"], p["span_segments"])
    origin = path[0].copy()
    local = [q - origin for q in path]
    rings, frames = P.sweep_rings(P.circle_pts(p["radius"], p["sides"]), local)
    v, f = P.rings_to_mesh(rings, False, "ngon", "ngon")
    geo = P.Geo().add_solid(v, f)
    obj = _new(ctx, p["name"], geo, "hard.cable", p)
    obj.location = origin
    m = _solid_metrics(obj, "cable")
    length = sum((path[i + 1] - path[i]).length for i in range(len(path) - 1))
    steps = P.frame_step_angles(frames)
    m.update({"length": round(length, 6), "path_points": len(path), "max_frame_step_angle": round(max(steps), 6),
              "start_tangent": [round(c, 6) for c in frames[0][0]], "end_tangent": [round(c, 6) for c in frames[-1][0]],
              "end_point": [round(c, 6) for c in path[-1]]})
    return {"objects": [ctx.describe(obj)], "metrics": m}


# ----------------------------------------------------------------------------- housing
@operation(name="hard.housing", category="hard_surface", side_effects="creates objects",
           summary="Rounded box enclosure shell with real wall thickness, split line with tongue-and-groove lip "
                   "and clearance, optional lid as a separate child object.",
           params={"width": {"type": "number", "exclusiveMinimum": 0, "default": 0.12, "description": "X size"},
                   "depth": {"type": "number", "exclusiveMinimum": 0, "default": 0.08, "description": "Y size"},
                   "height": {"type": "number", "exclusiveMinimum": 0, "default": 0.05, "description": "Z size incl. lid"},
                   "wall": {"type": "number", "exclusiveMinimum": 0, "default": 0.003},
                   "corner_radius": {"type": "number", "minimum": 0, "default": 0.01, "description": "vertical edge radius (plan view)"},
                   "corner_segments": {"type": "integer", "minimum": 1, "maximum": 32, "default": 6},
                   "edge_radius": {"type": "number", "minimum": 0, "default": 0.0, "description": "fillet of the outer bottom/top edges"},
                   "edge_segments": {"type": "integer", "minimum": 1, "maximum": 16, "default": 3},
                   "split": {"type": "number", "exclusiveMinimum": 0, "description": "split line height (default 0.7 x height)"},
                   "split_gap": {"type": "number", "minimum": 0, "default": 0.0004, "description": "visible seam gap between body and lid"},
                   "lip": {"type": "number", "minimum": 0, "description": "tongue height on the body (default = wall; 0 = plain butt joint)"},
                   "clearance": {"type": "number", "minimum": 0, "default": 0.0002, "description": "fit clearance of lip in lid groove"},
                   "lid": {"type": "boolean", "default": True},
                   "name": dict(NAME, default="Housing"), **PLACE},
           limitations="Origin at the center of the bottom face. Inner corner radius is corner_radius - wall with a "
                       "floor of 0.25 x wall (walls are slightly thicker in tight corners). No bosses, ribs or "
                       "screw posts; end faces are planar n-gons. lid=false returns only the open body.",
           examples=[{"width": 0.12, "depth": 0.08, "height": 0.05, "wall": 0.003, "corner_radius": 0.01}])
def housing(ctx, p):
    W, D, H, wall = p["width"], p["depth"], p["height"], p["wall"]
    R, cs, er, es = p["corner_radius"], p["corner_segments"], p["edge_radius"], p["edge_segments"]
    zs = p.get("split", 0.7 * H)
    lip = p.get("lip", wall)
    clr, gap = p["clearance"], p["split_gap"]
    if 2 * wall >= min(W, D) - 1e-9 or 2 * wall >= H:
        raise OperationError("wall too thick for the box size", "invalid_params")
    if R > min(W, D) / 2:
        raise OperationError("corner_radius exceeds half of the smaller side", "invalid_params")
    if er > R + 1e-12:
        raise OperationError("edge_radius must not exceed corner_radius", "invalid_params")
    zl = zs + lip + clr
    if not (wall + er < zs) or not (zs + gap < H - wall) or (p["lid"] and lip > 0 and zl >= H - wall):
        raise OperationError("split/lip do not fit between floor and ceiling", "invalid_params",
                             {"split": zs, "lip": lip, "height": H, "wall": wall})
    if lip > 0 and wall / 2 - clr <= 0.1 * wall:
        raise OperationError("clearance too large for the wall thickness", "invalid_params")
    rmin = 0.25 * wall

    def ring(d, z):
        r = max(R - d, rmin) if R > 0 else 0.0
        return _lift(P.rounded_rect_pts(W - 2 * d, D - 2 * d, r, cs), z)

    def fillet(z_edge, sign):
        if er <= 0:
            return [ring(0.0, z_edge)]
        out = []
        for k in range(es + 1):
            a = (k / es) * math.pi / 2
            out.append(ring(er * (1 - math.sin(a)), z_edge + sign * er * (1 - math.cos(a))))
        return out

    body = fillet(0.0, 1.0) + [ring(0.0, zs)]
    if lip > 0:
        body += [ring(wall / 2, zs), ring(wall / 2, zs + lip), ring(wall, zs + lip)]
    else:
        body += [ring(wall, zs)]
    body.append(ring(wall, wall))
    geo = P.Geo()
    _loft_solid(geo, body)
    base = _new(ctx, f"{p['name']}_Body", geo, "hard.housing", p)
    objs = [base]
    if p["lid"]:
        lidr = fillet(H, -1.0) + [ring(0.0, zs + gap)]
        if lip > 0:
            lidr += [ring(wall / 2 - clr, zs + gap), ring(wall / 2 - clr, zl), ring(wall, zl)]
        else:
            lidr += [ring(wall, zs + gap)]
        lidr.append(ring(wall, H - wall))
        geo = P.Geo()
        _loft_solid(geo, lidr)
        objs.append(_new(ctx, f"{p['name']}_Lid", geo, "hard.housing", p, parent=base))
    _place(base, p)
    metrics = {"wall": wall, "split": round(zs, 9), "lip": round(lip, 9), "split_gap": gap, "clearance": clr,
               "inner_size": [round(W - 2 * wall, 9), round(D - 2 * wall, 9), round(H - 2 * wall, 9)],
               "inner_corner_radius": round(max(R - wall, rmin) if R > 0 else 0.0, 9),
               "parts": {o.name: _solid_metrics(o, "housing part") for o in objs}}
    return {"objects": [ctx.describe(o) for o in objs], "metrics": metrics}


# ----------------------------------------------------------------------------- sockets
SOCKET_PREFIX = "SOCKET_"
SOCKET_NAME = {"type": "string", "minLength": 1, "maxLength": 40, "pattern": r"[A-Za-z0-9_\-]+"}


def make_socket(ctx, parent, name: str, location=(0, 0, 0), normal=(0, 0, 1), kind: str = "generic",
                size: float = 0.02, rotation: Matrix | None = None):
    """Create a child empty 'SOCKET_<name>' whose local +Z is the attach normal."""
    e = ctx.new_object(SOCKET_PREFIX + name, None)
    e.empty_display_type = "SINGLE_ARROW"
    e.empty_display_size = max(size, 1e-4)
    e.parent = parent
    rot = rotation if rotation is not None else P.z_to(normal)
    e.location = Vector(location)
    e.rotation_euler = rot.to_euler("XYZ")
    e["mf_socket"] = name
    e["mf_socket_kind"] = kind
    return e


@operation(name="hard.socket", category="hard_surface", side_effects="creates objects",
           summary="Modular mount socket: bolted flange (round or square) with locating boss and a child empty "
                   "SOCKET_<name> marking the attach point (+Z = attach normal).",
           params={"socket": dict(SOCKET_NAME, default="mount", description="socket name (empty is named SOCKET_<name>)"),
                   "kind": {"type": "string", "maxLength": 40, "default": "flange", "description": "free-form compatibility tag"},
                   "shape": {"type": "string", "enum": ["round", "square"], "default": "round"},
                   "diameter": {"type": "number", "exclusiveMinimum": 0, "default": 0.06, "description": "flange diameter / square side"},
                   "thickness": {"type": "number", "exclusiveMinimum": 0, "default": 0.006},
                   "bolts": {"type": "integer", "minimum": 0, "maximum": 24, "default": 4},
                   "bolt_size": {"type": "string", "enum": list(FASTENER_DIMS), "default": "M5"},
                   "bolt_scale": {"type": "number", "exclusiveMinimum": 0, "default": 1.0},
                   "parent": dict(OBJ_REF, description="optional managed object to parent the socket to (keeps world transform)"),
                   "segments": SEGMENTS, "name": dict(NAME, default="MountSocket"), **PLACE},
           limitations="Bolt heads are separate closed shells seated on the flange (no holes cut). The square "
                       "flange has rounded corners; its boss ring intersects the plate (intended overlap). The "
                       "socket empty sits on the flange face center; mating parts attach with opposed normals.",
           examples=[{"socket": "arm", "diameter": 0.06, "bolts": 6, "bolt_size": "M5", "location": [0, 0, 0.1]}])
def socket(ctx, p):
    Rf, t, seg = p["diameter"] / 2, p["thickness"], p["segments"]
    r1, r2, bh, ch = 0.55 * Rf, 0.40 * Rf, 0.5 * t, min(0.15 * t, 0.05 * Rf)
    geo = P.Geo()
    if p["shape"] == "round":
        _revolve_solid(geo, [(0, 0), (Rf, 0), (Rf, t - ch), (Rf - ch, t), (r1, t), (r1, t + bh), (r2, t + bh),
                             (r2, 0.5 * t), (0, 0.5 * t)], seg)
        bolt_r = (r1 + Rf - ch) / 2
        room = (Rf - ch - r1) / 2
    else:
        rc = 0.15 * Rf
        side = 2 * Rf
        _loft_solid(geo, [_lift(P.rounded_rect_pts(side, side, rc, 4), 0.0),
                          _lift(P.rounded_rect_pts(side, side, rc, 4), t - ch),
                          _lift(P.rounded_rect_pts(side - 2 * ch, side - 2 * ch, rc - ch * 0.5, 4), t)])
        _tube(geo, P.circle_pts(r1, seg), P.circle_pts(r2, seg), 0.5 * t, t + bh)
        edge = 0.2 * Rf                              # corner bolt center distance from both sides
        bolt_r = math.sqrt(2.0) * (Rf - edge)
        room = min(edge - ch, bolt_r - r1)
    bolts = p["bolts"]
    dims = {}
    if bolts:
        bgeo, dims = fastener_geo("hex_bolt", p["bolt_size"], p["bolt_scale"], 12)
        if dims["across_corners"] / 2 >= room:
            raise OperationError("bolt heads do not fit on the flange: use a smaller bolt_size/bolt_scale or a "
                                 "larger diameter", "invalid_params",
                                 {"available_radius": room, "bolt_across_corners": dims["across_corners"]})
        if p["shape"] == "square" and bolts != 4:
            raise OperationError("square flange supports exactly 4 corner bolts (or 0)", "invalid_params")
        a0 = math.pi / 4 if p["shape"] == "square" else 0.0
        for i in range(bolts):
            a = a0 + 2 * math.pi * i / bolts
            geo.add(bgeo.verts, bgeo.faces, Matrix.Translation((bolt_r * math.cos(a), bolt_r * math.sin(a), t)))
    obj = _new(ctx, p["name"], geo, "hard.socket", p)
    _place(obj, p)
    if "parent" in p:
        par = ctx.resolve(p["parent"], managed=True)
        bpy.context.view_layer.update()
        obj.parent = par
        obj.matrix_parent_inverse = par.matrix_world.inverted()
    emp = make_socket(ctx, obj, p["socket"], (0, 0, t), (0, 0, 1), p["kind"], Rf)
    m = _solid_metrics(obj, "socket flange")
    m.update({"socket": p["socket"], "socket_object": emp.name, "attach_height": t, "bolt_circle_radius": round(bolt_r, 9),
              "bolts": bolts, "boss_outer_diameter": round(2 * r1, 9), "boss_height": round(bh, 9)})
    if dims:
        m["bolt_across_flats"] = round(dims["across_flats"], 9)
    return {"objects": [ctx.describe(obj), ctx.describe(emp)], "metrics": m}
