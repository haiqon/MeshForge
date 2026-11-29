"""B10 damaged-mesh fixture: a mesh with intentional, individually countable defects.

Base shape: a 2 m cube whose six sides are each split into 2x2 quads (26 verts, 48 edges, 24 quads),
built with outward winding. Defects are placed so that they do not share edges with each other,
which makes every expected count derivable by hand (see EXPECTED comments).

Use ``build_damaged_mesh()`` -> (bpy.types.Mesh, expected dict). The mesh is created with
``Mesh.from_pydata`` and is NOT validated (validation would silently remove some defects).
"""
import bpy


def _grid_cube():
    """26-vertex cube [-1,1]^3 with 2x2 quads per side, outward winding. Returns (verts, faces, key->index)."""
    verts, index, faces = [], {}, []

    def vid(p):
        if p not in index:
            index[p] = len(verts)
            verts.append(p)
        return index[p]

    for axis in range(3):
        u, v = (axis + 1) % 3, (axis + 2) % 3
        for sign in (-1, 1):
            for a in (-1, 0):
                for b in (-1, 0):
                    quad = []
                    for da, db in ((0, 0), (1, 0), (1, 1), (0, 1)):
                        p = [0, 0, 0]
                        p[axis] = sign
                        p[u] = a + da
                        p[v] = b + db
                        quad.append(vid(tuple(float(x) for x in p)))
                    # (u, v, axis) is a right-handed frame, so this order faces +axis
                    if sign < 0:
                        quad.reverse()
                    faces.append(quad)
    return verts, faces, index


def _find_face(verts, faces, axis, sign, lo_u, lo_v):
    """Index of the side quad on ``axis=sign`` whose lower corner in the other two axes is (lo_u, lo_v)."""
    u, v = (axis + 1) % 3, (axis + 2) % 3
    for i, f in enumerate(faces):
        pts = [verts[k] for k in f]
        if all(p[axis] == sign for p in pts) and min(p[u] for p in pts) == lo_u and min(p[v] for p in pts) == lo_v:
            return i
    raise AssertionError("fixture face not found")


def build_damaged_mesh(name="B10_damaged"):
    verts, faces, _ = _grid_cube()
    edges = []

    # 1. DUPLICATE VERTS: the top (+Z) quad x,y in [-1,0] is re-created on 4 new coincident vertices
    #    (an unwelded face). +4 duplicate verts; the gap in the body and the detached quad add
    #    4 + 4 boundary edges and 2 boundary loops; the detached quad is its own shell.
    top = _find_face(verts, faces, 2, 1, -1.0, -1.0)
    new = []
    for k in faces[top]:
        verts.append(verts[k])
        new.append(len(verts) - 1)
    faces[top] = new

    # 2. FLIPPED FACE: the bottom (-Z) quad x in [-1,0], y in [0,1] is reversed.
    #    Its 4 edges each join it to a correctly wound neighbour -> 4 inconsistent edges.
    bottom = _find_face(verts, faces, 2, -1, -1.0, 0.0)
    faces[bottom] = list(reversed(faces[bottom]))

    # 3. DUPLICATE FACE: the +Y quad z in [0,1], x in [0,1] exists twice on the same vertices.
    #    +1 duplicate face; its 4 edges now have 3 faces each -> 4 multi-face edges.
    side = _find_face(verts, faces, 1, 1, 0.0, 0.0)
    faces.append(list(faces[side]))

    # 4. HOLE: the +X quad y in [0,1], z in [-1,0] is removed (edges of neighbours remain).
    #    4 boundary edges, 1 boundary loop.
    hole = _find_face(verts, faces, 0, 1, 0.0, -1.0)
    del faces[hole]

    # 5. LOOSE GEOMETRY: 2 isolated vertices and 1 wire edge (2 more vertices).
    verts += [(3.0, 0.0, 0.0), (3.0, 1.0, 0.0)]
    verts += [(3.0, 0.0, 1.0), (3.0, 1.0, 1.0)]
    edges.append((len(verts) - 2, len(verts) - 1))

    # 6. ZERO-AREA FACE: a triangle on 3 collinear, distinct vertices (no zero-length edge).
    #    Its 3 edges are boundary edges forming 1 more boundary loop; it is its own shell.
    verts += [(-3.0, 0.0, 0.0), (-3.0, 1.0, 0.0), (-3.0, 2.0, 0.0)]
    faces.append([len(verts) - 3, len(verts) - 2, len(verts) - 1])

    # 7. SELF-INTERSECTION + INVERTED SHELL: a closed 0.4 m box pushed through the -X wall, in the
    #    interior of the -X quad y,z in [-1,0]. Its 4 side faces (+-Y, +-Z) cross that quad; the two
    #    faces parallel to the wall do not -> 4 intersecting face pairs, 5 faces involved.
    #    The box is wound inside-out -> 1 inverted closed shell.
    x0, x1, y0, y1, z0, z1 = -1.2, -0.8, -0.8, -0.4, -0.55, -0.15
    b = len(verts)
    verts += [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
              (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    outward = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (3, 0, 4, 7)]
    for q in outward:
        faces.append([b + i for i in reversed(q)])     # reversed = inside-out

    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, edges, faces)
    me.update(calc_edges=True)

    expected = {
        "verts": 26 + 4 + 2 + 2 + 3 + 8,            # 45
        "faces": 24 - 1 + 1 + 1 + 6,                 # 31
        "nan_verts": 0,
        "duplicate_verts": 4,
        "duplicate_faces": 1,
        "loose_verts": 2,
        "loose_edges": 1,
        "zero_area_faces": 1,
        "zero_length_edges": 0,
        "boundary_edges": 4 + 4 + 4 + 3,             # hole + gap + detached quad + degenerate tri = 15
        "multi_face_edges": 4,
        "non_manifold_edges": 19,
        "boundary_loops": 4,
        "inconsistent_normal_edges": 4,
        "shells": 4,                                  # body, detached quad, degenerate tri, small box
        "closed_shells": 1,
        "inverted_shells": 1,
        "self_intersecting_face_pairs": 4,
        "self_intersecting_faces": 5,
    }
    expected_after_repair = {
        # body welded + hole filled with one quad (24 quads, 26 verts) + small box (6 quads, 8 verts)
        "verts": 34, "faces": 30, "nan_verts": 0, "duplicate_verts": 0, "duplicate_faces": 0,
        "loose_verts": 0, "loose_edges": 0, "zero_area_faces": 0, "zero_length_edges": 0,
        "boundary_edges": 0, "multi_face_edges": 0, "non_manifold_edges": 0, "boundary_loops": 0,
        "inconsistent_normal_edges": 0, "shells": 2, "closed_shells": 2, "inverted_shells": 0,
        # repair does not resolve intersections: the box still pierces the wall
        "self_intersecting_face_pairs": 4,
    }
    return me, expected, expected_after_repair


def build_nan_mesh(name="B10_nan"):
    """A unit quad plus a triangle that uses one NaN vertex. Expected: 1 NaN vert, 1 NaN face."""
    me = bpy.data.meshes.new(name)
    me.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (float("nan"), 0.5, 1.0)], [],
                   [(0, 1, 2, 3), (1, 2, 4)])
    me.update(calc_edges=True)
    return me, {"nan_verts": 1, "nan_faces": 1}
