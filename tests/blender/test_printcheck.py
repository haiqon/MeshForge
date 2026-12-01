"""analyze.mesh / cleanup.* / edit.* (3D-print checks and helpers). Real geometry, numeric asserts."""
import math

import bmesh
import bpy
from mathutils import Vector

from helpers import run, run_fail, approx
from meshforge.core import executor, ids
from meshforge.ops import printcheck

ALL = ("non_manifold", "non_contiguous", "self_intersection", "degenerate", "non_planar", "thickness",
       "sharp", "overhang", "small_pieces")


def _obj(name, build, managed=True):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    build(bm)
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    if managed:
        return ids.new_object(name, me)
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    bpy.context.view_layer.update()
    return o


def _box(bm, size=(1.0, 1.0, 1.0), at=(0.0, 0.0, 0.0)):
    r = bmesh.ops.create_cube(bm, size=1.0)
    for v in r["verts"]:
        v.co = Vector((v.co.x * size[0] + at[0], v.co.y * size[1] + at[1], v.co.z * size[2] + at[2]))
    return r["verts"]


def _cube(name="Cube", size=1.0, managed=True):
    return _obj(name, lambda bm: _box(bm, (size, size, size)), managed)


def _open_box(name="Open"):
    def build(bm):
        _box(bm)
        top = max(bm.faces, key=lambda f: f.calc_center_median().z)
        bmesh.ops.delete(bm, geom=[top], context="FACES_ONLY")
    return _obj(name, build)


def _state(o):
    me = o.data
    return (len(me.vertices), len(me.edges), len(me.polygons),
            [tuple(round(c, 6) for c in v.co) for v in me.vertices],
            [round(v, 6) for row in o.matrix_world for v in row])


# ------------------------------------------------------------------ analyze
def test_cube_passes_every_check_with_statistics():
    o = _cube()
    o.scale = (2, 2, 2)
    o.location = (5, 0, 1)
    bpy.context.view_layer.update()
    before = _state(o)
    names = sorted(x.name for x in bpy.data.objects)
    r = run("analyze.mesh", object="Cube")
    assert _state(o) == before and sorted(x.name for x in bpy.data.objects) == names     # read-only
    assert r["status"] == "PASS" and r["passed"] and r["checks_run"] == list(ALL)
    st = r["statistics"]
    assert (st["verts"], st["edges"], st["faces"], st["triangles"]) == (8, 12, 6, 12)
    approx(st["volume"], 8.0, 1e-4)                 # world space: scale applied
    approx(st["area"], 24.0, 1e-4)
    approx(st["bbox_min"], [4, -1, 0], 1e-5)
    approx(st["bbox_max"], [6, 1, 2], 1e-5)
    approx(st["dimensions"], [2, 2, 2], 1e-5)
    assert st["closed"] and st["volume_reliable"]
    for k in ALL:
        c = r["checks"][k]
        assert c["count"] == 0 and c["status"] == "PASS" and c["samples"] == [], (k, c)
    assert r["checks"]["overhang"]["base_faces_ignored"] == 1       # the bottom rests on the plate
    assert r["checks"]["small_pieces"]["total_pieces"] == 1
    # the base face is an overhang when the plate is not considered; subset of checks is honoured
    r = run("analyze.mesh", object="Cube", checks=["overhang"], thresholds={"ignore_base": False})
    assert list(r["checks"]) == ["overhang"] and r["checks"]["overhang"]["count"] == 1
    assert r["status"] == "WARN" and r["passed"]
    approx(r["checks"]["overhang"]["samples"][0], [5, 0, 0], 1e-5)
    # evaluated mesh by default: a modifier changes what is analyzed
    m = o.modifiers.new("Sub", "SUBSURF")
    m.levels = 1
    bpy.context.view_layer.update()
    assert run("analyze.mesh", object="Cube", checks=[])["statistics"]["faces"] == 24
    assert run("analyze.mesh", object="Cube", checks=[], evaluated=False)["statistics"]["faces"] == 6
    f = run_fail("analyze.mesh", object="Cube", checks=["nonsense"])
    assert f["status"] == "invalid"


