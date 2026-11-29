# Integration candidates
These are research candidates, not verified integrations. Prefer Blender native operations; select one reliable backend per task. For every candidate verify URL, commit, license, redistribution, platform ABI, tests and upstream status. Do not download or execute blindly. Bundle only compatible, tested dependencies. Maintain SBOM and THIRD_PARTY_NOTICES.

| Candidate | Source | Purpose |
|---|---|---|
| InfHeartOS | bundled research/InfHeartOS.zip | MCP, main-thread dispatch, scene tools |
| Blender MCP | https://github.com/ahujasid/mcp-for-blender | MCP bridge reference |
| MCP SDK | https://github.com/modelcontextprotocol/python-sdk | protocol |
| Mesh Workbench | https://github.com/shakystar/mesh-workbench | candidate agent modeling |
| Sverchok | https://github.com/Sverchok/Sverchok | procedural geometry |
| Tissue | https://github.com/alessandro-zomparelli/tissue | tessellation |
| CAD Sketcher | https://github.com/hlorus/CAD_Sketcher | constraints |
| build123d | https://github.com/gumyr/build123d | CAD |
| CadQuery | https://github.com/CadQuery/cadquery | CAD alternative |
| Manifold | https://github.com/elalish/manifold | boolean |
| CurioMesh | https://github.com/CurioCrafter/CurioMesh | retopology candidate |
| EdgeFlow | https://github.com/BenjaminSauder/EdgeFlow | edge flow |
| Instant Meshes | https://github.com/wjakob/instant-meshes | retopology |
| Trimesh | https://github.com/mikedh/trimesh | mesh checks |
| xatlas | https://github.com/jpcy/xatlas | UV |
| Blender extensions | https://extensions.blender.org/ | LoopTools, F2, BSurfaces, Bool Tool, BoltFactory, Extra Objects, Rigify, Magic UV, Node Wrangler, A.N.T. Landscape, Cell Fracture, Archimesh, Sapling, 3D Print Toolbox |
| BMesh | https://docs.blender.org/api/current/bmesh.html | native geometry |

NumPy/SciPy/OpenCV/Pillow are optional local mathematical tools, not AI. Use compatible wheels. Never require CUDA. If GPL code is incorporated, comply with applicable GPL obligations; consult licensing requirements for combined distribution. Do not assume separate process automatically resolves licensing.
