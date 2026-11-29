"""Procedural: Geometry Nodes graph API, deterministic generators, scatter, math surfaces, SDF, tree."""
import json
import math

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from helpers import approx, run, run_fail
from meshforge.core import ids

GX, GY = 9, 7
GRAPH = {
    "name": "Wavy",
    "group_inputs": [{"name": "Geometry", "type": "GEOMETRY"},
                     {"name": "Amplitude", "type": "FLOAT", "default": 0.5, "min": 0.0, "max": 10.0},
                     {"name": "Count", "type": "INT", "default": GX, "min": 2, "max": 100}],
    "nodes": [
        {"id": "grid", "type": "GeometryNodeMeshGrid", "inputs": {"Size X": 4.0, "Size Y": 3.0, "Vertices Y": GY}},
        {"id": "noise", "type": "ShaderNodeTexNoise", "inputs": {"Scale": 1.5}, "properties": {"noise_dimensions": "3D"}},
        {"id": "sep", "type": "ShaderNodeSeparateXYZ"},
        {"id": "mul", "type": "ShaderNodeMath", "properties": {"operation": "MULTIPLY"}},
        {"id": "comb", "type": "ShaderNodeCombineXYZ"},
        {"id": "setpos", "type": "GeometryNodeSetPosition"},
    ],
    "links": [["group_input", "Count", "grid", "Vertices X"],
              ["noise", "Color", "sep", "Vector"],
              ["sep", "X", "mul", 0], ["group_input", "Amplitude", "mul", 1],
              ["mul", "Value", "comb", "Z"],
              ["grid", "Mesh", "setpos", "Geometry"], ["comb", "Vector", "setpos", "Offset"],
              ["setpos", "Geometry", "group_output", "Geometry"]],
}


def _obj(r, i=0):
    return bpy.data.objects[r["objects"][i]["name"]]