def test_open_box_non_manifold_fail_and_make_manifold_fixes_it():
    o = _open_box()
    r = run("analyze.mesh", object="Open")
    nm = r["checks"]["non_manifold"]
    assert nm["status"] == "FAIL" and nm["count"] == 4 and nm["boundary_edges"] == 4 and nm["elements"] == "edges"
    assert len(nm["samples"]) == 4 and all(abs(s[2] - 0.5) < 1e-6 for s in nm["samples"])   # rim of the hole
    assert r["status"] == "FAIL" and not r["passed"] and not r["statistics"]["closed"]
    assert any("not a closed solid" in w for w in executor.execute("analyze.mesh", {"object": "Open"})["warnings"])
    fx = run("cleanup.make_manifold", object="Open")
    assert fx["before"]["non_manifold"] == 4 and fx["after"]["non_manifold"] == 0 and fx["is_manifold"]
    assert fx["changes"]["holes_filled"] == 1 and fx["delta"]["faces"] == 1 and fx["delta"]["verts"] == 0
    approx(fx["after"]["volume"], 1.0, 1e-5)
    r = run("analyze.mesh", object="Open")
    assert r["status"] == "PASS" and r["statistics"]["closed"], r["checks"]
    approx(r["statistics"]["volume"], 1.0, 1e-5)
    assert len(o.data.polygons) == 6


def test_make_manifold_loose_interior_doubles_and_flipped_normals():
    def build(bm):
        # a box cut in two with the cut kept as an interior wall, half of it inside out, one
        # unwelded corner and loose junk next to it
        _box(bm, (1, 1, 1))
        r = bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=(0, 0, 0),
                                   plane_no=(1, 0, 0))
        cut = [e for e in r["geom_cut"] if isinstance(e, bmesh.types.BMEdge)]
        bmesh.ops.contextual_create(bm, geom=cut)                   # partition: every edge now has 3 faces
        bmesh.ops.reverse_faces(bm, faces=[f for f in bm.faces if f.calc_center_median().x > 0.1])
        side = next(f for f in bm.faces if f.calc_center_median().x > 0.49)
        bmesh.utils.face_vert_separate(side, side.verts[0])         # one unwelded corner (duplicate vertex)
        a = bm.verts.new((3, 0, 0))                                 # loose edge + loose vertex + loose face
        b = bm.verts.new((3, 1, 0))
        bm.edges.new((a, b))
        bm.verts.new((4, 4, 4))
        bm.faces.new([bm.verts.new(c) for c in ((5, 0, 0), (6, 0, 0), (6, 1, 0))])
    _obj("Mess", build)
    b = run("analyze.mesh", object="Mess")
    nm = b["checks"]["non_manifold"]
    assert nm["status"] == "FAIL" and nm["multi_face_edges"] == 4 and nm["boundary_edges"] >= 2, nm
    fx = run("cleanup.make_manifold", object="Mess")
    ch = fx["changes"]
    assert ch["interior_faces_deleted"] == 1 and ch["deleted"]["loose_faces"] == 1
    assert ch["deleted"]["loose_edges"] == 1 and ch["deleted"]["loose_verts"] == 1, ch
    assert ch["verts_merged"] == 1 and ch["faces_flipped"] > 0 and ch["non_manifold_verts_deleted"] == 0, ch
    assert fx["is_manifold"] and fx["after"]["non_manifold"] == 0 and fx["after"]["non_contiguous"] == 0
    approx(fx["after"]["volume"], 1.0, 1e-5)
    a = run("analyze.mesh", object="Mess")
    assert a["status"] == "PASS" and a["statistics"]["closed"], a["checks"]
    approx(a["statistics"]["bbox_max"], [0.5, 0.5, 0.5], 1e-6)      # the stray parts are gone

    # non_contiguous is detected on its own
    def flipped(bm):
        _box(bm)
        bm.faces.ensure_lookup_table()
        bmesh.ops.reverse_faces(bm, faces=[bm.faces[0]])
    _obj("Flip", flipped)
    c = run("analyze.mesh", object="Flip", checks=["non_contiguous", "non_manifold"])["checks"]
    assert c["non_contiguous"]["status"] == "FAIL" and c["non_contiguous"]["count"] == 4
    assert c["non_manifold"]["count"] == 0