def _co(obj):
    a = np.empty(len(obj.data.vertices) * 3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", a)
    return a.reshape(-1, 3)


def _topo(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    d = {"boundary": [e for e in bm.edges if e.is_boundary],
         "nonmanifold": sum(1 for e in bm.edges if not e.is_manifold and not e.is_boundary),
         "noncontiguous": sum(1 for e in bm.edges if e.is_manifold and not e.is_contiguous),
         "volume": bm.calc_volume(signed=True), "degenerate": sum(1 for f in bm.faces if f.calc_area() < 1e-12)}
    # boundary loops = connected components of the boundary-edge graph
    adj = {}
    for e in d["boundary"]:
        a, b = e.verts[0].index, e.verts[1].index
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    seen, loops = set(), 0
    for v in adj:
        if v in seen:
            continue
        loops += 1
        stack = [v]
        while stack:
            x = stack.pop()
            if x not in seen:
                seen.add(x)
                stack.extend(adj[x])
    d["boundary_loops"] = loops
    d["boundary_valence_ok"] = all(len(n) == 2 for n in adj.values())
    d["boundary"] = len(d["boundary"])
    bm.free()
    return d


def _scene_state():
    return {"objects": sorted(o.name for o in bpy.data.objects),
            "node_groups": sorted(g.name for g in bpy.data.node_groups),
            "modifiers": {o.name: [m.name for m in o.modifiers] for o in bpy.data.objects},
            "meshes": {o.name: len(o.data.vertices) for o in bpy.data.objects if o.type == "MESH"}}


def _cube_obj(name="Src", size=0.2):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    bm.to_mesh(me)
    bm.free()
    return ids.new_object(name, me)


# ----------------------------------------------------------------------------- geometry nodes
def test_nodes_create_grid_noise_setposition():
    r = run("proc.nodes_create", **GRAPH)
    obj = _obj(r)
    assert obj.modifiers[0].type == "NODES" and obj.modifiers[0].node_group.name == r["node_group"]
    assert len(obj.data.vertices) == 0                      # base mesh untouched, geometry is procedural
    assert r["invalid_links"] == []
    assert r["evaluated"]["verts"] == GX * GY, r["evaluated"]
    assert r["evaluated"]["faces"] == (GX - 1) * (GY - 1)
    b = r["evaluated"]["bounds"]
    approx(b["min"][:2], [-2.0, -1.5], 1e-5)
    approx(b["max"][:2], [2.0, 1.5], 1e-5)
    assert b["max"][2] - b["min"][2] > 0.02, "noise displacement must move vertices in Z"
    assert b["min"][2] >= 0.0 and b["max"][2] <= 0.5 + 1e-5  # noise colour in [0,1] * amplitude 0.5


def test_nodes_inspect_reports_graph():
    r = run("proc.nodes_create", **GRAPH)
    before = _scene_state()
    i = run("proc.nodes_inspect", object=r["objects"][0]["name"])
    assert _scene_state() == before
    by = {n["id"]: n for n in i["nodes"]}
    assert set(by) == {"group_input", "group_output", "grid", "noise", "sep", "mul", "comb", "setpos"}
    assert by["grid"]["type"] == "GeometryNodeMeshGrid"
    assert by["mul"]["properties"]["operation"] == "MULTIPLY"
    gin = {s["name"]: s for s in by["grid"]["inputs"]}
    assert gin["Vertices Y"]["value"] == GY and gin["Vertices X"]["linked"] is True
    approx(gin["Size X"]["value"], 4.0)
    assert len(i["links"]) == len(GRAPH["links"]) and i["invalid_links"] == []
    assert {"from": "grid", "from_socket": "Mesh", "to": "setpos", "to_socket": "Geometry", "valid": True} in i["links"]
    inputs = {s["name"]: s for s in i["inputs"]}
    approx(inputs["Amplitude"]["value"], 0.5)
    assert inputs["Count"]["value"] == GX and inputs["Geometry"]["type"] == "GEOMETRY"
    assert i["evaluated"]["verts"] == GX * GY


def test_nodes_set_input_changes_evaluated_mesh():
    r = run("proc.nodes_create", **GRAPH)
    name = r["objects"][0]["name"]
    rev = r["objects"][0]["revision"]
    s = run("proc.nodes_set_input", object=name, inputs={"Count": 12, "Amplitude": 2.0})
    assert s["evaluated"]["verts"] == 12 * GY
    assert s["objects"][0]["revision"] > rev
    assert s["evaluated"]["bounds"]["max"][2] > 0.5         # amplitude 2.0 > previous cap of 0.5
    # clamped to declared max
    s = run("proc.nodes_set_input", object=name, inputs={"Count": 1000})
    assert s["evaluated"]["verts"] == 100 * GY
    f = run_fail("proc.nodes_set_input", object=name, inputs={"Nope": 1.0})
    assert f["error"]["code"] == "unknown_input"
    f = run_fail("proc.nodes_set_input", object=name, inputs={"Count": 2.5})
    assert f["error"]["code"] == "bad_value"
    assert run("proc.nodes_inspect", object=name)["evaluated"]["verts"] == 100 * GY


def test_nodes_apply_makes_real_mesh():
    r = run("proc.nodes_create", **GRAPH)
    name = r["objects"][0]["name"]
    ev = run("proc.nodes_inspect", object=name)["evaluated"]
    a = run("proc.nodes_apply", object=name)
    obj = bpy.data.objects[name]
    assert len(obj.modifiers) == 0
    assert len(obj.data.vertices) == ev["verts"] == GX * GY
    assert len(obj.data.polygons) == ev["faces"] and a["metrics"]["tris"] == ev["tris"]
    approx(a["metrics"]["bounds"]["max"], ev["bounds"]["max"], 1e-5)
    assert "Wavy" not in bpy.data.node_groups               # unused group removed
    assert ids.is_managed(obj)
    assert run_fail("proc.nodes_apply", object=name)["error"]["code"] == "no_gn_modifier"


def test_nodes_apply_requires_first_in_stack():
    src = _cube_obj("Host", 1.0)
    src.modifiers.new("Sub", "SUBSURF")
    g = dict(GRAPH, object="Host")
    run("proc.nodes_create", **g)
    f = run_fail("proc.nodes_apply", object="Host")
    assert f["error"]["code"] == "modifier_order"
    assert [m.type for m in bpy.data.objects["Host"].modifiers] == ["SUBSURF", "NODES"]


def _expect_reject(code, **override):
    host = _cube_obj("Host", 1.0)
    before = _scene_state()
    f = run_fail("proc.nodes_create", **dict(GRAPH, object="Host", **override))
    assert f["error"]["code"] == code, f["error"]
    assert _scene_state() == before, "failed nodes_create must leave no trace"
    assert len(bpy.data.objects["Host"].data.vertices) == 8


def test_nodes_reject_unknown_node_type():
    _expect_reject("unknown_node_type", nodes=GRAPH["nodes"] + [{"id": "x", "type": "GeometryNodeDoesNotExist"}])


def test_nodes_reject_disallowed_node_types():
    for t in ("GeometryNodeImportOBJ", "GeometryNodeGroup", "CompositorNodeBlur", "GeometryNodeSimulationInput"):
        bpy.ops.wm.read_homefile(use_empty=True)
        _expect_reject("node_type_not_allowed", nodes=GRAPH["nodes"] + [{"id": "x", "type": t}])
    bpy.ops.wm.read_homefile(use_empty=True)
    # a shader-only node passes the prefix filter but Blender refuses it in a geometry tree
    _expect_reject("unknown_node_type", nodes=GRAPH["nodes"] + [{"id": "x", "type": "ShaderNodeBsdfPrincipled"}])


def test_nodes_reject_unknown_socket():
    _expect_reject("unknown_socket", links=GRAPH["links"] + [["grid", "NoSuchSocket", "setpos", "Geometry"]])
    bpy.ops.wm.read_homefile(use_empty=True)
    _expect_reject("unknown_socket", links=GRAPH["links"] + [["grid", 99, "setpos", "Geometry"]])
    bpy.ops.wm.read_homefile(use_empty=True)
    nodes = [dict(n) for n in GRAPH["nodes"]]
    nodes[0] = dict(nodes[0], inputs={"Bogus Input": 1.0})
    _expect_reject("unknown_socket", nodes=nodes)


def test_nodes_reject_bad_property():
    def with_prop(props):
        nodes = [dict(n) for n in GRAPH["nodes"]]
        nodes[3] = dict(nodes[3], properties=props)
        return nodes
    _expect_reject("property_not_allowed", nodes=with_prop({"no_such_prop": 1}))
    for bad in ({"parent": "grid"}, {"location": [0, 0]}, {"name": "evil"}, {"inputs": []}, {"bl_idname": "x"}):
        bpy.ops.wm.read_homefile(use_empty=True)
        _expect_reject("property_not_allowed", nodes=with_prop(bad))
    bpy.ops.wm.read_homefile(use_empty=True)
    _expect_reject("bad_value", nodes=with_prop({"operation": "NOT_AN_OPERATION"}))
    bpy.ops.wm.read_homefile(use_empty=True)
    _expect_reject("bad_value", nodes=with_prop({"use_clamp": "yes"}))


def test_nodes_reject_invalid_link_and_values():
    # geometry -> float socket: Blender marks the link invalid
    _expect_reject("invalid_link", links=GRAPH["links"] + [["grid", "Mesh", "mul", 1]])
    bpy.ops.wm.read_homefile(use_empty=True)
    nodes = [dict(n) for n in GRAPH["nodes"]]
    nodes[0] = dict(nodes[0], inputs={"Vertices Y": "seven"})
    _expect_reject("bad_value", nodes=nodes)
    bpy.ops.wm.read_homefile(use_empty=True)
    _expect_reject("unknown_node", links=GRAPH["links"] + [["ghost", "Mesh", "setpos", "Geometry"]])
    bpy.ops.wm.read_homefile(use_empty=True)
    _expect_reject("bad_interface", group_outputs=[{"name": "V", "type": "FLOAT"}])


def test_nodes_create_refuses_unmanaged_object():
    me = bpy.data.meshes.new("User")
    o = bpy.data.objects.new("User", me)
    bpy.context.scene.collection.objects.link(o)
    f = run_fail("proc.nodes_create", **dict(GRAPH, object="User"))
    assert f["error"]["code"] == "not_managed"
    assert len(o.modifiers) == 0 and len(bpy.data.node_groups) == 0


# ----------------------------------------------------------------------------- determinism
def test_seed_repeatability_all_generators():
    cases = [("proc.terrain", {"resolution": 24, "erosion_iterations": 4}),
             ("proc.rock", {"subdivisions": 3}),
             ("proc.tree_simple", {"levels": 2, "leaves": True})]
    for op, params in cases:
        a = _co(_obj(run(op, name="A", seed=5, **params)))
        b = _co(_obj(run(op, name="B", seed=5, **params)))
        c = _co(_obj(run(op, name="C", seed=6, **params)))
        assert a.shape == b.shape and np.array_equal(a, b), f"{op}: same seed must give identical vertices"
        assert a.shape != c.shape or not np.array_equal(a, c), f"{op}: different seed must differ"
        assert a.shape != c.shape or np.abs(a - c).max() > 1e-3, f"{op}: seed change too small"


def test_provenance_properties_recorded():
    r = run("proc.rock", name="R", seed=42, radius=0.8)
    o = _obj(r)
    assert o["mf_generator"] == "proc.rock" and o["mf_seed"] == 42 and r["seed"] == 42
    params = json.loads(o["mf_params"])
    assert params["radius"] == 0.8 and params["seed"] == 42 and params["subdivisions"] == 4
    assert ids.is_managed(o)
    t = _obj(run("proc.terrain", name="T", seed=1, resolution=8))
    assert t["mf_generator"] == "proc.terrain" and json.loads(t["mf_params"])["resolution"] == 8


# ----------------------------------------------------------------------------- terrain / rock
def test_terrain_counts_bounds_and_height_range():
    r = run("proc.terrain", name="T", seed=3, size=[20, 10], resolution=40, resolution_y=20,
            height_min=-1.5, height_max=4.0)
    o = _obj(r)
    m = r["metrics"]
    assert m["verts"] == 41 * 21 == len(o.data.vertices) and m["faces"] == 40 * 20 and m["tris"] == 2 * 40 * 20
    co = _co(o)
    approx([co[:, 0].min(), co[:, 0].max(), co[:, 1].min(), co[:, 1].max()], [-10, 10, -5, 5], 1e-5)
    approx(float(co[:, 2].min()), -1.5, 1e-5)
    approx(float(co[:, 2].max()), 4.0, 1e-5)
    approx(m["bounds"]["min"], [-10, -5, -1.5], 1e-5)
    assert np.unique(np.round(co[:, 2], 3)).size > 100, "terrain must not be flat/stepped"
    assert all(p.normal.z > 0 for p in o.data.polygons), "faces must point up"
    assert len(o.data.uv_layers) == 1
    assert run_fail("proc.terrain", height_min=2, height_max=1)["error"]["code"] == "invalid_params"
    assert run_fail("proc.terrain", resolution=1)["status"] == "invalid"


def test_terrain_erosion_reduces_slopes_and_terraces_quantize():
    def max_slope(o, nx):
        z = _co(o)[:, 2].reshape(nx + 1, nx + 1)
        return max(np.abs(np.diff(z, axis=0)).max(), np.abs(np.diff(z, axis=1)).max())

    def rough(o, nx):
        z = _co(o)[:, 2].reshape(nx + 1, nx + 1).astype(np.float64)
        return float(np.abs(np.diff(z, n=2, axis=0)).mean())
    kw = dict(seed=9, resolution=48, size=[10, 10], height_max=5.0, octaves=6, gain=0.6)
    raw = _obj(run("proc.terrain", name="Raw", erosion_iterations=0, **kw))
    ero = _obj(run("proc.terrain", name="Ero", erosion_iterations=60, erosion_talus=0.3, **kw))
    assert rough(ero, 48) < 0.85 * rough(raw, 48), (rough(ero, 48), rough(raw, 48))
    assert max_slope(ero, 48) < max_slope(raw, 48)
    ter = _obj(run("proc.terrain", name="Ter", erosion_iterations=0, terraces=5, terrace_sharpness=1.0, **kw))
    z = _co(ter)[:, 2] / 5.0 * 5          # in terrace units (height 5, 5 steps)
    near_step = np.abs(z - np.round(z)) < 0.1
    assert near_step.mean() > 0.6, f"only {near_step.mean():.2f} of vertices sit on terrace levels"
    zr = _co(raw)[:, 2]
    assert (np.abs(zr - np.round(zr)) < 0.1).mean() < 0.4


def test_rock_closed_displaced_and_faceted():
    r = run("proc.rock", name="Rock", seed=2, radius=1.0, scale=[1, 1, 1], subdivisions=4, facets=8, facet_depth=0.3)
    o = _obj(r)
    m = r["metrics"]
    assert m["verts"] == 10 * 4 ** 3 + 2 and m["faces"] == m["tris"] == 20 * 4 ** 3
    t = _topo(o)
    assert t["boundary"] == 0 and t["nonmanifold"] == 0 and t["noncontiguous"] == 0 and m["watertight"] is True
    rad = np.linalg.norm(_co(o), axis=1)
    assert rad.max() <= 1.0 + 0.22 + 1e-5 and rad.min() >= 0.4
    assert rad.std() > 0.02, "rock must not be a sphere"
    sphere = 4 / 3 * math.pi
    assert 0.5 * sphere < t["volume"] < 1.15 * sphere
    approx(m["volume"], t["volume"], 1e-5)
    # facets: with zero noise, vertices cut by a plane are exactly coplanar -> many faces share a normal
    f = _obj(run("proc.rock", name="Facet", seed=2, radius=1.0, scale=[1, 1, 1], noise_strength=0.0, facets=6,
                 facet_depth=0.4))
    normals = np.array([tuple(p.normal) for p in f.data.polygons])
    co = _co(f)
    flat = np.abs(np.linalg.norm(co, axis=1) - 1.0) > 1e-4          # vertices moved off the unit sphere
    assert flat.sum() > 50
    _, counts = np.unique(np.round(normals, 3), axis=0, return_counts=True)
    assert counts.max() > 20, "expected at least one flat facet made of many coplanar triangles"


# ----------------------------------------------------------------------------- scatter / arrays
def _surface_bvh(obj):
    """BVH over exactly the triangles the op samples (mesh loop triangles, world space)."""
    me = obj.data
    me.calc_loop_triangles()
    verts = [obj.matrix_world @ v.co for v in me.vertices]
    return BVHTree.FromPolygons(verts, [tuple(t.vertices) for t in me.loop_triangles])


def _min_pair_distance(pts):
    P = np.asarray(pts, dtype=np.float64)
    d = np.linalg.norm(P[:, None, :] - P[None, :, :], axis=2)
    d[np.diag_indices(len(P))] = np.inf
    return float(d.min())


def test_scatter_density_min_distance_on_surface():
    terr = _obj(run("proc.terrain", name="Ground", seed=4, size=[10, 10], resolution=20, height_max=1.5))
    _cube_obj("Src", 0.2)
    before_co = _co(terr).copy()
    terr.data.calc_loop_triangles()
    area = sum(t.area for t in terr.data.loop_triangles)      # the op samples the triangulated surface
    r = run("proc.scatter", object="Src", surface="Ground", name="Sc", seed=1, density=1.0, min_distance=0.5)
    m = r["metrics"]
    approx(m["surface_area"], area, 1e-3 * area)
    target = round(area)
    assert m["requested"] == target
    assert abs(m["placed"] - target) <= 0.1 * target, (m["placed"], target)
    insts = [bpy.data.objects[n] for n in r["instance_names"]]
    assert len(insts) == m["placed"] == m["instances"]
    pts = [tuple(o.matrix_world.translation) for o in insts]
    assert _min_pair_distance(pts) >= 0.5 - 1e-6, _min_pair_distance(pts)
    bvh = _surface_bvh(terr)
    aligned = 0
    for o in insts:
        loc, nrm, _, dist = bvh.find_nearest(o.matrix_world.translation)
        assert dist < 1e-4, dist
        z = (o.matrix_world.to_3x3() @ Vector((0, 0, 1))).normalized()
        aligned += z.dot(nrm) > 0.9999
    # nearest-face lookup can pick the neighbour for points on a shared edge, hence not 100 %
    assert aligned >= 0.9 * len(insts), f"only {aligned}/{len(insts)} instances follow the surface normal"
    assert all(o.data is bpy.data.objects["Src"].data for o in insts), "instances must share mesh data"
    assert all(ids.is_managed(o) for o in insts)
    root = bpy.data.objects["Sc"]
    assert root.type == "EMPTY" and root["mf_generator"] == "proc.scatter" and root["mf_seed"] == 1
    approx(r["points"][0], list(pts[0]), 1e-5)
    assert np.array_equal(_co(terr), before_co), "surface must not be modified"


def test_scatter_deterministic_and_seeded():
    run("proc.terrain", name="Ground", seed=4, size=[8, 8], resolution=8, height_max=1.0)
    _cube_obj("Src", 0.2)
    kw = dict(object="Src", surface="Ground", density=0.8, min_distance=0.4, scale_range=[0.5, 1.5])
    a = run("proc.scatter", name="A", seed=3, **kw)
    b = run("proc.scatter", name="B", seed=3, **kw)
    c = run("proc.scatter", name="C", seed=4, **kw)
    assert a["points"] == b["points"]
    assert a["points"] != c["points"]
    ma = [tuple(round(v, 6) for row in bpy.data.objects[n].matrix_world for v in row) for n in a["instance_names"]]
    mb = [tuple(round(v, 6) for row in bpy.data.objects[n].matrix_world for v in row) for n in b["instance_names"]]
    assert ma == mb
    scales = [bpy.data.objects[n].matrix_world.to_scale().x for n in a["instance_names"]]
    assert min(scales) >= 0.5 - 1e-5 and max(scales) <= 1.5 + 1e-5 and max(scales) - min(scales) > 0.3


def test_scatter_slope_mask_rejects_and_height_mask_filters():
    def plane(name, rot_x, z):
        me = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_grid(bm, x_segments=4, y_segments=4, size=2.0)
        bm.to_mesh(me)
        bm.free()
        o = ids.new_object(name, me)
        o.rotation_euler.x = rot_x
        o.location.z = z
        return o
    plane("Tilt", math.radians(60), 0.0)
    bpy.context.view_layer.update()
    src = _cube_obj("Src", 0.2)
    n_before = len(bpy.data.objects)
    f = run_fail("proc.scatter", object="Src", surface="Tilt", name="None", density=2.0, slope_range=[0.0, 0.5])
    assert f["error"]["code"] == "empty_result" and len(bpy.data.objects) == n_before
    ok = run("proc.scatter", object="Src", surface="Tilt", name="Steep", density=2.0, slope_range=[1.0, 1.1])
    assert ok["metrics"]["placed"] == 32                     # 16 m^2 * 2, no mask loss, no min distance
    h = run("proc.scatter", object="Src", surface="Tilt", name="High", density=4.0, height_range=[0.5, 10.0],
            output="joined", align_to_normal=False, rotation_range=[0, 0])
    zs = [p[2] for p in h["points"]]
    assert min(zs) >= 0.5 and 0 < len(zs) < 64
    j = bpy.data.objects["High"]
    assert j.type == "MESH" and len(j.data.vertices) == 8 * len(zs) and len(j.data.polygons) == 6 * len(zs)
    assert h["metrics"]["verts"] == 8 * len(zs) and h["instance_names"] == []
    # every copy is an axis-aligned 0.2 cube centred on its point
    co = _co(j).reshape(len(zs), 8, 3)
    approx(co.mean(axis=1).tolist()[0], h["points"][0], 1e-5)
    approx(float(np.ptp(co[0], axis=0).max()), 0.2, 1e-5)
    assert len(bpy.data.objects["Src"].data.vertices) == 8   # (re-fetch: rollback re-creates objects)
    assert run_fail("proc.scatter", object="Src", surface="Tilt", density=1000.0)["error"]["code"] == "too_many_instances"


def test_array_pattern_grid_radial_curve():
    src = _cube_obj("Src", 0.2)
    g = run("proc.array_pattern", object="Src", mode="grid", name="G", grid_count=[4, 3, 2], spacing=[1.0, 2.0, 0.5],
            center=[1, 0, 0])
    assert g["metrics"]["instances"] == 24 and len(g["instance_names"]) == 24
    P = np.array(g["points"])
    approx(P.min(axis=0).tolist(), [1, 0, 0], 1e-6)
    approx(P.max(axis=0).tolist(), [4, 4, 0.5], 1e-6)
    assert len({tuple(p) for p in g["points"]}) == 24
    r = run("proc.array_pattern", object="Src", mode="radial", name="R", count=6, radius=2.0, output="joined")
    assert r["metrics"]["verts"] == 48 and r["metrics"]["faces"] == 36
    P = np.array(r["points"])
    approx(np.linalg.norm(P[:, :2], axis=1).tolist(), [2.0] * 6, 1e-5)
    ang = np.sort(np.arctan2(P[:, 1], P[:, 0]) % (2 * math.pi))
    approx(np.diff(ang).tolist(), [math.pi / 3] * 5, 1e-5)
    approx(r["metrics"]["step_angle"], math.pi / 3, 1e-6)
    # joined radial copies are rotated: bounds of a rotated 0.2 cube ring
    co = _co(bpy.data.objects["R"]).reshape(6, 8, 3)
    approx(np.linalg.norm(co.mean(axis=1)[:, :2], axis=1).tolist(), [2.0] * 6, 1e-5)
    c = run("proc.array_pattern", object="Src", mode="curve", name="C", count=5,
            path_points=[[0, 0, 0], [4, 0, 0], [4, 4, 0]])
    approx(c["metrics"]["path_length"], 8.0, 1e-6)
    approx(sum(c["points"], []), [0, 0, 0, 2, 0, 0, 4, 0, 0, 4, 2, 0, 4, 4, 0], 1e-6)
    last = bpy.data.objects[c["instance_names"][-1]]
    approx(list(last.matrix_world.to_3x3() @ Vector((1, 0, 0))), [0, 1, 0], 1e-5)   # +X follows tangent
    assert len(src.data.vertices) == 8


def test_array_pattern_along_curve_object_and_errors():
    _cube_obj("Src", 0.2)
    cu = bpy.data.curves.new("Path", "CURVE")
    cu.dimensions = "3D"
    sp = cu.splines.new("POLY")
    sp.points.add(2)
    for pt, co in zip(sp.points, [(0, 0, 0), (0, 3, 0), (0, 3, 3)]):
        pt.co = (*co, 1.0)
    cobj = bpy.data.objects.new("Path", cu)
    bpy.context.scene.collection.objects.link(cobj)
    cobj.location = (5, 0, 0)
    bpy.context.view_layer.update()
    c = run("proc.array_pattern", object="Src", mode="curve", curve="Path", count=4, name="OnCurve")
    approx(c["metrics"]["path_length"], 6.0, 1e-5)
    approx(sum(c["points"], []), [5, 0, 0, 5, 2, 0, 5, 3, 1, 5, 3, 3], 1e-5)
    n = len(bpy.data.objects)
    assert run_fail("proc.array_pattern", object="Src", mode="curve", count=4)["error"]["code"] == "invalid_params"
    assert run_fail("proc.array_pattern", object="Src", mode="grid", grid_count=[100, 100, 10])["error"]["code"] == "too_many_instances"
    assert run_fail("proc.array_pattern", object="Missing", mode="grid")["error"]["code"] == "not_found"
    assert len(bpy.data.objects) == n


# ----------------------------------------------------------------------------- math surfaces
def test_math_surface_mobius_one_boundary_loop():
    U, V = 48, 6
    r = run("proc.math_surface", kind="mobius", name="Mob", segments_u=U, segments_v=V, radius=1.0, width=0.6)
    m = r["metrics"]
    assert m["verts"] == U * (V + 1) and m["faces"] == U * V
    assert m["closed"] is False and m["orientable"] is False and m["self_intersecting"] is False
    t = _topo(_obj(r))
    assert t["boundary"] == 2 * U == m["boundary_edges"]
    assert t["boundary_loops"] == 1 and t["boundary_valence_ok"], t     # a cylinder would have 2 loops
    assert t["nonmanifold"] == 0 and t["degenerate"] == 0
    assert t["noncontiguous"] > 0, "a Moebius strip cannot have globally consistent winding"
    # Euler characteristic of a Moebius band is 0
    me = _obj(r).data
    assert len(me.vertices) - len(me.edges) + len(me.polygons) == 0
    assert run_fail("proc.math_surface", kind="mobius", radius=0.2, width=0.6)["error"]["code"] == "invalid_params"


def test_math_surface_torus_knot_closed_tube():
    U, V = 120, 10
    r = run("proc.math_surface", kind="torus_knot", name="Knot", p=2, q=3, segments_u=U, segments_v=V,
            radius=1.0, minor_radius=0.4, tube_radius=0.08)
    m = r["metrics"]
    assert m["verts"] == U * V and m["faces"] == U * V and m["watertight"] is True
    t = _topo(_obj(r))
    assert t["boundary"] == 0 and t["nonmanifold"] == 0 and t["noncontiguous"] == 0 and t["degenerate"] == 0
    me = _obj(r).data
    assert len(me.vertices) - len(me.edges) + len(me.polygons) == 0      # torus topology
    assert t["volume"] > 0, "tube must be wound outward"
    # volume ~ pi r^2 * knot length (length computed numerically from the same curve)
    s = np.linspace(0, 2 * math.pi, 20001)
    w = 1.0 + 0.4 * np.cos(3 * s)
    c = np.stack([w * np.cos(2 * s), w * np.sin(2 * s), 0.4 * np.sin(3 * s)], axis=1)
    length = np.linalg.norm(np.diff(c, axis=0), axis=1).sum()
    expect = math.pi * 0.08 ** 2 * length
    assert abs(t["volume"] - expect) / expect < 0.08, (t["volume"], expect)
    approx(m["bounds"]["max"][2], 0.48, 0.01)
    for bad in ({"p": 2, "q": 4}, {"tube_radius": 0.5}, {"minor_radius": 1.5}):
        assert run_fail("proc.math_surface", kind="torus_knot", **bad)["error"]["code"] == "invalid_params"


def test_math_surface_klein_supershape_heightfield():
    k = run("proc.math_surface", kind="klein", name="Klein", segments_u=64, segments_v=24, radius=1.0, tube_radius=0.3)
    mk = k["metrics"]
    assert mk["verts"] == 64 * 24 and mk["faces"] == 64 * 24
    assert mk["self_intersecting"] is True and mk["orientable"] is False and mk["closed"] is True
    assert mk["boundary_edges"] == 0 and mk["non_manifold_edges"] == 0 and "volume" not in mk
    tk = _topo(_obj(k))
    assert tk["boundary"] == 0 and tk["noncontiguous"] > 0
    me = _obj(k).data
    assert len(me.vertices) - len(me.edges) + len(me.polygons) == 0      # Klein bottle: chi = 0
    assert _obj(k)["mf_self_intersecting"] == True  # noqa: E712
    # supershape with m=0, n=1 is exactly a sphere
    U, V = 48, 24
    s = run("proc.math_surface", kind="supershape", name="Sph", m1=0, m2=0, n=[1, 1, 1], segments_u=U, segments_v=V,
            radius=2.0)
    ms = s["metrics"]
    assert ms["verts"] == U * (V - 1) + 2 and ms["faces"] == U * V and ms["tris"] == 2 * U * (V - 2) + 2 * U
    # r = (|cos0|^1 + |sin0|^1)^-1 = 1 for both angles -> sphere of radius 2
    approx(np.linalg.norm(_co(_obj(s)), axis=1).tolist(), [2.0] * ms["verts"], 1e-4)
    ts = _topo(_obj(s))
    assert ts["boundary"] == 0 and ts["nonmanifold"] == 0 and ts["noncontiguous"] == 0
    assert abs(ts["volume"] - 4 / 3 * math.pi * 8) / (4 / 3 * math.pi * 8) < 0.02 and ts["volume"] > 0
    star = run("proc.math_surface", kind="supershape", name="Star", m1=5, m2=5, n=[0.5, 1.7, 1.7], segments_u=60,
               segments_v=30)
    rad = np.linalg.norm(_co(_obj(star)), axis=1)
    assert rad.max() / rad.min() > 1.3 and star["metrics"]["watertight"] is True
    assert run_fail("proc.math_surface", kind="supershape", n=[0, 1, 1])["error"]["code"] == "invalid_params"
    h = run("proc.math_surface", kind="heightfield", name="HF", segments_u=40, segments_v=20, size=[4, 2],
            amplitude=0.25, frequency=[1.0, 1.0])
    mh = h["metrics"]
    assert mh["verts"] == 41 * 21 and mh["faces"] == 800 and mh["closed"] is False
    approx(mh["bounds"]["min"], [-2, -1, -0.25], 1e-5)
    approx(mh["bounds"]["max"], [2, 1, 0.25], 1e-5)
    assert _topo(_obj(h))["boundary_loops"] == 1
    assert run_fail("proc.math_surface", kind="nonsense")["status"] == "invalid"


# ----------------------------------------------------------------------------- SDF
def _sdf(name, prims, res=48, **kw):
    r = run("proc.sdf", name=name, primitives=prims, resolution=res, **kw)
    return r, _topo(_obj(r))


def _assert_watertight(r, t):
    assert t["boundary"] == 0 and t["nonmanifold"] == 0 and t["noncontiguous"] == 0, t
    assert r["metrics"]["watertight"] is True and r["metrics"]["capped_at_bounds"] is False
    assert t["volume"] > 0, "normals must point outward"
    assert r["metrics"]["faces"] == r["metrics"]["tris"] > 0


def test_sdf_sphere_watertight_volume():
    R = 0.75
    r, t = _sdf("S", [{"type": "sphere", "radius": R, "position": [0.3, -0.2, 0.1]}], res=48)
    _assert_watertight(r, t)
    exact = 4 / 3 * math.pi * R ** 3
    assert abs(t["volume"] - exact) / exact < 0.03, (t["volume"], exact)
    approx(r["metrics"]["volume"], t["volume"], 1e-4)
    rad = np.linalg.norm(_co(_obj(r)) - np.array([0.3, -0.2, 0.1], dtype=np.float32), axis=1)
    assert abs(rad - R).max() < 0.01, abs(rad - R).max()     # vertices lie on the sphere (linear interp of exact SDF)
    me = _obj(r).data
    assert len(me.vertices) - len(me.edges) + len(me.polygons) == 2      # genus 0
    approx(r["metrics"]["bounds"]["max"], [0.3 + R, -0.2 + R, 0.1 + R], 0.01)
    # finer grid converges
    r2, t2 = _sdf("S2", [{"type": "sphere", "radius": R}], res=80)
    assert abs(t2["volume"] - exact) < abs(t["volume"] - exact) + 1e-4
    assert abs(t2["volume"] - exact) / exact < 0.01


def test_sdf_primitive_volumes():
    box, tb = _sdf("B", [{"type": "box", "size": [1.0, 0.6, 0.4]}], res=64)
    _assert_watertight(box, tb)
    assert abs(tb["volume"] - 0.24) / 0.24 < 0.04, tb["volume"]
    cyl, tc = _sdf("C", [{"type": "cylinder", "radius": 0.4, "height": 1.2}], res=64)
    _assert_watertight(cyl, tc)
    ec = math.pi * 0.16 * 1.2
    assert abs(tc["volume"] - ec) / ec < 0.04, (tc["volume"], ec)
    cap, tcap = _sdf("K", [{"type": "capsule", "radius": 0.3, "height": 1.0, "rotation": [0, math.pi / 2, 0]}], res=64)
    _assert_watertight(cap, tcap)
    ek = math.pi * 0.09 * 1.0 + 4 / 3 * math.pi * 0.027
    assert abs(tcap["volume"] - ek) / ek < 0.03, (tcap["volume"], ek)
    b = cap["metrics"]["bounds"]
    approx([b["max"][0], b["max"][1], b["max"][2]], [0.8, 0.3, 0.3], 0.01)   # rotated onto X
    tor, tt = _sdf("T", [{"type": "torus", "radius": 0.6, "minor_radius": 0.2}], res=72)
    _assert_watertight(tor, tt)
    et = 2 * math.pi ** 2 * 0.6 * 0.04
    assert abs(tt["volume"] - et) / et < 0.03, (tt["volume"], et)
    me = _obj(tor).data
    assert len(me.vertices) - len(me.edges) + len(me.polygons) == 0      # genus 1


def test_sdf_boolean_and_smooth_union_volumes():
    R, d = 0.5, 0.6
    a = {"type": "sphere", "radius": R, "position": [-d / 2, 0, 0]}
    b = {"type": "sphere", "radius": R, "position": [d / 2, 0, 0]}
    v1 = 4 / 3 * math.pi * R ** 3
    lens = math.pi * (2 * R - d) ** 2 * (d * d + 4 * d * R) / (12 * d)      # sphere-sphere intersection
    bounds = dict(bounds_min=[-1.2, -0.8, -0.8], bounds_max=[1.2, 0.8, 0.8])  # same grid for every variant
    hard, th = _sdf("U", [a, b], res=72, **bounds)
    _assert_watertight(hard, th)
    assert abs(th["volume"] - (2 * v1 - lens)) / (2 * v1 - lens) < 0.03, (th["volume"], 2 * v1 - lens)
    smooth, tsm = _sdf("SU", [a, dict(b, k=0.2)], res=72, **bounds)
    _assert_watertight(smooth, tsm)
    assert th["volume"] < tsm["volume"] < 2 * v1, (th["volume"], tsm["volume"], 2 * v1)
    assert tsm["volume"] - th["volume"] > 0.005, "smooth union must add a visible fillet"
    assert max(v1, v1) < th["volume"] < 2 * v1
    inter, ti = _sdf("I", [a, dict(b, op="intersect")], res=72, **bounds)
    _assert_watertight(inter, ti)
    assert abs(ti["volume"] - lens) / lens < 0.05, (ti["volume"], lens)
    sub, ts = _sdf("D", [a, dict(b, op="subtract")], res=72, **bounds)
    _assert_watertight(sub, ts)
    assert abs(ts["volume"] - (v1 - lens)) / (v1 - lens) < 0.04, (ts["volume"], v1 - lens)
    ssub, tss = _sdf("SD", [a, dict(b, op="subtract", k=0.15)], res=72, **bounds)
    _assert_watertight(ssub, tss)
    assert tss["volume"] < ts["volume"]                                   # smooth subtract removes more
    sint, tsi = _sdf("SI", [a, dict(b, op="intersect", k=0.15)], res=72, **bounds)
    assert 0 < tsi["volume"] < ti["volume"]


def test_sdf_errors_caps_and_provenance():
    n = len(bpy.data.objects)
    f = run_fail("proc.sdf", primitives=[{"type": "sphere", "op": "subtract"}])
    assert f["error"]["code"] == "invalid_params"
    f = run_fail("proc.sdf", primitives=[{"type": "torus", "radius": 0.2, "minor_radius": 0.3}])
    assert f["error"]["code"] == "invalid_params"
    f = run_fail("proc.sdf", primitives=[{"type": "sphere", "radius": 0.2}],
                 bounds_min=[2, 2, 2], bounds_max=[3, 3, 3])
    assert f["error"]["code"] == "empty_result"
    assert run_fail("proc.sdf", primitives=[{"type": "pyramid"}])["status"] == "invalid"
    assert run_fail("proc.sdf", primitives=[])["status"] == "invalid"
    assert len(bpy.data.objects) == n
    # sphere poking out of explicit bounds is capped: still closed, warning issued
    from meshforge.core import executor
    env = executor.execute("proc.sdf", {"name": "Cap", "primitives": [{"type": "sphere", "radius": 0.5}],
                                        "resolution": 40, "bounds_min": [-1, -1, -1], "bounds_max": [1, 1, 0.25]})
    assert env["status"] == "ok" and any("capped" in w for w in env["warnings"])
    cap = bpy.data.objects["Cap"]
    t = _topo(cap)
    assert t["boundary"] == 0 and t["nonmanifold"] == 0 and env["result"]["metrics"]["capped_at_bounds"] is True
    full = 4 / 3 * math.pi * 0.125
    assert 0.5 * full < t["volume"] < 0.95 * full
    assert cap["mf_generator"] == "proc.sdf" and json.loads(cap["mf_params"])["resolution"] == 40
    # determinism: identical params -> identical arrays
    a = _co(_obj(run("proc.sdf", name="A", primitives=[{"type": "box"}], resolution=24)))
    b = _co(_obj(run("proc.sdf", name="B", primitives=[{"type": "box"}], resolution=24)))
    assert np.array_equal(a, b)


# ----------------------------------------------------------------------------- tree
def test_tree_deterministic_structure():
    kw = dict(levels=2, branches=3, segments=5, sides=6, height=3.0, trunk_radius=0.2)
    r = run("proc.tree_simple", name="T1", seed=8, **kw)
    m = r["metrics"]
    nb = 1 + 3 + 9
    assert m["branches"] == nb and m["leaf_cards"] == 0
    assert m["verts"] == nb * (5 * 6 + 1) and m["faces"] == nb * (1 + 4 * 6 + 6)
    t = _topo(_obj(r))
    assert t["boundary"] == 0 and t["nonmanifold"] == 0 and t["noncontiguous"] == 0 and m["watertight"] is True
    assert t["volume"] > 0, "tubes must be wound outward"
    trunk = math.pi * 0.2 ** 2 * 3.0
    assert 0.3 * trunk < t["volume"] < 2.5 * trunk
    co = _co(_obj(r))
    assert abs(co[:, 2].min()) < 0.2   # base ring is perpendicular to the (wobbled) first tangent
    assert 2.5 < co[:, 2].max() < 7.0
    assert max(np.abs(co[:, 0]).max(), np.abs(co[:, 1]).max()) > 0.6, "branches must spread sideways"
    r2 = run("proc.tree_simple", name="T2", seed=8, **kw)
    assert np.array_equal(co, _co(_obj(r2)))
    faces1 = [tuple(p.vertices) for p in _obj(r).data.polygons]
    faces2 = [tuple(p.vertices) for p in _obj(r2).data.polygons]
    assert faces1 == faces2
    r3 = run("proc.tree_simple", name="T3", seed=9, **kw)
    assert not np.array_equal(co, _co(_obj(r3)))
    # ctx.seed participates: executor seed shifts the effective seed
    from meshforge.core import executor
    e = executor.execute("proc.tree_simple", dict(kw, name="T4", seed=7), seed=1)
    assert e["status"] == "ok" and e["result"]["seed"] == 8
    assert np.array_equal(co, _co(bpy.data.objects["T4"]))


def test_tree_leaves_and_limits():
    r = run("proc.tree_simple", name="L", seed=1, levels=2, branches=2, leaves=True, leaves_per_tip=3, leaf_size=0.3)
    m = r["metrics"]
    tips = 4
    assert m["branches"] == 7 and m["leaf_cards"] == tips * 3
    me = _obj(r).data
    flags = [d.value for d in me.attributes["mf_leaf"].data]
    assert sum(flags) == 12 and flags[-12:] == [1] * 12
    leaf_polys = [p for p, f in zip(me.polygons, flags) if f]
    assert all(len(p.vertices) == 4 and 0.3 * 0.09 * 0.6 < p.area < 0.09 * 1.2 ** 2 * 0.61 for p in leaf_polys)
    assert m["boundary_edges"] == 12 * 4 and m["watertight"] is False
    bare = run("proc.tree_simple", name="Bare", levels=0)
    assert bare["metrics"]["branches"] == 1 and bare["metrics"]["self_intersecting"] is False
    assert run_fail("proc.tree_simple", levels=9)["status"] == "invalid"
    assert run_fail("proc.tree_simple", sides=2)["status"] == "invalid"