def test_two_overlapping_cubes_self_intersection():
    def build(bm):
        _box(bm)
        _box(bm, at=(0.5, 0.5, 0.5))
    _obj("Two", build)
    r = run("analyze.mesh", object="Two", checks=["self_intersection", "non_manifold"])
    si = r["checks"]["self_intersection"]
    assert si["status"] == "FAIL" and si["count"] == 6 and si["face_pairs"] >= 6 and not si["sampled"], si
    assert r["checks"]["non_manifold"]["count"] == 0 and r["status"] == "FAIL"
    for s in si["samples"]:                                         # the faces around the overlap corner
        assert all(-0.51 <= c <= 1.01 for c in s), s

    def apart(bm):
        _box(bm)
        _box(bm, at=(3, 0, 0))
    _obj("Apart", apart)
    assert run("analyze.mesh", object="Apart", checks=["self_intersection"])["checks"]["self_intersection"]["count"] == 0


def test_thin_slab_thickness_fail_and_thresholds():
    _obj("Slab", lambda bm: _box(bm, (1.0, 1.0, 0.0005)))
    r = run("analyze.mesh", object="Slab", checks=["thickness"])
    th = r["checks"]["thickness"]
    assert th["status"] == "FAIL" and th["count"] >= 2 and r["status"] == "FAIL", th
    approx(th["min_thickness"], 0.0005, 2e-5)
    assert th["threshold"] == {"thickness_min": 0.001}
    # the same slab is fine for a 0.4 mm limit, and a 2 mm slab passes the default
    ok = run("analyze.mesh", object="Slab", checks=["thickness"], thresholds={"thickness_min": 0.0004})
    assert ok["checks"]["thickness"]["status"] == "PASS" and ok["checks"]["thickness"]["count"] == 0
    _obj("Thick", lambda bm: _box(bm, (1.0, 1.0, 0.002)))
    assert run("analyze.mesh", object="Thick", checks=["thickness"])["checks"]["thickness"]["count"] == 0
    # object scale counts (world space): a 1 m cube scaled to 0.5 mm in Z is thin
    o = _cube("Scaled")
    o.scale = (1, 1, 0.0005)
    bpy.context.view_layer.update()
    assert run("analyze.mesh", object="Scaled", checks=["thickness"])["checks"]["thickness"]["status"] == "FAIL"


def test_overhang_sharp_nonplanar_degenerate():
    # mushroom: a wide cap on a narrow stem -> the underside of the cap overhangs
    def mushroom(bm):
        _box(bm, (0.2, 0.2, 1.0), (0, 0, 0.5))
        _box(bm, (1.0, 1.0, 0.2), (0, 0, 1.1))
    _obj("Mushroom", mushroom)
    r = run("analyze.mesh", object="Mushroom", checks=["overhang"])
    ov = r["checks"]["overhang"]
    assert ov["status"] == "WARN" and ov["count"] == 1 and ov["base_faces_ignored"] == 1, ov
    approx(ov["samples"][0], [0, 0, 1.0], 1e-5)
    approx(ov["area"], 1.0, 1e-5)
    assert r["status"] == "WARN" and r["passed"]
    # printed lying on its side (plate towards -X): the cap's side is the base, the stem's side hangs
    side = run("analyze.mesh", object="Mushroom", checks=["overhang"],
               thresholds={"support_direction": [-1, 0, 0]})["checks"]["overhang"]
    assert side["count"] == 1 and side["base_faces_ignored"] == 1, side
    approx(side["samples"][0], [-0.1, 0, 0.5], 1e-5)

    # shallow funnel standing on its tip: all 16 flanks overhang; a steeper limit accepts them
    def cone(bm):
        bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=0.0, radius2=0.5, depth=0.2)
    _obj("Funnel", cone)
    f = run("analyze.mesh", object="Funnel", checks=["overhang", "sharp"])["checks"]
    assert f["overhang"]["count"] == 16, f["overhang"]
    assert f["sharp"]["count"] == 0
    assert run("analyze.mesh", object="Funnel", checks=["overhang"],
               thresholds={"overhang_angle_deg": 75})["checks"]["overhang"]["count"] == 0

    # knife edge: two faces meeting at 5 degrees
    def wedge(bm):
        h = math.tan(math.radians(2.5))
        vs = [bm.verts.new(c) for c in ((0, 0, 0), (0, 1, 0), (1, 0, h), (1, 1, h), (1, 0, -h), (1, 1, -h))]
        for q in ((0, 2, 3, 1), (0, 1, 5, 4), (2, 4, 5, 3), (0, 4, 2), (1, 3, 5)):
            bm.faces.new([vs[i] for i in q])
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    _obj("Wedge", wedge)
    w = run("analyze.mesh", object="Wedge", checks=["sharp", "non_manifold", "non_contiguous"])["checks"]
    assert w["non_manifold"]["count"] == 0 and w["non_contiguous"]["count"] == 0
    assert w["sharp"]["status"] == "WARN" and w["sharp"]["count"] == 1, w["sharp"]
    approx(w["sharp"]["samples"][0], [0, 0.5, 0], 1e-5)

    # one corner pulled up -> the three quads around it are non-planar; cleanup.distorted triangulates them
    def twisted(bm):
        vs = _box(bm)
        top = [v for v in vs if v.co.z > 0][0]
        top.co += top.co.normalized() * 0.3
    o = _obj("Twist", twisted)
    n = run("analyze.mesh", object="Twist", checks=["non_planar"])["checks"]["non_planar"]
    assert n["status"] == "WARN" and n["count"] == 3, n
    assert run("analyze.mesh", object="Twist", checks=["non_planar"],
               thresholds={"nonplanar_angle_deg": 80})["checks"]["non_planar"]["count"] == 0
    d = run("cleanup.distorted", object="Twist")
    assert d["faces_triangulated"] == 3 and d["before"]["non_planar"] == 3 and d["after"]["non_planar"] == 0
    assert d["delta"]["faces"] == 3 and len(o.data.polygons) == 9

    # degenerate: a 20 micron edge; cleanup.degenerate dissolves it
    def sliver(bm):
        _box(bm)
        bm.edges.ensure_lookup_table()
        e = bm.edges[0]
        a, b = e.verts[0].co.copy(), e.verts[1].co.copy()
        r = bmesh.ops.subdivide_edges(bm, edges=[e], cuts=2)
        new = [x for x in r["geom_inner"] if isinstance(x, bmesh.types.BMVert)]
        mid, d = (a + b) * 0.5, (b - a).normalized()
        new.sort(key=lambda v: (v.co - a).length)
        new[0].co = mid - d * 1e-5
        new[1].co = mid + d * 1e-5
    o = _obj("Sliver", sliver)
    g = run("analyze.mesh", object="Sliver", checks=["degenerate"])["checks"]["degenerate"]
    assert g["status"] == "FAIL" and g["zero_edges"] == 1 and g["zero_faces"] == 0 and g["count"] == 1, g
    assert run("analyze.mesh", object="Sliver", checks=["degenerate"],
               thresholds={"degenerate_threshold": 1e-6})["checks"]["degenerate"]["count"] == 0
    c = run("cleanup.degenerate", object="Sliver")
    assert c["before"]["degenerate"] == 1 and c["after"]["degenerate"] == 0 and c["delta"]["verts"] == -1, c
    assert c["after"]["non_manifold"] == 0 and len(o.data.vertices) == 9


def test_small_pieces_modes():
    def build(bm):
        _box(bm)                                            # 1 m3
        _box(bm, (0.005, 0.005, 0.005), (2, 0, 0))          # 5 mm crumb: 1.25e-7 m3, diag 8.7 mm, 1.5e-4 m2
        _box(bm, (0.05, 0.05, 0.05), (3, 0, 0))             # 5 cm block
    _obj("Bits", build)
    r = run("analyze.mesh", object="Bits", checks=["small_pieces"])
    sp = r["checks"]["small_pieces"]
    assert sp["status"] == "WARN" and sp["count"] == 1 and sp["total_pieces"] == 3, sp
    approx(sp["samples"][0], [2, 0, 0], 1e-5)
    approx(sp["pieces"][0]["size"], 1.25e-7, 1e-10)
    assert sp["threshold"]["small_piece_threshold"] == 1e-6 and sp["threshold"]["small_piece_mode"] == "volume"
    d = run("analyze.mesh", object="Bits", checks=["small_pieces"],
            thresholds={"small_piece_mode": "diagonal", "small_piece_threshold": 0.1})["checks"]["small_pieces"]
    assert d["count"] == 2                                  # crumb and 5 cm block are under 10 cm
    a = run("analyze.mesh", object="Bits", checks=["small_pieces"],
            thresholds={"small_piece_mode": "area"})["checks"]["small_pieces"]
    assert a["count"] == 0                                  # crumb area 1.5e-4 m2 is above the 1e-4 default
    # a single small part is the part itself, not a 'small piece'
    _cube("Tiny", 0.004)
    assert run("analyze.mesh", object="Tiny", checks=["small_pieces"])["checks"]["small_pieces"]["count"] == 0


# ------------------------------------------------------------------ transaction
def test_make_manifold_rolls_back_on_failure():
    o = _open_box()
    before = _state(o)
    # second step fails at run time -> the already applied make_manifold must be undone
    env = executor.run_steps([("cleanup.make_manifold", {"object": "Open"}),
                              ("analyze.mesh", {"object": "DoesNotExist"})])
    assert env["status"] == "failed" and env["rolled_back"] and env["failed_step"] == 1, env
    assert env["completed_steps"][0]["after"]["non_manifold"] == 0      # it really ran before the rollback
    o = bpy.data.objects["Open"]
    assert _state(o) == before
    assert run("analyze.mesh", object="Open")["checks"]["non_manifold"]["count"] == 4

    # the operation's own failure (everything would be deleted) changes nothing either
    def plane(bm):
        bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=0.5)
    p = _obj("Plane", plane)
    pb = _state(p)
    f = run_fail("cleanup.make_manifold", object="Plane")
    assert f["error"]["code"] == "empty_result" and f["rolled_back"], f
    assert _state(bpy.data.objects["Plane"]) == pb
    # user objects outside the managed collection are refused
    _cube("User", managed=False)
    assert run_fail("cleanup.make_manifold", object="User")["error"]["code"] == "not_managed"


# ------------------------------------------------------------------ hollow
def _shell_bounds(o):
    """Bounding boxes (world) of the connected shells of an object, biggest first."""
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.transform(o.matrix_world)
    seen, out = set(), []
    for v in bm.verts:
        if v in seen:
            continue
        stack, comp = [v], []
        seen.add(v)
        while stack:
            x = stack.pop()
            comp.append(x.co.copy())
            for e in x.link_edges:
                y = e.other_vert(x)
                if y not in seen:
                    seen.add(y)
                    stack.append(y)
        lo = [min(c[i] for c in comp) for i in range(3)]
        hi = [max(c[i] for c in comp) for i in range(3)]
        out.append((lo, hi))
    bm.free()
    return sorted(out, key=lambda b: -(b[1][0] - b[0][0]))


def _check_hollow(method):
    o = _cube("Solid")
    o.location = (2, 0, 0.5)
    bpy.context.view_layer.update()
    src = _state(o)
    off, vox = 0.1, 0.025
    r = run("edit.hollow", object="Solid", offset=off, voxel_size=vox, method=method)
    assert r["method"] == method and r["direction"] == "inside"
    h = bpy.data.objects["Solid_hollow"]
    assert _state(o) == src and ids.is_managed(h)                       # keep_original: source untouched
    shells = _shell_bounds(h)
    assert len(shells) == 2, len(shells)
    approx(shells[0][0], [1.5, -0.5, 0.0], 1e-5)                        # outer skin = the source
    approx(shells[0][1], [2.5, 0.5, 1.0], 1e-5)
    approx(shells[1][0], [1.5 + off, -0.5 + off, off], vox)             # cavity: offset +- one voxel
    approx(shells[1][1], [2.5 - off, 0.5 - off, 1.0 - off], vox)
    approx(r["offset_shell"]["bbox_min"], shells[1][0], 1e-5)
    res = r["result"]
    assert res["closed"] and res["non_manifold"] == 0 and res["non_contiguous"] == 0, res
    # wall volume = solid - cavity (signed volumes add up because the cavity faces inwards)
    cavity = 1.0 - res["volume"]
    assert (1 - 2 * (off + vox)) ** 3 <= cavity <= (1 - 2 * (off - vox)) ** 3, cavity
    a = run("analyze.mesh", object="Solid_hollow", checks=["non_manifold", "non_contiguous", "thickness"],
            thresholds={"thickness_min": off - 2 * vox})
    assert a["status"] == "PASS", a["checks"]                           # wall is at least offset - 2 voxels
    thin = run("analyze.mesh", object="Solid_hollow", checks=["thickness"],
               thresholds={"thickness_min": off + 2 * vox})
    assert thin["checks"]["thickness"]["status"] == "FAIL"              # ... and thinner than offset + 2 voxels
    return r


def test_hollow_openvdb_inner_shell_offset():
    assert printcheck.openvdb_module() is not None, "OpenVDB python module missing in this Blender"
    _check_hollow("openvdb")
    assert run("edit.hollow", object="Solid", offset=0.05, output="shell")["method"] == "openvdb"   # auto


def test_hollow_modifier_fallback_inner_shell_offset():
    _check_hollow("modifiers")


def test_hollow_outside_replace_and_failures():
    o = _cube("Core")
    o.rotation_euler = (0, 0, math.radians(90))
    o.scale = (2, 1, 1)                                                 # world size 1 x 2 x 1 after rotation
    bpy.context.view_layer.update()
    uuid = ids.ensure_uuid(o)
    r = run("edit.hollow", object="Core", offset=0.1, direction="outside", voxel_size=0.025, keep_original=False)
    o = bpy.data.objects["Core"]
    assert "Core_hollow" not in bpy.data.objects and ids.ensure_uuid(o) == uuid
    approx(list(o.scale), [1, 1, 1], 1e-6)                              # rotation/scale baked
    shells = _shell_bounds(o)
    assert len(shells) == 2
    approx(shells[0][0], [-0.6, -1.1, -0.6], 0.025)                     # new outer skin
    approx(shells[0][1], [0.6, 1.1, 0.6], 0.025)
    approx(shells[1][0], [-0.5, -1.0, -0.5], 1e-5)                      # the source is now the cavity
    assert r["result"]["closed"] and 0.5 < r["result"]["volume"] < 1.2 * 2.2 * 1.2 - 2.0 + 0.1
    assert run("analyze.mesh", object="Core", checks=["non_manifold", "non_contiguous"])["status"] == "PASS"
    # same outside offset without OpenVDB: Solidify + voxel Remesh (mitred corners, +- one voxel)
    c2 = _cube("Core2")
    c2.location = (0, 5, 0)
    bpy.context.view_layer.update()
    m = run("edit.hollow", object="Core2", offset=0.1, direction="outside", voxel_size=0.025, method="modifiers")
    assert m["method"] == "modifiers" and m["result"]["closed"], m["result"]
    shells = _shell_bounds(bpy.data.objects["Core2_hollow"])
    assert len(shells) == 2
    approx(shells[0][0], [-0.6, 4.4, -0.6], 0.025)
    approx(shells[0][1], [0.6, 5.6, 0.6], 0.025)
    approx(shells[1][1], [0.5, 5.5, 0.5], 1e-5)
    assert 1.2 ** 3 - 1.0 - 0.15 < m["result"]["volume"] < 1.25 ** 3 - 1.0
    # shell only
    _cube("S2")
    s = run("edit.hollow", object="S2", offset=0.2, voxel_size=0.05, output="shell")
    sh = bpy.data.objects["S2_offset"]
    assert len(_shell_bounds(sh)) == 1 and s["result"]["closed"]
    approx(s["result"]["volume"], 0.6 ** 3, 0.08)
    # open mesh, offset too large, voxel grid too fine: clear errors, nothing created
    _open_box("Leaky")
    names = sorted(x.name for x in bpy.data.objects)
    f = run_fail("edit.hollow", object="Leaky", offset=0.05)
    assert f["error"]["code"] == "not_closed" and f["error"]["details"]["non_manifold_edges"] == 4, f
    assert run_fail("edit.hollow", object="S2", offset=0.6, voxel_size=0.05)["error"]["code"] == "empty_offset"
    assert run_fail("edit.hollow", object="S2", offset=0.1, voxel_size=0.0005)["error"]["code"] == "voxel_size_too_small"
    assert run_fail("edit.hollow", object="S2", offset=0.6, voxel_size=0.05,
                    method="modifiers")["error"]["code"] == "empty_offset"
    assert sorted(x.name for x in bpy.data.objects) == names
    assert not [m for m in bpy.data.meshes if m.name.startswith("mf_tmp")]


# ------------------------------------------------------------------ align / scale
def test_align_xy_points_face_normal_down():
    o = _cube("Part")
    o.rotation_euler = (0.4, -0.7, 1.1)
    o.scale = (1.5, 1.5, 1.5)
    o.location = (1, 2, 3)
    bpy.context.view_layer.update()
    top = max(o.data.polygons, key=lambda pl: pl.center.z).index
    r = run("edit.align_xy", object="Part", faces={"index": [top]})
    assert r["faces_used"] == 1 and r["error_deg"] < 1e-3, r
    approx(r["normal_after"], [0, 0, -1], 1e-5)
    o = bpy.data.objects["Part"]
    n = (o.matrix_world.to_3x3().inverted().transposed() @ o.data.polygons[top].normal).normalized()
    approx(list(n), [0, 0, -1], 1e-5)                                   # measured on the object itself
    approx(list(o.matrix_world.translation), [1, 2, 3], 1e-6)           # location and scale kept
    approx(list(o.matrix_world.to_scale()), [1.5, 1.5, 1.5], 1e-5)
    # default = faces selected in the mesh data
    p = _cube("Sel")
    for pl in p.data.polygons:
        pl.select = abs(pl.normal.x - 1.0) < 1e-6
    r = run("edit.align_xy", object="Sel")
    assert r["faces_used"] == 1
    approx(r["normal_before"], [1, 0, 0], 1e-6)
    approx(r["normal_after"], [0, 0, -1], 1e-5)
    p = bpy.data.objects["Sel"]
    for pl in p.data.polygons:
        pl.select = False
    assert run_fail("edit.align_xy", object="Sel")["error"]["code"] == "empty_selection"
    assert run_fail("edit.align_xy", object="Sel", faces={"all": True})["error"]["code"] == "degenerate_normal"
    # area weighting: a big +Y face against a small +X face
    def slab(bm):
        _box(bm, (0.1, 1.0, 1.0))           # +-X faces 1 m2, +-Y faces 0.1 m2
    _obj("W", slab)
    sel = {"or": [{"faces_by_normal": {"direction": [1, 0, 0]}}, {"faces_by_normal": {"direction": [0, 1, 0]}}]}
    r = run("edit.align_xy", object="W", faces=sel)
    assert r["faces_used"] == 2 and r["normal_before"][0] > 0.99, r     # dominated by the large face
    _obj("W2", slab)
    r = run("edit.align_xy", object="W2", faces=sel, use_face_area=False)
    approx(r["normal_before"], [math.sqrt(0.5), math.sqrt(0.5), 0], 1e-5)


def test_scale_to_volume_and_bounds():
    o = _cube("V")
    o.location = (1, 1, 0.5)
    o.scale = (1, 2, 0.5)                                               # 1 m3 world volume
    bpy.context.view_layer.update()
    z0 = 0.25
    target = 2.5e-5                                                     # 25 cm3
    r = run("edit.scale_to_volume", object="V", volume=target, pivot="bbox_bottom")
    approx(r["factor"], target ** (1 / 3), 1e-9)
    assert r["relative_error"] < 5e-3
    vol = run("analyze.mesh", object="V", checks=[])["statistics"]
    assert abs(vol["volume"] - target) / target < 5e-3, vol["volume"]
    approx(vol["bbox_min"][2], z0, 1e-6)                                # bottom stays where it was
    approx([(vol["bbox_min"][i] + vol["bbox_max"][i]) / 2 for i in (0, 1)], [1, 1], 1e-6)
    # two objects, one factor, summed volume; a modifier is part of the measured volume
    a = _cube("A")
    b = _cube("B", 2.0)
    b.location = (5, 0, 0)
    m = a.modifiers.new("Sub", "SUBSURF")
    m.levels = 2
    bpy.context.view_layer.update()
    r = run("edit.scale_to_volume", objects=["A", "B"], volume=1.0, pivot="individual_origins")
    assert abs(r["after"]["volume"] - 1.0) < 5e-3 and 8.0 < r["before"]["volume"] < 9.0
    tot = sum(run("analyze.mesh", object=n, checks=[])["statistics"]["volume"] for n in ("A", "B"))
    assert abs(tot - 1.0) < 5e-3, tot
    a, b = bpy.data.objects["A"], bpy.data.objects["B"]
    approx(list(a.scale), [r["factor"]] * 3, 1e-6)
    approx(list(b.location), [5, 0, 0], 1e-6)                           # individual origins: nothing moves
    # bounds: longest axis by default, explicit axis on request
    c = _cube("L")
    c.scale = (1, 3, 2)
    bpy.context.view_layer.update()
    r = run("edit.scale_to_bounds", object="L", length=0.12)
    assert r["axis"] == "y"
    approx(r["factor"], 0.04, 1e-9)
    approx(r["length_after"], 0.12, 1e-6)
    c = bpy.data.objects["L"]
    approx(list(c.dimensions), [0.04, 0.12, 0.08], 1e-6)
    r = run("edit.scale_to_bounds", object="L", length=0.2, axis="x", pivot="world_origin")
    assert r["axis"] == "x"
    approx(list(bpy.data.objects["L"].dimensions), [0.2, 0.6, 0.4], 1e-6)

    # failures: flat mesh has no volume; user objects are not touched
    def plane(bm):
        bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=0.5)
    _obj("Flat", plane)
    assert run_fail("edit.scale_to_volume", object="Flat", volume=1.0)["error"]["code"] == "zero_volume"
    assert run_fail("edit.scale_to_bounds", object="Flat", length=1.0, axis="z")["error"]["code"] == "zero_extent"
    _cube("User", managed=False)
    assert run_fail("edit.scale_to_bounds", object="User", length=1.0)["error"]["code"] == "not_managed"
