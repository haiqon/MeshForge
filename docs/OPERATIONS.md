# MESH FORGE — operation reference

> GENERATED FILE — do not edit by hand. Regenerate with
> `blender -b --factory-startup --python tools/gen_operations_doc.py -- docs/OPERATIONS.md`.

Generated from the live registry on Blender 5.2.5 LTS; extension version 0.1.0. **170 operations** in **23 categories**; **24 MCP tools**.

Every operation is called through `meshforge_execute_operation` (`operation`, `params`), as a step of a MeshDSL recipe (`meshforge_execute_recipe`), or through its dedicated MCP tool where one exists. Parameters are validated against the schema below before anything is mutated; unknown parameters are rejected (`additionalProperties: false`).

## Module load status

| Module (`meshforge.ops.*`) | Status |
|---|---|
| `system` | loaded |
| `scripting` | loaded |
| `geometry` | loaded |
| `surfaces` | loaded |
| `hard_surface` | loaded |
| `topology` | loaded |
| `uv` | loaded |
| `materials` | loaded |
| `render` | loaded |
| `quality` | loaded |
| `export` | loaded |
| `printcheck` | loaded |
| `rigging` | loaded |
| `kitbash` | loaded |
| `procedural` | loaded |
| `organic` | loaded |
| `environment` | loaded |
| `baking` | loaded |
| `assets` | loaded |
| `cad` | loaded |
| `animation` | loaded |
| `optimization` | loaded |
| `uv_pro` | loaded |
| `weights` | loaded |
| `measure` | loaded |
| `estimate` | loaded |

## MCP tools

| Tool | Backing operation | Required args | Description |
|---|---|---|---|
| `meshforge_ping` | — |  | Check that the MESH FORGE server and Blender main thread respond. |
| `meshforge_status` | — |  | Blender version, file, managed objects, scene revision, pending jobs, capability availability. |
| `meshforge_list_capabilities` | — |  | List registered operations grouped by category (name + summary). |
| `meshforge_describe_operation` | — | `operation` | Full schema, units, side effects, limitations and examples of one operation. |
| `meshforge_execute_operation` | — | `operation` | Execute one registered operation (schema-validated, transactional, rollback on failure). |
| `meshforge_edit_geometry` | — | `operation` | Execute a geometry.*/surface.*/hard.* editing operation (same contract as execute_operation). |
| `meshforge_execute_recipe` | — | `recipe` | Execute a MeshDSL recipe atomically (validated first; whole recipe rolls back on failure). status: ok \| invalid \| failed \| cancelled ('valid' with dry_run=true); errors name the step (steps[N], id, op). Limits: at most 256 steps per recipe counted AFTER repeat expansion (a repeat over N values counts as N steps; max 64 values per repeat); larger builds must be split into several recipes (objects persist between recipes; refer to them by name). |
| `meshforge_validate_recipe` | — | `recipe` | Validate a MeshDSL recipe without executing anything. Returns status 'valid' (never 'ok': nothing was executed) with valid=true and the expanded steps, or status 'invalid' with valid=false and errors that name each step (steps[N], id, op). Limits: at most 256 steps per recipe counted AFTER repeat expansion (a repeat over N values counts as N steps; max 64 values per repeat); larger builds must be split into several recipes (objects persist between recipes; refer to them by name). |
| `meshforge_get_job_status` | — | `job_id` | Status/result of a job. |
| `meshforge_cancel_job` | — | `job_id` | Request cancellation: queued jobs never run; running jobs stop at the next checkpoint and roll back. |
| `meshforge_inspect_scene` | `scene.inspect` |  | List objects in the scene / MESHFORGE collection with UUIDs, revisions, dimensions, triangle counts. (operation scene.inspect) |
| `meshforge_inspect_object` | `scene.inspect_object` | `object` | Detailed info for one object: transforms, modifiers, materials, bounds, custom data. (operation scene.inspect_object) |
| `meshforge_inspect_mesh` | `topology.inspect` |  | Topology/quality metrics for a mesh: manifold, duplicates, degenerate faces, normals, poles, UV, triangles. (operation topology.inspect) |
| `meshforge_query_geometry` | `geometry.query` | `object` | Query geometry via selectors (region/normal/angle/attribute) without modifying it; returns counts, bounds, centroids. (operation geometry.query) |
| `meshforge_render` | `render.contact_sheet` |  | Render real images (views, clay, wireframe, material, UV checker) and return them as images + file paths. (operation render.contact_sheet) |
| `meshforge_compare_reference` | `render.compare_reference` | `reference` | Overlay/compare a render against a reference image; returns difference metrics and overlay image. (operation render.compare_reference) |
| `meshforge_validate_asset` | `quality.validate` |  | Run QA gates (QUALITY_STANDARD) and write qa.json; PASS/FAIL/NOT_RUN per check with evidence. (operation quality.validate) |
| `meshforge_repair_asset` | `topology.repair` | `object` | Selective repair: merge duplicates, remove degenerate/loose, recalc normals, fill holes; returns before/after metrics. (operation topology.repair) |
| `meshforge_manage_assets` | `assets.manage` | `action` | Asset library: list/save/load components with provenance and previews. (operation assets.manage) |
| `meshforge_create_checkpoint` | `system.checkpoint_create` |  | Persistently snapshot the MESHFORGE collection. (operation system.checkpoint_create) |
| `meshforge_restore_checkpoint` | `system.checkpoint_restore` |  | Restore the MESHFORGE collection from a checkpoint: {checkpoint: id-or-label}. Without 'checkpoint' it only lists the checkpoints. (operation system.checkpoint_restore) |
| `meshforge_export_asset` | `export.asset` | `path` | Export to GLB/glTF/FBX/OBJ/STL/PLY with engine profile, optional re-import verification. (operation export.asset) |
| `meshforge_create_asset` | `asset.create` | `asset`, `brief` | Create an asset workspace (brief.json, output dir) for the production workflow. (operation asset.create) |
| `meshforge_execute_python` | `system.execute_python` | `code` | UNSAFE, opt-in, NOT a sandbox: run a Python script inside Blender with full bpy access (namespace: bpy, mathutils, bmesh, result dict) and return result + captured stdout/stderr. Refused with python_disabled unless the user enabled 'Allow Python execution (unsafe)' in the add-on preferences or set MESHFORGE_ALLOW_PYTHON=1. Rollback on failure covers only the MESHFORGE collection; the timeout is cooperative. Prefer the typed operations whenever one exists. (operation system.execute_python) |

Operation-backed tools also accept `wait_seconds` (0–600, default 120) and `idempotency_key` in addition to the operation parameters.

## Index

* **animation** (5): `anim.action`, `anim.cycle`, `anim.keyframe`, `anim.list`, `anim.retarget`
* **assets** (2): `assets.list`, `assets.manage`
* **baking** (2): `baking.bake_maps`, `baking.make_baked_material`
* **cad** (7): `cad.chamfer`, `cad.fillet`, `cad.hole`, `cad.measure`, `cad.pattern`, `cad.revolve_profile`, `cad.sketch_extrude`
* **environment** (8): `env.collision_proxies`, `env.kit_module`, `env.layout`, `env.lighting_setup`, `env.navigation_check`, `env.place_props`, `env.snap`, `env.validate_grid`
* **export** (3): `export.asset`, `export.formats`, `export.godot_smoke`
* **geometry** (24): `geometry.apply_transform`, `geometry.bevel`, `geometry.bisect`, `geometry.boolean`, `geometry.bridge`, `geometry.dissolve`, `geometry.extrude`, `geometry.grid_fill`, `geometry.inset`, `geometry.join`, `geometry.loop_cut`, `geometry.mesh_from_data`, `geometry.mirror`, `geometry.modifier`, `geometry.primitive`, `geometry.query`, `geometry.separate`, `geometry.set_shading`, `geometry.solidify`, `geometry.split`, `geometry.store_selection`, `geometry.subdivide`, `geometry.transform_elements`, `geometry.weld`
* **hard_surface** (13): `hard.armor_plate`, `hard.cable`, `hard.fastener`, `hard.gear`, `hard.hinge`, `hard.housing`, `hard.joint`, `hard.panel_lines`, `hard.piston`, `hard.recess`, `hard.socket`, `hard.support_loops`, `hard.vent`
* **kitbash** (4): `kitbash.attach`, `kitbash.list_components`, `kitbash.list_sockets`, `kitbash.spawn`
* **materials** (6): `material.add_layer`, `material.assign`, `material.create`, `material.describe`, `material.list`, `material.texture_generate`
* **optimization** (3): `optimization.collision`, `optimization.lod`, `optimization.triangle_budget`
* **organic** (7): `organic.creature_base`, `organic.deform`, `organic.humanoid_base`, `organic.proportion_check`, `organic.retopo`, `organic.shape_key`, `organic.volume_sculpt`
* **printcheck** (8): `analyze.mesh`, `cleanup.degenerate`, `cleanup.distorted`, `cleanup.make_manifold`, `edit.align_xy`, `edit.hollow`, `edit.scale_to_bounds`, `edit.scale_to_volume`
* **procedural** (11): `proc.array_pattern`, `proc.math_surface`, `proc.nodes_apply`, `proc.nodes_create`, `proc.nodes_inspect`, `proc.nodes_set_input`, `proc.rock`, `proc.scatter`, `proc.sdf`, `proc.terrain`, `proc.tree_simple`
* **quality** (1): `quality.validate`
* **render** (4): `render.compare_reference`, `render.contact_sheet`, `render.snapshot`, `render.view`
* **rigging** (14): `rig.armature_create`, `rig.bind_auto`, `rig.bind_rigid`, `rig.deformation_test`, `rig.ik`, `rig.inspect`, `rig.limits`, `rig.normalize_weights`, `rig.pose`, `rig.weights_check`, `rig.weights_mirror`, `rig.weights_set`, `rig.weights_smooth`, `rig.weights_transfer`
* **scene** (12): `scene.adopt`, `scene.delete`, `scene.duplicate`, `scene.inspect`, `scene.inspect_object`, `scene.instance`, `scene.measure`, `scene.rename`, `scene.set_parent`, `scene.set_role`, `scene.set_visibility`, `scene.transform`
* **surfaces** (8): `surface.curve`, `surface.curve_to_mesh`, `surface.loft`, `surface.patch`, `surface.profile`, `surface.revolve`, `surface.sweep`, `surface.thickness`
* **system** (5): `system.checkpoint_create`, `system.checkpoint_restore`, `system.estimate`, `system.execute_python`, `system.wait`
* **topology** (4): `topology.inspect`, `topology.remesh`, `topology.repair`, `topology.surface_deviation`
* **uv** (15): `uv.analyze`, `uv.auto`, `uv.auto_seams`, `uv.checker_material`, `uv.cube_project`, `uv.layout_image`, `uv.lightmap`, `uv.mark_seams`, `uv.orient`, `uv.pack`, `uv.pack_pro`, `uv.smart_project`, `uv.straighten`, `uv.texel_normalize`, `uv.unwrap`
* **workflow** (4): `asset.activate`, `asset.create`, `asset.objects`, `asset.save_file`

## Category: animation

### `anim.action`

Create, assign, unassign, rename, delete actions or push an action to an NLA track for export.

* Mutates scene: **yes**
* Side effects: creates/modifies action datablocks and object animation data
* Units: meters, radians
* Limitations: push_nla clears the object's active action (the strip keeps playing it). delete refuses actions still used by objects outside the MESHFORGE collection.
* Required params: `action`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `action` | string | yes |  | one of `"create"`, `"assign"`, `"unassign"`, `"rename"`, `"push_nla"`, `"delete"` |  |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Action name (create/assign/rename/delete; push_nla default: active action). |
| `new_name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `object` | string |  |  | minLength=`1`; maxLength=`128` | Target object (assign/unassign/push_nla; optional for create). |
| `track` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | push_nla: NLA track name (default: action name). |
| `start_frame` | integer |  | `1` |  | push_nla: strip start frame. |

Examples:

```json
{"action": "push_nla", "object": "Arm", "track": "Wave"}
```

### `anim.cycle`

Make an object's (or one bone's) animation curves cyclic with a Cycles F-Curve modifier.

* Mutates scene: **yes**
* Side effects: adds/removes F-Curve modifiers; optionally edits last keys
* Units: meters, radians
* Limitations: Cycles modifiers affect playback in Blender; exporters bake only the action's frame range, so looping in an engine is set there. match_ends overwrites the last key value.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `action` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Action to modify (default: the object's active action). |
| `bone` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Only curves of this pose bone. |
| `mode` | string |  | `"REPEAT"` | one of `"REPEAT"`, `"REPEAT_OFFSET"`, `"MIRROR"` |  |
| `match_ends` | boolean |  | `false` |  | Set the last key of each curve to the first key's value (seamless loop). |
| `remove` | boolean |  | `false` |  | Remove Cycles modifiers instead. |

Examples:

```json
{"object": "Arm", "mode": "REPEAT", "match_ends": true}
```

### `anim.keyframe`

Insert keyframes for object or pose-bone location/rotation/scale at given frames.

* Mutates scene: **yes**
* Side effects: creates/extends an action; leaves the object at the scene frame
* Units: meters, radians
* Limitations: Keys location/rotation/scale channels only. Keying rotation_euler on a quaternion-mode target (or vice versa) switches its rotation mode. For a bone, values are local pose values.
* Required params: `object`, `keys`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `bone` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Pose bone name (object must be an armature). Omit to key the object. |
| `keys` | array<object> | yes |  | minItems=`1`; maxItems=`10000`; items: keys: `frame`, `location`, `rotation_euler`, `rotation_quaternion`, `scale` |  |
| `interpolation` | string |  | `"BEZIER"` | one of `"BEZIER"`, `"LINEAR"`, `"CONSTANT"` |  |
| `action` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Action to key into (created if missing and assigned). Default: the object's current action, or a new one. |

Examples:

```json
{"object": "Arm", "bone": "upper", "keys": [{"frame": 1, "rotation_euler": [0, 0, 0]}, {"frame": 24, "rotation_euler": [0.8, 0, 0]}]}
```

### `anim.list`

List actions and the animation state (active action, NLA tracks) of managed objects.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Required params: none

_No parameters._

Examples:

```json
{}
```

### `anim.retarget`

Retarget a humanoid animation from any armature onto a managed armature: bones are matched by meaning (humanoid slots), rotations transfer as world-space deltas from each rest pose, hips carry scaled root motion; bakes a new action on the target.

* Mutates scene: **yes**
* Side effects: creates a new action and assigns it to the target (its previous action stays in the file with a fake user); sets rotation mode QUATERNION on the mapped target bones; scene frame is restored; user preferences are not touched; the source is only read
* Units: radians (errors also in degrees), meters, frames
* Limitations: FK transfer only: no A-pose/T-pose correction (a target with a different rest POSE keeps that offset), no foot locking / IK, fingers are not matched automatically (use bone_map). Object-level animation of either armature is not transferred, and the target's previous action (including object channels) is replaced by the baked one. Constraints or drivers on target bones can override the keys - the per-slot error report shows it. Bones are matched by name rules; unusual names need bone_map. Max 20000 baked frames. Keys are LINEAR, one per sampled frame.
* Required params: `source`, `target`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `source` | string | yes |  | minLength=`1`; maxLength=`128` | Animated source armature (any object, managed or not; only read). |
| `target` | string | yes |  | minLength=`1`; maxLength=`128` | Managed armature that receives the baked action. |
| `bone_map` | object |  |  |  | Explicit overrides {source bone: target bone}. A pair replaces any automatic match that involves either bone; pairs the name rules cannot classify are transferred as extra slots 'custom:<source bone>'. |
| `frame_start` | integer |  |  | minimum=`-100000`; maximum=`100000` | Default: first frame of the source's action. |
| `frame_end` | integer |  |  | minimum=`-100000`; maximum=`100000` | Default: last frame of the source's action. |
| `frame_step` | integer |  | `1` | minimum=`1`; maximum=`100` |  |
| `root_motion` | boolean |  | `true` |  | Key hips location: source hips travel from its rest position, rotated by the facing alignment and scaled by root_scale. false = rotations only. |
| `root_scale` | number |  |  | maximum=`1000`; exclusiveMinimum=`0` | Root-motion scale. Default: target leg length / source leg length (upper leg head -> lower leg head -> foot head, world rest pose), 1.0 if not measurable. |
| `align_facing` | boolean |  | `true` |  | Rotate the motion about world Z so that a source rig facing another way (e.g. -Y vs +Y) drives the target in the target's own facing. |
| `action` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Name of the new action (default '<target>_from_<source action>'). |
| `verify_samples` | integer |  | `5` | minimum=`1`; maximum=`50` | Number of evenly spaced frames at which the baked result is evaluated and compared with the intended world rotations. |

Examples:

```json
{"source": "MocapRig", "target": "HeroRig"}
{"source": "MocapRig", "target": "HeroRig", "root_motion": false, "frame_start": 1, "frame_end": 40, "bone_map": {"Bip_Jaw": "jaw"}}
```

## Category: assets

### `assets.list`

Read-only list of the local asset library (same as assets.manage action=list, no checkpoint).

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Required params: none

_No parameters._

Examples:

```json
{}
```

### `assets.manage`

Local asset library: list / save / load / delete / describe assets (.blend + metadata JSON).

* Mutates scene: **yes**
* Side effects: save/delete change files in the user library folder; load appends objects into MESHFORGE
* Units: meters, radians
* Limitations: One version per asset name (overwrite replaces it). Triangle count is of base meshes. Children of saved objects are not saved unless listed; parents and data dependencies are. delete removes the asset folder permanently.
* Required params: `action`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `action` | string | yes |  | one of `"list"`, `"save"`, `"load"`, `"delete"`, `"describe"` |  |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Asset name (folder name inside the library). |
| `objects` | array<string> |  |  | minItems=`1`; items: minLength=`1`; maxLength=`128` | save: objects to store. |
| `version` | string |  | `"1.0.0"` | pattern=`"[0-9A-Za-z.\\-+]{1,32}"` |  |
| `license` | string |  |  | minLength=`1`; maxLength=`200` | save: license of the asset (e.g. 'CC0-1.0', 'proprietary'). Required. |
| `provenance` | string |  |  | maxLength=`2000` | save: where the asset comes from (author, source, recipe id). |
| `description` | string |  |  | maxLength=`2000` |  |
| `tags` | array<string> |  |  | maxItems=`32`; items: maxLength=`64` |  |
| `parameters` | object |  |  |  | save: free-form parameters used to build the asset. |
| `sockets` | array<object> |  |  | maxItems=`256`; items: keys: `name`, `location`, `rotation_euler` | save: attachment points. Empties named 'socket*' among the objects are added automatically. |
| `preview` | string |  |  |  | save: existing PNG inside the allowed roots; copied into the asset. |
| `overwrite` | boolean |  | `false` |  |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` | load: offset applied to root objects. |

Examples:

```json
{"action": "save", "name": "bolt_m8", "objects": ["Bolt"], "license": "CC0-1.0"}
{"action": "load", "name": "bolt_m8", "location": [1, 0, 0]}
```

## Category: baking

### `baking.bake_maps`

Bake PBR maps (base_color, roughness, metallic, normal, ao, emission) with Cycles to PNG files.

* Mutates scene: **yes**
* Side effects: writes PNG files and creates image datablocks; material nodes are changed only temporarily
* Units: pixels, meters
* Limitations: Needs a non-overlapping UV layer on the target. 8-bit PNG. Tangent-space OpenGL normals. base_color/roughness/metallic are baked through an emission pass (lighting-free); AO ignores other objects unless they are passed as 'source'. GPU (HIP) is used only when already enabled in the user's Cycles preferences. Blocks Blender while baking; cancellation is checked between maps. NORMAL: without 'source' only shader relief (Bump / Normal Map nodes) is recorded, never the mesh's own geometry; a near-flat result (relief_std < 0.01, measured against an extra bake without the materials' normal input when the raw channel std is under 0.05) is reported with the reason (maps.normal.flat / flat_reason + warning). EMISSION: the map stores emission COLOUR only - Principled 'Emission Strength' is normalised to 1.0 for the bake (strongest material = 1, weaker ones proportionally darker) and returned as maps.emission.emission_strength; baking.make_baked_material re-applies it, so the look is preserved and never applied twice. AO-BASED MASKS: material edge_wear / dirt layers use the AO shader node, which Cycles ray-traces (the bake) while EEVEE approximates it in screen space, so the baked base_color/roughness/metallic are usually visibly dirtier / more worn than an EEVEE preview; this is warned about (ao_mask_materials) - approve the look from an engine='cycles' render or the baked material.
* Requires capabilities: `cycles`
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `maps` | array<string> |  | `["base_color", "roughness", "metallic", "normal", "ao"]` | minItems=`1`; maxItems=`6`; items: one of `"base_color"`, `"roughness"`, `"metallic"`, `"normal"`, `"ao"`, `"emission"` |  |
| `resolution` | integer |  | `1024` | minimum=`16`; maximum=`4096` |  |
| `margin` | integer |  | `8` | minimum=`0`; maximum=`64` | Island padding in pixels. |
| `uv_layer` | string |  |  | maxLength=`63` | UV layer to bake into (default: active). |
| `samples` | integer |  | `32` | minimum=`1`; maximum=`1024` |  |
| `source` | array<string> |  |  | maxItems=`50`; items: minLength=`1`; maxLength=`128` | High-poly source object(s): bake selected-to-active onto 'object'. |
| `cage_extrusion` | number |  | `0.02` | minimum=`0`; maximum=`10` | Selected-to-active ray origin offset along normals (meters). |
| `max_ray_distance` | number |  | `0.0` | minimum=`0`; maximum=`100` | Selected-to-active ray length limit (0 = unlimited). |
| `device` | string |  | `"cpu"` | one of `"cpu"`, `"auto"`, `"gpu"` | auto/gpu use the GPU only if one is already enabled in Cycles preferences. |
| `asset_dir` | string |  |  | maxLength=`400` | Write to <asset_dir>/textures (default outputs/bakes/<object>/). |
| `prefix` | string |  |  | pattern=`"[A-Za-z0-9_\\-]{1,40}"` |  |

Examples:

```json
{"object": "Body", "maps": ["base_color", "roughness", "normal", "ao"], "resolution": 1024}
{"object": "Body_low", "source": ["Body_high"], "maps": ["normal", "ao"], "cage_extrusion": 0.03}
```

### `baking.make_baked_material`

Create an image-texture Principled material from baked maps and assign it (glTF/FBX friendly).

* Mutates scene: **yes**
* Side effects: creates a material and images; replaces the object's material slots
* Units: meters, radians
* Limitations: Emission: the baked map is colour at strength 1; emission_strength (default = recorded original strength) is the only place the strength is applied. Maps given explicitly from another bake carry no record: pass emission_strength then. AO is wired to the glTF exporter's 'glTF Material Output' group (not visible in Blender shading). Original procedural materials stay in the file but are unassigned when assign=true.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `maps` | object |  |  | keys: `base_color`, `roughness`, `metallic`, `normal`, `ao`, `emission` | map -> PNG path (default: maps recorded by the last baking.bake_maps on this object). |
| `uv_layer` | string |  |  | maxLength=`63` |  |
| `normal_strength` | number |  | `1.0` | minimum=`0`; maximum=`10` |  |
| `emission_strength` | number |  |  | minimum=`0`; maximum=`1000` | Principled Emission Strength of the new material. Default: the strength baking.bake_maps recorded for this object (the emission map holds colour only, normalised to strength 1), else 1.0. Do NOT multiply by the original strength yourself - the default already restores it. |
| `assign` | boolean |  | `true` |  | Replace all material slots of the object with the baked material. |

Examples:

```json
{"object": "Body"}
```

## Category: cad

### `cad.chamfer`

Chamfer selected edges with an exact setback distance along both adjacent faces.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters
* Limitations: Symmetric chamfer only (equal setback on both faces). Exact for straight edges between planar faces; fails instead of clamping when the distance does not fit.
* Required params: `object`, `select`, `distance`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object | yes |  | keys: `region`, `faces_by_normal`, `sharp_edges` | edge selector |
| `distance` | number | yes |  | exclusiveMinimum=`0` | setback from the edge along each adjacent face |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Block", "select": {"faces_by_normal": {"direction": [0, 0, 1]}}, "distance": 0.001}
```

### `cad.fillet`

Round selected edges with an exact radius (circular bevel profile, segments from tolerance).

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters
* Limitations: Mesh bevel, not a B-rep fillet: the arc is a polyline with vertices on the true radius. All selected edges must have the same dihedral angle (call once per angle group); the radius is exact for straight edges between planar faces, approximate where three or more filleted edges meet at a vertex. Fails instead of clamping when the radius does not fit the adjacent faces.
* Required params: `object`, `select`, `radius`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object | yes |  | keys: `region`, `faces_by_normal`, `sharp_edges` | edge selector |
| `radius` | number | yes |  | exclusiveMinimum=`0` |  |
| `tolerance` | number |  | `0.0001` | maximum=`1.0`; exclusiveMinimum=`0` | max chordal deviation of curved edges from the ideal curve, meters |
| `segments` | integer |  |  | minimum=`2`; maximum=`128` | override tolerance-derived count |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Block", "select": {"sharp_edges": {"min_angle_deg": 80}}, "radius": 0.002, "tolerance": 5e-05}
```

### `cad.hole`

Drill a through or blind cylindrical hole at a position along a direction (exact boolean).

* Mutates scene: **yes**
* Side effects: modifies mesh (exact boolean)
* Units: meters
* Limitations: Polygonal hole (see 'fit'); flat bottom for blind holes (no drill point, counterbore or thread). The target should be a closed manifold; fails if no material is removed. Leaves n-gons around the hole.
* Required params: `object`, `position`, `diameter`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `position` | array<number> | yes |  | minItems=`3`; maxItems=`3` | point on the hole axis (entry point for blind holes) |
| `direction` | array<number> |  | `[0, 0, -1]` | minItems=`3`; maxItems=`3` | drilling direction (into the material) |
| `space` | string |  | `"object"` | one of `"object"`, `"world"` | space of position/direction; diameter and depth are always world meters |
| `diameter` | number | yes |  | exclusiveMinimum=`0` |  |
| `depth` | number |  |  | exclusiveMinimum=`0` | blind hole depth; omit for a through hole |
| `tolerance` | number |  | `0.0001` | maximum=`1.0`; exclusiveMinimum=`0` | max chordal deviation of curved edges from the ideal curve, meters |
| `segments` | integer |  |  | minimum=`6`; maximum=`512` | override tolerance-derived count |
| `fit` | string |  | `"inscribed"` | one of `"inscribed"`, `"circumscribed"` | inscribed: polygon vertices on the nominal circle (hole never larger than nominal); circumscribed: polygon flats on the nominal circle (nominal pin always fits) |
| `overshoot` | number |  |  | exclusiveMinimum=`0` | blind hole: how far the cutter starts before 'position' (default = diameter) |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Plate", "position": [0.02, 0.01, 0.01], "direction": [0, 0, -1], "diameter": 0.006}
{"object": "Plate", "position": [0, 0, 0.01], "diameter": 0.008, "depth": 0.005}
```

### `cad.measure`

Measure an object (bounds, size, volume, surface area, closedness) and/or the distance between two points / object origins / selection centroids.

* Mutates scene: **no**
* Side effects: none
* Units: meters, square meters, cubic meters
* Limitations: Volume is the signed mesh volume (bmesh calc_volume) and is only meaningful for closed manifold meshes with consistent normals ('closed_manifold' is reported; a warning is added otherwise). Values are those of the tessellated mesh, not of an ideal analytic shape.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string |  |  | minLength=`1`; maxLength=`128` | mesh object to measure (any object, read-only) |
| `space` | string |  | `"world"` | one of `"world"`, `"object"` |  |
| `evaluated` | boolean |  | `true` |  | measure with modifiers applied |
| `distance` | object |  |  |  | {from, to}: each [x,y,z] (world), an object reference (its origin) or {object, select, domain} (world centroid of the selection) |

Examples:

```json
{"object": "Plate"}
{"distance": {"from": "Bolt", "to": [0, 0, 0]}}
```

### `cad.pattern`

Linear (1D/2D) or circular pattern of a managed object, as linked duplicates or joined into the source mesh.

* Mutates scene: **yes**
* Side effects: creates linked duplicate objects or grows the mesh
* Units: meters, radians
* Limitations: Linked duplicates share mesh data: editing one edits all. Joined copies are not booleaned together (overlapping copies remain intersecting shells). Modifiers are copied to linked duplicates as-is.
* Required params: `object`, `mode`, `count`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `mode` | string | yes |  | one of `"linear"`, `"circular"` |  |
| `count` | integer | yes |  | minimum=`2`; maximum=`2000` | total instances including the original |
| `offset` | array<number> |  |  | minItems=`3`; maxItems=`3` | linear: world-space spacing between consecutive instances |
| `count2` | integer |  | `1` | minimum=`1`; maximum=`2000` | linear: second direction count |
| `offset2` | array<number> |  |  | minItems=`3`; maxItems=`3` | linear: second direction spacing |
| `axis` | array<number> |  | `[0, 0, 1]` | minItems=`3`; maxItems=`3` | circular: world rotation axis |
| `center` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` | circular: world point on the axis |
| `angle` | number |  | `6.283185307179586` |  | circular: total angle (rad). Full turn: step = angle/count; partial: step = angle/(count-1) |
| `rotate_instances` | boolean |  | `true` |  | circular: instances rotate with the pattern |
| `output` | string |  | `"linked"` | one of `"linked"`, `"joined"` | linked: new objects sharing the mesh datablock; joined: copies merged into the source mesh |
| `weld_distance` | number |  | `0.0` | minimum=`0` | joined: merge touching vertices |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Bolt", "mode": "circular", "count": 6, "center": [0, 0, 0], "axis": [0, 0, 1]}
{"object": "Rib", "mode": "linear", "count": 5, "offset": [0.02, 0, 0], "output": "joined"}
```

### `cad.revolve_profile`

Revolve a 2D (radius, height) profile about an axis; segment count derived from a chordal tolerance.

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Mesh-based: the circle of radius r is an inscribed polygon; reported max_deviation = r_max*(1-cos(step/2)) <= tolerance unless 'segments' overrides it. Profile points with r=0 become poles. Profile must not self-intersect or cross the axis. Mesh volume = ideal volume * sin(step)/step. The segment count follows r_max, so two revolves of different size get different counts: where they share a ring (same circle) the polygons do not match - only some vertices coincide. This is detected against other revolved objects in the MESHFORGE collection and reported (warning + metrics.ring_segment_mismatch); fix with match_segments or equal 'segments'.
* Required params: `profile`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `profile` | array<array<number>> \| object | yes |  |  | points [r, h] or [r, h, bulge]: r = distance from the axis (>= 0), h = position along the axis |
| `closed` | boolean |  | `true` |  | closed profile -> solid; open -> surface |
| `axis` | string |  | `"Z"` | one of `"X"`, `"Y"`, `"Z"` |  |
| `angle` | number |  | `6.283185307179586` | maximum=`6.283185307179587`; exclusiveMinimum=`0` |  |
| `tolerance` | number |  | `0.0001` | maximum=`1.0`; exclusiveMinimum=`0` | max chordal deviation of curved edges from the ideal curve, meters |
| `segments` | integer |  |  | minimum=`1`; maximum=`2048` | override the tolerance-derived segment count (deviation is then reported, not bounded) |
| `match_segments` | string |  |  | minLength=`1`; maxLength=`128` | use the segment count of this earlier cad.revolve_profile object (same angle) so that rings shared with it get identical vertices; exclusive with 'segments' |
| `cap_ends` | boolean |  | `true` |  | partial angle + closed profile: close both ends |
| `smooth_angle_deg` | number |  | `30.0` | minimum=`0`; maximum=`180` | shading only (geometry is unchanged): faces are smooth shaded and edges whose face angle exceeds this many degrees are marked sharp, so curved walls look round while caps and real corners stay crisp. 0 = flat shading |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |
| `rotation` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |

Examples:

```json
{"profile": [[0, 0], [0.05, 0], [0.05, 0.1], [0, 0.1]], "tolerance": 0.0002}
{"profile": [[0.04, 0], [0.05, 0], [0.05, 0.02], [0.04, 0.02]], "angle": 3.14159, "axis": "Y"}
```

### `cad.sketch_extrude`

Extrude a closed 2D profile (lines + arcs) with optional holes into a manifold solid of exact depth.

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Mesh-based (no B-rep): arcs are polylines within 'tolerance' (inscribed, so area/volume are slightly below the ideal). Profiles must be simple (no self-intersection); holes must lie strictly inside the outer profile and not touch each other. Caps with holes are triangulated; without holes they are n-gons. Returns mesh volume and the exact volume of the tessellated profile.
* Required params: `profile`, `depth`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `profile` | array<array<number>> \| object | yes |  |  | 2D profile: [[x,y] \| [x,y,bulge], ...] (bulge = tan(arc_angle/4), + = CCW arc to the next point) or {circle:{center:[x,y],radius}} or {rect:{center:[x,y],size:[w,h]}} |
| `holes` | array<array<array<number>> \| object> |  | `[]` | maxItems=`500` |  |
| `depth` | number | yes |  | exclusiveMinimum=`0` |  |
| `plane` | string |  | `"XY"` | one of `"XY"`, `"XZ"`, `"YZ"` | sketch plane; profile (x, y) maps to (X,Y) / (X,Z) / (Y,Z); extrusion along +Z / +Y / +X |
| `offset` | number |  | `0.0` |  | start of the extrusion along the plane normal |
| `symmetric` | boolean |  | `false` |  | center the depth on the sketch plane (+offset) |
| `tolerance` | number |  | `0.0001` | maximum=`1.0`; exclusiveMinimum=`0` | max chordal deviation of curved edges from the ideal curve, meters |
| `smooth_angle_deg` | number |  | `30.0` | minimum=`0`; maximum=`180` | shading only (geometry is unchanged): faces are smooth shaded and edges whose face angle exceeds this many degrees are marked sharp, so curved walls look round while caps and real corners stay crisp. 0 = flat shading |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |
| `rotation` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |

Examples:

```json
{"profile": {"rect": {"center": [0, 0], "size": [0.1, 0.06]}}, "holes": [{"circle": {"center": [0.02, 0], "radius": 0.01}}], "depth": 0.02, "tolerance": 0.0001}
{"profile": [[0, 0], [0.1, 0], [0.1, 0.05, 1], [0, 0.05]], "depth": 0.01}
```

## Category: environment

### `env.collision_proxies`

Create simple box/convex collision objects per kit module, named for the target engine (Godot '<name>_NN-convcolonly', Unreal 'UCX_<name>_NN'); door/window openings stay open.

* Mutates scene: **yes**
* Side effects: creates wire-display mesh objects parented to their modules, tagged mf_role='collision' (auxiliary: left out of default render / QA object lists)
* Units: meters, radians
* Limitations: Proxies come from the module's declared envelope (boxes; convex prism for stairs and ramps), not from styling details. Module names longer than ~50 characters are rejected because Blender truncates names at 63 characters, which would break the engine naming convention. Engine import of these names is not verified here.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `collection` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Layout sub-collection. Default: all kit modules. |
| `objects` | array<string> |  |  | maxItems=`2000`; items: minLength=`1`; maxLength=`128` | Explicit module list (overrides collection). |
| `engine` | string |  | `"godot"` | one of `"godot"`, `"unreal"`, `"generic"` |  |
| `godot_suffix` | string |  | `"-convcolonly"` | one of `"-col"`, `"-convcol"`, `"-colonly"`, `"-convcolonly"` | Godot import hint. Default -convcolonly (convex shape, no visible mesh): every proxy is a box or a convex prism; it is the suffix optimization.collision uses too. -colonly = trimesh shape only; -col / -convcol also keep the proxy as a visible mesh. |
| `replace` | boolean |  | `true` |  | Delete proxies previously generated for the same modules. |

Examples:

```json
{"collection": "Plan", "engine": "unreal"}
```

### `env.kit_module`

Create one parametric grid-aligned kit piece (wall/door/window/floor/ceiling/corner/pillar/stairs/ramp/doorway frame/railing) with brutalist styling, SNAP points and kit metadata.

* Mutates scene: **yes**
* Side effects: creates a mesh object (+ child empties) in MESHFORGE
* Units: meters
* Limitations: Rectilinear geometry only (no curved walls/arches). doorway_frame, pillar and railing are not grid-sized by nature. Styling (panel/ribs/board-form) applies to wall pieces; chamfer to walls, corners, pillars and frames. Snap empties are named SNAP_<module>_<snap> (stable per module; the bare snap name is in the 'mf_env_snap' property; Blender truncates object names at 63 bytes). UVs are a box projection at 1 UV unit per meter (tiling, overlapping by design: the mesh is tagged mf_uv_tiling so quality.validate does not gate overlap/bounds/padding). Faces are triangles and convex quads only (coplanar regions are merged, then triangulated explicitly: no n-gons). Board-form grooves stay 1.5*chamfer away from chamfered edges.
* Required params: `piece`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `piece` | string | yes |  | one of `"wall"`, `"wall_door"`, `"wall_window"`, `"floor"`, `"ceiling"`, `"corner_inner"`, `"corner_outer"`, `"pillar"`, `"stairs"`, `"ramp"`, `"doorway_frame"`, `"railing"` |  |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` | Pivot (grid corner) position. |
| `rotation` | integer |  | `0` | one of `0`, `90`, `180`, `270` | Rotation about Z at the pivot (degrees). |
| `snap_empties` | boolean |  | `true` |  | Create child empties SNAP_<module>_<snap> (snap data is always stored in custom properties too). |
| `grid` | number |  | `2.0` | exclusiveMinimum=`0` | Module grid size (m). |
| `height` | number |  | `3.0` | exclusiveMinimum=`0` | Storey clear height / wall height (m). |
| `thickness` | number |  | `0.2` | exclusiveMinimum=`0` | Wall thickness (m). |
| `floor_thickness` | number |  | `0.2` | exclusiveMinimum=`0` | Floor/ceiling slab thickness (m). |
| `width` | number |  |  | exclusiveMinimum=`0` | Piece length along X (m); must be a multiple of grid. Default: grid. |
| `depth` | number |  |  | exclusiveMinimum=`0` | Floor/ceiling size along Y (m); multiple of grid. Default: grid. |
| `door_width` | number |  | `1.0` | exclusiveMinimum=`0` | Clear door opening width (m). |
| `door_height` | number |  | `2.1` | exclusiveMinimum=`0` | Clear door opening height (m). |
| `door_offset` | number |  |  | exclusiveMinimum=`0` | Distance from the left end to the opening (m). Default: centred. |
| `window_width` | number |  | `1.0` | exclusiveMinimum=`0` | Window opening width (m). |
| `window_height` | number |  | `1.2` | exclusiveMinimum=`0` | Window opening height (m). |
| `window_sill` | number |  | `0.9` | exclusiveMinimum=`0` | Window sill height above floor (m). |
| `pillar_size` | number |  | `0.4` | exclusiveMinimum=`0` | Square pillar section (m). |
| `stair_height` | number |  |  | exclusiveMinimum=`0` | Total stair rise (m). Default: height. |
| `steps` | integer |  |  | minimum=`1`; maximum=`200` | Number of risers. Default: ceil(stair_height / max_rise). |
| `stair_length` | number |  |  | exclusiveMinimum=`0` | Total going along Y (m). Default: steps*min_run rounded up to the grid. |
| `max_rise` | number |  | `0.18` | exclusiveMinimum=`0` | Comfort limit for riser height (m). |
| `min_run` | number |  | `0.28` | exclusiveMinimum=`0` | Comfort limit for tread depth (m). |
| `ramp_rise` | number |  | `0.5` | exclusiveMinimum=`0` | Ramp total rise (m). |
| `ramp_length` | number |  |  | exclusiveMinimum=`0` | Ramp run along Y (m). Default: rise/limit rounded up to the grid. |
| `accessible` | boolean |  | `true` |  | Ramp slope limit: true = 1:12 (accessible), false = 1:3. |
| `trim_left` | number |  | `0.0` | minimum=`0` | Wall pieces: shorten the left end (local x=0) by this much (m), e.g. one wall thickness where a corner post takes the joint. The pivot, the snap points and the door/window position stay on the untrimmed grid module. |
| `trim_right` | number |  | `0.0` | minimum=`0` | Wall pieces: shorten the right end (local x=width) by this much (m). |
| `frame_width` | number |  | `0.1` | exclusiveMinimum=`0` | Doorway frame member width (m). |
| `rail_height` | number |  | `1.0` | exclusiveMinimum=`0` | Railing height (m). |
| `chamfer` | number |  | `0.0` | minimum=`0` | Brutalist chamfer on primary convex edges (m); 0 = off. Bounds stay exact. |
| `panel_inset` | number |  | `0.0` | minimum=`0` | Recessed panel distance from module edges/openings (m); 0 = off. |
| `panel_depth` | number |  | `0.03` | minimum=`0` | Recessed panel depth (m). |
| `ribs` | integer |  | `0` | minimum=`0`; maximum=`16` | Vertical full-thickness structural ribs crossing the recessed panel. |
| `rib_width` | number |  | `0.12` | exclusiveMinimum=`0` | Rib / frame member width (m). |
| `board_form` | number |  | `0.0` | minimum=`0` | Board-form groove spacing (board height, m); 0 = off. |
| `groove_width` | number |  | `0.012` | exclusiveMinimum=`0` | Board-form groove width (m). |
| `groove_depth` | number |  | `0.006` | exclusiveMinimum=`0` | Board-form groove depth (m). |
| `style_sides` | string |  | `"interior"` | one of `"interior"`, `"both"` | Apply panel/ribs/grooves to the +Y face only or to both faces. |

Examples:

```json
{"piece": "wall_door", "chamfer": 0.02, "panel_inset": 0.25, "board_form": 0.15}
{"piece": "stairs", "stair_height": 3.0}
```

### `env.layout`

Build a modular layout from a 2D char map (rooms, auto walls, doors/windows) and/or an explicit cell list, as linked duplicates in a MESHFORGE sub-collection; validates occupancy and exact grid alignment.

* Mutates scene: **yes**
* Side effects: creates a sub-collection with linked-duplicate module objects
* Units: meters
* Limitations: One shared kit parameter set per layout (one mesh per piece type, plus up to three end-trimmed variants per wall type with corners=posts). Map walls are one module wide and sit inside the owning cell (boundary walls inside the room cell; shared walls inside the west/south cell). Corner posts and trims are generated for map walls only: walls given as explicit 'cells' are placed full length and may interpenetrate at corners (reported as corner joints with a z-fighting warning); an explicit corner piece in a slot that already holds an automatic post is an occupancy_overlap. Occupancy is checked per cell slot (floor, ceiling, each edge, corner, volume), not by exact solid intersection. The sub-collection is created inside the active asset's collection when an asset is active, else directly in MESHFORGE.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `name` | string |  | `"Layout"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Sub-collection / name prefix. |
| `map` | array<string> |  |  | minItems=`1`; maxItems=`256`; items: maxLength=`256` | Rows top (max Y) to bottom. ' ' or '.' = void, any other char = room id. Walls are generated on room/void and room/room boundaries. |
| `doors` | array<object> |  | `[]` | items: keys: `x`, `y`, `side` | Door openings on wall edges of map cells (x from left, y from the bottom row = 0). |
| `windows` | array<object> |  | `[]` | items: keys: `x`, `y`, `side` |  |
| `ceiling` | boolean |  | `false` |  | Add ceiling slabs (map). |
| `corners` | string |  | `"posts"` | one of `"posts"`, `"overlap"` | Map walls at corners. posts (default): a corner_outer post (thickness x thickness) takes every wall corner / T-junction and the wall ends are shortened by one thickness (trimmed mesh variants), so no two modules interpenetrate; notches at outer (reflex) corners get a post too. overlap: legacy full-length walls that interpenetrate with coplanar faces (z-fighting; reported as a warning). |
| `level` | integer |  | `0` |  | Level of the map cells. |
| `cells` | array<object> |  | `[]` | maxItems=`5000`; items: keys: `x`, `y`, `level`, `piece`, `rotation` | Explicit placements (added to the map result). |
| `origin` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` | World position of cell (0,0); x,y must be multiples of grid. |
| `level_height` | number |  |  | exclusiveMinimum=`0` | Vertical pitch between levels. Default height + floor_thickness. |
| `snap_empties` | boolean |  | `false` |  |  |
| `kit` | object |  | `{}` | keys: `grid`, `height`, `thickness`, `floor_thickness`, `width`, `depth`, `door_width`, `door_height`, `door_offset`, `window_width`, `window_height`, `window_sill`, `pillar_size`, `stair_height`, `steps`, `stair_length`, `max_rise`, `min_run`, `ramp_rise`, `ramp_length`, `accessible`, `trim_left`, `trim_right`, `frame_width`, `rail_height`, `chamfer`, `panel_inset`, `panel_depth`, `ribs`, `rib_width`, `board_form`, `groove_width`, `groove_depth`, `style_sides` | Kit parameters shared by all pieces (see env.kit_module). |

Examples:

```json
{"name": "Plan", "map": ["AABBCC", "AABBCC"], "doors": [{"x": 1, "y": 0, "side": "E"}, {"x": 3, "y": 0, "side": "E"}]}
```

### `env.lighting_setup`

Practical interior light rig: area/point lights on a ceiling grid over the layout floors (power in W, colour temperature in K) plus an optional landmark emphasis spot.

* Mutates scene: **yes**
* Side effects: creates light objects in a MESHFORGE sub-collection
* Units: meters, radians
* Limitations: Colour temperature is converted to linear RGB with an analytic blackbody approximation (not spectral). Energies are Blender watts, not electrical watts or lumens. No exposure, world lighting or light baking is configured; the result is not photometrically validated.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `collection` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Layout sub-collection. Default: all kit modules. |
| `into` | string |  | `"ENV_LIGHTS"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Target sub-collection. |
| `light_type` | string |  | `"AREA"` | one of `"AREA"`, `"POINT"` |  |
| `every` | integer |  | `1` | minimum=`1`; maximum=`16` | One light per N floor cells in X and Y. |
| `energy` | number |  | `120.0` | exclusiveMinimum=`0` | Power per light (W, Blender radiant watts). |
| `color_temperature` | number |  | `4000.0` | minimum=`1000`; maximum=`20000` | Kelvin. |
| `size` | number |  | `0.6` | exclusiveMinimum=`0` | Area light size / point soft radius x4 (m). |
| `drop` | number |  | `0.15` | minimum=`0` | Distance below the ceiling (m). |
| `level` | integer |  | `0` |  |  |
| `landmark` | object |  |  | keys: `target`, `energy`, `color_temperature`, `spot_angle`, `offset` |  |

Examples:

```json
{"collection": "Plan", "every": 2, "energy": 150, "color_temperature": 3500}
```

### `env.navigation_check`

Walkability check: capsule-agent collision against scene geometry, per-door clearance, stair/ramp limits and shortest-path connectivity between start and goal with the list of blocking elements. single_level: flat lattice over the floor modules of one level. multi_level: layered walkable surfaces (floors of every level, kit stairs/ramps, objects declared walkable) connected wherever the height change per lattice step is <= max_step, so steps, stairs, ramps and raised platforms are actually traversed.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Limitations: single_level is a 2.5D check on the flat floor of one level: stairs and ramps are only validated by their parameters (rise/run/slope), not traversed, and they are obstacles. multi_level samples walkable surfaces by vertical rays (up to 8 layers per lattice column, layers closer than 2 cm merged, surfaces buried inside a walkable solid dropped); a height change is climbable only if it is <= max_step between two adjacent lattice nodes, so a stair whose run is shorter than cell_size is not climbable; the capsule is lifted by max_step, hence stairs much steeper than the comfort limits collide with the agent. Walkable objects are obstacles from the side like any other mesh. An object start/goal uses the top surface of a walkable object, else the walkable layer nearest to the object's world Z; path points are [x, y, z] in multi_level and [x, y] in single_level. Agent is a capsule sampled on a lattice (resolution = cell_size); openings barely wider than 2*radius may be missed between lattice points. Collision is against mesh surfaces of visible MESHFORGE objects (collision proxies excluded; kit modules outside the checked scope are ignored, any non-kit object is an obstacle), so the hollow interior of a large closed obstacle is not marked. Door clearance is measured by rays inside the opening and assumes closed (watertight) obstacles.
* Required params: `start`, `goal`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `collection` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Floors of these modules define the walkable area. Layout sub-collection to check ('MESHFORGE' = every kit module in the scene). Default: the single env.layout of the active asset (or of MESHFORGE when no asset is active); several layouts -> error ambiguous_collection; no layout -> the loose kit modules of the active asset (or of MESHFORGE). The scope used is returned as 'scope'. |
| `start` | string \| array<integer> | yes |  |  | Object name/UUID (its world XY is used; a kit door module stands for the centre of its opening) or layout cell [x, y] (cell centre). |
| `goal` | string \| array<integer> | yes |  |  | Object name/UUID (its world XY is used; a kit door module stands for the centre of its opening) or layout cell [x, y] (cell centre). |
| `level` | integer |  | `0` |  | single_level: the level checked. multi_level: the level whose floor height a [x, y] cell start/goal refers to. |
| `mode` | string |  | `"auto"` | one of `"auto"`, `"single_level"`, `"multi_level"` | auto = multi_level when 'walkable' is given or a visible managed mesh carries the custom property mf_walkable (scene.set_role walkable=true), else single_level. |
| `walkable` | array<string> |  |  | maxItems=`500`; items: minLength=`1`; maxLength=`128` | Managed mesh objects whose upward-facing surfaces are walkable in this check (platforms, hand-made steps, decks), in addition to objects tagged mf_walkable. |
| `max_slope` | number |  | `45.0` | maximum=`89.0`; exclusiveMinimum=`0` | multi_level: steepest walkable surface, DEGREES from horizontal. |
| `agent_radius` | number |  | `0.3` | exclusiveMinimum=`0` | Agent radius (m). |
| `agent_height` | number |  | `1.8` | exclusiveMinimum=`0` | Agent height (m). |
| `margin` | number |  | `0.05` | minimum=`0` | Extra door width beyond 2*radius (m). |
| `max_step` | number |  | `0.18` | minimum=`0` | Obstacles lower than this are stepped over; stair riser limit (m). |
| `min_run` | number |  | `0.28` | exclusiveMinimum=`0` | Stair tread limit (m). |
| `cell_size` | number |  | `0.1` | exclusiveMinimum=`0.01` | Navigation lattice spacing (m). |

Examples:

```json
{"collection": "Plan", "start": [0, 0], "goal": [5, 0]}
{"collection": "Plan", "start": "Plan_wall_door_1_0_0_90", "goal": "Platform", "walkable": ["Platform"]}
```

### `env.place_props`

Rule-based placement of linked duplicates of a managed object along solid walls or inside rooms, with spacing and keep-clear zones around doors, custom zones and navigation paths (deterministic for a given seed).

* Mutates scene: **yes**
* Side effects: creates linked-duplicate objects in a sub-collection
* Units: meters, radians
* Limitations: Prop footprint is treated as a disc of radius max(x,y dimension)/2. Clearance against modules uses their axis-aligned envelopes (door walls count as solid). Greedy random selection, not an optimal packing. Props stand on the level floor plane (pivot Z).
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `collection` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Layout sub-collection. Default: all kit modules. |
| `mode` | string |  | `"along_walls"` | one of `"along_walls"`, `"in_rooms"` |  |
| `count` | integer |  | `8` | minimum=`1`; maximum=`2000` | Maximum number of props. |
| `min_count` | integer |  | `1` | minimum=`0` | Fail (no scene change) if fewer can be placed. |
| `spacing` | number |  | `1.0` | exclusiveMinimum=`0` | Minimum centre distance between props (m). |
| `wall_gap` | number |  | `0.05` | minimum=`0` | Gap between prop footprint and wall face (m). |
| `door_clearance` | number |  | `1.0` | minimum=`0` | Keep-clear radius around door centres (m). |
| `path_clearance` | number |  | `0.6` | minimum=`0` | Keep-clear half-width around nav paths (m). |
| `paths` | array<array<array<number>>> |  | `[]` | maxItems=`64`; items: minItems=`2`; maxItems=`4096`; items: minItems=`2`; maxItems=`2` | Polylines [[x,y],...] to keep clear, e.g. the 'path' returned by env.navigation_check. |
| `keep_clear` | array<object> |  | `[]` | maxItems=`256`; items: keys: `center`, `radius` |  |
| `level` | integer |  | `0` |  |  |
| `into` | string |  | `"ENV_PROPS"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Target sub-collection. |
| `seed` | integer |  | `0` |  |  |

Examples:

```json
{"object": "Crate", "collection": "Plan", "count": 6, "spacing": 1.5, "seed": 3}
```

### `env.snap`

Move a module so one of its snap points coincides with a snap point of another module (full matrix alignment; facing=true mates the two points outward-to-outward).

* Mutates scene: **yes**
* Side effects: changes object transform
* Units: meters, radians
* Limitations: Uses snap data stored on kit modules (custom property mf_env_snaps); objects must be unparented or the parent transform is respected via matrix_world. Scale is preserved from the target frame only if both are unscaled.
* Required params: `object`, `snap`, `target`, `target_snap`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `snap` | string | yes |  | minLength=`1`; maxLength=`32` |  |
| `target` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `target_snap` | string | yes |  | minLength=`1`; maxLength=`32` |  |
| `facing` | boolean |  | `true` |  | true: outward axes oppose (pieces continue each other); false: frames coincide. |

Examples:

```json
{"object": "WallB", "snap": "left", "target": "WallA", "target_snap": "right"}
```

### `env.validate_grid`

Report off-grid modules, gaps/overlaps between modules (bounds comparison) and duplicated coincident pieces.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Limitations: Axis-aligned bounds of the declared module envelope, not exact solids: openings and styling are ignored. Wall-to-wall interpenetration no larger than one wall thickness in plan (non-parallel pieces only) is a corner joint: it is listed in corner_overlaps with its real overlap extent/volume and the coplanar faces (z-fighting risk, also returned as a warning) but fails the check only with strict_corners=true. O(n^2) pairs.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `collection` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Layout sub-collection to check ('MESHFORGE' = every kit module in the scene). Default: the single env.layout of the active asset (or of MESHFORGE when no asset is active); several layouts -> error ambiguous_collection; no layout -> the loose kit modules of the active asset (or of MESHFORGE). The scope used is returned as 'scope'. |
| `strict_corners` | boolean |  | `false` |  | true: wall corner joints that interpenetrate (corner_overlaps) fail the check like overlaps. |
| `grid` | number |  |  | exclusiveMinimum=`0` | Grid to test against. Default: each module's own kit grid. |
| `tolerance` | number |  | `1e-06` | exclusiveMinimum=`0` | Position tolerance (m). |
| `gap_max` | number |  | `0.05` | exclusiveMinimum=`0` | Separations in (tolerance, gap_max] along one axis are gaps (m). |
| `z_step` | number |  | `0.0` | minimum=`0` | If > 0, pivot Z must be a multiple of this (m). |

Examples:

```json
{"collection": "Plan"}
```

## Category: export

### `export.asset`

Export objects/collection to glb/gltf/fbx/obj/stl/ply/usd/usdz with an engine profile and verify by re-import.

* Mutates scene: **no**
* Side effects: writes files; scene, selection and active object are left unchanged. With an active asset that has a workspace (outputs/<asset>/brief.json) the result is also stored as outputs/<asset>/export_last.json and, if outputs/<asset>/qa.json exists, its 'export' check is set to the verify status (result key 'qa')
* Units: meters
* Limitations: Engine profiles set Blender exporter options only; behaviour inside Unreal/Unity is not tested here (Godot only via export.godot_smoke when Godot is installed). Bounds are compared with armatures in rest position; with object-level animation the bounds check is NOT_APPLICABLE. STL/PLY merge all meshes and carry no materials; Blender's STL importer drops exactly duplicated coincident triangles, which shows up as a triangle_count FAIL. save_blend stores the whole file, not only the exported objects. Action check requires >=1 imported action, not equality. usd/usdz: Blender's USD exporter, Z up and metres for every profile (engine profiles do not change USD options), always evaluated geometry, UsdPreviewSurface materials; usdz packs the textures into the archive. The file is checked by Blender's own importer only - Apple AR Quick Look / usdchecker compliance is NOT tested. Armature, bone and action checks are NOT_APPLICABLE for USD.
* Required params: `path`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `path` | string | yes |  | minLength=`1` | Output file. Relative paths go under the user outputs dir; extension is added/replaced to match 'format'. |
| `format` | string |  | `"glb"` | one of `"glb"`, `"gltf"`, `"fbx"`, `"obj"`, `"stl"`, `"ply"`, `"usd"`, `"usdz"` |  |
| `profile` | string |  | `"generic"` | one of `"generic"`, `"godot"`, `"unreal"`, `"unity"` | Engine axis/scale/collision-name conventions. |
| `objects` | array<string> |  |  | items: minLength=`1`; maxLength=`128` | Objects to export. Default: every object of the ACTIVE ASSET (asset.create / asset.activate) when one is active, otherwise every object of the MESHFORGE collection. |
| `collection` | string |  |  |  | Export all objects of this collection instead. |
| `override_blocked_export` | boolean |  | `false` |  | Export although the active asset's qa.json has critical FAILs. Only with explicit user approval. |
| `apply_modifiers` | boolean |  | `true` |  |  |
| `materials` | boolean |  | `true` |  | Include materials and textures (embedded in GLB). |
| `animations` | boolean |  | `true` |  |  |
| `triangulate` | boolean |  | `true` |  | FBX/OBJ/PLY/USD: write triangles (glTF and STL always do). |
| `tangents` | boolean |  | `false` |  |  |
| `scale` | number |  | `1.0` | exclusiveMinimum=`0` | Extra global scale (not allowed for glTF and USD). |
| `fbx_scale_mode` | string |  |  | one of `"FBX_SCALE_NONE"`, `"FBX_SCALE_UNITS"`, `"FBX_SCALE_CUSTOM"`, `"FBX_SCALE_ALL"` | Override the profile's FBX 'apply scalings' mode. |
| `include_armatures` | boolean |  | `true` |  | Also export armatures that deform or parent the chosen objects. |
| `save_blend` | boolean |  | `false` |  | Also save an editable copy of the whole current .blend next to the export. |
| `verify` | boolean |  | `true` |  | Re-import the file into a temporary scene and compare with the source. |
| `tolerance` | number |  | `0.0001` | exclusiveMinimum=`0` | Bounds tolerance in metres for the round-trip check. |
| `strict` | boolean |  | `false` |  | Fail the operation (file is kept) when a round-trip check fails. |

Examples:

```json
{"path": "crate.glb", "format": "glb", "profile": "godot"}
{"path": "arm.fbx", "format": "fbx", "profile": "unreal", "objects": ["Arm"]}
```

### `export.formats`

List which exporters (and matching importers used for verification) exist in this Blender.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Required params: none

_No parameters._

### `export.godot_smoke`

Load an exported GLB in a headless Godot project and report node/mesh/triangle counts (status NOT_RUN when Godot is not installed).

* Mutates scene: **no**
* Side effects: creates a temporary Godot project under the user data dir and runs Godot
* Units: meters, radians
* Limitations: Requires a Godot 4.x executable; without it the result status is NOT_RUN (not a pass). Blocks Blender while Godot runs. Checks loading and counts only, not rendering or gameplay.
* Required params: `path`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `path` | string | yes |  | minLength=`1` | Existing .glb/.gltf file inside the allowed roots (relative: user outputs dir). |
| `timeout` | number |  | `120` | minimum=`5`; maximum=`600` | Seconds per Godot invocation. |
| `expect_triangles` | integer |  |  | minimum=`0` | If given, the triangle count seen by Godot must match. |
| `keep_project` | boolean |  | `false` |  |  |

Examples:

```json
{"path": "crate.glb"}
```

## Category: geometry

### `geometry.apply_transform`

Apply location/rotation/scale of an object to its mesh (world shape unchanged).

* Mutates scene: **yes**
* Side effects: bakes object transform into mesh data
* Units: meters, radians
* Limitations: Refused when the mesh data is shared by several objects. Children keep their world transform. Applying rotation but not a non-uniform scale bakes a shear into the mesh (exact in world space).
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `location` | boolean |  | `false` |  |  |
| `rotation` | boolean |  | `true` |  |  |
| `scale` | boolean |  | `true` |  |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "location": false, "rotation": true, "scale": true}
```

### `geometry.bevel`

Bevel edges (selector or sharp edges by angle) destructively, or add/configure a non-destructive Bevel modifier with angle limit and harden normals.

* Mutates scene: **yes**
* Side effects: modifies mesh or adds a Bevel modifier
* Units: meters, radians
* Limitations: With clamp=true the effective width may be smaller than requested where edges are short. harden_normals in mesh mode needs smooth shading to be visible. harden_normals only fixes the faces next to the bevel; it does NOT fix streaks on large boolean-cut faces - use weighted_normals=true for that (works in both modes, always as a modifier; needs smooth or auto shading - on a flat-shaded mesh it has no visible effect and a warning is returned). Modifier mode is non-destructive; the base mesh counts do not change until geometry.modifier action=apply.
* Required params: `object`, `width`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object |  |  | keys: `region`, `faces_by_normal`, `sharp_edges` | edge selector; omit to use sharp edges >= sharp_angle_deg. In modifier mode a selector is written to bevel weights. |
| `sharp_angle_deg` | number |  | `30.0` | minimum=`0`; maximum=`180` |  |
| `width` | number | yes |  | exclusiveMinimum=`0` |  |
| `segments` | integer |  | `1` | minimum=`1`; maximum=`64` |  |
| `profile` | number |  | `0.5` | exclusiveMinimum=`0`; exclusiveMaximum=`1` | 0.5 = round |
| `clamp` | boolean |  | `true` |  | clamp overlap |
| `width_type` | string |  | `"OFFSET"` | one of `"OFFSET"`, `"WIDTH"`, `"DEPTH"`, `"PERCENT"`, `"ABSOLUTE"` |  |
| `mode` | string |  | `"mesh"` | one of `"mesh"`, `"modifier"` |  |
| `harden_normals` | boolean |  | `false` |  |  |
| `weighted_normals` | boolean |  | `false` |  | Also add/configure a WEIGHTED_NORMAL modifier 'MF_WeightedNormal' (face-area weighting, keep_sharp, face influence; placed last) so large flat faces - e.g. boolean-cut ngon fans - shade flat next to the bevel. Use this instead of harden_normals when smooth shading shows diagonal streaks; in modifier mode the Bevel then marks face strength (FSTR_AFFECTED) and its own harden_normals is turned off. |
| `modifier_name` | string |  | `"MF_Bevel"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "width": 0.01, "segments": 2}
{"object": "Body", "width": 0.005, "segments": 3, "mode": "modifier", "sharp_angle_deg": 35, "harden_normals": true}
```

### `geometry.bisect`

Cut the mesh with a plane; optionally clear one side and fill the cut.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: Fill triangulates then dissolves the cap (Blender triangle_fill); caps of open meshes may be incomplete.
* Required params: `object`, `plane_point`, `plane_normal`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `plane_point` | array<number> | yes |  | minItems=`3`; maxItems=`3` |  |
| `plane_normal` | array<number> | yes |  | minItems=`3`; maxItems=`3` |  |
| `space` | string |  | `"object"` | one of `"object"`, `"world"` |  |
| `clear_inner` | boolean |  | `false` |  | remove geometry behind the plane (-normal side) |
| `clear_outer` | boolean |  | `false` |  | remove geometry in front of the plane (+normal side) |
| `fill` | boolean |  | `false` |  | cap the cut (requires clearing exactly one side) |
| `threshold` | number |  | `1e-05` | minimum=`0` |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "plane_point": [0, 0, 0.5], "plane_normal": [0, 0, 1], "clear_outer": true, "fill": true}
```

### `geometry.boolean`

Boolean difference/union/intersect with another managed mesh object (exact solver by default).

* Mutates scene: **yes**
* Side effects: modifies mesh or adds a Boolean modifier; may hide/delete the cutter
* Units: meters, radians
* Limitations: Both operands should be closed manifold meshes with outward normals for a reliable result; the result is checked for emptiness and non-manifold edges are reported, not repaired. Booleans leave n-gons and dense vertices around cuts (clean up before subdivision).
* Required params: `object`, `cutter`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `cutter` | string | yes |  | minLength=`1`; maxLength=`128` | managed mesh object used as the operand |
| `operation` | string |  | `"difference"` | one of `"difference"`, `"union"`, `"intersect"` |  |
| `solver` | string |  | `"exact"` | one of `"exact"`, `"fast"`, `"manifold"` |  |
| `apply` | boolean |  | `true` |  |  |
| `cutter_action` | string |  | `"hide"` | one of `"keep"`, `"hide"`, `"delete"` | 'delete' requires apply=true |
| `modifier_name` | string |  | `"MF_Boolean"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "cutter": "Cutter", "operation": "difference", "cutter_action": "delete"}
```

### `geometry.bridge`

Bridge two (or more) edge loops with faces.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: Loops should have the same edge count for clean quads; otherwise Blender triangulates the bridge.
* Required params: `object`, `select`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object | yes |  | keys: `region`, `faces_by_normal`, `sharp_edges` | edges of all loops to bridge |
| `select_b` | object |  |  | keys: `region`, `faces_by_normal`, `sharp_edges` | optional second loop (unioned with 'select') |
| `twist` | integer |  | `0` |  | twist offset for closed loops |
| `cyclic` | boolean |  | `false` |  | also connect last loop to first |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Pipe", "select": {"boundary": true}}
```

### `geometry.dissolve`

Dissolve verts/edges/faces by selector, or limited dissolve by angle.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: Dissolving produces n-gons; triangulate before export if the target needs it.
* Required params: `object`, `mode`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `mode` | string | yes |  | one of `"verts"`, `"edges"`, `"faces"`, `"limited"` |  |
| `select` | object |  |  | keys: `region`, `faces_by_normal`, `sharp_edges` | elements to dissolve; in 'limited' mode restricts the affected edges (default all) |
| `angle_deg` | number |  | `5.0` | maximum=`180`; exclusiveMinimum=`0` | limited dissolve: max angle between faces |
| `dissolve_verts` | boolean |  | `true` |  | edges/faces mode: also dissolve leftover 2-edge vertices |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "mode": "limited", "angle_deg": 1.0}
```

### `geometry.extrude`

Extrude a face region along its normals or along a vector by an exact distance.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: Region mode moves each new vertex along the normalized average of adjacent extruded face normals (exact offset only for planar regions). No self-intersection check.
* Required params: `object`, `select`, `distance`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object | yes |  | keys: `region`, `faces_by_normal`, `sharp_edges` | Selector spec: {all:true} \| {index:[..]} \| {faces_by_normal:{direction,max_angle_deg,space}} \| {region:{min,max,space,mode}} \| {sharp_edges:{min_angle_deg}} \| {boundary:true} \| {attribute:name} \| {vertex_group:{name,min_weight}} \| {and:[..]} \| {or:[..]} \| {not:{..}}; optional 'domain' per leaf. Indices are not stable across topology changes. region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is selected when all its vertices are inside) or 'center' (its centre is inside); space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, min_angle_deg). |
| `distance` | number | yes |  |  | meters; negative extrudes inward |
| `direction` | array<number> |  |  | minItems=`3`; maxItems=`3` | object-space direction (normalized internally). Omit to move along the averaged normals of the region. |
| `individual` | boolean |  | `false` |  | extrude each face separately along its own normal |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "select": {"faces_by_normal": {"direction": [0, 0, 1]}}, "distance": 0.2}
```

### `geometry.grid_fill`

Fill between two edge chains, or a single closed edge loop, with a quad grid.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: A closed loop needs an even edge count; rails are the 'span' edges starting at 'offset' and the opposite 'span' edges. Curvature is interpolated from the boundary only.
* Required params: `object`, `select`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object | yes |  | keys: `region`, `faces_by_normal`, `sharp_edges` | edges: two open chains of equal length, or one closed loop |
| `span` | integer |  |  | minimum=`1` | closed loop: edges per rail (default loop/4) |
| `offset` | integer |  | `0` |  | closed loop: rotate the rail start |
| `simple_blend` | boolean |  | `false` |  |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Cap", "select": {"boundary": true}, "span": 4}
```

### `geometry.inset`

Inset faces by thickness (and optional depth), as a region or individually.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: Thickness larger than the face allows produces overlapping geometry (not clamped).
* Required params: `object`, `select`, `thickness`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object | yes |  | keys: `region`, `faces_by_normal`, `sharp_edges` | Selector spec: {all:true} \| {index:[..]} \| {faces_by_normal:{direction,max_angle_deg,space}} \| {region:{min,max,space,mode}} \| {sharp_edges:{min_angle_deg}} \| {boundary:true} \| {attribute:name} \| {vertex_group:{name,min_weight}} \| {and:[..]} \| {or:[..]} \| {not:{..}}; optional 'domain' per leaf. Indices are not stable across topology changes. region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is selected when all its vertices are inside) or 'center' (its centre is inside); space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, min_angle_deg). |
| `thickness` | number | yes |  | exclusiveMinimum=`0` |  |
| `depth` | number |  | `0.0` |  |  |
| `individual` | boolean |  | `false` |  |  |
| `even_offset` | boolean |  | `true` |  |  |
| `outset` | boolean |  | `false` |  | region mode only |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "select": {"faces_by_normal": {"direction": [0, 0, 1]}}, "thickness": 0.05, "depth": -0.02}
```

### `geometry.join`

Join managed mesh objects into the first one (world positions preserved).

* Mutates scene: **yes**
* Side effects: merges meshes into the first object, deletes the others
* Units: meters, radians
* Limitations: Modifiers of the target stay live; modifiers of the joined objects are dropped unless apply_modifiers. Joined parts are not booleaned: overlapping volumes stay as intersecting shells.
* Required params: `objects`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `objects` | array<string> | yes |  | minItems=`2`; maxItems=`500`; items: minLength=`1`; maxLength=`128` |  |
| `apply_modifiers` | boolean |  | `false` |  | bake modifiers of the joined (non-target) objects |
| `weld_distance` | number |  | `0.0` | minimum=`0` | > 0 merges coincident vertices afterwards |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"objects": ["Body", "Handle"]}
```

### `geometry.loop_cut`

Insert edge loops across the quad edge ring(s) containing the selected edge(s).

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: Cuts are evenly spaced (no slide factor). The ring stops at non-quad faces.
* Required params: `object`, `select`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object | yes |  | keys: `region`, `faces_by_normal`, `sharp_edges` | one or more seed edges of the ring to cut |
| `cuts` | integer |  | `1` | minimum=`1`; maximum=`64` |  |
| `expand_ring` | boolean |  | `true` |  | false: cut exactly the selected edges |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "select": {"index": [0]}, "cuts": 2}
```

### `geometry.mesh_from_data`

Create a mesh object from explicit vertices and faces (validated).

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Max 200k vertices. Rejects out-of-range indices, repeated indices in a face or edge, zero-area faces, duplicate faces and loose edges unless allow_defects=true (which never relaxes index checks: a face that repeats a vertex cannot exist in a Blender mesh). Does not check self-intersection. A mesh built with allow_defects fails quality gates until topology.repair is run.
* Required params: `vertices`, `faces`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `vertices` | array<array<number>> | yes |  | minItems=`3`; maxItems=`200000`; items: minItems=`3`; maxItems=`3` |  |
| `faces` | array<array<integer>> | yes |  | minItems=`1`; maxItems=`800000`; items: minItems=`3`; maxItems=`4096`; items: minimum=`0` |  |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |
| `recalc_normals` | boolean |  | `false` |  | Make winding consistent/outward (closed meshes). |
| `allow_loose_vertices` | boolean |  | `false` |  |  |
| `edges` | array<array<integer>> |  | `[]` | maxItems=`800000`; items: minItems=`2`; maxItems=`2`; items: minimum=`0` | Extra edges as vertex index pairs. An edge that no face uses is a loose (wire) edge and needs allow_defects=true. |
| `allow_defects` | boolean |  | `false` |  | Test fixtures / damaged-mesh reproduction only: keep zero-area faces, duplicate faces (same vertex set), loose edges and loose vertices instead of rejecting them. Every kept defect is counted in metrics.defects and in a warning. |

Examples:

```json
{"vertices": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], "faces": [[0, 1, 2, 3]]}
{"vertices": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [2, 0, 0], [2, 1, 0]], "faces": [[0, 1, 2, 3], [0, 1, 2, 3]], "edges": [[4, 5]], "allow_defects": true}
```

### `geometry.mirror`

Mirror across object-local axes with merge threshold, as a modifier or applied.

* Mutates scene: **yes**
* Side effects: adds a Mirror modifier or modifies mesh
* Units: meters, radians
* Limitations: apply=true evaluates only this modifier on the base mesh. Vertices on the plane merge only within merge_threshold.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `axis` | array<string> |  | `["x"]` | minItems=`1`; maxItems=`3`; items: one of `"x"`, `"y"`, `"z"` |  |
| `merge_threshold` | number |  | `0.0001` | minimum=`0` | 0 disables merging |
| `bisect` | boolean |  | `false` |  | cut away geometry crossing the mirror plane first |
| `clipping` | boolean |  | `false` |  |  |
| `mirror_object` | string |  |  | minLength=`1`; maxLength=`128` | optional object whose origin/orientation defines the mirror plane |
| `apply` | boolean |  | `false` |  |  |
| `modifier_name` | string |  | `"MF_Mirror"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Half", "axis": ["x"], "apply": true}
```

### `geometry.modifier`

Modifier lifecycle: add, configure, apply, remove, move, list. Types: BEVEL, SUBSURF, MIRROR, SOLIDIFY, ARRAY, BOOLEAN, WEIGHTED_NORMAL, TRIANGULATE, DECIMATE, REMESH, DISPLACE, SMOOTH.

* Mutates scene: **yes**
* Side effects: adds/configures/applies/removes modifiers
* Units: meters, radians
* Limitations: apply with a single name evaluates ONLY that modifier on the base mesh (like Blender when it is not first); apply all=true bakes the whole visible stack in order. Applying is refused on meshes with shape keys. DISPLACE has no texture support here (strength along direction only). Angles in radians.
* Required params: `object`, `action`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `action` | string | yes |  | one of `"add"`, `"configure"`, `"apply"`, `"remove"`, `"move"`, `"list"` |  |
| `type` | string |  |  |  | modifier type for action=add (see summary) |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | modifier name (add: optional new name; others: required, except apply/remove with all=true) |
| `settings` | object |  |  |  | validated per type; e.g. BEVEL {width, segments, limit_method, angle_limit(rad), harden_normals}; SUBSURF {levels, render_levels}; ARRAY {count, relative_offset_displace}; BOOLEAN {operation, solver, object}; DECIMATE {decimate_type, ratio}; object references by name/UUID. action=list returns the full allowed set with current values. |
| `all` | boolean |  | `false` |  | apply/remove every modifier (stack order) |
| `index` | integer |  |  | minimum=`0` | action=move: new stack position |
| `show_viewport` | boolean |  |  |  |  |
| `show_render` | boolean |  |  |  |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "action": "add", "type": "BEVEL", "settings": {"width": 0.01, "segments": 2, "limit_method": "ANGLE", "angle_limit": 0.5236}}
{"object": "Body", "action": "apply", "all": true}
{"object": "Body", "action": "list"}
```

### `geometry.primitive`

Create a mesh primitive: cube/box, cylinder, cone, uv_sphere, ico_sphere, torus, plane, grid.

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Polygonal approximations: cylinder/sphere vertices lie on the nominal radius (inscribed). Flat shaded; use geometry.set_shading. Primitives are a starting point, not a finished asset.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `type` | string |  |  | one of `"cube"`, `"box"`, `"cylinder"`, `"cone"`, `"uv_sphere"`, `"ico_sphere"`, `"torus"`, `"plane"`, `"grid"` |  |
| `kind` | string |  |  | one of `"cube"`, `"box"`, `"cylinder"`, `"cone"`, `"uv_sphere"`, `"ico_sphere"`, `"torus"`, `"plane"`, `"grid"` | alias of 'type' (give exactly one of them) |
| `size` | number \| array<number> |  | `1.0` |  | cube/box: edge lengths (number or [x,y,z]); plane/grid: side lengths [x,y,(ignored)] |
| `radius` | number |  | `0.5` | exclusiveMinimum=`0` | cylinder/cone base/sphere radius; torus major radius |
| `radius_top` | number |  | `0.0` | minimum=`0` | cone top radius |
| `minor_radius` | number |  | `0.125` | exclusiveMinimum=`0` | torus tube radius |
| `depth` | number |  | `1.0` | exclusiveMinimum=`0` | cylinder/cone height (Z) |
| `segments` | integer |  | `32` | minimum=`3`; maximum=`1024` | around-axis segments (cylinder/cone/uv_sphere/torus major) |
| `rings` | integer |  | `16` | minimum=`2`; maximum=`1024` | uv_sphere latitude rings; torus minor segments (min 3) |
| `subdivisions` | integer |  | `2` | minimum=`1`; maximum=`7` | ico_sphere |
| `cells` | array<integer> |  | `[10, 10]` | minItems=`2`; maxItems=`2`; items: minimum=`1`; maximum=`1000` | grid cells [x, y] |
| `cap_ends` | boolean |  | `true` |  |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |
| `rotation` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` | XYZ euler, radians |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |

Examples:

```json
{"type": "box", "size": [2, 1, 0.5], "name": "Body"}
{"type": "cylinder", "radius": 0.2, "depth": 1.0, "segments": 48}
```

### `geometry.query`

Resolve a selector on a mesh: counts, bounds, centroid, area/length, optional indices.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Limitations: Element indices are NOT stable: any topology-changing operation renumbers them. Use the returned 'revision' as expected_revision in the next call, or geometry.store_selection. Works on the base mesh (modifiers not evaluated). Read-only; also works on non-managed objects.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object |  | `{"all": true}` | keys: `region`, `faces_by_normal`, `sharp_edges` | Selector spec: {all:true} \| {index:[..]} \| {faces_by_normal:{direction,max_angle_deg,space}} \| {region:{min,max,space,mode}} \| {sharp_edges:{min_angle_deg}} \| {boundary:true} \| {attribute:name} \| {vertex_group:{name,min_weight}} \| {and:[..]} \| {or:[..]} \| {not:{..}}; optional 'domain' per leaf. Indices are not stable across topology changes. region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is selected when all its vertices are inside) or 'center' (its centre is inside); space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, min_angle_deg). |
| `domain` | string |  | `"faces"` | one of `"verts"`, `"edges"`, `"faces"` |  |
| `space` | string |  | `"object"` | one of `"object"`, `"world"` | space of the reported bounds/centroid/area |
| `include_indices` | boolean |  | `false` |  |  |
| `max_indices` | integer |  | `1000` | minimum=`1`; maximum=`20000` |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "select": {"faces_by_normal": {"direction": [0, 0, 1], "max_angle_deg": 5}}}
```

### `geometry.separate`

Separate disconnected mesh islands (loose parts) into individual objects.

* Mutates scene: **yes**
* Side effects: splits loose parts into new objects
* Units: meters, radians
* Limitations: Connectivity is by shared vertices. The original keeps the island with the most vertices and its modifiers; new parts get no modifiers.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `max_parts` | integer |  | `256` | minimum=`2`; maximum=`1000` |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Joined"}
```

### `geometry.set_shading`

Set shading: flat, smooth, or auto (smooth faces + sharp edges where the face angle exceeds a limit).

* Mutates scene: **yes**
* Side effects: modifies face smooth flags and sharp edges
* Units: meters, radians
* Limitations: 'auto' is static in Blender 4.5: it marks sharp edges once (Mesh.set_sharp_from_angle); re-run after topology edits. It does not add the 'Smooth by Angle' node modifier.
* Required params: `object`, `mode`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `mode` | string | yes |  | one of `"flat"`, `"smooth"`, `"auto"` |  |
| `angle_deg` | number |  | `30.0` | minimum=`0`; maximum=`180` | auto: edges sharper than this are marked sharp |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "mode": "auto", "angle_deg": 35}
```

### `geometry.solidify`

Give a surface thickness (Solidify modifier, applied by default).

* Mutates scene: **yes**
* Side effects: adds a Solidify modifier or modifies mesh
* Units: meters, radians
* Limitations: Simple-extrude solidify: thickness is exact on flat areas with even_thickness, approximate at sharp corners; a closed input gives two nested shells.
* Required params: `object`, `thickness`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `thickness` | number | yes |  | exclusiveMinimum=`0` |  |
| `offset` | number |  | `-1.0` | minimum=`-1`; maximum=`1` | -1 inward, 0 centered, +1 outward (relative to normals) |
| `even_thickness` | boolean |  | `true` |  |  |
| `rim` | boolean |  | `true` |  | close open boundaries |
| `apply` | boolean |  | `true` |  |  |
| `modifier_name` | string |  | `"MF_Solidify"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Panel", "thickness": 0.02}
```

### `geometry.split`

Split geometry: detach a face region from its surroundings, or split along edges.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: Split parts stay in the same object with coincident vertices (use geometry.separate to make objects).
* Required params: `object`, `select`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object | yes |  | keys: `region`, `faces_by_normal`, `sharp_edges` | Selector spec: {all:true} \| {index:[..]} \| {faces_by_normal:{direction,max_angle_deg,space}} \| {region:{min,max,space,mode}} \| {sharp_edges:{min_angle_deg}} \| {boundary:true} \| {attribute:name} \| {vertex_group:{name,min_weight}} \| {and:[..]} \| {or:[..]} \| {not:{..}}; optional 'domain' per leaf. Indices are not stable across topology changes. region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is selected when all its vertices are inside) or 'center' (its centre is inside); space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, min_angle_deg). |
| `mode` | string |  | `"faces"` | one of `"faces"`, `"edges"` |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "select": {"faces_by_normal": {"direction": [0, 0, 1]}}}
```

### `geometry.store_selection`

Store a selector result as a named boolean attribute that survives topology edits; reuse with {"attribute": name}.

* Mutates scene: **yes**
* Side effects: adds/overwrites a boolean mesh attribute
* Units: meters, radians
* Limitations: Attribute propagation through later operations follows Blender's bmesh rules (new faces created from tagged faces usually inherit the tag); verify with geometry.query.
* Required params: `object`, `select`, `name`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object | yes |  | keys: `region`, `faces_by_normal`, `sharp_edges` | Selector spec: {all:true} \| {index:[..]} \| {faces_by_normal:{direction,max_angle_deg,space}} \| {region:{min,max,space,mode}} \| {sharp_edges:{min_angle_deg}} \| {boundary:true} \| {attribute:name} \| {vertex_group:{name,min_weight}} \| {and:[..]} \| {or:[..]} \| {not:{..}}; optional 'domain' per leaf. Indices are not stable across topology changes. region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is selected when all its vertices are inside) or 'center' (its centre is inside); space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, min_angle_deg). |
| `domain` | string |  | `"faces"` | one of `"verts"`, `"edges"`, `"faces"` |  |
| `name` | string | yes |  | pattern=`"[A-Za-z_][A-Za-z0-9_]{0,40}"` |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "select": {"faces_by_normal": {"direction": [0, 0, 1]}}, "name": "top"}
```

### `geometry.subdivide`

Subdivide selected edges (default all) with N cuts and optional smoothing.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: Topological subdivision (not Catmull-Clark; use geometry.modifier SUBSURF for that). Partial selections create triangles/ngons at the transition.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object |  | `{"all": true}` | keys: `region`, `faces_by_normal`, `sharp_edges` | Selector spec: {all:true} \| {index:[..]} \| {faces_by_normal:{direction,max_angle_deg,space}} \| {region:{min,max,space,mode}} \| {sharp_edges:{min_angle_deg}} \| {boundary:true} \| {attribute:name} \| {vertex_group:{name,min_weight}} \| {and:[..]} \| {or:[..]} \| {not:{..}}; optional 'domain' per leaf. Indices are not stable across topology changes. region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is selected when all its vertices are inside) or 'center' (its centre is inside); space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, min_angle_deg). |
| `cuts` | integer |  | `1` | minimum=`1`; maximum=`64` |  |
| `smooth` | number |  | `0.0` | minimum=`0`; maximum=`1` |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "cuts": 2}
```

### `geometry.transform_elements`

Translate/rotate/scale selected mesh elements (order: scale, rotate, translate) about a pivot.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: Rotation/scale axes are object-local. No collision or self-intersection check.
* Required params: `object`, `select`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object | yes |  | keys: `region`, `faces_by_normal`, `sharp_edges` | Selector spec: {all:true} \| {index:[..]} \| {faces_by_normal:{direction,max_angle_deg,space}} \| {region:{min,max,space,mode}} \| {sharp_edges:{min_angle_deg}} \| {boundary:true} \| {attribute:name} \| {vertex_group:{name,min_weight}} \| {and:[..]} \| {or:[..]} \| {not:{..}}; optional 'domain' per leaf. Indices are not stable across topology changes. region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is selected when all its vertices are inside) or 'center' (its centre is inside); space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, min_angle_deg). |
| `domain` | string |  | `"verts"` | one of `"verts"`, `"edges"`, `"faces"` |  |
| `translate` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |
| `scale` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |
| `rotate` | array<number> |  |  | minItems=`3`; maxItems=`3` | XYZ euler radians |
| `pivot` | string \| array<number> |  | `"centroid"` |  | pivot for scale/rotate (object space): selection centroid, object origin, or a point |
| `space` | string |  | `"object"` | one of `"object"`, `"world"` | space of the translate vector |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "select": {"faces_by_normal": {"direction": [0, 0, 1]}}, "domain": "faces", "translate": [0, 0, 0.1], "scale": [0.8, 0.8, 1]}
```

### `geometry.weld`

Merge vertices by distance.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: Merging can create non-manifold geometry if distinct surfaces touch.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `select` | object |  | `{"all": true}` | keys: `region`, `faces_by_normal`, `sharp_edges` | Selector spec: {all:true} \| {index:[..]} \| {faces_by_normal:{direction,max_angle_deg,space}} \| {region:{min,max,space,mode}} \| {sharp_edges:{min_angle_deg}} \| {boundary:true} \| {attribute:name} \| {vertex_group:{name,min_weight}} \| {and:[..]} \| {or:[..]} \| {not:{..}}; optional 'domain' per leaf. Indices are not stable across topology changes. region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is selected when all its vertices are inside) or 'center' (its centre is inside); space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, min_angle_deg). |
| `distance` | number |  | `0.0001` | exclusiveMinimum=`0` |  |
| `expected_revision` | integer |  |  |  | Fail with revision_conflict unless the object has this revision. |

Examples:

```json
{"object": "Body", "distance": 0.0001}
```

## Category: hard_surface

### `hard.armor_plate`

Build a separate armor plate from a face region: shrunk by a margin, floated at a gap, given thickness and chamfered outer edges; follows curved regions.

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: The source mesh is not modified. Region must have a boundary. Chamfer must be smaller than thickness and margin geometry; no fasteners are added (use hard.fastener). Region islands too small for the margin (e.g. recess/groove walls caught by a normal filter) are skipped with a warning (metrics.islands_skipped); it fails only when no island survives.
* Required params: `object`, `region`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `region` | object | yes |  | keys: `faces`, `normal`, `angle`, `box_min`, `box_max`, `attribute` | Face region (object space), criteria intersected: faces=[indices], normal+angle, box_min/box_max (face centers), attribute (bool face attribute). |
| `thickness` | number |  | `0.01` | exclusiveMinimum=`0` |  |
| `margin` | number |  | `0.01` | minimum=`0` | plate edge pulled in from the region border |
| `gap` | number |  | `0.0` | minimum=`0` | stand-off between surface and plate underside |
| `chamfer` | number |  | `0.002` | minimum=`0` | chamfer of the outer top edge |
| `parent` | boolean |  | `true` |  | parent the plate to the source object |
| `name` | string |  | `"ArmorPlate"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |

Examples:

```json
{"object": "Hull", "region": {"normal": [0, 0, 1]}, "thickness": 0.012, "margin": 0.02, "gap": 0.002}
```

### `hard.cable`

Cable/hose: round tube swept between two or more anchor points with a parabolic sag per span (rotation-minimizing frames, capped ends).

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Sag is a parabola (close to a catenary for small sag), identical for every span; cable kinks at intermediate anchors (clamped). No collision avoidance with other geometry.
* Required params: `points`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `points` | array<array<number>> | yes |  | minItems=`2`; maxItems=`256`; items: minItems=`3`; maxItems=`3` | anchor/clamp points in world space |
| `sag` | number |  | `0.05` | minimum=`0` | maximum drop at the middle of each span |
| `gravity` | array<number> |  | `[0, 0, -1]` | minItems=`3`; maxItems=`3` |  |
| `radius` | number |  | `0.005` | exclusiveMinimum=`0` |  |
| `sides` | integer |  | `12` | minimum=`3`; maximum=`64` |  |
| `span_segments` | integer |  | `16` | minimum=`2`; maximum=`256` |  |
| `name` | string |  | `"Cable"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |

Examples:

```json
{"points": [[0, 0, 1], [1, 0, 1]], "sag": 0.1, "radius": 0.006}
```

### `hard.fastener`

Place ISO-proportioned fasteners (hex bolt, socket cap screw, hex nut, rivet; M3-M24, thread-less) at points, aligned to a given normal or to the nearest surface of a target mesh.

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: No thread geometry (smooth shank, plain nut bore = nominal diameter). Hex chamfer is a corner clip, not a true 30-degree cone. All fasteners are joined in one object whose origin is the centroid of the seat points (origin='first': the first seat). metrics.bounds_min/max are WORLD space (like the seat list); metrics.local_bounds_min/max are relative to the origin (metrics.origin). No holes are cut into the target.
* Required params: `points`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `type` | string |  | `"hex_bolt"` | one of `"hex_bolt"`, `"socket_cap"`, `"hex_nut"`, `"rivet"` |  |
| `size` | string |  | `"M8"` | one of `"M3"`, `"M4"`, `"M5"`, `"M6"`, `"M8"`, `"M10"`, `"M12"`, `"M14"`, `"M16"`, `"M20"`, `"M24"` |  |
| `points` | array<array<number>> | yes |  | minItems=`1`; maxItems=`5000`; items: minItems=`3`; maxItems=`3` | world-space seat positions |
| `normal` | array<number> |  |  | minItems=`3`; maxItems=`3` | seat normal for all points (default +Z, or target surface normal) |
| `target` | string |  |  | minLength=`1`; maxLength=`128` | mesh to snap points onto (nearest surface point + its normal) |
| `spin` | number |  | `0.0` |  | rotation about the fastener axis, radians |
| `shank` | number |  | `0.0` | minimum=`0` | plain shank length below the seat (meters, after scale); 0 = head only |
| `scale` | number |  | `1.0` | exclusiveMinimum=`0` | uniform scale of the real ISO size (1 = true millimetres in meters) |
| `segments` | integer |  | `24` | one of `6`, `12`, `24`, `48` |  |
| `parent` | boolean |  | `true` |  | parent to target (when given) |
| `origin` | string |  | `"center"` | one of `"center"`, `"first"` | Object origin: center = centroid of all (snapped) seat points; first = the first seat point. |
| `name` | string |  | `"Fasteners"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |

Examples:

```json
{"type": "hex_bolt", "size": "M8", "points": [[0.05, 0.05, 0.02]], "normal": [0, 0, 1]}
{"type": "rivet", "size": "M4", "points": [[0, 0, 1], [0.1, 0, 1]], "target": "Hull"}
```

### `hard.gear`

Spur gear from real parameters: module, tooth count, pressure angle, sampled involute flanks, face width and bore.

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Involute is sampled (flank_steps segments); root fillet is a straight transition, undercut of low tooth counts is not modeled; no profile shift, helix or keyway. Addendum = module, dedendum = 1.25 module. End faces are quads from outline to bore (or to a hub n-gon).
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `module` | number |  | `0.002` | exclusiveMinimum=`0` | pitch diameter / teeth (meters) |
| `teeth` | integer |  | `20` | minimum=`6`; maximum=`400` |  |
| `pressure_angle` | number |  | `0.349066` | minimum=`0.2`; maximum=`0.5` | radians (20 deg default) |
| `width` | number |  | `0.01` | exclusiveMinimum=`0` | face width along Z |
| `bore` | number |  | `0.0` | minimum=`0` | bore diameter (0 = solid) |
| `flank_steps` | integer |  | `4` | minimum=`1`; maximum=`16` | segments per involute flank |
| `backlash` | number |  | `0.0` | minimum=`0` | tooth thinning at the pitch circle (meters) |
| `name` | string |  | `"Gear"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |
| `rotation` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` | XYZ euler, radians |

Examples:

```json
{"module": 0.002, "teeth": 24, "width": 0.008, "bore": 0.008}
```

### `hard.hinge`

Pin hinge: two leaves with interleaved knuckles and a headed pin, real radial and axial clearance; leaf B is a child rotated by the opening angle about the pin axis.

* Mutates scene: **yes**
* Side effects: creates objects
* Units: meters, radians
* Limitations: Each leaf is a plate with fingers penetrating its knuckle tubes (intended overlap inside the tube wall, separate closed shells; not booleaned). No screw holes. Collision between leaves at small angles is not checked.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `length` | number |  | `0.08` | exclusiveMinimum=`0` | hinge length along the pin (local Z) |
| `pin_diameter` | number |  | `0.004` | exclusiveMinimum=`0` |  |
| `knuckle_diameter` | number |  |  | exclusiveMinimum=`0` | outer knuckle diameter (default 2.2 x pin) |
| `knuckles` | integer |  | `5` | minimum=`2`; maximum=`31` |  |
| `clearance` | number |  | `0.0003` | exclusiveMinimum=`0` | radial pin/bore clearance and axial gap between knuckles |
| `leaf_width` | number |  | `0.03` | exclusiveMinimum=`0` | pin axis to leaf edge |
| `leaf_thickness` | number |  | `0.002` | exclusiveMinimum=`0` |  |
| `angle` | number |  | `3.141592653589793` | minimum=`0`; maximum=`6.2831854` | angle of leaf B about the pin relative to leaf A (pi = flat open) |
| `segments` | integer |  | `24` | minimum=`6`; maximum=`256` | radial segments |
| `name` | string |  | `"Hinge"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |
| `rotation` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` | XYZ euler, radians |

Examples:

```json
{"length": 0.08, "pin_diameter": 0.004, "knuckles": 5, "angle": 1.5708}
```

### `hard.housing`

Rounded box enclosure shell with real wall thickness, split line with tongue-and-groove lip and clearance, optional lid as a separate child object.

* Mutates scene: **yes**
* Side effects: creates objects
* Units: meters, radians
* Limitations: Origin at the center of the bottom face. Inner corner radius is corner_radius - wall with a floor of 0.25 x wall (walls are slightly thicker in tight corners). No bosses, ribs or screw posts; end faces are planar n-gons. lid=false returns only the open body.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `width` | number |  | `0.12` | exclusiveMinimum=`0` | X size |
| `depth` | number |  | `0.08` | exclusiveMinimum=`0` | Y size |
| `height` | number |  | `0.05` | exclusiveMinimum=`0` | Z size incl. lid |
| `wall` | number |  | `0.003` | exclusiveMinimum=`0` |  |
| `corner_radius` | number |  | `0.01` | minimum=`0` | vertical edge radius (plan view) |
| `corner_segments` | integer |  | `6` | minimum=`1`; maximum=`32` |  |
| `edge_radius` | number |  | `0.0` | minimum=`0` | fillet of the outer bottom/top edges |
| `edge_segments` | integer |  | `3` | minimum=`1`; maximum=`16` |  |
| `split` | number |  |  | exclusiveMinimum=`0` | split line height (default 0.7 x height) |
| `split_gap` | number |  | `0.0004` | minimum=`0` | visible seam gap between body and lid |
| `lip` | number |  |  | minimum=`0` | tongue height on the body (default = wall; 0 = plain butt joint) |
| `clearance` | number |  | `0.0002` | minimum=`0` | fit clearance of lip in lid groove |
| `lid` | boolean |  | `true` |  |  |
| `name` | string |  | `"Housing"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |
| `rotation` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` | XYZ euler, radians |

Examples:

```json
{"width": 0.12, "depth": 0.08, "height": 0.05, "wall": 0.003, "corner_radius": 0.01}
```

### `hard.joint`

Ball joint: socket cup (revolved, retaining past the equator) plus ball stud child with radial clearance; reports the maximum tilt before the stud touches the rim.

* Mutates scene: **yes**
* Side effects: creates objects
* Units: meters, radians
* Limitations: Socket is one rigid revolved cup (no split/retainer ring, so real assembly is not modeled). Ball center is the object origin; socket has a flat seat at its bottom.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `ball_diameter` | number |  | `0.02` | exclusiveMinimum=`0` |  |
| `stud_diameter` | number |  |  | exclusiveMinimum=`0` | default 0.45 x ball |
| `stud_length` | number |  |  | exclusiveMinimum=`0` | above the ball top (default = ball diameter) |
| `clearance` | number |  | `0.0002` | exclusiveMinimum=`0` |  |
| `wall` | number |  |  | exclusiveMinimum=`0` | socket wall thickness (default 0.15 x ball) |
| `opening_angle` | number |  | `0.9` | minimum=`0.35`; maximum=`1.5` | half-angle of the socket opening measured from +Z (radians, < pi/2 retains the ball) |
| `tilt` | array<number> |  | `[0, 0]` | minItems=`2`; maxItems=`2` | stud tilt about X and Y, radians |
| `segments` | integer |  | `32` | minimum=`6`; maximum=`256` | radial segments |
| `name` | string |  | `"BallJoint"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |
| `rotation` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` | XYZ euler, radians |

Examples:

```json
{"ball_diameter": 0.02, "tilt": [0.2, 0]}
```

### `hard.panel_lines`

Cut a panel seam: a shallow trapezoid groove along the boundary loop of a face region, or a V-groove along the intersection with a plane.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: Loop mode needs a region with a boundary (not the whole closed surface); inset+width must be smaller than the region's narrowest part (zero-area results are rejected). Plane mode bisects the region (or whole mesh) and bevels the cut; groove ends taper where the cut stops inside the mesh. No UV correction.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `region` | object |  |  | keys: `faces`, `normal`, `angle`, `box_min`, `box_max`, `attribute` | Face region (object space), criteria intersected: faces=[indices], normal+angle, box_min/box_max (face centers), attribute (bool face attribute). |
| `mode` | string |  | `"loop"` | one of `"loop"`, `"plane"` |  |
| `width` | number |  | `0.004` | exclusiveMinimum=`0` | groove width at the surface |
| `depth` | number |  | `0.002` | exclusiveMinimum=`0` |  |
| `inset` | number |  | `0.0` | minimum=`0` | loop mode: distance of the seam from the region border |
| `bottom_ratio` | number |  | `0.4` | minimum=`0.1`; maximum=`0.95` | loop mode: groove floor width / top width |
| `plane_point` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |
| `plane_normal` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |

Examples:

```json
{"object": "Hull", "region": {"normal": [0, 0, 1]}, "width": 0.004, "depth": 0.002, "inset": 0.02}
{"object": "Hull", "mode": "plane", "plane_point": [0, 0, 0], "plane_normal": [1, 0, 0]}
```

### `hard.piston`

Linear actuator: hollow barrel with gland, piston head + rod child positioned by extension x stroke, clevis eyes at both ends.

* Mutates scene: **yes**
* Side effects: creates objects
* Units: meters, radians
* Limitations: Axis is local +Z, rear eye center at the origin, eye axes along X. Eyes overlap barrel end / rod end as separate closed shells (not booleaned). No seals, ports or hoses.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `bore` | number |  | `0.04` | exclusiveMinimum=`0` | cylinder bore diameter |
| `wall` | number |  |  | exclusiveMinimum=`0` | barrel wall thickness (default 0.12 x bore) |
| `rod_diameter` | number |  |  | exclusiveMinimum=`0` | default 0.45 x bore |
| `stroke` | number |  | `0.1` | exclusiveMinimum=`0` |  |
| `extension` | number |  | `0.0` | minimum=`0`; maximum=`1` | 0 = retracted, 1 = fully extended |
| `clearance` | number |  | `0.0003` | exclusiveMinimum=`0` |  |
| `mount_hole` | number |  |  | exclusiveMinimum=`0` | clevis eye hole diameter (default 0.5 x rod) |
| `segments` | integer |  | `32` | minimum=`6`; maximum=`256` | radial segments |
| `name` | string |  | `"Piston"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |
| `rotation` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` | XYZ euler, radians |

Examples:

```json
{"bore": 0.04, "stroke": 0.12, "extension": 0.5}
```

### `hard.recess`

Recess a face region: inset by a margin, then push the inner faces inward with a vertical or chamfered (sloped) wall.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: Depth follows vertex normals (even offset); on curved regions the floor is an offset surface. No collision test against the opposite side of thin walls. Region islands too small for margin + wall_chamfer (e.g. vent slot / groove walls on another face that a normal filter also catches) are skipped with a warning (metrics.islands_skipped); it fails only when no island survives.
* Required params: `object`, `region`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `region` | object | yes |  | keys: `faces`, `normal`, `angle`, `box_min`, `box_max`, `attribute` | Face region (object space), criteria intersected: faces=[indices], normal+angle, box_min/box_max (face centers), attribute (bool face attribute). |
| `margin` | number |  | `0.01` | minimum=`0` | border left around the recess |
| `depth` | number |  | `0.005` | exclusiveMinimum=`0` |  |
| `wall_chamfer` | number |  | `0.0` | minimum=`0` | horizontal run of the sloped wall (0 = vertical wall) |

Examples:

```json
{"object": "Body", "region": {"normal": [0, 0, 1]}, "margin": 0.02, "depth": 0.01, "wall_chamfer": 0.004}
```

### `hard.socket`

Modular mount socket: bolted flange (round or square) with locating boss and a child empty SOCKET_<name> marking the attach point (+Z = attach normal).

* Mutates scene: **yes**
* Side effects: creates objects
* Units: meters, radians
* Limitations: Bolt heads are separate closed shells seated on the flange (no holes cut). The square flange has rounded corners; its boss ring intersects the plate (intended overlap). The socket empty sits on the flange face center; mating parts attach with opposed normals.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `socket` | string |  | `"mount"` | minLength=`1`; maxLength=`40`; pattern=`"[A-Za-z0-9_\\-]+"` | socket name (empty is named SOCKET_<name>) |
| `kind` | string |  | `"flange"` | maxLength=`40` | free-form compatibility tag |
| `shape` | string |  | `"round"` | one of `"round"`, `"square"` |  |
| `diameter` | number |  | `0.06` | exclusiveMinimum=`0` | flange diameter / square side |
| `thickness` | number |  | `0.006` | exclusiveMinimum=`0` |  |
| `bolts` | integer |  | `4` | minimum=`0`; maximum=`24` |  |
| `bolt_size` | string |  | `"M5"` | one of `"M3"`, `"M4"`, `"M5"`, `"M6"`, `"M8"`, `"M10"`, `"M12"`, `"M14"`, `"M16"`, `"M20"`, `"M24"` |  |
| `bolt_scale` | number |  | `1.0` | exclusiveMinimum=`0` |  |
| `parent` | string |  |  | minLength=`1`; maxLength=`128` | optional managed object to parent the socket to (keeps world transform) |
| `segments` | integer |  | `32` | minimum=`6`; maximum=`256` | radial segments |
| `name` | string |  | `"MountSocket"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |
| `rotation` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` | XYZ euler, radians |

Examples:

```json
{"socket": "arm", "diameter": 0.06, "bolts": 6, "bolt_size": "M5", "location": [0, 0, 0.1]}
```

### `hard.support_loops`

Add holding edge loops next to sharp edges (bevel, 2 segments, flat profile) so the shape survives subdivision; reports the measured subdivided volume before/after.

* Mutates scene: **yes**
* Side effects: modifies mesh; optionally adds a Subdivision modifier
* Units: meters, radians
* Limitations: Uses a bevel with profile 1.0 (original corner kept, loops at 'width' on both faces); width is clamped by Blender where faces are too small. Volume verification only for closed manifold meshes without existing modifiers changing topology.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `angle` | number |  | `0.5236` | maximum=`3.141592653589793`; exclusiveMinimum=`0` | edges whose face angle exceeds this get support loops (radians) |
| `width` | number |  | `0.01` | exclusiveMinimum=`0` | distance of the holding loops from the sharp edge |
| `levels` | integer |  | `2` | minimum=`1`; maximum=`4` | subdivision level used for verification (and the modifier) |
| `add_modifier` | boolean |  | `false` |  |  |

Examples:

```json
{"object": "Body", "angle": 0.5236, "width": 0.005, "add_modifier": true}
```

### `hard.vent`

Cut a framed array of rectangular vent slots into a planar face region (recessed wells with floors, or open through-slots), optional raised frame.

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: When the region filter selects several separate islands, only one is used (nearest to 'center' if given, else the largest; warning + metrics.islands_skipped). Region must be planar with a single boundary loop and no holes; slots are rectangular and parallel. The surrounding surface is re-triangulated and re-joined into quads/tris (planar, so shading is unaffected). Depth is not checked against the opposite wall.
* Required params: `object`, `region`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `region` | object | yes |  | keys: `faces`, `normal`, `angle`, `box_min`, `box_max`, `attribute` | Face region (object space), criteria intersected: faces=[indices], normal+angle, box_min/box_max (face centers), attribute (bool face attribute). |
| `count` | integer |  | `6` | minimum=`1`; maximum=`200` | number of slots |
| `width` | number |  |  | exclusiveMinimum=`0` | vent size along the slot direction (default 70% of region) |
| `height` | number |  |  | exclusiveMinimum=`0` | vent size across the slots (default 70% of region) |
| `frame` | number |  |  | exclusiveMinimum=`0` | frame border width (default 10% of the smaller vent side) |
| `bar` | number |  |  | exclusiveMinimum=`0` | bar width between slots (default 0.6 x slot height) |
| `depth` | number |  |  | exclusiveMinimum=`0` | slot depth (default = slot height) |
| `taper` | number |  | `0.0` | minimum=`0` | inward slope of slot walls |
| `frame_height` | number |  | `0.0` | minimum=`0` | raise the frame ring by this amount |
| `through` | boolean |  | `false` |  | leave slots open at the bottom (declared open boundary; for shells) |
| `direction` | array<number> |  |  | minItems=`3`; maxItems=`3` | slot long axis, object space (default: the longest boundary edge of the region; the direction actually used is returned in metrics.slot_direction and named in every size error) |
| `center` | array<number> |  |  | minItems=`3`; maxItems=`3` | vent center in object space (default: region center) |

Examples:

```json
{"object": "Housing", "region": {"normal": [0, 1, 0]}, "count": 8, "depth": 0.004}
```

## Category: kitbash

### `kitbash.attach`

Snap a socket of object A onto a socket of object B: origins coincide, normals opposed, X axes aligned (plus roll); A's component root is moved.

* Mutates scene: **yes**
* Side effects: moves (and optionally re-parents) an object
* Units: meters, radians
* Limitations: Rigid alignment only; scale of A is preserved, no collision check. Socket names default to the first socket of each object.
* Required params: `object`, `target_object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | object A (moved) |
| `socket` | string |  |  | minLength=`1`; maxLength=`40`; pattern=`"[A-Za-z0-9_\\-]+"` |  |
| `target_object` | string | yes |  | minLength=`1`; maxLength=`128` | object B (stays) |
| `target_socket` | string |  |  | minLength=`1`; maxLength=`40`; pattern=`"[A-Za-z0-9_\\-]+"` |  |
| `roll` | number |  | `0.0` |  |  |
| `offset` | number |  | `0.0` |  |  |
| `parent` | boolean |  | `true` |  |  |

Examples:

```json
{"object": "Gear", "socket": "bore_bottom", "target_object": "Flange", "target_socket": "mount"}
```

### `kitbash.list_components`

List the generated component library: id, version, license, parameter schema, sockets.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Limitations: All components are generated procedurally by MESH FORGE operations; there are no imported third-party assets and no preview thumbnails.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `component` | string |  |  |  | only this component id |

### `kitbash.list_sockets`

List sockets of an object/assembly with world position, attach normal (+Z) and X axis.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Limitations: World frames are computed from the object parent chain (constraints/drivers ignored).
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `nested` | boolean |  | `false` |  | include sockets of sub-components attached below |

### `kitbash.spawn`

Instantiate a library component with parameters, record provenance, create its SOCKET_ empties and optionally snap one of them onto a target socket (opposed normals).

* Mutates scene: **yes**
* Side effects: creates objects
* Units: meters, radians
* Limitations: Snapping is a rigid alignment of socket frames (no collision or fit check; socket 'kind' mismatch only produces a warning).
* Required params: `component`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `component` | string | yes |  | minLength=`1` | id from kitbash.list_components |
| `params` | object |  | `{}` |  | component parameters (see params_schema) |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `location` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |
| `rotation` | array<number> |  |  | minItems=`3`; maxItems=`3` | XYZ euler, radians |
| `socket` | string |  |  | minLength=`1`; maxLength=`40`; pattern=`"[A-Za-z0-9_\\-]+"` | socket of the new component to mate (default: first) |
| `target` | object |  |  | keys: `object`, `socket` | existing object + socket name to snap onto |
| `roll` | number |  | `0.0` |  | rotation about the mated normal, radians |
| `offset` | number |  | `0.0` |  | gap along the target normal |
| `parent` | boolean |  | `true` |  | parent to the target socket's owner |

Examples:

```json
{"component": "spur_gear", "params": {"teeth": 24, "module": 0.002}}
{"component": "fastener", "params": {"size": "M6"}, "target": {"object": "MountSocket", "socket": "mount"}}
```

## Category: materials

### `material.add_layer`

Add a procedural layer (edge_wear, dirt, scratches, decal) on top of a Principled material.

* Mutates scene: **yes**
* Side effects: modifies the material node tree
* Units: meters, radians
* Limitations: Layers stack in call order by inserting Mix nodes before Base Color/Roughness/Metallic. Masks are procedural (not exported until baked). Image decals need UVs when coords='uv'.
* Required params: `material`, `layer`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `material` | string | yes |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `layer` | object | yes |  | keys: `type`, `color`, `color2`, `roughness`, `metallic`, `amount`, `width`, `scale`, `bump`, `pattern`, `image`, `angle`, `stripe_width`, `coords`, `region_min`, `region_max`, `opacity` |  |

Examples:

```json
{"material": "HullPaint", "layer": {"type": "decal", "pattern": "hazard", "scale": 6, "region_min": [-1, -1, 0.2], "region_max": [1, 1, 0.3]}}
```

### `material.assign`

Assign a material to a whole object or to faces selected by slot index, normal direction or bbox.

* Mutates scene: **yes**
* Side effects: modifies material slots / face material indices
* Units: meters, radians
* Limitations: mode=all replaces every slot with the one material. bbox selects faces whose centre lies in the box.
* Required params: `object`, `material`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `material` | string | yes |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `selector` | object |  |  | keys: `mode`, `material_index`, `normal`, `angle`, `min`, `max`, `space` |  |
| `expected_revision` | integer |  |  |  |  |

Examples:

```json
{"object": "Body", "material": "HullPaint"}
{"object": "Body", "material": "Rubber", "selector": {"mode": "normal", "normal": [0, 0, -1], "angle": 0.3}}
```

### `material.create`

Create a Principled BSDF material from a preset with overrides and optional procedural layers.

* Mutates scene: **yes**
* Side effects: creates (or rebuilds) a material datablock. Returns {material: <name>, created: bool (false = an existing material was rebuilt because replace=true), replaced: bool, preset, values: {base_color, metallic, roughness, users, layers...}, layers}
* Units: linear RGB 0..1, meters
* Limitations: Procedural detail/layers are shader nodes: they render in EEVEE Next and Cycles but are NOT exported by glTF/FBX until baked (baking.bake_maps + baking.make_baked_material). Anisotropy shows in Cycles only. Edge wear/dirt masks use the AO node: screen-space in EEVEE, ray-traced in Cycles - so a Cycles render and every baking.bake_maps result show clearly MORE dirt/wear than the EEVEE preview (bake_maps warns; judge the look from engine='cycles' or the baked material). Review renders use sun lights and the Standard view transform (no tone mapping): a FLAT face that mirrors the key light into the camera clips to white when a metallic or glossy material has roughness below about 0.6 (bare_metal is tuned to stay below white; brushed_metal, plastic_glossy, carbon and low roughness overrides can still clip on such a face - bevel/break up large flat faces or raise roughness).
* Required params: `name`, `preset`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `name` | string | yes |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `preset` | string | yes |  | one of `"bare_metal"`, `"brushed_metal"`, `"carbon"`, `"concrete"`, `"emissive"`, `"fabric"`, `"glass"`, `"painted_metal"`, `"plastic_glossy"`, `"plastic_matte"`, `"rubber"`, `"skin"`, `"wood"` |  |
| `base_color` | array<number> |  |  | minItems=`3`; maxItems=`4`; items: minimum=`0`; maximum=`1` | Linear RGB(A), 0..1. |
| `metallic` | number |  |  | minimum=`0`; maximum=`1` |  |
| `roughness` | number |  |  | minimum=`0`; maximum=`1` |  |
| `ior` | number |  |  | minimum=`1.0`; maximum=`4.0` |  |
| `alpha` | number |  |  | minimum=`0`; maximum=`1` |  |
| `emission_color` | array<number> |  |  | minItems=`3`; maxItems=`4`; items: minimum=`0`; maximum=`1` | Linear RGB(A), 0..1. |
| `emission_strength` | number |  |  | minimum=`0`; maximum=`1000` |  |
| `transmission` | number |  |  | minimum=`0`; maximum=`1` |  |
| `coat` | number |  |  | minimum=`0`; maximum=`1` |  |
| `coat_roughness` | number |  |  | minimum=`0`; maximum=`1` |  |
| `sheen` | number |  |  | minimum=`0`; maximum=`1` |  |
| `subsurface` | number |  |  | minimum=`0`; maximum=`1` |  |
| `anisotropic` | number |  |  | minimum=`0`; maximum=`1` |  |
| `specular` | number |  |  | minimum=`0`; maximum=`1` |  |
| `detail` | boolean |  | `true` |  | Add the preset's procedural variation (object-space noise/bump). |
| `detail_scale` | number |  | `1.0` | maximum=`1000`; exclusiveMinimum=`0` | Frequency multiplier of procedural detail. |
| `bump_strength` | number |  | `1.0` | minimum=`0`; maximum=`5` |  |
| `layers` | array<object> |  |  | maxItems=`8`; items: keys: `type`, `color`, `color2`, `roughness`, `metallic`, `amount`, `width`, `scale`, `bump`, `pattern`, `image`, `angle`, `stripe_width`, `coords`, `region_min`, `region_max`, `opacity` |  |
| `replace` | boolean |  | `false` |  | Rebuild an existing material of the same name in place. |

Examples:

```json
{"name": "HullPaint", "preset": "painted_metal", "base_color": [0.1, 0.25, 0.12], "layers": [{"type": "edge_wear", "amount": 0.6}, {"type": "dirt", "amount": 0.4}]}
```

### `material.describe`

Node tree summary of a material: nodes, links, Principled inputs, images, glTF readiness.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Required params: `material`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `material` | string | yes |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |

Examples:

```json
{"material": "HullPaint"}
```

### `material.list`

List materials with preset, users and key values.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `only_meshforge` | boolean |  | `false` |  | Only materials created by material.create / baking. |
| `limit` | integer |  | `200` | minimum=`1`; maximum=`1000` |  |

Examples:

```json
{}
```

### `material.texture_generate`

Generate tileable procedural PBR texture PNGs (base color, roughness, metallic, normal, height) with numpy.

* Mutates scene: **yes**
* Side effects: writes PNG files, loads them as images, optionally creates a material
* Units: linear RGB in, sRGB-encoded base colour PNG out
* Limitations: 8-bit PNG; normal map is OpenGL (+Y) tangent space derived from the height field; textures are square and tileable; patterns are simple procedural approximations, not scanned materials.
* Required params: `name`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `name` | string | yes |  | pattern=`"[A-Za-z0-9_\\-]{1,40}"` |  |
| `pattern` | string |  | `"noise"` | one of `"noise"`, `"brushed"`, `"concrete"`, `"fabric"`, `"wood"`, `"scratches"` |  |
| `resolution` | integer |  | `1024` | one of `256`, `512`, `1024`, `2048` |  |
| `maps` | array<string> |  | `["base_color", "roughness", "normal"]` | minItems=`1`; maxItems=`5`; items: one of `"base_color"`, `"roughness"`, `"metallic"`, `"normal"`, `"height"` |  |
| `base_color` | array<number> |  | `[0.5, 0.5, 0.5]` | minItems=`3`; maxItems=`4`; items: minimum=`0`; maximum=`1` | Linear RGB(A), 0..1. |
| `color2` | array<number> |  |  | minItems=`3`; maxItems=`4`; items: minimum=`0`; maximum=`1` | Secondary colour (weave/rings/scratch/valley colour). |
| `color_variation` | number |  | `0.15` | minimum=`0`; maximum=`1` |  |
| `roughness` | number |  | `0.6` | minimum=`0`; maximum=`1` |  |
| `roughness_variation` | number |  | `0.15` | minimum=`0`; maximum=`1` |  |
| `metallic` | number |  | `0.0` | minimum=`0`; maximum=`1` |  |
| `normal_strength` | number |  | `1.0` | minimum=`0`; maximum=`10` |  |
| `scale` | number |  | `2` | minimum=`1`; maximum=`64` | Pattern repetitions / base frequency across the tile (rounded to integer). |
| `seed` | integer |  | `0` | minimum=`0`; maximum=`2147483647` |  |
| `asset_dir` | string |  |  | maxLength=`400` | Write to <asset_dir>/textures (default outputs/textures/<name>/). |
| `material` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Also create a glTF-friendly image-texture material with this name. |

Examples:

```json
{"name": "concrete_a", "pattern": "concrete", "resolution": 1024, "material": "ConcreteTex"}
```

## Category: optimization

### `optimization.collision`

Create collision meshes: convex hull, box (from the mesh bounds or from explicit bounds), or one convex hull per loose part

* Mutates scene: **yes**
* Side effects: creates collision objects (wire display, tagged mf_role='collision': excluded from default render / QA object lists); source is not modified
* Units: meters
* Limitations: convex_parts splits by existing loose parts only - it is not an approximate convex decomposition (no V-HACD): a single concave part still gets one convex hull that fills its concavities. Hulls are not vertex-count limited. Convexity is verified with a tolerance of max(1e-6 m, 0.1% of the hull bbox diagonal) (reported per part); when merging coplanar faces breaks it, the unsimplified triangle hull is kept (planar_simplified=false). The box is axis-aligned in the source object's local space (bounds_space=world or no object: axis-aligned in world space; with parent=true it still follows the source). Give 'object' and/or box 'bounds'. Engine import behaviour of the names is not verified here.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string |  |  | minLength=`1`; maxLength=`128` | Source mesh. Optional only for method=box with explicit 'bounds' (then 'name' is required and the box is a free-standing world-space collision object). |
| `method` | enum |  | `"convex_hull"` | one of `"convex_hull"`, `"box"`, `"convex_parts"` |  |
| `bounds` | object |  |  | keys: `min`, `max` | method=box: explicit box corners (m) instead of the mesh bounding box, e.g. a thin floor slab, a closed window opening or one box covering several render meshes. |
| `bounds_space` | enum |  | `"local"` | one of `"local"`, `"world"` | Space of 'bounds' when 'object' is given: the object's local space or world space. Without 'object' bounds are always world. |
| `engine` | enum |  | `"godot"` | one of `"godot"`, `"none"`, `"unity"`, `"unreal"` | Naming convention: godot '<name>-convcolonly' for every shape incl. boxes (convex collision shape, no visible mesh), unreal 'UCX_<name>_NN' (box: 'UBX_'), unity '<name>_collider' (no engine convention), none. |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `max_parts` | integer |  | `32` | minimum=`1`; maximum=`256` | convex_parts: refuse meshes with more loose parts than this. |
| `simplify_planar` | boolean |  | `true` |  | Merge coplanar hull triangles into polygons. |
| `parent` | boolean |  | `true` |  | Parent the collision objects to the source (same local space). |
| `replace` | boolean |  | `false` |  |  |

Examples:

```json
{"object": "Crate", "method": "box", "engine": "unreal"}
{"object": "Mech", "method": "convex_parts", "engine": "godot"}
{"method": "box", "name": "Floor", "bounds": {"min": [0, 0, -0.2], "max": [8, 6, 0]}}
```

### `optimization.lod`

Create an LOD chain (<name>_LOD0..N) by decimation with measured silhouette deviation

* Mutates scene: **yes**
* Side effects: creates one new object per level (tagged mf_role='lod': excluded from default render / QA object lists); the source object is not modified
* Units: meters
* Limitations: Decimate (collapse) is not silhouette-aware by construction: silhouette preservation is only MEASURED (sampled two-sided surface distance + bbox change) and enforced through the deviation limit. Views are not rendered - check LODs in a render at the intended distance. Modifiers are baked into the LOD meshes. UVs are preserved by decimate but can distort; rig weights are kept as vertex groups without quality guarantees. Achieved triangle counts are approximate and reported.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `ratios` | array<number> |  | `[1.0, 0.5, 0.25, 0.1]` | minItems=`1`; maxItems=`8`; items: maximum=`1`; exclusiveMinimum=`0` | Triangle ratio per level relative to the source; must be non-increasing. |
| `max_deviation` | number |  |  | exclusiveMinimum=`0` | Largest accepted Hausdorff distance to LOD0 in meters. Default: max_deviation_fraction x bbox diagonal. |
| `max_deviation_fraction` | number |  | `0.03` | maximum=`1`; exclusiveMinimum=`0` | Deviation limit as a fraction of the LOD0 bbox diagonal. |
| `allow_exceed` | boolean |  | `false` |  | Keep levels that exceed the deviation limit (flagged) instead of rejecting the whole chain. |
| `replace` | boolean |  | `false` |  | Overwrite existing _LODn objects. |
| `base_name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |

Examples:

```json
{"object": "Mech_Body"}
{"object": "Rock", "ratios": [1, 0.4, 0.15], "allow_exceed": true}
```

### `optimization.triangle_budget`

Report triangle counts against a budget and optionally decimate to fit

* Mutates scene: **yes**
* Side effects: apply=false: none. apply=true: replaces mesh data of the objects
* Units: triangles, meters
* Limitations: Counts triangles of the evaluated mesh (modifiers applied, triangulated). apply=true works on the base mesh and therefore refuses objects with modifiers (bake or remove them first, or use optimization.lod). Decimate collapse is generic: it does not know which details matter - review renders afterwards.
* Required params: `budget`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string |  |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `objects` | array<string> |  |  | maxItems=`256`; items: minLength=`1`; maxLength=`128` |  |
| `budget` | integer | yes |  | minimum=`4` | Total triangle budget for all listed objects together. |
| `apply` | boolean |  | `false` |  | Decimate over-budget meshes (proportionally) until the total fits. |
| `max_deviation_fraction` | number |  | `0.05` | maximum=`1`; exclusiveMinimum=`0` | apply: reject if any object's Hausdorff deviation exceeds this fraction of its bbox diagonal. |
| `allow_exceed` | boolean |  | `false` |  |  |

Examples:

```json
{"object": "Crate", "budget": 5000}
{"objects": ["A", "B"], "budget": 20000, "apply": true}
```

## Category: organic

### `organic.creature_base`

Procedural quadruped / multi-legged creature base mesh from a spine curve, leg pairs, neck, head and tail parameters (all quads, joint loops, X-symmetric, seeded variation).

* Mutates scene: **yes**
* Side effects: creates a mesh object and landmark empties in the MESHFORGE collection
* Units: meters, radians
* Limitations: Generic four-legged blockout body: digitigrade-style legs with two joint loop triples and a simple paw, ears are tapered extrusions, no eyes/mouth/toes/claws, no UVs. Legs leave the trunk through a 2x2 face hole on the lower side, so very thick legs or many pairs on a short trunk are rejected. Strong neck/tail bends relative to their radius can self-intersect; this is not checked. With variation > 0 the realised sizes differ from the parameters (reported).
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `name` | string |  | `"Creature"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `body_length` | number |  | `0.9` | minimum=`0.2`; maximum=`10` | Hip to shoulder distance (m). Ignored when 'spine' is given. |
| `chest_radius` | number |  | `0.17` | minimum=`0.03`; maximum=`3` | Half height of the trunk at the chest (m); half width is 0.8 x this. |
| `spine` | array<array<number>> |  |  | minItems=`3`; maxItems=`12`; items: minItems=`2`; maxItems=`2` | Optional trunk centre line as [y, z] points from hips (rear, larger y) to shoulders (front); replaces body_length / spine_arch. |
| `spine_arch` | number |  | `0.03` | minimum=`-0.2`; maximum=`0.2` | Rise (+) or sag (-) of the back as a fraction of body length. |
| `leg_pairs` | integer |  | `2` | minimum=`1`; maximum=`4` |  |
| `leg_length` | number |  | `0.5` | minimum=`0.1`; maximum=`6` | Ground to trunk underside, approximately (m). |
| `leg_thickness` | number |  | `0.045` | minimum=`0.01`; maximum=`1` | Leg radius at the first joint (m). |
| `neck_length` | number |  | `0.32` | minimum=`0.05`; maximum=`5` |  |
| `neck_angle` | number |  | `0.75` | minimum=`0`; maximum=`1.2` | Neck elevation above horizontal (radians). |
| `head_length` | number |  | `0.3` | minimum=`0.05`; maximum=`3` |  |
| `head_radius` | number |  | `0.095` | minimum=`0.02`; maximum=`2` |  |
| `tail_length` | number |  | `0.5` | minimum=`0`; maximum=`6` | 0 = no tail. |
| `tail_angle` | number |  | `0.5` | minimum=`-0.6`; maximum=`1.3` | Tail droop below horizontal (radians). |
| `ears` | boolean |  | `true` |  |  |
| `variation` | number |  | `0.35` | minimum=`0`; maximum=`1` | Amplitude of seeded proportion jitter (0 = exact parameters). |
| `seed` | integer |  |  | minimum=`0` | Variation seed. Default: the call's seed. |
| `triangle_budget` | integer |  | `20000` | minimum=`1500`; maximum=`200000` | Upper limit of triangles after subdivision. |
| `subdivisions` | integer |  |  | minimum=`0`; maximum=`2` | Catmull-Clark levels applied to the base cage. Default: the highest level (0-2) that fits triangle_budget. |
| `density` | number |  | `1.0` | minimum=`0.6`; maximum=`2.0` | Ring density multiplier along trunk and limbs (joint loops are always kept). |
| `landmark_empties` | boolean |  | `true` |  | Create one empty per landmark, parented to the mesh. |

Examples:

```json
{"name": "Beast", "leg_pairs": 2, "tail_length": 0.6, "seed": 7}
```

### `organic.deform`

Deterministic brush-like deformation with falloff: grab, inflate, smooth, pinch, flatten, twist, bend.

* Mutates scene: **yes**
* Side effects: moves mesh vertices (or shape key points)
* Units: meters, radians
* Limitations: One dab per call (no stroke). Only vertices inside the radius move, except 'bend', where the radius is the half length of the bend zone and everything beyond it along 'direction' rotates rigidly. Where mirrored dabs overlap, their displacements are weight-averaged (no doubling). Uniform (umbrella) Laplacian for smooth. Topology never changes; no collision or volume preservation. On meshes with shape keys the Basis is edited unless shape_key is given.
* Required params: `object`, `mode`, `center`, `radius`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `mode` | string | yes |  | one of `"grab"`, `"inflate"`, `"smooth"`, `"pinch"`, `"flatten"`, `"twist"`, `"bend"` |  |
| `center` | array<number> | yes |  | minItems=`3`; maxItems=`3` | Brush centre, world space. |
| `radius` | number | yes |  | exclusiveMinimum=`0` | Brush radius (m, world). |
| `falloff` | string |  | `"smooth"` | one of `"smooth"`, `"linear"`, `"sharp"`, `"sphere"` |  |
| `strength` | number |  | `1.0` | minimum=`-10`; maximum=`10` | grab: multiplier of vector; inflate: metres along the normal; smooth / pinch / flatten: 0..1 fraction. |
| `vector` | array<number> |  |  | minItems=`3`; maxItems=`3` | grab: world displacement at the brush centre. |
| `axis` | array<number> |  |  | minItems=`3`; maxItems=`3` | twist / bend: rotation axis through the centre; flatten: plane normal (default: mean normal of the region). |
| `angle` | number |  |  | minimum=`-6.3`; maximum=`6.3` | twist / bend angle (radians). |
| `direction` | array<number> |  |  | minItems=`3`; maxItems=`3` | bend: direction along the limb; the far side rotates. |
| `iterations` | integer |  | `5` | minimum=`1`; maximum=`200` | smooth passes. |
| `symmetry_x` | boolean |  | `false` |  | Mirror the brush across the object's local YZ plane. |
| `shape_key` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Write the result into this shape key (created if missing) instead of the base shape. |

Examples:

```json
{"object": "Humanoid", "mode": "grab", "center": [0.1, -0.1, 1.6], "radius": 0.08, "vector": [0, -0.02, 0], "symmetry_x": true}
```

### `organic.humanoid_base`

Procedural stylized humanoid base mesh (ring-tube construction, all quads, joint + face loops, X-symmetric) with joint landmarks and a ready bone list for rig.armature_create.

* Mutates scene: **yes**
* Side effects: creates a mesh object and landmark empties in the MESHFORGE collection
* Units: meters, radians
* Limitations: A neutral mannequin base, not a finished character: mitten hands with a block thumb, sock-like feet, no ears, no fingers/toes, nose is a soft bump; eye and mouth are concentric loop rings on a smooth head (no eyeballs, no mouth cavity). No UVs or materials. The Mirror modifier is applied (mesh is welded). Head count is realised through landmark layout; subdivision shrinks the cage slightly, so measured ratios deviate by up to a few percent. Shoulders have no clavicle/deltoid modelling beyond the loop layout.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `name` | string |  | `"Humanoid"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `height` | number |  | `1.75` | minimum=`0.3`; maximum=`4.0` | Total height in metres (exact after build). |
| `heads` | number |  | `7.5` | minimum=`6.5`; maximum=`8.5` | Body height in head heights (head count). |
| `shoulder_width` | number |  |  | exclusiveMinimum=`0` | Distance between shoulder joint centres (m). Default 0.235 x height. |
| `hip_width` | number |  |  | exclusiveMinimum=`0` | Pelvis width at its widest (m). Default 0.20 x height. |
| `limb_thickness` | number |  | `1.0` | minimum=`0.6`; maximum=`1.5` | Multiplier on arm / leg / neck radii. |
| `stylization` | number |  | `0.3` | minimum=`0`; maximum=`1` | 0 = neutral; 1 = larger hands and feet, narrower waist. |
| `arm_angle` | number |  | `0.0` | minimum=`0`; maximum=`0.9` | Arms lowered from the T-pose by this angle (radians); 0 = T-pose. |
| `triangle_budget` | integer |  | `20000` | minimum=`1500`; maximum=`200000` | Upper limit of triangles after subdivision. |
| `subdivisions` | integer |  |  | minimum=`0`; maximum=`2` | Catmull-Clark levels applied to the base cage. Default: the highest level (0-2) that fits triangle_budget. |
| `density` | number |  | `1.0` | minimum=`0.6`; maximum=`2.0` | Ring density multiplier along trunk and limbs (joint loops are always kept). |
| `landmark_empties` | boolean |  | `true` |  | Create one empty per landmark, parented to the mesh. |

Examples:

```json
{"name": "Hero", "height": 1.8, "heads": 7.5, "triangle_budget": 20000}
```

### `organic.proportion_check`

Measure landmark distances (head count, limb ratios), X-symmetry deviation, joint loop counts and whether landmarks lie inside the mesh.

* Mutates scene: **no**
* Side effects: none (read-only)
* Units: meters, radians
* Limitations: Uses stored landmarks (they are not re-fitted after deformations). Head height = mesh top minus chin landmark. Symmetry = distance from each mirrored vertex to the nearest vertex (object local X). Joint loops are closed edge rings around the stored joint axis within its zone; eye/mouth entries count true closed quad edge loops around the feature centre. Inside test is ray parity on the base mesh (modifiers ignored) and needs a closed mesh.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `landmarks` | object |  |  |  | World-space landmark overrides / additions (name -> xyz). Default: landmarks stored by organic.humanoid_base / creature_base. |

Examples:

```json
{"object": "Humanoid"}
```

### `organic.retopo`

Automatic retopology of a dense volume: voxel remesh, QuadriFlow to a target face count, optional projection back to the source; reports surface deviation.

* Mutates scene: **yes**
* Side effects: creates '<name>_retopo' (keep_original) or replaces the object's mesh data
* Units: meters, radians
* Limitations: QuadriFlow's face count is approximate and it ignores intended edge flow (no joint/face loop placement) — this is automatic retopo, not artist topology. Thin features below the voxel size are lost. Deviation is sampled (vertices + random surface points), two-sided. UVs, vertex groups and shape keys are not transferred.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `target_faces` | integer |  | `3000` | minimum=`50`; maximum=`200000` |  |
| `voxel_size` | number |  |  | exclusiveMinimum=`0` | Pre-remesh voxel size (m, world). Default: bbox diagonal / 150. |
| `pre_voxel` | boolean |  | `true` |  | Voxel remesh before QuadriFlow (makes any closed input usable). |
| `project` | boolean |  | `true` |  | Snap retopo vertices to the nearest point of the source surface. |
| `keep_original` | boolean |  | `true` |  |  |
| `output_name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |

Examples:

```json
{"object": "Blob", "target_faces": 2500}
```

### `organic.shape_key`

Create a shape key from one or more deform dabs, set key values, list or remove shape keys.

* Mutates scene: **yes**
* Side effects: adds / edits / removes shape keys (list: none)
* Units: meters, radians
* Limitations: Relative keys against the Basis only. Keys are plain vertex offsets: creating them does not validate anatomy. 'list' is read-only but the operation as a whole is registered as mutating.
* Required params: `object`, `action`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `action` | string | yes |  | one of `"create"`, `"set"`, `"list"`, `"remove"` |  |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `deforms` | array<object> |  |  | minItems=`1`; maxItems=`32`; items: keys: `mode`, `center`, `radius`, `falloff`, `strength`, `vector`, `axis`, `angle`, `direction`, `iterations`, `symmetry_x` | create: deform dabs (same fields as organic.deform) applied to the Basis; the result becomes the key. |
| `value` | number |  |  | minimum=`-10`; maximum=`10` | create / set: key value (slider range is widened when needed). |

Examples:

```json
{"object": "Humanoid", "action": "create", "name": "smile", "value": 0.0, "deforms": [{"mode": "grab", "center": [0.03, -0.09, 1.57], "radius": 0.04, "vector": [0.006, 0, 0.008], "symmetry_x": true}]}
```

### `organic.volume_sculpt`

Compose a blobby volume from balls / ellipsoids / capsules / cubes (metaball field or voxel union) and convert it to a closed mesh.

* Mutates scene: **yes**
* Side effects: creates a mesh object in the MESHFORGE collection
* Units: meters, radians
* Limitations: Output is a dense triangle/quad soup meant as retopo input (use organic.retopo). Metaball surfaces lie inside the element radius (how far depends on threshold and stiffness), so check the reported bounds. Voxel method: no negative elements, creases at unions. Resolution is clamped so the grid stays below about 400 cells per axis.
* Required params: `elements`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `name` | string |  | `"Volume"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `elements` | array<object> | yes |  | minItems=`1`; maxItems=`200`; items: keys: `type`, `location`, `radius`, `size`, `rotation`, `stiffness`, `negative` |  |
| `method` | string |  | `"metaball"` | one of `"metaball"`, `"voxel"` | metaball = smooth implicit blend; voxel = hard union of primitives, voxel remeshed. |
| `resolution` | number |  |  | exclusiveMinimum=`0` | Polygonisation cell / voxel size (m). Default: smallest radius / 5. |
| `threshold` | number |  | `0.6` | minimum=`0.05`; maximum=`5` | Metaball iso threshold. |
| `symmetry_x` | boolean |  | `false` |  | Also add every element with x > 0 mirrored to -x. |

Examples:

```json
{"name": "Blob", "elements": [{"location": [0, 0, 0.5], "radius": 0.5}, {"location": [0.4, 0, 0.9], "radius": 0.35}]}
```

## Category: printcheck

### `analyze.mesh`

3D-print analysis: volume/area/bbox statistics and manifold, normals, self-intersection, degenerate, non-planar, thickness, sharp, overhang and small-piece checks with verdicts

* Mutates scene: **no**
* Side effects: none (read-only; no temporary objects)
* Units: meters, m2, m3 (world space); degrees
* Limitations: Status per check: FAIL for non_manifold, non_contiguous, self_intersection, degenerate, thickness; WARN for non_planar, sharp, overhang, small_pieces; overall status is the worst. volume is \|signed volume\| and only reliable when statistics.closed is true. self_intersection ignores face pairs sharing a vertex index and uses epsilon 1e-5 m, so unwelded coincident seams are reported too. thickness is a seeded sampling (6 rays per triangle): thin spots smaller than the sampling can be missed, and a sharp wedge is reported as thin near its edge. small_pieces 'volume' is the bounding-box volume (0 for axis-aligned flat pieces) and a mesh with a single piece is never reported. Indices refer to the evaluated mesh (or base mesh with evaluated=false). Not checked here: UVs, poles, duplicates (topology.inspect / quality.validate).
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string |  |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `objects` | array<string> |  |  | maxItems=`256`; items: minLength=`1`; maxLength=`128` | Several meshes; each gets its own report. |
| `checks` | array<string> |  |  | items: one of `"non_manifold"`, `"non_contiguous"`, `"self_intersection"`, `"degenerate"`, `"non_planar"`, `"thickness"`, `"sharp"`, `"overhang"`, `"small_pieces"` | Subset of checks to run. Default: all. |
| `thresholds` | object |  |  | keys: `degenerate_threshold`, `nonplanar_angle_deg`, `thickness_min`, `sharp_angle_deg`, `overhang_angle_deg`, `support_direction`, `ignore_base`, `small_piece_mode`, `small_piece_threshold` | Per-check limits; all lengths in METERS (world space), angles in DEGREES. |
| `evaluated` | boolean |  | `true` |  | Analyze the mesh with modifiers applied (what would be printed). |
| `max_samples` | integer |  | `10` | minimum=`0`; maximum=`1000` | Max sample locations / element indices per check. |
| `max_triangles` | integer |  | `200000` | minimum=`100` | Above this triangle count self_intersection and thickness test a seeded random subset and set sampled=true. |

Examples:

```json
{"object": "Part"}
{"object": "Part", "checks": ["thickness", "overhang"], "thresholds": {"thickness_min": 0.0012, "overhang_angle_deg": 50}}
```

### `cleanup.degenerate`

Dissolve zero-length edges and zero-area faces below a threshold; before/after counts

* Mutates scene: **yes**
* Side effects: modifies mesh data of the object
* Units: meters
* Limitations: Collapses short edges and removes the faces that become degenerate, so neighbouring faces can gain or lose a vertex; UVs at collapsed vertices are merged. Counts before/after are measured in world space on the evaluated mesh.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `threshold` | number |  | `0.0001` | minimum=`0`; maximum=`0.2` | Meters (converted to local space with the mean scale); same meaning as analyze.mesh thresholds.degenerate_threshold. |

Examples:

```json
{"object": "Scan"}
{"object": "Scan", "threshold": 0.0005}
```

### `cleanup.distorted`

Triangulate non-planar (distorted) quads/n-gons above an angle; before/after counts

* Mutates scene: **yes**
* Side effects: modifies mesh data of the object
* Units: degrees
* Limitations: Only splits the offending faces into triangles (BEAUTY method); it does not flatten them, and all-quad topology is lost on those faces. The measure is evaluated on the base mesh in local space (non-uniform object scale changes the angles seen in world space).
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `angle_deg` | number |  | `5.0` | minimum=`0`; maximum=`180` | Degrees; same measure as analyze.mesh non_planar (2 x angle between a corner normal and the face normal). |

Examples:

```json
{"object": "Hull"}
{"object": "Hull", "angle_deg": 15}
```

### `cleanup.make_manifold`

Make a mesh a printable solid: delete loose -> delete interior faces -> merge by distance -> fill holes (deleting non-manifold leftovers) -> normals outward; before/after counts

* Mutates scene: **yes**
* Side effects: modifies mesh data of the object (inside the transaction: any failure rolls the scene back)
* Units: meters
* Limitations: Heuristic and destructive: the fill step deletes every non-manifold vertex (wire, bow-tie, 3+ face edges), which can remove large regions that are then capped by a flat n-gon - compare before/after and volume. Interior faces are detected by the 'all edges shared by 3+ faces' rule only. A filled hole is one n-gon without UVs; custom normals and UV seams near edits are not preserved. Self-intersections are not resolved (reported in after). Fails with empty_result (nothing written) if no faces would remain.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `merge_distance` | number |  | `0.0001` | minimum=`0` | Weld distance in meters (converted to local space with the object's mean scale). 0 = no merge. |
| `fill_holes` | boolean |  | `true` |  | Fill boundary loops and delete non-manifold vertices until the mesh stops changing. false: skip that whole step. |
| `max_hole_sides` | integer |  | `0` | minimum=`0` | Largest hole (boundary edges) to fill; 0 = any size. |
| `delete_interior` | boolean |  | `true` |  | Delete faces whose every edge is shared by 3+ faces (partitions inside a solid). |

Examples:

```json
{"object": "Scan"}
{"object": "Scan", "merge_distance": 0.0005, "max_hole_sides": 32}
```

### `edit.align_xy`

Rotate an object so the average normal of chosen faces points to -Z (lay it flat on the build plate); location and scale are kept

* Mutates scene: **yes**
* Side effects: changes the object's rotation only (mesh data untouched)
* Units: meters, radians
* Limitations: Only the rotation is solved: the object is not moved onto Z=0 and the rotation about Z is the shortest-arc one. Normals come from the base mesh (modifiers ignored). Fails with empty_selection when no faces are chosen and with degenerate_normal when the chosen normals cancel out.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `faces` | object |  |  | keys: `region`, `faces_by_normal`, `sharp_edges` | Face selector (see geometry selectors). Default: faces flagged selected in the mesh data. |
| `use_face_area` | boolean |  | `true` |  | Weight each face normal by its area. |

Examples:

```json
{"object": "Part", "faces": {"index": [12]}}
{"object": "Part", "faces": {"faces_by_normal": {"direction": [1, 0, 0], "max_angle_deg": 5}}}
```

### `edit.hollow`

Hollow a closed mesh: offset surface (inside or outside) by a wall thickness, as a hollow solid (original + offset shell) or the offset shell alone

* Mutates scene: **yes**
* Side effects: creates one mesh object (keep_original=true) or replaces the object's mesh data
* Units: meters (world space)
* Limitations: The source must be a closed, consistently oriented manifold (fails with not_closed otherwise; run cleanup.make_manifold). Works on the evaluated mesh; the result has rotation/scale baked and its origin at the source's world location. The offset surface is a uniform voxel quad mesh without UVs or materials on the new shell; features smaller than a voxel are lost. An inside offset larger than half the local thickness leaves no cavity there, and none at all fails with empty_offset. No drain holes are made. method=modifiers with direction=outside keeps convex edges mitred instead of rounded. Grids above 1024 voxels per axis are refused.
* Required params: `object`, `offset`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `offset` | number | yes |  | maximum=`10`; exclusiveMinimum=`0` | Wall thickness / offset distance in meters. |
| `direction` | string |  | `"inside"` | one of `"inside"`, `"outside"` | inside: cavity surface offset inwards (outer size kept). outside: new outer skin offset outwards (the original becomes the cavity). |
| `voxel_size` | number |  |  | minimum=`0.0001` | Voxel edge in meters. Default: max(offset / 3, largest dimension / 256). The offset surface is accurate to about one voxel. |
| `keep_original` | boolean |  | `true` |  | true: result is a new object '<name>_hollow' / '<name>_offset' and the source is untouched. false: the source object's mesh is replaced by the result (modifiers removed, rotation/scale baked). |
| `output` | string |  | `"hollow"` | one of `"hollow"`, `"shell"` | hollow: closed solid with a cavity (source surface + offset shell, normals consistent). shell: only the offset surface (cavity shells face inwards). |
| `method` | string |  | `"auto"` | one of `"auto"`, `"openvdb"`, `"modifiers"` | openvdb: level set from Blender's bundled OpenVDB python module. modifiers: pure-bpy fallback (inside: Mesh to Volume + Volume to Mesh; outside: Solidify + voxel Remesh). auto: openvdb when importable, else modifiers. |

Examples:

```json
{"object": "Statue", "offset": 0.002}
{"object": "Statue", "offset": 0.003, "direction": "outside", "output": "shell", "voxel_size": 0.001}
```

### `edit.scale_to_bounds`

Uniformly scale objects so the combined bounding box measures a target length along its longest (or a given) axis; reports the factor and axis

* Mutates scene: **yes**
* Side effects: changes object scale (and location relative to the pivot); mesh data untouched
* Units: meters (world space)
* Limitations: Bounds are world axis-aligned bounds of the evaluated meshes. Modifier parameters in absolute units do not scale; 'after' is re-measured. Fails with zero_extent when the chosen axis has no extent.
* Required params: `length`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string |  |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `objects` | array<string> |  |  | maxItems=`256`; items: minLength=`1`; maxLength=`128` | Meshes scaled together by one factor (combined world bounds). |
| `length` | number | yes |  | maximum=`100000.0`; exclusiveMinimum=`0` | Target extent in meters. |
| `axis` | string |  |  | one of `"x"`, `"y"`, `"z"` | World axis to fit. Default: the longest axis of the bounding box. |
| `pivot` | string |  | `"bbox_center"` | one of `"bbox_center"`, `"bbox_bottom"`, `"world_origin"`, `"individual_origins"` | Fixed point of the scaling: centre of the combined world bounding box, centre of its bottom face (keeps the part on the build plate), the world origin, or each object's own origin (objects keep their locations). |

Examples:

```json
{"object": "Part", "length": 0.12}
{"objects": ["A", "B"], "length": 0.2, "axis": "z"}
```

### `edit.scale_to_volume`

Uniformly scale objects so their total volume equals a target in m3; reports the factor

* Mutates scene: **yes**
* Side effects: changes object scale (and location relative to the pivot); mesh data untouched
* Units: m3, meters (world space)
* Limitations: factor = cbrt(target / current) with the current volume measured on the evaluated meshes (modifiers applied) as the sum of \|signed volume\| per object: open meshes give an unreliable volume (warning) and overlapping objects are counted twice. Modifier parameters in absolute units (bevel width, solidify thickness) do not scale, so the result can deviate; 'after' is re-measured. Fails with zero_volume for flat meshes.
* Required params: `volume`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string |  |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `objects` | array<string> |  |  | maxItems=`256`; items: minLength=`1`; maxLength=`128` | Meshes scaled together by one factor (volumes are summed). |
| `volume` | number | yes |  | maximum=`100000.0`; exclusiveMinimum=`0` | Target total volume in cubic meters (1 cm3 = 1e-6). |
| `pivot` | string |  | `"bbox_center"` | one of `"bbox_center"`, `"bbox_bottom"`, `"world_origin"`, `"individual_origins"` | Fixed point of the scaling: centre of the combined world bounding box, centre of its bottom face (keeps the part on the build plate), the world origin, or each object's own origin (objects keep their locations). |

Examples:

```json
{"object": "Part", "volume": 2.5e-05}
{"objects": ["A", "B"], "volume": 0.0001, "pivot": "bbox_bottom"}
```

## Category: procedural

### `proc.array_pattern`

Array copies of an object in a grid, radially, or along a curve/polyline

* Mutates scene: **yes**
* Side effects: creates objects
* Units: meters, radians
* Limitations: Copies are placed at even arc-length steps; the source's world transform is ignored (copies use identity rotation/scale plus the pattern transform). Curve objects are sampled from their evaluated polyline (set resolution on the curve); only un-bevelled curves give a clean path.
* Required params: `object`, `mode`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Managed mesh object to copy. |
| `name` | string |  | `"Array"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `output` | string |  | `"instances"` | one of `"instances"`, `"joined"` | 'instances': linked-duplicate objects (shared mesh data) parented to an Empty named `name`; 'joined': one mesh object with all copies. |
| `mode` | string | yes |  | one of `"grid"`, `"radial"`, `"curve"` |  |
| `count` | integer |  | `8` | minimum=`1`; maximum=`10000` | radial/curve: number of copies. |
| `grid_count` | array<integer> |  | `[3, 3, 1]` | minItems=`3`; maxItems=`3`; items: minimum=`1`; maximum=`1000` |  |
| `spacing` | array<number> |  | `[1.0, 1.0, 1.0]` | minItems=`3`; maxItems=`3` | grid: step along world X/Y/Z (m). |
| `center` | array<number> |  | `[0.0, 0.0, 0.0]` | minItems=`3`; maxItems=`3` | radial: centre; grid: position of the first copy. |
| `radius` | number |  | `2.0` | minimum=`0` |  |
| `axis` | string |  | `"Z"` | one of `"X"`, `"Y"`, `"Z"` |  |
| `angle` | number |  | `6.283185307179586` |  | radial: total sweep (rad). Full turn spaces copies by angle/count, otherwise by angle/(count-1). |
| `rotate_instances` | boolean |  | `true` |  | radial: rotate copies with the sweep; curve: local +X follows the tangent. |
| `curve` | string |  |  | minLength=`1`; maxLength=`128` | curve mode: CURVE object (first evaluated spline polyline is used). |
| `path_points` | array<array<number>> |  |  | minItems=`2`; maxItems=`10000`; items: minItems=`3`; maxItems=`3` | curve mode alternative: world-space polyline. |
| `closed` | boolean |  | `false` |  | curve mode: treat the polyline as closed. |
| `max_count` | integer |  | `5000` | minimum=`1`; maximum=`100000` |  |

Examples:

```json
{"object": "Bolt", "mode": "radial", "count": 6, "radius": 0.4}
{"object": "Post", "mode": "grid", "grid_count": [5, 1, 1], "spacing": [2, 0, 0]}
```

### `proc.math_surface`

Parametric surfaces: torus-knot tube, Moebius strip, Klein figure-8, supershape, sinusoidal heightfield

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: mobius is an open, non-orientable sheet (one boundary loop; normals cannot be globally consistent). klein is a closed non-orientable immersion that self-intersects by construction (flagged). torus_knot requires tube_radius < minor_radius < radius and coprime p,q; thick tubes of dense knots can still self-intersect (not checked). supershape has pole triangle fans.
* Required params: `kind`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `kind` | string | yes |  | one of `"torus_knot"`, `"mobius"`, `"klein"`, `"supershape"`, `"heightfield"` |  |
| `name` | string |  | `"MathSurface"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `segments_u` | integer |  | `96` | minimum=`3`; maximum=`2048` |  |
| `segments_v` | integer |  | `16` | minimum=`2`; maximum=`1024` |  |
| `radius` | number |  | `1.0` | exclusiveMinimum=`0` | torus_knot/mobius/klein: major radius; supershape: overall scale. |
| `minor_radius` | number |  | `0.4` | exclusiveMinimum=`0` | torus_knot: radius of the torus the knot winds on. |
| `tube_radius` | number |  | `0.08` | exclusiveMinimum=`0` | torus_knot: tube radius; klein: figure-8 scale. |
| `p` | integer |  | `2` | minimum=`1`; maximum=`32` | torus_knot: turns around the axis (coprime with q). |
| `q` | integer |  | `3` | minimum=`1`; maximum=`32` | torus_knot: turns around the tube. |
| `width` | number |  | `0.6` | exclusiveMinimum=`0` | mobius: strip width. |
| `m1` | number |  | `6.0` | minimum=`0`; maximum=`64` | supershape longitude symmetry. |
| `m2` | number |  | `3.0` | minimum=`0`; maximum=`64` | supershape latitude symmetry. |
| `n` | array<number> |  | `[1.0, 1.0, 1.0]` | minItems=`3`; maxItems=`3` | supershape longitude exponents n1,n2,n3 (n1 != 0, n2,n3 > 0). |
| `n_lat` | array<number> |  |  | minItems=`3`; maxItems=`3` | supershape latitude exponents (default = n). |
| `size` | array<number> |  | `[4.0, 4.0]` | minItems=`2`; maxItems=`2` | heightfield extent. |
| `amplitude` | number |  | `0.3` |  | heightfield amplitude (m). |
| `frequency` | array<number> |  | `[2.0, 2.0]` | minItems=`2`; maxItems=`2` | heightfield: whole waves across X and Y. |

Examples:

```json
{"kind": "torus_knot", "p": 2, "q": 3}
{"kind": "mobius", "segments_u": 64, "segments_v": 8}
{"kind": "supershape", "m1": 7, "m2": 3, "n": [0.2, 1.7, 1.7], "segments_u": 96, "segments_v": 48}
```

### `proc.nodes_apply`

Apply a Geometry Nodes modifier to real mesh data (via the evaluated mesh; works headless)

* Mutates scene: **yes**
* Side effects: replaces mesh data, removes the modifier
* Units: meters, radians
* Limitations: The modifier must be first in the stack (apply order). Only the mesh component is kept; instances must be realized inside the graph. Other modifiers are kept unapplied.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `modifier` | string |  |  |  |  |
| `remove_group` | boolean |  | `true` |  | Delete the node group afterwards if nothing else uses it. |

Examples:

```json
{"object": "Wavy"}
```

### `proc.nodes_create`

Create a Geometry Nodes group from a declarative graph and attach it as a modifier

* Mutates scene: **yes**
* Side effects: creates node group + NODES modifier (and an object if none given)
* Units: meters, radians
* Limitations: No zones (simulation/repeat/for-each), nested groups, image/file/import/script nodes or object/collection/material socket values. Any invalid node type, socket, property, value or link aborts with nothing created. Node properties are set before inputs and links.
* Required params: `nodes`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `nodes` | array<object> | yes |  | minItems=`1`; maxItems=`256`; items: keys: `id`, `type`, `inputs`, `properties` |  |
| `links` | array<array<string/integer>> |  | `[]` | maxItems=`1024`; items: minItems=`4`; maxItems=`4` |  |
| `group_inputs` | array<object> |  | `[{"name": "Geometry", "type": "GEOMETRY"}]` | maxItems=`64`; items: keys: `name`, `type`, `default`, `min`, `max` |  |
| `group_outputs` | array<object> |  | `[{"name": "Geometry", "type": "GEOMETRY"}]` | minItems=`1`; maxItems=`16`; items: keys: `name`, `type`, `default`, `min`, `max` | First output must be GEOMETRY (modifier requirement). |
| `name` | string |  | `"MF_Nodes"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `object` | string |  |  | minLength=`1`; maxLength=`128` | Managed mesh object to receive the modifier; omitted = new empty mesh object named `name`. |
| `inputs` | object |  | `{}` |  | Initial modifier values {group input name: value}. |

Examples:

```json
{"name": "Wavy", "nodes": [{"id": "grid", "type": "GeometryNodeMeshGrid", "inputs": {"Vertices X": 8, "Vertices Y": 8}}, {"id": "noise", "type": "ShaderNodeTexNoise", "inputs": {"Scale": 2.0}}, {"id": "setpos", "type": "GeometryNodeSetPosition"}], "links": [["grid", "Mesh", "setpos", "Geometry"], ["noise", "Color", "setpos", "Offset"], ["setpos", "Geometry", "group_output", "Geometry"]]}
```

### `proc.nodes_inspect`

Inspect a Geometry Nodes modifier: nodes, links, inputs, invalid links, evaluated mesh stats

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Limitations: Evaluated stats describe the object's final evaluated mesh (all modifiers); non-mesh output components (instances, curves, points) are not counted.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `modifier` | string |  |  |  | Modifier name; default first NODES modifier. |

Examples:

```json
{"object": "Wavy"}
```

### `proc.nodes_set_input`

Set group input values on a Geometry Nodes modifier

* Mutates scene: **yes**
* Side effects: changes modifier inputs
* Units: meters, radians
* Limitations: FLOAT/INT values are clamped to the input's min/max. GEOMETRY and datablock inputs cannot be set.
* Required params: `object`, `inputs`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `modifier` | string |  |  |  |  |
| `inputs` | object | yes |  |  | {group input name or identifier: value} |

Examples:

```json
{"object": "Wavy", "inputs": {"Amplitude": 0.4}}
```

### `proc.rock`

Rock: ico sphere displaced by fractal noise with flattened facet cuts

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Closed triangle mesh with ico topology; facets are projections (flat regions keep the ico tessellation, no clean n-gon caps). No UVs/materials.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `name` | string |  | `"Rock"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `seed` | integer |  | `0` | minimum=`0`; maximum=`2147483647` | Explicit seed; the effective seed is ctx.seed + seed. |
| `radius` | number |  | `0.5` | exclusiveMinimum=`0` |  |
| `scale` | array<number> |  | `[1.0, 0.85, 0.65]` | minItems=`3`; maxItems=`3` | Non-uniform stretch applied last. |
| `subdivisions` | integer |  | `4` | minimum=`1`; maximum=`6` |  |
| `noise_strength` | number |  | `0.22` | minimum=`0`; maximum=`0.6` | Radial displacement amplitude as a fraction of radius. |
| `noise_scale` | number |  | `1.4` | exclusiveMinimum=`0` | Noise frequency on the unit sphere. |
| `octaves` | integer |  | `4` | minimum=`1`; maximum=`8` |  |
| `facets` | integer |  | `9` | minimum=`0`; maximum=`64` | Number of random planar cuts (vertices beyond a plane are projected onto it). |
| `facet_depth` | number |  | `0.18` | minimum=`0.02`; maximum=`0.6` | Maximum cut depth as a fraction of radius. |

Examples:

```json
{"name": "Boulder", "seed": 3, "radius": 1.2, "subdivisions": 4}
```

### `proc.scatter`

Scatter copies of an object over a mesh surface (Poisson-disk rejection, slope/height masks)

* Mutates scene: **yes**
* Side effects: creates objects
* Units: meters, radians
* Limitations: Samples the surface's base mesh (modifiers ignored) with flat face normals. Candidates are uniform by area; min_distance is enforced by dart-throwing rejection with up to 30 refill rounds, so the placed count can be below density*area (reported). The source object's own transform is ignored. 'joined' output copies geometry and material slots only (no UVs/attributes).
* Required params: `object`, `surface`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Managed mesh object to copy. |
| `surface` | string | yes |  | minLength=`1`; maxLength=`128` | Mesh object to scatter on (read-only; any collection). |
| `name` | string |  | `"Scatter"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `seed` | integer |  | `0` | minimum=`0`; maximum=`2147483647` | Explicit seed; the effective seed is ctx.seed + seed. |
| `output` | string |  | `"instances"` | one of `"instances"`, `"joined"` | 'instances': linked-duplicate objects (shared mesh data) parented to an Empty named `name`; 'joined': one mesh object with all copies. |
| `density` | number |  | `1.0` | exclusiveMinimum=`0` | Target instances per square metre of surface before masks. |
| `min_distance` | number |  | `0.0` | minimum=`0` | Minimum Euclidean distance between instance origins (m). |
| `align_to_normal` | boolean |  | `true` |  | Rotate local +Z onto the surface face normal. |
| `rotation_range` | array<number> |  | `[0.0, 6.283185307179586]` | minItems=`2`; maxItems=`2` | Random twist about local Z [min,max] rad. |
| `scale_range` | array<number> |  | `[1.0, 1.0]` | minItems=`2`; maxItems=`2` | Uniform random scale [min,max]. |
| `slope_range` | array<number> |  | `[0.0, 3.141592653589793]` | minItems=`2`; maxItems=`2` | Keep points whose face normal is within [min,max] rad of world +Z. |
| `height_range` | array<number> |  |  | minItems=`2`; maxItems=`2` | Keep points whose world Z is within [min,max]. |
| `max_count` | integer |  | `5000` | minimum=`1`; maximum=`100000` |  |

Examples:

```json
{"object": "Rock", "surface": "Terrain", "density": 0.2, "min_distance": 1.0, "scale_range": [0.6, 1.4], "slope_range": [0.0, 0.6]}
```

### `proc.sdf`

Signed-distance composition (smooth union/subtract/intersect) meshed to a watertight triangle mesh

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Meshing is marching tetrahedra (numpy, Kuhn 6-tet cube split), not classic 256-case marching cubes: output is a closed, consistently oriented triangle 2-manifold but contains thin sliver triangles and ~2x the triangles of marching cubes; features smaller than one voxel are lost and sharp edges are chamfered at voxel scale. Geometry reaching the sampling bounds is capped there (warning). No UVs. Use topology/remesh operations for production topology.
* Required params: `primitives`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `name` | string |  | `"SDF"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `primitives` | array<object> | yes |  | minItems=`1`; maxItems=`64`; items: keys: `type`, `op`, `k`, `position`, `rotation`, `radius`, `minor_radius`, `height`, `size`, `rounding` | Combined in order: result = op(result, primitive, k). |
| `resolution` | integer |  | `48` | minimum=`8`; maximum=`160` | Voxels along the longest axis of the bounds. |
| `bounds_min` | array<number> |  |  | minItems=`3`; maxItems=`3` | Optional explicit sampling bounds (default: auto from primitives). |
| `bounds_max` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |
| `smooth_shading` | boolean |  | `true` |  |  |

Examples:

```json
{"name": "Blob", "resolution": 64, "primitives": [{"type": "sphere", "radius": 0.5}, {"type": "sphere", "radius": 0.35, "position": [0.55, 0, 0], "k": 0.15}, {"type": "cylinder", "radius": 0.15, "height": 2, "op": "subtract", "k": 0.03}]}
```

### `proc.terrain`

Heightfield terrain: fractal Perlin noise, thermal-erosion-lite, optional terraces

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Open quad sheet (not a solid). Erosion is a thermal slope-relaxation pass, not hydraulic simulation. Heights are renormalised so min/max equal height_min/height_max exactly.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `name` | string |  | `"Terrain"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `seed` | integer |  | `0` | minimum=`0`; maximum=`2147483647` | Explicit seed; the effective seed is ctx.seed + seed. |
| `size` | array<number> |  | `[20.0, 20.0]` | minItems=`2`; maxItems=`2` | Extent in X and Y (m), centred on origin. |
| `resolution` | integer |  | `64` | minimum=`2`; maximum=`512` | Cells along X; vertices = (resolution+1)*(resolution_y+1). |
| `resolution_y` | integer |  |  | minimum=`2`; maximum=`512` | Cells along Y (default = resolution). |
| `feature_size` | number |  | `8.0` | exclusiveMinimum=`0` | Wavelength of the first noise octave (m). |
| `octaves` | integer |  | `5` | minimum=`1`; maximum=`10` |  |
| `lacunarity` | number |  | `2.0` | minimum=`1.0`; maximum=`4.0` |  |
| `gain` | number |  | `0.5` | minimum=`0.0`; maximum=`1.0` |  |
| `height_min` | number |  | `0.0` |  |  |
| `height_max` | number |  | `3.0` |  |  |
| `erosion_iterations` | integer |  | `8` | minimum=`0`; maximum=`200` |  |
| `erosion_talus` | number |  | `0.6` | minimum=`0` | Slope (rise/run, in final metres) above which material slides. |
| `erosion_rate` | number |  | `0.5` | minimum=`0`; maximum=`1` |  |
| `terraces` | integer |  | `0` | minimum=`0`; maximum=`64` | Number of terrace steps (0 = off). |
| `terrace_sharpness` | number |  | `0.7` | minimum=`0`; maximum=`1` |  |

Examples:

```json
{"name": "Hills", "seed": 7, "size": [40, 40], "resolution": 128, "height_max": 6, "terraces": 0}
```

### `proc.tree_simple`

Simple recursive tree: trunk and branches as tapered swept tubes, optional leaf cards

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Each branch is its own closed tube that interpenetrates its parent (no welded junctions, so the mesh self-intersects at forks and is not a single solid). Leaves are single-sided quad cards (open boundaries) marked by the integer face attribute 'mf_leaf'. No UVs/materials. Stylised blockout quality, not botanical accuracy.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `name` | string |  | `"Tree"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `seed` | integer |  | `0` | minimum=`0`; maximum=`2147483647` | Explicit seed; the effective seed is ctx.seed + seed. |
| `height` | number |  | `3.0` | exclusiveMinimum=`0` | Trunk length (m). |
| `trunk_radius` | number |  | `0.18` | exclusiveMinimum=`0` |  |
| `levels` | integer |  | `3` | minimum=`0`; maximum=`5` | Branching depth. |
| `branches` | integer |  | `3` | minimum=`1`; maximum=`5` | Children per branch. |
| `branch_angle` | number |  | `0.7` | minimum=`0.05`; maximum=`1.5` |  |
| `angle_jitter` | number |  | `0.2` | minimum=`0`; maximum=`0.6` |  |
| `length_ratio` | number |  | `0.65` | minimum=`0.2`; maximum=`1.0` |  |
| `radius_ratio` | number |  | `0.6` | minimum=`0.2`; maximum=`1.0` |  |
| `taper` | number |  | `0.55` | minimum=`0.05`; maximum=`1.0` | Radius at the last ring as a fraction of the branch base radius. |
| `wobble` | number |  | `0.12` | minimum=`0`; maximum=`0.6` |  |
| `segments` | integer |  | `6` | minimum=`2`; maximum=`24` |  |
| `sides` | integer |  | `8` | minimum=`3`; maximum=`32` |  |
| `leaves` | boolean |  | `false` |  |  |
| `leaves_per_tip` | integer |  | `4` | minimum=`1`; maximum=`16` |  |
| `leaf_size` | number |  | `0.25` | exclusiveMinimum=`0` |  |

Examples:

```json
{"name": "Oak", "seed": 11, "levels": 3, "branches": 3, "leaves": true}
```

## Category: quality

### `quality.validate`

Run QUALITY_STANDARD technical gates on meshes and write qa.json

* Mutates scene: **no**
* Side effects: writes qa.json (and a deformation record file when the deformation test runs here); does not modify the scene (test poses are applied temporarily and restored)
* Units: meters, pixels
* Limitations: Technical gates only. Shading artifacts, silhouette and material quality are NOT measured: visual_review entries are UNCERTAIN unless the caller supplies them. Deformation (critical): skinned meshes are gated on skin weights (normalized, no unweighted vertices) and on rig.deformation_test - a recorded result is ingested while mesh / weights / rig are unchanged, otherwise the test runs here (recorded poses, the given poses or standard single-bone poses; see 'deformation'); meshes without an armature, bone-parented parts and rigid skins (every vertex on one bone, no edge across bones) are NOT_APPLICABLE; NOT_RUN only with the stated reason (armature modifier without object, rigging module unavailable, no testable pose). Standard poses test single joints only, not combined poses: run rig.deformation_test with the asset's real poses. The export check is PASS/FAIL only from an export.asset verify result (export_report or the asset's recorded last export), otherwise NOT_RUN. Triangle budgets for environment_module and ps1 are project assumptions. Inherits the limits of topology.inspect and uv.analyze.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string |  |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `objects` | array<string> |  |  | maxItems=`256`; items: minLength=`1`; maxLength=`128` | Meshes to validate together as one asset. Default (no object/objects): all meshes of the ACTIVE ASSET, if one is active, without its LOD / collision helper objects (mf_role; see include_auxiliary). |
| `include_auxiliary` | boolean |  | `false` |  | Default object list only: also validate LOD and collision objects created by optimization.lod / optimization.collision (otherwise they are listed in excluded_auxiliary). |
| `profile` | enum |  | `"small_prop"` | one of `"custom"`, `"environment_module"`, `"hero_mech"`, `"large_prop"`, `"ps1"`, `"small_prop"`, `"stylized_character"` |  |
| `asset` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\-]+"` | Asset name for the report; default: the active asset, else the first object's name. |
| `triangle_budget` | integer |  |  | minimum=`1` | Overrides the profile budget (required for profile custom). |
| `texture_size` | integer |  |  | minimum=`16`; maximum=`16384` | Texture size for texel density / padding; default by profile. |
| `asset_dir` | string |  |  | minLength=`1` | Directory for qa.json (relative = under the MESH FORGE outputs dir). Default: the asset workspace outputs/<asset>/ when it exists (asset.create), else qa/<asset>. |
| `export_report` | object |  |  |  | Result of export.asset (needs 'path' and 'verify'): fills the 'export' check. Default: the last export recorded for this asset dir by export.asset (export_last.json); without either the check is NOT_RUN. A record whose triangle count / object set no longer matches is treated as stale (NOT_RUN). |
| `texel_density_scope` | enum |  | `"combined"` | one of `"combined"`, `"per_object"` | combined (default): with several objects the texel_density gate is computed over ALL faces of all objects together (one shared texture size assumed): >= 95% of the total world area must lie within +/-20% of the combined area-weighted mean density AND each object's own mean density must be within +/-20% of that mean (so a tiny part with a wildly different density still fails). per_object: each object only against its own mean (separate texture sets). |
| `allow_open_boundaries` | boolean |  | `false` |  | Declare the asset an open sheet (boundaries permitted). |
| `allow_self_intersections` | boolean |  | `false` |  | Declare intersections as intended assembled overlaps. Also permits coincident vertices between separate closed shells (duplicate_vertices counts only the others). |
| `mirrored_uv_declared` | boolean |  | `false` |  |  |
| `uv_tiling_declared` | boolean |  | `false` |  | Declare ALL validated objects as tiling / trim-sheet UVs (repeating texture): uv_overlap, uv_bounds and uv_padding become NOT_APPLICABLE for them. Per mesh the same is declared by custom property mf_uv_tiling (set by uv.cube_project tiling=true and on env.kit_module / env.layout meshes; cleared by unwrap/pack ops). Tiling objects are gated on texel density per object and are left out of the combined texel_density (separate texture set). Declared objects are listed in the report as uv_tiling_declared. |
| `deformation` | object |  | `{}` | keys: `poses`, `max_stretch`, `collapse_ratio`, `tear_ratio`, `max_volume_change`, `max_self_intersections`, `auto_angle_deg`, `rerun` | Deformation gate for skinned meshes (Armature modifier with deforming, non-rigid weights). Default {}: ingest the object's recorded rig.deformation_test result while its fingerprint (mesh, weights, rig) is unchanged; re-run the recorded poses when it is stale; with no record run the standard poses (every weighted deform bone alone, rotated auto_angle_deg about its local X and Z within its limits). Giving poses or any threshold here always runs the test now with them. A FAIL is a critical QA failure. |
| `require_uv` | boolean |  | `true` |  | False: UV checks become NOT_APPLICABLE (e.g. vertex-colour assets). |
| `visual_review` | array<object> |  |  | maxItems=`64`; items: keys: `criterion`, `status`, `finding` | The caller's own critique of real renders, keyed by the ART_DIRECTION rubric: silhouette, proportion, shape_hierarchy, functional_plausibility, surface_shading, detail_distribution, material_contrast, reference_fit. Names are case/space-insensitive; listed aliases are mapped; any other name is rejected (invalid_params, allowed names listed). Several entries for one criterion are merged (worst status, findings joined). Criteria not supplied stay UNCERTAIN / 'requires render review'. |

Examples:

```json
{"object": "Crate", "profile": "small_prop"}
{"objects": ["Mech_Body", "Mech_Arm"], "profile": "hero_mech", "asset": "mech", "visual_review": [{"criterion": "silhouette", "status": "REVISE", "finding": "arm reads as a plain cylinder in the 3/4 view"}]}
```

## Category: render

### `render.compare_reference`

Render the same view at a reference image's aspect, compute silhouette IoU and write an overlay PNG.

* Mutates scene: **no**
* Side effects: writes overlay and render PNGs; scene is not modified
* Units: meters, radians
* Limitations: Silhouette comparison only (no pose/camera estimation): iou_raw depends on the reference framing; iou_aligned compares bbox-normalised silhouettes (ignores position and uniform scale). Background mode needs a fairly uniform reference background.
* Required params: `reference`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `objects` | array<string> |  |  | maxItems=`500`; items: minLength=`1`; maxLength=`128` | Objects to render. Default: the geometry of the ACTIVE ASSET (asset.create / asset.activate) when one is active, otherwise all geometry in the MESHFORGE collection. LOD / collision helper objects (mf_role) are left out of this default. |
| `include_auxiliary` | boolean |  | `false` |  | Default object list only: also render LOD objects (optimization.lod). Collision objects are hide_render; name them in 'objects' to see them. |
| `engine` | string |  | `"auto"` | one of `"auto"`, `"eevee"`, `"workbench"`, `"cycles"` | auto = EEVEE, falling back to Workbench then Cycles CPU (fallback reason reported). |
| `samples` | integer |  | `16` | minimum=`1`; maximum=`256` |  |
| `background` | array<number> |  | `[0.86, 0.87, 0.89]` | minItems=`3`; maxItems=`3`; items: minimum=`0`; maximum=`1` | Display-space RGB behind the object. |
| `wire_px` | number |  | `2.0` | minimum=`0.5`; maximum=`8` | Approximate wireframe line width in pixels. |
| `view` | string |  | `"three_quarter"` | one of `"back"`, `"bottom"`, `"front"`, `"left"`, `"right"`, `"side"`, `"three_quarter"`, `"three_quarter_rear"`, `"top"`, `"custom"` |  |
| `azimuth` | number |  |  |  | custom view: radians around +Z; 0 = front (camera at -Y), pi/2 = right. |
| `elevation` | number |  |  | minimum=`-1.5707963267948966`; maximum=`1.5707963267948966` | custom view: radians above the horizon. |
| `projection` | string |  | `"orthographic"` | one of `"orthographic"`, `"perspective"` |  |
| `lens` | number |  | `50` | minimum=`10`; maximum=`300` | Perspective focal length, mm. |
| `margin` | number |  | `1.12` | minimum=`1.0`; maximum=`3.0` | Framing margin factor. |
| `camera` | object |  |  | keys: `matrix_world`, `projection`, `ortho_scale`, `lens`, `sensor_width`, `clip_start`, `clip_end`, `pixel_world`, `distance`, `azimuth`, `elevation`, `aspect`, `view` | Exact camera from a previous render result ('camera'); overrides view/azimuth/elevation/projection so before/after renders share one camera. |
| `frame_min` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |
| `frame_max` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |
| `target` | object |  |  | keys: `object`, `normal`, `point`, `size`, `normal_tolerance`, `oblique` | Aim the camera: frame this object, or with 'normal' (local space) look at that face, or with 'point' (local space) frame a cube around it. Overrides frame_min/frame_max and, when a face is aimed at, view/azimuth/elevation. Ignored when 'camera' is given. |
| `reference` | string | yes |  | minLength=`1`; maxLength=`400` | Reference image path (PNG/JPG) inside allowed roots. |
| `shading` | string |  | `"clay"` | one of `"clay"`, `"material"`, `"wireframe"`, `"uv_checker"`, `"normals"`, `"backface"` |  |
| `resolution` | integer |  | `768` | minimum=`64`; maximum=`2048` | Longest side of the comparison image. |
| `mask_mode` | string |  | `"auto"` | one of `"auto"`, `"alpha"`, `"background"` | Reference silhouette: alpha channel, or difference from the corner background colour (auto picks alpha when it varies). |
| `threshold` | number |  | `0.08` | minimum=`0.005`; maximum=`0.9` | Background-difference threshold (0..1). |
| `path` | string |  |  | maxLength=`400` | Overlay PNG output path (default: a fresh folder renders/compare_<run id>/). Existing files are not overwritten unless overwrite=true. |
| `overwrite` | boolean |  | `false` |  |  |
| `asset_dir` | string |  |  | maxLength=`400` |  |

Examples:

```json
{"reference": "refs/front.png", "view": "front"}
```

### `render.contact_sheet`

Render the required QA set (front, back, side, top, 3/4, clay, wireframe, material, UV checker + optional detail crops / before images) and compose one labelled grid PNG.

* Mutates scene: **no**
* Side effects: writes PNG files (result 'sheet' = 'path' = images[0]: absolute path of the composed sheet); scene is not modified
* Units: meters, radians
* Limitations: Standard cells: front/back/side(right)/top are orthographic clay; three_quarter (front-right) and clay (rear-left) are perspective clay; wireframe/material/uv_checker are perspective front-right. Objects without UVs get a temporary box-projection UV on the render copy for the checker cell (labelled AUTO UV; it says nothing about real UV quality). The NORMALS/BACKFACE cell is two half-size perspective renders (front-right, rear-left), so faces seen only from below can be missed; red also appears legitimately on open/single-sided surfaces seen from behind; it is rendered with EEVEE or Cycles even when engine='workbench'. Labels use a built-in 5x7 bitmap font (ASCII upper case). Deformation poses are not rendered here.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `objects` | array<string> |  |  | maxItems=`500`; items: minLength=`1`; maxLength=`128` | Objects to render. Default: the geometry of the ACTIVE ASSET (asset.create / asset.activate) when one is active, otherwise all geometry in the MESHFORGE collection. LOD / collision helper objects (mf_role) are left out of this default. |
| `include_auxiliary` | boolean |  | `false` |  | Default object list only: also render LOD objects (optimization.lod). Collision objects are hide_render; name them in 'objects' to see them. |
| `engine` | string |  | `"auto"` | one of `"auto"`, `"eevee"`, `"workbench"`, `"cycles"` | auto = EEVEE, falling back to Workbench then Cycles CPU (fallback reason reported). |
| `samples` | integer |  | `16` | minimum=`1`; maximum=`256` |  |
| `background` | array<number> |  | `[0.86, 0.87, 0.89]` | minItems=`3`; maxItems=`3`; items: minimum=`0`; maximum=`1` | Display-space RGB behind the object. |
| `wire_px` | number |  | `2.0` | minimum=`0.5`; maximum=`8` | Approximate wireframe line width in pixels. |
| `asset_dir` | string |  |  | maxLength=`400` | Asset folder; every call writes into its own new folder <asset_dir>/renders/<name>_<run id>/ (default outputs/renders/<name>_<run id>/), so earlier passes are never overwritten and stay valid as before_views. |
| `cell_resolution` | integer |  | `512` | minimum=`128`; maximum=`1024` | Per-view size; reduced automatically so the sheet is <= 2048 px wide. |
| `title` | string |  |  | maxLength=`80` |  |
| `detail_crops` | array<object> |  |  | maxItems=`6`; items: keys: `name`, `min`, `max`, `object`, `normal`, `point`, `size`, `normal_tolerance`, `oblique`, `view`, `shading` | Extra detail cells. Either a world-space box (min + max), or a target: object (+ local-space normal = 'aim at this face', and/or local-space point) which is auto-framed; the resolved frame is returned under 'crops'. |
| `cameras` | object |  |  |  | Reuse cameras from a previous sheet result ('cameras') for same-camera before/after. |
| `before_views` | object |  |  |  | name -> PNG path from a previous sheet ('views'); shown as BEFORE cells next to the new renders (max 6). |
| `consistent_scale` | boolean |  | `true` |  | One ortho_scale for front/back/side/top (fits the largest extent) so all orthographic cells share the same scale; false = frame each view. |
| `include_normals_cell` | boolean |  | `true` |  | Add the NORMALS/BACKFACE cell: backface culling off, front faces blue, back-facing (flipped) faces red; left half = 3/4 front-right, right half = 3/4 rear-left. Makes the grid 4 columns. |
| `name` | string |  | `"contact_sheet"` | pattern=`"[A-Za-z0-9_\\-]{1,40}"` |  |

Examples:

```json
{"objects": ["Body"], "cell_resolution": 512}
```

### `render.snapshot`

Read-only preview PNG of the WHOLE scene (all visible geometry, including user objects outside the MESHFORGE collection), auto-framed or through a named camera.

* Mutates scene: **no**
* Side effects: writes one PNG; the scene is not modified (copies of the evaluated meshes are rendered in a temporary scene with a temporary camera, lights and world, all removed afterwards; the scene state is fingerprinted before and after and the operation fails if it differs)
* Units: meters, radians
* Limitations: A neutral preview, not the user's final render: the user's lights, world, render settings and compositor are not used (temporary three-sun rig + grey world). Geometry = evaluated mesh / curve / surface / text / metaball objects of the current view layer; collection instances, particles, hair, volumes, grease pencil and image empties are not drawn (instancers are listed in 'not_rendered'). Camera lens shift, panoramic cameras and depth of field are not reproduced. Height is limited to 2048 px.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `camera` | string |  |  | minLength=`1`; maxLength=`128` | Name of a camera object to look through (any camera, only read). Without it the camera auto-frames all visible objects. |
| `use_scene_camera` | boolean |  | `false` |  | Look through the scene's active camera (error when none). |
| `view` | string |  | `"three_quarter"` | one of `"back"`, `"bottom"`, `"front"`, `"left"`, `"right"`, `"side"`, `"three_quarter"`, `"three_quarter_rear"`, `"top"`, `"custom"` |  |
| `azimuth` | number |  |  |  | custom view: radians around +Z; 0 = front (camera at -Y), pi/2 = right. |
| `elevation` | number |  |  | minimum=`-1.5707963267948966`; maximum=`1.5707963267948966` | custom view: radians above the horizon. |
| `projection` | string |  | `"perspective"` | one of `"orthographic"`, `"perspective"` |  |
| `lens` | number |  | `50` | minimum=`10`; maximum=`300` | Perspective focal length, mm. |
| `margin` | number |  | `1.12` | minimum=`1.0`; maximum=`3.0` | Framing margin factor. |
| `shading` | string |  | `"material"` | one of `"material"`, `"clay"` |  |
| `include_hidden` | boolean |  | `false` |  | Also render objects hidden in the viewport / disabled for render. |
| `resolution` | integer |  | `1024` | minimum=`64`; maximum=`2048` | Image width in pixels. |
| `aspect` | number |  |  | minimum=`0.25`; maximum=`4.0` | width / height. Default: 1.0 when auto-framing, the scene's render aspect when looking through a camera. |
| `engine` | string |  | `"auto"` | one of `"auto"`, `"eevee"`, `"workbench"`, `"cycles"` | auto = EEVEE, falling back to Workbench then Cycles CPU (fallback reason reported). |
| `samples` | integer |  | `16` | minimum=`1`; maximum=`256` |  |
| `background` | array<number> |  | `[0.86, 0.87, 0.89]` | minItems=`3`; maxItems=`3`; items: minimum=`0`; maximum=`1` | Display-space RGB behind the object. |
| `path` | string |  |  | maxLength=`400` | Explicit output PNG (inside allowed roots; not overwritten unless overwrite=true). Default: outputs/renders/snapshot_<run id>/snapshot.png. |
| `overwrite` | boolean |  | `false` |  |  |

Examples:

```json
{}
{"camera": "Camera", "resolution": 1280}
{"view": "top", "projection": "orthographic"}
```

### `render.view`

Render one auto-framed review image (clay/material/wireframe/uv_checker/normals/backface) from a named or custom view.

* Mutates scene: **no**
* Side effects: writes one PNG into a new unique folder (or to 'path'); scene is not modified (temporary scene is created and deleted)
* Units: meters, radians
* Limitations: Renders copies of evaluated meshes (modifiers applied, instances/particles/volumes not included). Wireframe on very dense meshes (>~500k edges) is slow. Workbench fallback shows viewport colours instead of node materials. frame_min/frame_max frame a world-space box (detail crop); target aims at an object / local-space face normal / point. target face selection is by normal direction only (all faces within normal_tolerance), not by connectivity.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `objects` | array<string> |  |  | maxItems=`500`; items: minLength=`1`; maxLength=`128` | Objects to render. Default: the geometry of the ACTIVE ASSET (asset.create / asset.activate) when one is active, otherwise all geometry in the MESHFORGE collection. LOD / collision helper objects (mf_role) are left out of this default. |
| `include_auxiliary` | boolean |  | `false` |  | Default object list only: also render LOD objects (optimization.lod). Collision objects are hide_render; name them in 'objects' to see them. |
| `engine` | string |  | `"auto"` | one of `"auto"`, `"eevee"`, `"workbench"`, `"cycles"` | auto = EEVEE, falling back to Workbench then Cycles CPU (fallback reason reported). |
| `samples` | integer |  | `16` | minimum=`1`; maximum=`256` |  |
| `background` | array<number> |  | `[0.86, 0.87, 0.89]` | minItems=`3`; maxItems=`3`; items: minimum=`0`; maximum=`1` | Display-space RGB behind the object. |
| `wire_px` | number |  | `2.0` | minimum=`0.5`; maximum=`8` | Approximate wireframe line width in pixels. |
| `view` | string |  | `"three_quarter"` | one of `"back"`, `"bottom"`, `"front"`, `"left"`, `"right"`, `"side"`, `"three_quarter"`, `"three_quarter_rear"`, `"top"`, `"custom"` |  |
| `azimuth` | number |  |  |  | custom view: radians around +Z; 0 = front (camera at -Y), pi/2 = right. |
| `elevation` | number |  |  | minimum=`-1.5707963267948966`; maximum=`1.5707963267948966` | custom view: radians above the horizon. |
| `projection` | string |  | `"orthographic"` | one of `"orthographic"`, `"perspective"` |  |
| `lens` | number |  | `50` | minimum=`10`; maximum=`300` | Perspective focal length, mm. |
| `margin` | number |  | `1.12` | minimum=`1.0`; maximum=`3.0` | Framing margin factor. |
| `camera` | object |  |  | keys: `matrix_world`, `projection`, `ortho_scale`, `lens`, `sensor_width`, `clip_start`, `clip_end`, `pixel_world`, `distance`, `azimuth`, `elevation`, `aspect`, `view` | Exact camera from a previous render result ('camera'); overrides view/azimuth/elevation/projection so before/after renders share one camera. |
| `frame_min` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |
| `frame_max` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |
| `target` | object |  |  | keys: `object`, `normal`, `point`, `size`, `normal_tolerance`, `oblique` | Aim the camera: frame this object, or with 'normal' (local space) look at that face, or with 'point' (local space) frame a cube around it. Overrides frame_min/frame_max and, when a face is aimed at, view/azimuth/elevation. Ignored when 'camera' is given. |
| `shading` | string |  | `"clay"` | one of `"clay"`, `"material"`, `"wireframe"`, `"uv_checker"`, `"normals"`, `"backface"` | wireframe = real mesh edges (Wireframe modifier on a temp copy of the evaluated mesh) over clay; normals = camera-space shading normals; backface = culling off, front faces blue / back-facing (flipped) faces red (EEVEE or Cycles only). |
| `resolution` | integer |  | `768` | minimum=`64`; maximum=`2048` | Image width in pixels. |
| `aspect` | number |  | `1.0` | minimum=`0.25`; maximum=`4.0` | width / height. |
| `path` | string |  |  | maxLength=`400` | Explicit output PNG (inside allowed roots). An existing file is NOT overwritten unless overwrite=true. |
| `overwrite` | boolean |  | `false` |  | Allow replacing an existing file at 'path'. |
| `asset_dir` | string |  |  | maxLength=`400` | Without 'path' the image goes to a fresh folder <asset_dir>/renders/view_<run id>/ (never reused). |

Examples:

```json
{"view": "front", "shading": "wireframe", "resolution": 512}
{"view": "custom", "azimuth": 0.6, "elevation": 0.4, "projection": "perspective", "shading": "material"}
```

## Category: rigging

### `rig.armature_create`

Create an armature object from a list of bones (head/tail/parent/roll/connected/deform).

* Mutates scene: **yes**
* Side effects: creates an armature object in the MESHFORGE collection
* Units: meters, radians
* Limitations: Bone head/tail are armature-local. Bones shorter than 1e-5 m are rejected. The result lists each bone's rest-pose local axes in world space (x_axis, y_axis = bone direction, z_axis) and rotation_mode, so rig.limits axes can be chosen without probing. Creates a new armature only (no editing of existing armatures).
* Required params: `bones`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `name` | string |  | `"Armature"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `bones` | array<object> | yes |  | minItems=`1`; maxItems=`512`; items: keys: `name`, `head`, `tail`, `parent`, `roll`, `connected`, `deform` |  |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` | World location of the armature object. |
| `rotation_mode` | string |  | `"XYZ"` | one of `"XYZ"`, `"QUATERNION"` | Pose bone rotation mode (XYZ euler suits mechanical joints and limits). |

Examples:

```json
{"name": "ArmRig", "bones": [{"name": "base", "head": [0, 0, 0], "tail": [0, 0, 0.5]}, {"name": "upper", "head": [0, 0, 0.5], "tail": [0, 0, 1.2], "parent": "base", "connected": true}]}
```

### `rig.bind_auto`

Bind a mesh to an armature with automatic (bone heat) or envelope weights, then normalize.

* Mutates scene: **yes**
* Side effects: adds vertex groups, armature modifier, parents mesh to armature
* Units: meters, radians
* Limitations: Uses Blender's bone-heat solver (bpy.ops.object.parent_set); it fails on meshes with disconnected/non-manifold parts or bones outside the mesh — then the operation fails with code 'auto_weights_failed' and nothing is changed. Existing deform groups are replaced.
* Required params: `object`, `armature`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `armature` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `method` | string |  | `"auto"` | one of `"auto"`, `"envelope"` |  |
| `max_influences` | integer |  | `4` | minimum=`0`; maximum=`16` | Limit of bone influences per vertex after binding (0 = no limit). |

Examples:

```json
{"object": "Tube", "armature": "TubeRig"}
```

### `rig.bind_rigid`

Rigid (mechanical) binding: parent each part to a bone, or give each part 100% weight to one bone.

* Mutates scene: **yes**
* Side effects: re-parents parts / adds vertex groups and armature modifiers
* Units: meters, radians
* Limitations: World transforms of parts are preserved. join_as uses base meshes (modifiers are not applied) and does not fix normals of negatively scaled parts.
* Required params: `armature`, `parts`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `armature` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `parts` | array<object> | yes |  | minItems=`1`; items: keys: `object`, `bone` |  |
| `mode` | string |  | `"bone_parent"` | one of `"bone_parent"`, `"vertex_groups"` | bone_parent: object parented to the bone (no skinning). vertex_groups: armature modifier + one group with weight 1.0 per part. |
| `join_as` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | vertex_groups mode only: build one joined skinned mesh with this name from the parts (parts themselves are left untouched). |

Examples:

```json
{"armature": "ArmRig", "parts": [{"object": "Base", "bone": "base"}]}
```

### `rig.deformation_test`

Apply test poses; measure edge stretch, volume change and posed self-intersections vs rest, with locations of the worst edges and per-bone region summaries. The result is recorded for quality.validate.

* Mutates scene: **no**
* Side effects: none in the scene (pose is changed temporarily and restored); writes the deformation record file
* Units: meters, radians
* Limitations: Numeric test only (no render). Rest state = all pose bones at identity (constraints stay active). Volume is evaluated only for closed manifold meshes. Skinning cannot literally tear a mesh; 'tearing' flags edges stretched beyond tear_ratio. Per pose: 'locations' lists, for each FAILING metric (stretch / collapse / tearing / self_intersection), the worst edges or intersecting face pairs with posed world position, rest position, 'bone' (dominant vertex group of the vertices, 'a\|b' = the joint between two bones) and 'nearest_bone' (posed bone segment closest to the location); 'regions' summarises all edges grouped the same way. Edge / vertex / face indices are those of the evaluated mesh (= base mesh unless a modifier changes topology). Self-intersection: face pairs sharing a vertex are ignored, pairs already intersecting at rest do not count as new, skipped above 400k triangles (self_intersection_checked=false). Deep joint flexion normally produces some interpenetration: raise max_self_intersections deliberately, it is recorded. The record is written to outputs/<active asset>/deformation_<object>.json (object of the active asset) or outputs/qa/_deformation/<uuid>.json together with a fingerprint of mesh, weights and rig; quality.validate ingests it as the 'deformation' check while the fingerprint matches and re-runs the recorded poses when it does not.
* Required params: `object`, `poses`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `armature` | string |  |  | minLength=`1`; maxLength=`128` | Default: armature bound to the object. |
| `poses` | array<object> | yes |  | minItems=`1`; maxItems=`64`; items: keys: `name`, `bones` |  |
| `max_stretch` | number |  | `0.5` | exclusiveMinimum=`0` | Allowed max relative edge length change (\|L/L0 - 1\|). |
| `collapse_ratio` | number |  | `0.1` | exclusiveMinimum=`0` | Edges shorter than this fraction of rest length count as collapsed. |
| `tear_ratio` | number |  | `3.0` | exclusiveMinimum=`1` | Edges longer than this multiple of rest length count as torn. |
| `max_volume_change` | number |  | `0.2` | exclusiveMinimum=`0` | Allowed relative volume change (closed meshes only). |
| `max_self_intersections` | integer |  | `0` | minimum=`0` | Allowed number of intersecting face pairs that appear in a pose and are not present at rest. |
| `self_intersection` | boolean |  | `true` |  | BVH overlap test of the posed mesh against itself. |
| `max_locations` | integer |  | `8` | minimum=`0`; maximum=`64` | Worst N edges / intersecting face pairs listed per failing metric. |
| `max_regions` | integer |  | `12` | minimum=`0`; maximum=`256` | Region rows returned per pose (failing and most stretched first). |
| `record` | boolean |  | `true` |  | Store the result as the object's deformation record (see limitations). |

Examples:

```json
{"object": "Tube", "poses": [{"name": "bend", "bones": [{"bone": "b2", "rotation_euler": [1.2, 0, 0]}]}]}
```

### `rig.ik`

Add an IK constraint to a bone with a target (and optional pole) empty or existing object.

* Mutates scene: **yes**
* Side effects: adds an IK constraint; may create target/pole empties
* Units: meters, radians
* Limitations: Standard (iTaSC-free) Blender IK solver; reachability is not guaranteed — check 'distance_to_target' in the result. Replaces a previous MESH FORGE IK constraint on the bone.
* Required params: `armature`, `bone`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `armature` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `bone` | string | yes |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `chain_length` | integer |  | `2` | minimum=`0`; maximum=`255` | Number of bones in the chain (0 = up to the root). |
| `target` | array<number> |  |  | minItems=`3`; maxItems=`3` | World position; an empty is created there. |
| `target_object` | string |  |  | minLength=`1`; maxLength=`128` | Use this existing object as target instead. |
| `pole` | array<number> |  |  | minItems=`3`; maxItems=`3` | World position of a pole empty to create. |
| `pole_angle` | number |  | `0.0` |  |  |
| `iterations` | integer |  | `500` | minimum=`1`; maximum=`5000` |  |
| `use_tail` | boolean |  | `true` |  | Effector is the bone tail. |

Examples:

```json
{"armature": "ArmRig", "bone": "fore", "chain_length": 2, "target": [0.8, 0, 1.0]}
```

### `rig.inspect`

List an armature's bones: hierarchy, rest head/tail, world-space local axes, rotation mode, limits.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Limitations: Axes are the REST-pose bone axes in world space (y_axis = bone direction head->tail); the current pose is not applied. Limits are only the active local-space XYZ Limit Rotation constraints.
* Required params: `armature`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `armature` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |

Examples:

```json
{"armature": "ArmRig"}
```

### `rig.limits`

Set per-bone rotation limits (LIMIT_ROTATION constraint in local space + matching IK limits).

* Mutates scene: **yes**
* Side effects: adds/replaces constraints; sets pose bone IK limits
* Units: meters, radians
* Limitations: Limits are XYZ euler; bones in quaternion/axis-angle mode are switched to XYZ euler. IK limits are clamped to Blender's range (min in [-pi,0], max in [0,pi]); an axis with min=max=0 is locked for IK.
* Required params: `armature`, `limits`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `armature` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `limits` | array<object> | yes |  | minItems=`1`; items: keys: `bone`, `min`, `max` |  |

Examples:

```json
{"armature": "ArmRig", "limits": [{"bone": "upper", "min": [-1.57, 0, 0], "max": [1.57, 0, 0]}]}
```

### `rig.normalize_weights`

Normalize deform weights to sum 1 per vertex and limit the number of influences.

* Mutates scene: **yes**
* Side effects: modifies vertex group weights
* Units: meters, radians
* Limitations: Unweighted vertices stay unweighted (reported). Vertex-group lock flags are ignored.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `armature` | string |  |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `max_influences` | integer |  | `4` | minimum=`0`; maximum=`16` | Keep only the N largest influences (0 = keep all). |

Examples:

```json
{"object": "Tube", "max_influences": 4}
```

### `rig.pose`

Set pose bone rotations/locations; returns evaluated (constraint-clamped) bone transforms.

* Mutates scene: **yes**
* Side effects: changes the armature pose
* Units: meters, radians
* Limitations: rotation_euler is XYZ order; for bones in another rotation mode it is converted. Returned effective values come from the evaluated pose (after constraints such as limits and IK). On XYZ-euler bones with rotation limits (rig.limits) an out-of-range euler is clamped per axis to the limit before it is written (never wrapped by 2*pi); each bone reports requested / applied (evaluated with constraints) / clamped. 'clamped' only reflects rotation limits, not IK or other constraints (compare requested and applied for those).
* Required params: `armature`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `armature` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `bones` | array<object> |  | `[]` | items: keys: `bone`, `rotation_euler`, `rotation_quaternion`, `location` |  |
| `reset` | boolean |  | `false` |  | Reset every pose bone to rest before applying. |

Examples:

```json
{"armature": "ArmRig", "bones": [{"bone": "upper", "rotation_euler": [0.6, 0, 0]}]}
```

### `rig.weights_check`

Check skin weights: normalization error, unweighted vertices, >N influences, groups without bones.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Limitations: Only vertex groups named like deform bones count as skin weights (all groups if the mesh has no armature). Pure Python loop: slow above ~500k vertices.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `armature` | string |  |  | minLength=`1`; maxLength=`128` | Default: armature of the object's Armature modifier. |
| `max_influences` | integer |  | `4` | minimum=`1`; maximum=`16` |  |
| `tolerance` | number |  | `0.0001` | exclusiveMinimum=`0` |  |

Examples:

```json
{"object": "Tube"}
```

### `rig.weights_mirror`

Mirror skin weights across the object's local X=0 plane: copy one side to the other with left/right group names swapped (.L/.R, _L/_R, _l/_r ...) and symmetrize the centre line.

* Mutates scene: **yes**
* Side effects: modifies vertex group weights on the target side and the centre line
* Units: meters, radians
* Limitations: Nearest-vertex mapping on the base mesh in object space, axis X only (no topology mirror): the mesh must be geometrically symmetric within max_distance where it is mirrored. Group pairs by suffix .L/.R, _L/_R, .l/.r, _l/_r, Left/Right; groups without such a suffix are centre groups and are copied to themselves. A missing counterpart group is created when the armature has that deform bone, otherwise the operation fails (no_mirror_group). Centre vertices get the average of their own weights and their left/right-swapped weights.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `armature` | string |  |  | minLength=`1`; maxLength=`128` | Default: armature of the object's Armature modifier. |
| `source_side` | string |  | `"+x"` | one of `"+x"`, `"-x"` | Side (object-space X sign) whose weights are copied to the other side. |
| `max_distance` | number |  | `0.001` | exclusiveMinimum=`0` | Metres (object space). A target vertex is matched to the nearest source vertex of its mirrored position only within this distance; others are left unchanged and reported as unmatched. |
| `center_tolerance` | number |  | `1e-05` | minimum=`0` | \|x\| up to this value counts as the centre line. |
| `select` | object |  | `{"all": true}` | keys: `region`, `faces_by_normal`, `sharp_edges` | Restrict the vertices that are WRITTEN (target side and centre). Selector spec: {all:true} \| {index:[..]} \| {faces_by_normal:{direction,max_angle_deg,space}} \| {region:{min,max,space,mode}} \| {sharp_edges:{min_angle_deg}} \| {boundary:true} \| {attribute:name} \| {vertex_group:{name,min_weight}} \| {and:[..]} \| {or:[..]} \| {not:{..}}; optional 'domain' per leaf. Indices are not stable across topology changes. region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is selected when all its vertices are inside) or 'center' (its centre is inside); space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, min_angle_deg). |
| `normalize` | boolean |  | `true` |  | Re-normalize the edited vertices over all deform groups (sum 1). |
| `max_influences` | integer |  | `4` | minimum=`0`; maximum=`16` | Keep only the N largest influences on edited vertices (0 = no limit). |

Examples:

```json
{"object": "Body", "source_side": "+x"}
```

### `rig.weights_set`

Paint by region: set / add / subtract the weight of one vertex group on the vertices picked by a geometry selector (constant value or linear gradient between two points), then normalize.

* Mutates scene: **yes**
* Side effects: modifies vertex group weights of the selected vertices
* Units: meters, radians
* Limitations: Base mesh only (modifiers not evaluated), Object Mode. With normalize=true the painted value of 'group' is kept and the OTHER deform groups of each edited vertex are scaled to fill 1 - value; a vertex with no other influence gets weight 1 (or stays unweighted for value 0). Vertex-group lock flags are ignored. Selector regions are rest-pose coordinates.
* Required params: `object`, `group`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `armature` | string |  |  | minLength=`1`; maxLength=`128` | Default: armature of the object's Armature modifier. |
| `group` | string | yes |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Vertex group (deform bone name). Created when it names a deform bone of the bound armature and does not exist yet. |
| `select` | object |  | `{"all": true}` | keys: `region`, `faces_by_normal`, `sharp_edges` | Vertices to edit (geometry selector, vertex domain). Selector spec: {all:true} \| {index:[..]} \| {faces_by_normal:{direction,max_angle_deg,space}} \| {region:{min,max,space,mode}} \| {sharp_edges:{min_angle_deg}} \| {boundary:true} \| {attribute:name} \| {vertex_group:{name,min_weight}} \| {and:[..]} \| {or:[..]} \| {not:{..}}; optional 'domain' per leaf. Indices are not stable across topology changes. region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is selected when all its vertices are inside) or 'center' (its centre is inside); space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, min_angle_deg). |
| `weight` | number |  |  | minimum=`0`; maximum=`1` | Constant value. Give exactly one of weight / gradient. |
| `gradient` | object |  |  | keys: `start`, `end`, `space`, `start_weight`, `end_weight`, `smooth` | Linear ramp instead of a constant: the value is start_weight at 'start', end_weight at 'end' (by projection of the vertex onto start->end, clamped outside). |
| `mode` | string |  | `"replace"` | one of `"replace"`, `"add"`, `"subtract"` |  |
| `normalize` | boolean |  | `true` |  | Re-normalize the edited vertices over all deform groups (sum 1). |
| `max_influences` | integer |  | `4` | minimum=`0`; maximum=`16` | Keep only the N largest influences on edited vertices (0 = no limit). |

Examples:

```json
{"object": "Tube", "group": "b2", "weight": 1.0, "select": {"region": {"min": [-1, -1, 1.2], "max": [1, 1, 3]}}}
{"object": "Tube", "group": "b2", "select": {"region": {"min": [-1, -1, 0.7], "max": [1, 1, 1.3]}}, "gradient": {"start": [0, 0, 0.7], "end": [0, 0, 1.3], "start_weight": 0.0, "end_weight": 1.0}}
```

### `rig.weights_smooth`

Laplacian smoothing of skin weights along mesh edges for chosen vertex groups, optionally restricted to the vertices of a selector; normalizes afterwards.

* Mutates scene: **yes**
* Side effects: modifies vertex group weights of the selected vertices
* Units: meters, radians
* Limitations: Base mesh only, Object Mode. Neighbours = vertices sharing an edge (uniform weights, not cotangent); vertices outside the selector are read but never changed, so a region selector blends into its surroundings. Each iteration widens the transition by about one edge ring: use more iterations on dense meshes. Weights do not cross between disconnected mesh islands. Smoothing only some groups changes the others through the final normalization.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `armature` | string |  |  | minLength=`1`; maxLength=`128` | Default: armature of the object's Armature modifier. |
| `groups` | array<string> |  |  | minItems=`1`; maxItems=`512`; items: minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Vertex groups to smooth. Default: all deform groups. |
| `select` | object |  | `{"all": true}` | keys: `region`, `faces_by_normal`, `sharp_edges` | Vertices to edit (geometry selector, vertex domain). Selector spec: {all:true} \| {index:[..]} \| {faces_by_normal:{direction,max_angle_deg,space}} \| {region:{min,max,space,mode}} \| {sharp_edges:{min_angle_deg}} \| {boundary:true} \| {attribute:name} \| {vertex_group:{name,min_weight}} \| {and:[..]} \| {or:[..]} \| {not:{..}}; optional 'domain' per leaf. Indices are not stable across topology changes. region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is selected when all its vertices are inside) or 'center' (its centre is inside); space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, min_angle_deg). |
| `iterations` | integer |  | `2` | minimum=`1`; maximum=`200` |  |
| `factor` | number |  | `0.5` | maximum=`1`; exclusiveMinimum=`0` | Blend towards the mean of the edge-connected neighbours per iteration. |
| `normalize` | boolean |  | `true` |  | Re-normalize the edited vertices over all deform groups (sum 1). |
| `max_influences` | integer |  | `4` | minimum=`0`; maximum=`16` | Keep only the N largest influences on edited vertices (0 = no limit). |

Examples:

```json
{"object": "Tube", "iterations": 4, "factor": 0.5}
{"object": "Tube", "groups": ["b1", "b2"], "iterations": 8, "select": {"region": {"min": [-1, -1, 0.6], "max": [1, 1, 1.4]}}}
```

### `rig.weights_transfer`

Transfer skin weights from a source mesh to a target mesh: each target vertex takes the weights interpolated on the nearest source face (e.g. body -> clothing shell, old mesh -> retopo).

* Mutates scene: **yes**
* Side effects: creates missing vertex groups on the target, replaces the weights of the selected vertices; bind=true may add an Armature modifier and parent the target
* Units: meters, radians
* Limitations: Base meshes in their rest shape, world space (modifiers and pose are not evaluated); own BVH nearest-surface lookup + barycentric interpolation on the source triangles, no Data Transfer modifier. Without 'groups' ALL deform weights of the edited target vertices are replaced; with 'groups' only those groups are replaced and the vertex's other deform groups are scaled to fill the remainder (a vertex with no other influence gets the transferred groups scaled up to sum 1). The nearest surface is purely geometric: where two source parts are close (fingers, inner thighs) weights can come from the wrong part - check with rig.deformation_test.
* Required params: `object`, `source`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Target mesh (managed). |
| `source` | string | yes |  | minLength=`1`; maxLength=`128` | Mesh to read weights from (not modified; may be unmanaged). |
| `groups` | array<string> |  |  | minItems=`1`; maxItems=`512`; items: minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Source groups to transfer. Default: all deform groups of the source. |
| `select` | object |  | `{"all": true}` | keys: `region`, `faces_by_normal`, `sharp_edges` | Vertices to edit (geometry selector, vertex domain). Selector spec: {all:true} \| {index:[..]} \| {faces_by_normal:{direction,max_angle_deg,space}} \| {region:{min,max,space,mode}} \| {sharp_edges:{min_angle_deg}} \| {boundary:true} \| {attribute:name} \| {vertex_group:{name,min_weight}} \| {and:[..]} \| {or:[..]} \| {not:{..}}; optional 'domain' per leaf. Indices are not stable across topology changes. region: axis-aligned box min/max (meters); mode 'all_verts' (default: an element is selected when all its vertices are inside) or 'center' (its centre is inside); space 'object' (default) or 'world'. Angles are in DEGREES (max_angle_deg, min_angle_deg). |
| `max_distance` | number |  |  | exclusiveMinimum=`0` | Metres (world). Target vertices farther from the source surface are left unchanged and reported. Default: no limit. |
| `bind` | boolean |  | `true` |  | When the target has no armature yet: add an Armature modifier for the source's armature and parent the target to it (world transform kept). |
| `normalize` | boolean |  | `true` |  | Re-normalize the edited vertices over all deform groups (sum 1). |
| `max_influences` | integer |  | `4` | minimum=`0`; maximum=`16` | Keep only the N largest influences on edited vertices (0 = no limit). |

Examples:

```json
{"object": "Jacket", "source": "Body"}
```

## Category: scene

### `scene.adopt`

Copy a user object into the MESHFORGE collection so it can be edited non-destructively.

* Mutates scene: **yes**
* Side effects: creates a copy inside MESHFORGE collection
* Units: meters, radians
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `hide_original` | boolean |  | `false` |  |  |

### `scene.delete`

Delete managed objects (never user objects outside MESHFORGE) together with the SOCKET_* empties parented to them, and/or whole managed sub-collections (e.g. an env.layout) with everything inside. Sub-collections left empty are removed too.

* Mutates scene: **yes**
* Side effects: deletes managed objects and their child SOCKET_* empties; removes the managed sub-collections this leaves empty
* Units: meters, radians
* Limitations: Give 'objects' and/or 'collections' (at least one). Only socket empties (custom prop mf_socket) directly parented to a deleted object are removed with it (reported as deleted_sockets); other children are kept and become unparented at their current world transform. Deleting an asset collection (MF_<asset>) by name removes its objects but does not delete the asset workspace folder.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `objects` | array<string> |  |  | minItems=`1`; maxItems=`500`; items: minLength=`1`; maxLength=`128` |  |
| `collections` | array<string> |  |  | minItems=`1`; maxItems=`50`; items: minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Sub-collections of MESHFORGE to delete with all their objects and child collections (not MESHFORGE itself). |
| `remove_empty_collections` | boolean |  | `true` |  | Remove managed sub-collections that held a deleted object and are now empty (no objects, no child collections). The MESHFORGE root and asset collections (MF_<asset>) are kept. |

Examples:

```json
{"objects": ["Crate"]}
{"collections": ["Plan"]}
```

### `scene.duplicate`

Duplicate a managed object: full copy (own data, default) or linked duplicate (shared data). The copy gets a new UUID and goes into the active asset's collection.

* Mutates scene: **yes**
* Side effects: creates a managed object in the active asset collection (or the MESHFORGE root)
* Units: meters
* Limitations: One object per call; children (sockets, snap empties) are not duplicated (scene.instance copies snap empties for linked instances). The copy keeps the source's parent, modifiers, custom properties and role tags. Materials and actions are always shared, also with linked=false (only the object data is copied). Objects without data (empties) are copied the same way for both modes.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Default: <source>_copy, <source>_copy_002, ... |
| `linked` | boolean |  | `false` |  | true = share the source's data (like Alt+D): geometry edits affect both. false = independent copy of the data (like Shift+D). |
| `offset` | array<number> |  |  | minItems=`3`; maxItems=`3` | World-space translation added to the copy (m). Default: none, the copy sits exactly on the source. |
| `collection` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Existing collection inside MESHFORGE to link the copy to. Default: active asset collection, else MESHFORGE. |

Examples:

```json
{"object": "Crate", "offset": [2, 0, 0]}
{"object": "Bolt", "linked": true, "name": "Bolt_B"}
```

### `scene.inspect`

List scene objects (default: MESHFORGE collection only) with UUID, revision, dims, tris; paged with offset/limit (objects sorted by name).

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Limitations: Paging is by name order at call time; objects created or deleted between pages shift the pages (compare scene_revision). metrics count ALL matching objects, not just the returned page.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `scope` | string |  | `"managed"` | one of `"managed"`, `"all"`, `"asset"` | asset = only the active asset's collection |
| `limit` | integer |  | `200` | minimum=`1`; maximum=`2000` | Page size. |
| `offset` | integer |  | `0` | minimum=`0` | Index of the first object of the page (use next_offset of the previous page). |
| `include_auxiliary` | boolean |  | `true` |  | false = leave out LOD / collision helper objects (mf_role), like the render and QA defaults. |
| `types` | array<string> |  |  | maxItems=`12`; items: one of `"MESH"`, `"EMPTY"`, `"LIGHT"`, `"CAMERA"`, `"CURVE"`, `"ARMATURE"` | Only objects of these types (default: every type). |

Examples:

```json
{"scope": "managed"}
{"scope": "asset", "offset": 200, "limit": 200, "include_auxiliary": false}
```

### `scene.inspect_object`

Detailed description of one object: transforms, bounds, modifiers, materials, custom props.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |

### `scene.instance`

Place linked-data instances of a managed object (e.g. a customised kit module): every instance shares the source's mesh data and has its own transform; custom properties (kit metadata, snap data), modifiers and material slots are carried over.

* Mutates scene: **yes**
* Side effects: creates managed objects that share the source object's data (and its snap empties)
* Units: meters, radians
* Limitations: Instances are unparented (placements are world transforms). Mesh data is SHARED: any geometry/UV edit of one instance changes all of them; per-instance mesh edits need scene.adopt-style copies instead. Kit instances keep the source's mf_env_* metadata (including mf_env_layout, so they count as modules of that layout) but not its mf_env_cell. SOCKET_* empties and other children are not duplicated. Runs in the operation transaction like every mutating op (rolled back on failure, restorable via checkpoints).
* Required params: `object`, `placements`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `placements` | array<object> | yes |  | minItems=`1`; maxItems=`2000`; items: keys: `location`, `rotation`, `scale`, `name` |  |
| `collection` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | Existing collection inside MESHFORGE to link the instances to. Default: the source's collection. |
| `snap_empties` | boolean |  | `true` |  | Also duplicate the source's child SNAP empties (mf_env_snap) under each instance as SNAP_<instance>_<snap>. |

Examples:

```json
{"object": "KIT_wall_custom", "placements": [{"location": [2, 0, 0]}, {"location": [4, 0, 0], "rotation": [0, 0, 1.570796]}]}
```

### `scene.measure`

Read-only measurements on any object (managed or user): distance between points/objects (origins, bounding boxes or closest surface points), bounding-box dimensions, surface area / volume, angle between three points.

* Mutates scene: **no**
* Side effects: none
* Units: meters, square meters, cubic meters, radians (+ degrees)
* Limitations: World space, evaluated geometry (modifiers applied, object scale included); an object in Edit Mode is measured as of its last synced state. bbox is the axis-aligned world box of the evaluated vertices, not the rotated local box (local 'dimensions' are reported separately). surface distance between two meshes is seeded from vertices (every k-th above 20000) and refined by alternating closest-point projection: exact for vertex-face and parallel-face cases, a tight upper bound otherwise; intersecting surfaces report 0. Volume is the signed mesh volume and only meaningful for closed manifold meshes ('closed' is reported). Angle/origin modes accept objects without geometry (empties, cameras, armatures).
* Required params: `mode`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `mode` | string | yes |  | one of `"distance"`, `"bbox"`, `"mesh"`, `"angle"` | distance: needs a, b. bbox: needs objects (world AABB per object and combined). mesh: needs objects (area, volume). angle: needs a, b, c (angle at b between b->a and b->c). |
| `a` | string \| array<number> |  |  |  | World-space point [x, y, z] in meters, or an object reference (name or mf UUID; any object, never modified). |
| `b` | string \| array<number> |  |  |  | World-space point [x, y, z] in meters, or an object reference (name or mf UUID; any object, never modified). |
| `c` | string \| array<number> |  |  |  | World-space point [x, y, z] in meters, or an object reference (name or mf UUID; any object, never modified). |
| `method` | string |  | `"origin"` | one of `"origin"`, `"bbox"`, `"surface"` | distance only. origin = object origins; bbox = closest points of the world axis-aligned bounding boxes (0 when they overlap); surface = closest points on the evaluated surfaces (BVH). |
| `objects` | array<string> |  |  | minItems=`1`; maxItems=`200`; items: minLength=`1`; maxLength=`128` | bbox / mesh: objects to measure (any object, never modified). |

Examples:

```json
{"mode": "distance", "a": "CubeA", "b": "CubeB", "method": "surface"}
{"mode": "distance", "a": [0, 0, 0], "b": "CubeB", "method": "bbox"}
{"mode": "bbox", "objects": ["CubeA", "CubeB"]}
{"mode": "mesh", "objects": ["CubeA"]}
{"mode": "angle", "a": [1, 0, 0], "b": [0, 0, 0], "c": [0, 1, 0]}
```

### `scene.rename`

Rename a managed object; its UUID stays the same. Fails instead of letting Blender add a '.001' suffix when the name is taken.

* Mutates scene: **yes**
* Side effects: renames a managed object (optionally its data)
* Units: meters, radians
* Limitations: References by the old NAME stop working (use the UUID). Child SOCKET_/SNAP_ empties and engine collision helpers named after the object are not renamed. Custom properties that store the old name (e.g. mf_instance_of on its instances) are not updated.
* Required params: `object`, `name`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `name` | string | yes |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` | New object name (unique among ALL objects of the file, max 63 bytes). |
| `rename_data` | boolean |  | `false` |  | Also rename the object's data (mesh/curve/armature...) to the same name. Skipped with a warning when the data is shared with other objects. |
| `expected_revision` | integer |  |  |  |  |

Examples:

```json
{"object": "Cube", "name": "Crate_A"}
```

### `scene.set_parent`

Parent a managed object to another managed object, or clear its parent (parent=null), optionally keeping its world transform.

* Mutates scene: **yes**
* Side effects: changes the parent of a managed object
* Units: meters, radians
* Limitations: Object parenting only (no bone / vertex parenting; use the rig.* operations for skinning). The parent must be managed and must not be the object itself or one of its descendants. With keep_transform=true and a non-uniformly scaled, rotated parent the object can end up sheared (same as in Blender).
* Required params: `object`, `parent`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `parent` | string/null | yes |  | minLength=`1`; maxLength=`128` | Managed object reference (UUID or name); null = clear the parent. |
| `keep_transform` | boolean |  | `true` |  | true = the object stays where it is in world space. false = its location/rotation/scale values are kept and re-interpreted in the new parent's space (no parent: world space), so it moves. |
| `expected_revision` | integer |  |  |  |  |

Examples:

```json
{"object": "Wheel", "parent": "Car"}
{"object": "Wheel", "parent": null, "keep_transform": false}
```

### `scene.set_role`

Tag managed objects as auxiliary helpers (role collision / lod: left out of default render, QA and navigation obstacle lists, like the helpers made by optimization.collision / optimization.lod) and/or declare meshes walkable for env.navigation_check. Use it for hand-made collision meshes and platforms.

* Mutates scene: **yes**
* Side effects: sets/clears the custom properties mf_role and mf_walkable (and display options) on managed objects
* Units: meters, radians
* Limitations: Give 'role' and/or 'walkable'. The role does not rename objects: engine collision naming (Godot '-convcolonly'/'-colonly', Unreal 'UCX_') is still what exporters and importers use. walkable needs MESH objects. An object cannot be auxiliary and walkable at once (auxiliary objects are not part of the navigation scene).
* Required params: `objects`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `objects` | array<string> | yes |  | minItems=`1`; maxItems=`2000`; items: minLength=`1`; maxLength=`128` |  |
| `role` | string |  |  | one of `"collision"`, `"lod"`, `"none"` | collision / lod = auxiliary helper (mf_role); none = clear the role (a normal asset object again). Omit to leave it unchanged. |
| `walkable` | boolean |  |  |  | true = upward-facing surfaces of the mesh are walkable in env.navigation_check (mf_walkable); false = clear. |
| `collision_for` | string |  |  | minLength=`1`; maxLength=`128` | role=collision: the render object this collision mesh belongs to (stored as mf_collision_for = its UUID). |
| `display` | boolean |  | `true` |  | role=collision: show as wireframe and hide from renders (like generated proxies); role=none: restore textured display and render visibility. |

Examples:

```json
{"objects": ["Console_col-convcolonly"], "role": "collision", "collision_for": "Console"}
{"objects": ["Platform", "Step_A"], "walkable": true}
```

### `scene.set_visibility`

Hide or show managed objects in the viewport and/or in renders.

* Mutates scene: **yes**
* Side effects: sets viewport / render visibility flags of managed objects
* Units: meters, radians
* Limitations: Give 'hide_viewport' and/or 'hide_render'. Does not change collection visibility or view layer exclusion: an object in a hidden/excluded collection stays invisible (reported as visible_in_view_layer=false). Children are not affected. MESH FORGE renders follow hide_render; QA and export still see hidden objects.
* Required params: `objects`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `objects` | array<string> | yes |  | minItems=`1`; maxItems=`2000`; items: minLength=`1`; maxLength=`128` |  |
| `hide_viewport` | boolean |  |  |  | true = disable in viewports (Object.hide_viewport, stored in the file, all view layers). false = enable AND clear the per-view-layer 'eye' hide so the object is really visible. |
| `hide_render` | boolean |  |  |  | true = leave the object out of renders (Object.hide_render). |

Examples:

```json
{"objects": ["Proxy"], "hide_render": true}
{"objects": ["A", "B"], "hide_viewport": false}
```

### `scene.transform`

Set location/rotation(radians, XYZ euler)/scale/parent of a managed object.

* Mutates scene: **yes**
* Side effects: modifies object transform
* Units: meters, radians
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `location` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |
| `rotation` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |
| `scale` | array<number> |  |  | minItems=`3`; maxItems=`3` |  |
| `parent` | string/null |  |  |  |  |
| `expected_revision` | integer |  |  |  |  |

## Category: surfaces

### `surface.curve`

Create a managed curve object (POLY, BEZIER with smooth handles, or NURBS) from points; usable as a sweep path.

* Mutates scene: **yes**
* Side effects: creates curve object
* Units: meters, radians
* Limitations: Bezier handles are set to Catmull-Rom tangents (aligned); NURBS uses order min(4, n) with endpoint clamping, so it approximates rather than interpolates interior points.
* Required params: `points`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `points` | array<array<number>> | yes |  | minItems=`2`; maxItems=`20000`; items: minItems=`3`; maxItems=`3` |  |
| `type` | string |  | `"POLY"` | one of `"POLY"`, `"BEZIER"`, `"NURBS"` |  |
| `cyclic` | boolean |  | `false` |  |  |
| `resolution` | integer |  | `12` | minimum=`1`; maximum=`64` |  |
| `name` | string |  | `"Curve"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |

Examples:

```json
{"points": [[0, 0, 0], [1, 0, 0.5], [2, 1, 0.5]], "type": "BEZIER"}
```

### `surface.curve_to_mesh`

Convert a curve object to a tube mesh: round bevel (bevel_depth = radius) or any profile, swept with rotation-minimizing frames and capped.

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Uses MESH FORGE's own sweep (first spline only); the curve's own bevel/taper/tilt settings are ignored. The curve object is left untouched.
* Required params: `curve`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `curve` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `bevel_depth` | number |  |  | exclusiveMinimum=`0` | tube radius (round bevel) |
| `bevel_resolution` | integer |  | `12` | minimum=`3`; maximum=`128` | points around the round bevel |
| `profile` | object |  |  | keys: `type`, `width`, `height`, `radius`, `segments`, `chamfer`, `rx`, `ry`, `sides`, `exponent`, `flange`, `web`, `thickness`, `points`, `count`, `resample` | custom cross-section instead of bevel_depth |
| `twist` | number |  | `0.0` |  |  |
| `caps` | string |  | `"ngon"` | one of `"none"`, `"ngon"`, `"fan"`, `"grid"` | end caps: ngon, fan (center vertex) or grid (Coons quad patch, even point count). |
| `name` | string |  | `"CurveMesh"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `sharp_angle` | number |  | `0.523599` | minimum=`0`; maximum=`3.141592653589793` | smooth shading with edges sharper than this angle marked sharp (radians). |

Examples:

```json
{"curve": "Curve", "bevel_depth": 0.01, "bevel_resolution": 12}
```

### `surface.loft`

Loft through sections (profile spec or explicit points + transform) with matched rings, twist-minimizing start alignment, optional shape-preserving smoothing, caps or closed loop.

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Rings are matched by index after arc-length resampling; very different section shapes may shear. Smoothing interpolates matched points (not a NURBS skin). The monotone interpolation is per world axis (not rotation invariant) and only C1; tangents flatten at sections that are local extremes. No self-intersection test. Capped/closed results must be manifold or the operation fails.
* Required params: `sections`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `sections` | array<object> | yes |  | minItems=`2`; maxItems=`512`; items: keys: `profile`, `points`, `position`, `rotation`, `scale` |  |
| `count` | integer |  |  | minimum=`3`; maximum=`2048` | points per ring (default: largest section point count) |
| `resample` | string |  | `"corners"` | one of `"corners"`, `"uniform"` | corners: keep original vertices and subdivide edges; uniform: pure arc length. |
| `align` | boolean |  | `true` |  | rotate ring start points to minimize twist between sections |
| `caps` | string |  | `"ngon"` | one of `"none"`, `"ngon"`, `"fan"`, `"grid"` | end caps: ngon, fan (center vertex) or grid (Coons quad patch, even point count). |
| `closed` | boolean |  | `false` |  | connect last section back to the first (no caps) |
| `subdivisions` | integer |  | `0` | minimum=`0`; maximum=`64` | interpolated rings inserted between sections (see interpolation) |
| `interpolation` | string |  | `"monotone"` | one of `"monotone"`, `"catmull_rom"` | How subdivision rings are interpolated. monotone (default): shape-preserving monotone cubic (Fritsch-Carlson PCHIP per coordinate, mean chord-length parameter per span) - never leaves the bounds of the two neighbouring sections, collinear sections give flat sides, equal consecutive sections give an exactly straight wall. catmull_rom: rounder uniform Catmull-Rom that OVERSHOOTS (bulges past the sections, bows flat sides). |
| `name` | string |  | `"Loft"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `sharp_angle` | number |  | `0.523599` | minimum=`0`; maximum=`3.141592653589793` | smooth shading with edges sharper than this angle marked sharp (radians). |

Examples:

```json
{"sections": [{"profile": {"type": "rect", "width": 1, "height": 1}}, {"profile": {"type": "circle", "radius": 0.4}, "position": [0, 0, 1]}], "count": 32, "caps": "ngon"}
```

### `surface.patch`

Fill a boundary loop with a grid (Coons) patch, fan or n-gon: either a hole of an existing mesh or an explicit closed 3D point loop (new object).

* Mutates scene: **yes**
* Side effects: modifies mesh or creates object
* Units: meters, radians
* Limitations: Grid fill is a bilinearly blended Coons patch: interior follows the boundary only (no tangent continuity with neighbouring faces). Needs an even vertex count; fan otherwise.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string |  |  | minLength=`1`; maxLength=`128` | mesh with an open boundary loop to fill |
| `loop_index` | integer |  | `0` | minimum=`0` | which boundary loop (sorted by vertex count, largest first) |
| `points` | array<array<number>> |  |  | minItems=`3`; maxItems=`20000`; items: minItems=`3`; maxItems=`3` | closed loop of 3D points (creates a new object) |
| `mode` | string |  | `"auto"` | one of `"auto"`, `"grid"`, `"fan"`, `"ngon"` | auto = grid when the loop has an even count >= 4, else fan |
| `span` | integer |  |  | minimum=`1` | grid: points along the first side |
| `offset` | integer |  |  | minimum=`0` | grid: loop index of the first corner (default: sharpest 4 corners) |
| `name` | string |  | `"Patch"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |

Examples:

```json
{"object": "Body", "mode": "grid"}
```

### `surface.profile`

Evaluate a named 2D profile (rect, rounded_rect, chamfered_rect, circle, ellipse, polygon, superellipse, i_beam, t_beam, l_beam, c_channel, custom) into a closed CCW point list.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Limitations: Profiles are centered on their bounding box. 'corners' resampling keeps original vertices (curved profiles get chord subdivisions); circle/ellipse/superellipse use 'count' analytically.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `type` | string |  | `"circle"` | one of `"rect"`, `"rounded_rect"`, `"chamfered_rect"`, `"circle"`, `"ellipse"`, `"polygon"`, `"superellipse"`, `"i_beam"`, `"t_beam"`, `"l_beam"`, `"c_channel"`, `"custom"` |  |
| `width` | number |  |  | exclusiveMinimum=`0` | X size (rect-like and beam profiles). |
| `height` | number |  |  | exclusiveMinimum=`0` | Y size (rect-like and beam profiles). |
| `radius` | number |  |  | minimum=`0` | circle/polygon radius, or corner radius of rounded_rect. |
| `segments` | integer |  |  | minimum=`1`; maximum=`512` | circle/ellipse/superellipse point count, or segments per corner of rounded_rect. |
| `chamfer` | number |  |  | exclusiveMinimum=`0` | chamfered_rect corner cut length. |
| `rx` | number |  |  | exclusiveMinimum=`0` | ellipse/superellipse X semi-axis. |
| `ry` | number |  |  | exclusiveMinimum=`0` | ellipse/superellipse Y semi-axis. |
| `sides` | integer |  |  | minimum=`3`; maximum=`256` | polygon side count. |
| `exponent` | number |  |  | minimum=`0.2`; maximum=`50` | superellipse exponent (2 = ellipse, >2 squarer, <2 pinched). |
| `flange` | number |  |  | exclusiveMinimum=`0` | beam flange thickness. |
| `web` | number |  |  | exclusiveMinimum=`0` | beam web thickness. |
| `thickness` | number |  |  | exclusiveMinimum=`0` | L-profile leg thickness. |
| `points` | array<array<number>> |  |  | minItems=`3`; maxItems=`4096`; items: minItems=`2`; maxItems=`2` | custom closed polyline [[x,y],...] (any winding; made CCW). |
| `count` | integer |  |  | minimum=`3`; maximum=`2048` | resample the closed profile to exactly this many points. |
| `resample` | string |  | `"corners"` | one of `"corners"`, `"uniform"` | corners: keep original vertices and subdivide edges; uniform: pure arc length. |

Examples:

```json
{"type": "rounded_rect", "width": 0.2, "height": 0.1, "radius": 0.02, "segments": 6, "count": 64}
{"type": "i_beam", "width": 0.1, "height": 0.2, "flange": 0.012, "web": 0.008}
```

### `surface.revolve`

Revolve a (radius, height) profile around an axis; full turns weld the seam, on-axis points become poles, partial turns can be capped.

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Volume of an N-segment revolve is smaller than the analytic solid by sin(2pi/N)/(2pi/N). Open profiles that do not start and end on the axis give an open sheet (oriented away from the axis on average). Partial-turn caps are n-gons of the profile.
* Required params: `profile`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `profile` | array<array<number>> | yes |  | minItems=`2`; maxItems=`4096`; items: minItems=`2`; maxItems=`2` | [[radius, height], ...] with radius >= 0 |
| `closed_profile` | boolean |  | `false` |  | connect last profile point to the first |
| `axis` | string |  | `"Z"` | one of `"X"`, `"Y"`, `"Z"` |  |
| `angle` | number |  | `6.283185307179586` | maximum=`6.2831854`; exclusiveMinimum=`0` |  |
| `segments` | integer |  | `32` | minimum=`3`; maximum=`1024` |  |
| `caps` | boolean |  | `true` |  | cap the two ends of a partial turn |
| `location` | array<number> |  | `[0, 0, 0]` | minItems=`3`; maxItems=`3` |  |
| `name` | string |  | `"Revolve"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `sharp_angle` | number |  | `0.523599` | minimum=`0`; maximum=`3.141592653589793` | smooth shading with edges sharper than this angle marked sharp (radians). |

Examples:

```json
{"profile": [[1, 0], [2, 0], [2, 1], [1, 1]], "closed_profile": true, "segments": 64}
```

### `surface.sweep`

Sweep a profile along a polyline or curve object using rotation-minimizing (parallel transport) frames, with twist, scale along the path, caps and closed-path support.

* Mutates scene: **yes**
* Side effects: creates object
* Units: meters, radians
* Limitations: Profile X maps to the frame normal, Y to the binormal. Tight bends with radius smaller than the profile self-intersect (not detected). Curve tilt/radius are ignored. Miter stretch is capped at 3x. Exact 180-degree path reversals are degenerate.
* Required params: `profile`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `profile` | object | yes |  | keys: `type`, `width`, `height`, `radius`, `segments`, `chamfer`, `rx`, `ry`, `sides`, `exponent`, `flange`, `web`, `thickness`, `points`, `count`, `resample` |  |
| `path` | array<array<number>> |  |  | minItems=`2`; maxItems=`20000`; items: minItems=`3`; maxItems=`3` | polyline points (world space); alternative to 'curve' |
| `curve` | string |  |  | minLength=`1`; maxLength=`128` | curve object whose first spline is the path |
| `closed` | boolean |  | `false` |  | closed path (curve: taken from spline) |
| `smooth` | integer |  | `0` | minimum=`0`; maximum=`32` | Catmull-Rom points inserted per path span (polyline paths) |
| `twist` | number |  | `0.0` |  | total extra twist along the path, radians |
| `scale` | array<number> |  | `[1.0]` | minItems=`1`; maxItems=`256`; items: exclusiveMinimum=`0` | profile scale keys spread evenly along arc length (linear interpolation) |
| `up` | array<number> |  |  | minItems=`3`; maxItems=`3` | reference up vector for the first frame (profile Y ~ up); default +Z |
| `miter` | boolean |  | `true` |  | stretch sections at bends so the cross-section stays constant |
| `caps` | string |  | `"ngon"` | one of `"none"`, `"ngon"`, `"fan"`, `"grid"` | end caps: ngon, fan (center vertex) or grid (Coons quad patch, even point count). |
| `return_frames` | boolean |  | `false` |  |  |
| `name` | string |  | `"Sweep"` | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `sharp_angle` | number |  | `0.523599` | minimum=`0`; maximum=`3.141592653589793` | smooth shading with edges sharper than this angle marked sharp (radians). |

Examples:

```json
{"profile": {"type": "circle", "radius": 0.02, "segments": 12}, "path": [[0, 0, 0], [0.5, 0, 0], [0.5, 0.5, 0.2]], "smooth": 6}
```

### `surface.thickness`

Shell a sheet mesh: consistent offset along vertex normals, boundaries closed with rim faces (open sheet -> closed solid).

* Mutates scene: **yes**
* Side effects: modifies mesh
* Units: meters, radians
* Limitations: No self-intersection handling when thickness exceeds local curvature radius. Inconsistent face winding is repaired first (reported as warning). Non-manifold edges are rejected. UVs/attributes of new faces are copied from their source faces; rim faces get none.
* Required params: `object`, `thickness`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `thickness` | number | yes |  | exclusiveMinimum=`0` |  |
| `direction` | string |  | `"outward"` | one of `"outward"`, `"inward"`, `"centered"` | side of the existing surface that receives the new skin |
| `even` | boolean |  | `true` |  | compensate offset at creases for even wall thickness (factor capped at 4) |

Examples:

```json
{"object": "Sheet", "thickness": 0.01, "direction": "inward"}
```

## Category: system

### `system.checkpoint_create`

Persistent checkpoint of the MESHFORGE collection.

* Mutates scene: **no**
* Side effects: writes a .blend snapshot to the user data directory
* Units: meters, radians
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `label` | string |  | `"checkpoint"` | pattern=`"[A-Za-z0-9_\\-]{1,40}"` |  |

### `system.checkpoint_restore`

Restore a checkpoint by id/label ({checkpoint: id}); without 'checkpoint' (or action=list) list the checkpoints.

* Mutates scene: **yes**
* Side effects: replaces MESHFORGE collection content
* Units: meters, radians
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `action` | string |  |  | one of `"list"`, `"restore"` | Default: 'restore' when 'checkpoint' is given, else 'list'. action=list with a checkpoint is rejected (ambiguous). |
| `checkpoint` | string |  |  | maxLength=`80` | Checkpoint id or label (from system.checkpoint_create / the list). |

Examples:

```json
{"checkpoint": "cp_id_or_label"}
{"action": "list"}
```

### `system.estimate`

Validate an operation request without running it and estimate its duration from past runs (rolling average of this session) plus whether it mutates the scene.

* Mutates scene: **no**
* Side effects: none
* Units: seconds
* Limitations: Time only (no credits/costs). The estimate is the mean of at most the last 20 successful runs of the same operation in this Blender session regardless of their parameters, so it is rough for operations whose cost depends on mesh size or resolution; expected_seconds is null until the operation has run once. Validation covers the schema only, not scene state (missing objects are found at execution).
* Required params: `operation`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `operation` | string | yes |  | minLength=`3`; maxLength=`80` | Operation name, e.g. 'render.view'. |
| `params` | object |  | `{}` |  | Parameters that would be passed to the operation (validated against its schema; defaults are filled in the reply). |

Examples:

```json
{"operation": "render.view", "params": {"view": "front", "resolution": 512}}
```

### `system.execute_python`

UNSAFE, opt-in, NOT a sandbox: run a Python script inside Blender (full bpy access) and return its `result` dict plus captured stdout/stderr. Disabled unless the user enabled 'Allow Python execution (unsafe)' in the add-on preferences or set MESHFORGE_ALLOW_PYTHON=1.

* Mutates scene: **yes**
* Side effects: arbitrary: whatever the script does (scene, files, preferences, network). Bumps the scene revision.
* Units: seconds
* Limitations: NOT a security sandbox: the script has the full rights of the Blender process. Rollback on failure/timeout covers only the MESHFORGE collection; objects outside it, files and other side effects are not undone. The timeout is cooperative (sys.settrace): it cannot interrupt a long C call (render, heavy operator, time.sleep) and a script catching BaseException can swallow it. Blocked for the duration (footgun guard, bypassable): sys.exit/quit/exit and bpy.ops.wm.quit_blender, bpy.ops.wm.read_factory_settings, bpy.ops.wm.read_factory_userpref, bpy.ops.wm.read_homefile, bpy.ops.wm.read_userpref, bpy.ops.wm.save_userpref. Non-JSON values in `result` are returned as repr strings (mathutils types as float lists); result is capped at ~1 MB. Only Python-level output is captured. Runs on the main thread: Blender is blocked meanwhile.
* Required params: `code`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `code` | string | yes |  | minLength=`1`; maxLength=`100000` | Python source. Pre-defined names: bpy, mathutils, bmesh and `result` (a dict the script fills; it is returned). |
| `timeout_s` | number |  | `30` | maximum=`300`; exclusiveMinimum=`0` | Cooperative deadline in seconds (checked between Python lines). |
| `capture_output` | boolean |  | `true` |  | Capture Python-level stdout/stderr and return them (64 KB each, then truncated). false = leave them on the console. |

Examples:

```json
{"code": "result['objects'] = [o.name for o in bpy.data.objects]"}
{"code": "import bmesh\nprint('hello')\nresult['v'] = mathutils.Vector((1, 2, 3)) * 2", "timeout_s": 10}
```

### `system.wait`

Cooperative wait (testing cancellation/timeouts). Checks cancellation every 50 ms.

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `seconds` | number |  | `1` | minimum=`0`; maximum=`30` |  |

## Category: topology

### `topology.inspect`

Measure mesh topology defects and statistics with PASS/FAIL verdicts

* Mutates scene: **no**
* Side effects: none (read-only)
* Units: meters (world space)
* Limitations: Self-intersection ignores face pairs that share a vertex (also through unwelded duplicates) and coplanar overlaps; above max_intersection_tris only a sampled subset is tested. Inverted-shell detection needs a closed, consistently wound shell; open shells are only counted. Indices refer to the base mesh (or the evaluated mesh when evaluated=true). Shading artifacts are not measured here - render to judge them.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string |  |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `objects` | array<string> |  |  | maxItems=`256`; items: minLength=`1`; maxLength=`128` | Several meshes; each gets its own report. |
| `evaluated` | boolean |  | `false` |  | Inspect the mesh with modifiers applied instead of the base mesh. |
| `merge_tolerance` | number |  |  | minimum=`0` | Absolute duplicate/zero-length tolerance in meters. Default: 1e-6 x bbox diagonal (scale-aware). |
| `max_samples` | integer |  | `20` | minimum=`0`; maximum=`1000` | Max element indices returned per defect type. |
| `self_intersection` | boolean |  | `true` |  |  |
| `max_intersection_tris` | integer |  | `100000` | minimum=`100` | Above this triangle count a seeded random subset is tested against the whole mesh and the result is flagged as sampled. |
| `aspect_threshold` | number |  | `20.0` | exclusiveMinimum=`1` | Faces with a normalized aspect ratio above this are listed. |
| `allow_open_boundaries` | boolean |  | `false` |  | Declare the mesh an open sheet: boundary edges do not fail the gate. |
| `allow_self_intersections` | boolean |  | `false` |  | Declare intersections as intended assembled overlaps; coincident vertices BETWEEN separate closed shells (duplicate_verts_between_shells) then do not fail duplicate_verts. |

Examples:

```json
{"object": "Body"}
{"objects": ["Body", "Lid"], "evaluated": true}
```

### `topology.remesh`

Voxel remesh, QuadriFlow quad remesh, or decimate (collapse / planar)

* Mutates scene: **yes**
* Side effects: replaces mesh data (or creates a new object with keep_original)
* Units: meters, radians
* Limitations: Voxel and QuadriFlow discard UVs, vertex groups, sharp/seam marks and material slots per face (first material kept by Blender where possible). Voxel remesh rounds features smaller than the voxel size and merges intersecting shells. QuadriFlow requires a manifold, consistently oriented input and its face count is approximate; it runs blocking. Only the remesh is baked: other modifiers on the object stay on the stack. With non-uniform object scale the voxel size is converted using the mean scale.
* Required params: `object`, `mode`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `mode` | enum | yes |  | one of `"voxel"`, `"quadriflow"`, `"decimate_collapse"`, `"decimate_planar"` |  |
| `voxel_size` | number |  | `0.05` | exclusiveMinimum=`0` | World-space voxel edge in meters (mode voxel). |
| `adaptivity` | number |  | `0.0` | minimum=`0`; maximum=`1` | Voxel mode: >0 reduces faces in flat areas (output gets triangles). |
| `target_faces` | integer |  | `2000` | minimum=`4`; maximum=`2000000` | QuadriFlow target quad count (approximate). |
| `preserve_sharp` | boolean |  | `false` |  |  |
| `preserve_boundary` | boolean |  | `false` |  |  |
| `ratio` | number |  | `0.5` | maximum=`1`; exclusiveMinimum=`0` | decimate_collapse: fraction of faces to keep. |
| `planar_angle` | number |  | `0.08726646259971647` | maximum=`3.141592653589793`; exclusiveMinimum=`0` | decimate_planar: dissolve angle limit in radians. |
| `keep_original` | boolean |  | `false` |  | Work on a copy and leave the source object untouched. |
| `output_name` | string |  |  | minLength=`1`; maxLength=`63`; pattern=`"[A-Za-z0-9_.\\- ]+"` |  |
| `measure_deviation` | boolean |  | `true` |  | Report surface deviation between the result and the input. |

Examples:

```json
{"object": "Sculpt", "mode": "voxel", "voxel_size": 0.02}
{"object": "Sculpt", "mode": "quadriflow", "target_faces": 3000}
{"object": "Scan", "mode": "decimate_collapse", "ratio": 0.25}
```

### `topology.repair`

Selective mesh repair with before/after metrics

* Mutates scene: **yes**
* Side effects: modifies mesh data of the object
* Units: meters (object local space)
* Limitations: Does not resolve self-intersections (reported in 'after' metrics; use topology.remesh voxel or booleans). fix_new_ngons only handles n-gons created by remove_degenerate in this call; a 5-gon at a T-junction becomes a quad + a triangle, not all quads. Hole filling creates an n-gon per hole without matching surrounding curvature and gives the new face no UVs. Open shells get consistent winding but the outward direction is Blender's heuristic. Merging can change UV seams at welded vertices only if their UVs differed. Custom split normals are not preserved.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `fix_nan` | boolean |  | `true` |  | Delete vertices with NaN/Inf coordinates together with their faces. |
| `merge_duplicates` | boolean |  | `true` |  | Weld vertices closer than merge_distance. Two different closed shells are never welded to each other (see merge_across_shells). |
| `merge_across_shells` | boolean |  | `false` |  | merge_duplicates also welds coincident vertices of separate CLOSED shells (touching solids). This usually creates non-manifold edges; they are counted in changes.non_manifold_edges_created_by_weld and warned about. |
| `remove_duplicate_faces` | boolean |  | `true` |  | Delete faces that use exactly the same vertices as an earlier face. |
| `remove_degenerate` | boolean |  | `true` |  | Dissolve zero-length edges and zero-area faces. |
| `delete_loose` | boolean |  | `true` |  | Delete edges without faces and vertices without edges. |
| `fill_holes` | boolean |  | `false` |  | Fill open boundary loops of at most fill_holes_max_edges edges. |
| `triangulate_nonplanar` | boolean |  | `false` |  | Triangulate faces with >= nonplanar_min_sides that are warped beyond planar_tolerance. |
| `recalc_normals` | boolean |  | `true` |  | Make winding consistent; closed shells are oriented outward (signed volume). |
| `fix_new_ngons` | string |  | `"quads"` | one of `"quads"`, `"triangulate"`, `"none"` | What to do with faces that remove_degenerate turned into n-gons (a dissolved sliver leaves its apex on a neighbour's edge): 'quads' = dissolve stray 2-edge vertices, triangulate the rest and re-join coplanar triangle pairs into quads; 'triangulate' = same without the re-join; 'none' = leave them. Faces that were n-gons before the repair are never touched. |
| `merge_distance` | number |  |  | minimum=`0` | Local-space distance; default 1e-6 x bbox diagonal. |
| `fill_holes_max_edges` | integer |  | `32` | minimum=`0` | Largest hole (in boundary edges) to fill; 0 = any size. |
| `nonplanar_min_sides` | integer |  | `5` | minimum=`4` |  |
| `planar_tolerance` | number |  |  | minimum=`0` | Max vertex distance from the face plane in local units; default 1e-4 x bbox diagonal. |

Examples:

```json
{"object": "Scan"}
{"object": "Scan", "fill_holes": true, "fill_holes_max_edges": 16}
```

### `topology.surface_deviation`

Distance statistics (mean/max/RMS, Hausdorff) between two mesh surfaces

* Mutates scene: **no**
* Side effects: none (read-only)
* Units: meters (world space)
* Limitations: Sampled, not exact: distances are measured from vertices, triangle centroids and random surface points of one mesh to the nearest surface point of the other, so the true Hausdorff distance can be slightly larger than reported. Unsigned distances.
* Required params: `a`, `b`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `a` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `b` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `evaluated` | boolean |  | `true` |  | Use meshes with modifiers applied. |
| `extra_samples` | integer |  | `2000` | minimum=`0`; maximum=`1000000` | Area-weighted random surface points added to vertices and triangle centroids (seeded). |
| `max_points` | integer |  | `200000` | minimum=`100` |  |

Examples:

```json
{"a": "Body_LOD0", "b": "Body_LOD2"}
```

## Category: uv

### `uv.analyze`

UV metrics: islands, bounds, overlap, stretch, texel density, padding

* Mutates scene: **no**
* Side effects: none (read-only)
* Units: pixels, px/m, degrees
* Limitations: Overlap and padding come from point-sampled rasterization of the 0-1 tile: overlaps smaller than a raster pixel can be missed, and padding is accurate to about +/-1 raster pixel (chessboard distance, conservative). UVs outside 0-1 are reported by the bounds check but not rasterized (no UDIM support). Islands joined only at a single UV vertex count as separate. Mirrored = island with negative UV winding; a declared mirrored overlap is only recognised between islands of opposite winding. Meshes above 400k triangles skip the raster checks (NOT_RUN). Texel density uses world-space area.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `uv_layer` | string |  |  | minLength=`1`; maxLength=`63` | Default: active layer. |
| `texture_size` | integer |  | `2048` | minimum=`16`; maximum=`16384` |  |
| `raster_resolution` | integer |  |  | minimum=`64`; maximum=`4096` | Overlap/padding raster size; default min(texture_size, 2048). |
| `density_tolerance` | number |  | `0.2` | maximum=`1`; exclusiveMinimum=`0` |  |
| `density_min_fraction` | number |  | `0.95` | minimum=`0`; maximum=`1` | Area fraction that must lie within the tolerance to pass. |
| `mirrored_overlap_declared` | boolean |  | `false` |  | Declare overlaps between a mirrored (flipped) island and a non-mirrored one as intentional. |
| `min_padding_px` | number |  |  | minimum=`0` | Gate for the smallest island gap; default 4 px at 2K, scaled. |
| `overlap_tolerance` | number |  | `0.001` | minimum=`0`; maximum=`1` | Allowed overlapping fraction of used pixels. |

Examples:

```json
{"object": "Body", "texture_size": 2048}
```

### `uv.auto`

One-shot UVs: auto seams -> unwrap -> straighten quad grids -> orient -> equal texel density -> shape-aware pack (one shared atlas for several objects), with before/after metrics, checker render and UV layout image

* Mutates scene: **yes**
* Side effects: rewrites seams (unless keep_seams) and the UV layer of every listed object; writes PNG files; selects all faces
* Units: pixels, px/m, degrees
* Limitations: Give 'object' or 'objects' (all islands of all listed objects are packed into ONE 0-1 tile at one common texel density). Sum of the limitations of uv.auto_seams, uv.unwrap, uv.straighten, uv.orient, uv.texel_normalize and uv.pack_pro. The checker render shows the render-active UV layer. Result quality must still be judged on the returned images - metrics alone do not show seam placement.
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string |  |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `objects` | array<string> |  |  | minItems=`1`; maxItems=`256`; items: minLength=`1`; maxLength=`128` | Several managed mesh objects handled as ONE atlas: all their islands share one 0-1 tile and one texel density (each object keeps its own mesh and UV layer). |
| `texture_size` | integer |  | `2048` | minimum=`16`; maximum=`16384` | Square texture size in pixels used to convert pixel margins / densities. |
| `sharp_angle_deg` | number |  | `60.0` | maximum=`180`; exclusiveMinimum=`0` | Edges whose face angle is >= this become seams (hard-surface breaks). |
| `max_stretch` | number |  | `0.25` | maximum=`8`; exclusiveMinimum=`0` | Island distortion limit of the trial unwrap: area-weighted mean of \|log2(UV/3D area ratio)\| + angle error/90deg. Islands above it are split. |
| `max_iterations` | integer |  | `6` | minimum=`0`; maximum=`20` | Upper bound of unwrap -> measure -> split rounds. |
| `max_islands` | integer |  | `256` | minimum=`1`; maximum=`100000` | Distortion splitting stops when this many islands exist. |
| `max_span` | number |  | `1.25` | maximum=`100`; exclusiveMinimum=`0` | Islands whose long side exceeds max_span * sqrt(total surface area) are cut across their waist (such an island caps the atlas fill at 1/max_span^2). |
| `visibility_weight` | number |  | `0.6` | minimum=`0`; maximum=`1` | How strongly cut paths prefer concave, bottom-facing (-Z) and back-facing (+Y) edges; 0 = shortest crease-following path. |
| `margin_px` | number |  | `8.0` | minimum=`0` | Minimum gap between islands in pixels at texture_size, chessboard metric (the gap to the tile border is half of it). |
| `rotations` | enum |  | `4` | one of `1`, `2`, `4`, `8` | Orientations tried per island: 1 = keep, 2 = 0/90, 4 = 0/90/180/270, 8 = those plus the four quarter turns of the minimal-bounding-box angle. |
| `restarts` | integer |  | `3` | minimum=`0`; maximum=`32` | Extra placement orders tried after the area-sorted one (by longest side, by perimeter, then seeded random perturbations); the best fill is kept. |
| `time_budget_s` | number |  | `20.0` | maximum=`600`; exclusiveMinimum=`0` | Upper bound for the search. If it is hit the best layout found so far is used (budget_exhausted=true; such a result is not reproducible). |
| `grid` | integer |  |  | minimum=`128`; maximum=`2048` | Working grid (cells per tile side). Default: 1024 up to 96 islands, 768 up to 256, else 512; the scale search runs on half of it. |
| `lock_overlapping` | boolean |  | `false` |  | Keep islands that overlap in the current layout (declared mirrored / stacked islands) together as one rigid group. |
| `keep_seams` | boolean |  | `false` |  | Use the mesh's existing seams instead of uv.auto_seams. |
| `unwrap_method` | enum |  | `"MINIMUM_STRETCH"` | one of `"ANGLE_BASED"`, `"CONFORMAL"`, `"MINIMUM_STRETCH"` |  |
| `straighten` | boolean |  | `true` |  |  |
| `straighten_max_stretch` | number |  | `0.4` | minimum=`0`; maximum=`8` | See uv.straighten max_stretch. |
| `orient` | boolean |  | `true` |  |  |
| `align_up` | boolean |  | `false` |  | See uv.orient. |
| `target_px_per_m` | number |  |  | exclusiveMinimum=`0` | Fixed texel density (px/m at texture_size): the packer's common island scale is capped so the atlas lands on this density instead of filling the tile - give every module of a kit the same value (and texture_size) so their separate atlases share one density (quality.validate combined texel_density). If the islands do not fit the tile at that density the largest fitting scale is used and a warning + target_reached=false are returned (raise texture_size or lower the target). |
| `uv_layer` | string |  |  | minLength=`1`; maxLength=`63` | UV layer to write; created if missing. Default: active or 'UVMap'. |
| `render` | boolean |  | `true` |  | Write a 512 px UV-checker render (render.view) next to the layout. |
| `layout_size` | integer |  | `1024` | minimum=`64`; maximum=`4096` |  |
| `asset_dir` | string |  |  | maxLength=`400` | Asset folder for the images (default: outputs/uv/<stamp>). |

Examples:

```json
{"object": "Body", "texture_size": 2048, "margin_px": 8}
{"objects": ["Body", "Screen", "Screws", "Buttons"], "texture_size": 2048, "margin_px": 8}
{"object": "Crate", "sharp_angle_deg": 40, "texture_size": 1024, "margin_px": 4}
```

### `uv.auto_seams`

Automatic seams: sharp edges + boundaries, topology cuts to discs, distortion-driven splits along low-visibility paths

* Mutates scene: **yes**
* Side effects: changes seam flags only (trial unwraps use a temporary UV layer that is removed; existing UV layers are untouched)
* Units: degrees
* Limitations: Heuristic and deterministic, not an optimiser: (1) sharp/boundary seams, (2) every chart is cut to a disc (loops connected, handles cut via tree-cotree, closed surfaces slit between far points), (3) up to max_iterations rounds split the islands whose trial unwrap exceeds max_stretch along the cheapest central path between their two farthest boundary points and cut islands longer than max_span across their waist. Visibility is a static estimate (concave / bottom / back facing, crease following) - no camera or occlusion test, no symmetry awareness, so organic characters still deserve a manual review of seam placement. Python graph search: ~1-3 s per 10k faces per round. Hidden faces are ignored. 'converged' means no island is left that the splitter may cut (islands below min_island_faces are never split, so final_worst_stretch can stay above max_stretch). Sharp-edge seams that do not separate two islands are dropped. Long strips are cut by max_span, which adds seams.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `sharp_angle_deg` | number |  | `60.0` | maximum=`180`; exclusiveMinimum=`0` | Edges whose face angle is >= this become seams (hard-surface breaks). |
| `max_stretch` | number |  | `0.25` | maximum=`8`; exclusiveMinimum=`0` | Island distortion limit of the trial unwrap: area-weighted mean of \|log2(UV/3D area ratio)\| + angle error/90deg. Islands above it are split. |
| `max_iterations` | integer |  | `6` | minimum=`0`; maximum=`20` | Upper bound of unwrap -> measure -> split rounds. |
| `max_islands` | integer |  | `256` | minimum=`1`; maximum=`100000` | Distortion splitting stops when this many islands exist. |
| `max_span` | number |  | `1.25` | maximum=`100`; exclusiveMinimum=`0` | Islands whose long side exceeds max_span * sqrt(total surface area) are cut across their waist (such an island caps the atlas fill at 1/max_span^2). |
| `visibility_weight` | number |  | `0.6` | minimum=`0`; maximum=`1` | How strongly cut paths prefer concave, bottom-facing (-Z) and back-facing (+Y) edges; 0 = shortest crease-following path. |
| `mark_boundary` | boolean |  | `true` |  |  |
| `clear_existing` | boolean |  | `true` |  | Start from no seams (false keeps the existing ones). |
| `min_island_faces` | integer |  | `4` | minimum=`1` | Islands with fewer faces are never split. |
| `unwrap_method` | enum |  | `"ANGLE_BASED"` | one of `"ANGLE_BASED"`, `"CONFORMAL"`, `"MINIMUM_STRETCH"` | Method of the trial unwraps. |

Examples:

```json
{"object": "Crate", "sharp_angle_deg": 40}
{"object": "Rock", "max_stretch": 0.2}
```

### `uv.checker_material`

Assign (or remove) a generated UV-grid checker material for UV inspection

* Mutates scene: **yes**
* Side effects: replaces the object's material slots with a checker material (original slot materials are remembered on the object and returned by restore=true)
* Units: pixels
* Limitations: Inspection aid only: shows stretching and seams in a render; it measures nothing. The checker image is generated (not saved to disk).
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `pattern` | enum |  | `"COLOR_GRID"` | one of `"UV_GRID"`, `"COLOR_GRID"` |  |
| `size` | integer |  | `1024` | minimum=`64`; maximum=`4096` |  |
| `uv_layer` | string |  |  | minLength=`1`; maxLength=`63` | UV layer to display; default: the render-active layer. |
| `restore` | boolean |  | `false` |  | Put back the materials that were replaced by the checker. |

Examples:

```json
{"object": "Body"}
{"object": "Body", "restore": true}
```

### `uv.cube_project`

Cube (box) projection UVs

* Mutates scene: **yes**
* Side effects: writes the UV layer; sets/clears mesh property mf_uv_tiling
* Units: object units
* Limitations: Opposite sides project onto the same UV area, so the result OVERLAPS by design (fine for tiling materials, not for baking or lightmaps): pass tiling=true to declare that, otherwise quality.validate fails uv_overlap. Neighbouring sides stay connected in UV space, so uv.pack cannot separate the overlap - use uv.unwrap or uv.smart_project for unique UVs. The tiling flag is per mesh (active UV layer); uv.unwrap, uv.smart_project, uv.pack, uv.pack_pro and uv.auto clear it.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `cube_size` | number |  | `1.0` | exclusiveMinimum=`0` | Size of the projection cube in object units. |
| `correct_aspect` | boolean |  | `true` |  |  |
| `clip_to_bounds` | boolean |  | `false` |  |  |
| `scale_to_bounds` | boolean |  | `false` |  |  |
| `tiling` | boolean |  | `false` |  | Declare the result as tiling / world-space UVs: sets custom property mf_uv_tiling on the mesh data, so quality.validate reports uv_overlap, uv_bounds and uv_padding as NOT_APPLICABLE for this mesh (texel density is still gated per object). false clears the flag. |
| `uv_layer` | string |  |  | minLength=`1`; maxLength=`63` | UV layer name; created if missing. Default: active layer (or new 'UVMap'). |

Examples:

```json
{"object": "Wall", "cube_size": 2.0, "tiling": true}
```

### `uv.layout_image`

Save a PNG of the UV layout (islands, edges, borders)

* Mutates scene: **no**
* Side effects: writes one PNG; the scene is not modified
* Units: pixels
* Limitations: Shows the 0-1 tile only (anything outside is clipped). Lines are 1 px, not anti-aliased. Island colours only tell islands apart.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `uv_layer` | string |  |  | minLength=`1`; maxLength=`63` | UV layer name. Default: active layer. |
| `size` | integer |  | `1024` | minimum=`64`; maximum=`4096` |  |
| `path` | string |  |  | maxLength=`400` | Output PNG (inside allowed roots; relative = under outputs). |
| `asset_dir` | string |  |  | maxLength=`400` |  |

Examples:

```json
{"object": "Body", "size": 1024}
```

### `uv.lightmap`

Create a second, non-overlapping UV layer for lightmaps

* Mutates scene: **yes**
* Side effects: adds/overwrites the named UV layer; the previously active and render UV layers stay active
* Units: pixels, radians
* Limitations: Islands come from Smart UV Project (many small charts on curved surfaces), then packed. Fails with an error if the result still overlaps. A mesh with no UV layer first gets an empty 'UVMap' so the lightmap is the second layer.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `name` | string |  | `"UVMap_Lightmap"` | minLength=`1`; maxLength=`63` |  |
| `texture_size` | integer |  | `1024` | minimum=`16`; maximum=`8192` | Lightmap resolution used to convert margin_px. |
| `margin_px` | number |  | `4.0` | minimum=`0` |  |
| `angle_limit` | number |  | `1.1519173063162575` | maximum=`1.5533430342749532`; exclusiveMinimum=`0` |  |

Examples:

```json
{"object": "Wall_A", "texture_size": 512}
```

### `uv.mark_seams`

Mark UV seams by sharp angle, boundary, sharp marks or edge list

* Mutates scene: **yes**
* Side effects: changes seam flags on mesh edges
* Units: degrees
* Limitations: Angle-based seams suit hard-surface shapes; smooth organic meshes need explicit edge lists (no automatic seam placement by visibility or distortion).
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `sharp_angle_deg` | number |  |  | maximum=`180`; exclusiveMinimum=`0` | Edges whose face angle is >= this become seams. |
| `boundary` | boolean |  | `false` |  | Mark open boundary edges. |
| `from_sharp_marks` | boolean |  | `false` |  | Mark edges flagged sharp (smooth=False). |
| `edges` | array<integer> |  |  | maxItems=`100000`; items: minimum=`0` | Explicit edge indices to mark. |
| `clear_existing` | boolean |  | `true` |  | Remove all existing seams first. With no other criterion this just clears seams. |

Examples:

```json
{"object": "Body", "sharp_angle_deg": 60}
{"object": "Cloth", "boundary": true}
```

### `uv.orient`

Rotate every UV island to its minimal-area bounding box (rotating calipers), optionally upright to the 3D up axis

* Mutates scene: **yes**
* Side effects: rotates islands about their bounding-box centres
* Units: degrees
* Limitations: Islands are rotated in place and may overlap neighbours afterwards - pack afterwards (uv.pack_pro). Minimal bounding box is not always the most readable orientation for organic islands.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `prefer` | enum |  | `"auto"` | one of `"auto"`, `"horizontal"`, `"vertical"` | auto = smallest rotation; horizontal/vertical = long side along U/V. |
| `align_up` | boolean |  | `false` |  | After the min-bbox rotation add quarter turns so that the 3D up axis points to +V in the island (skipped per island when the island has no dominant up direction, e.g. floors or full tubes). |
| `up_axis` | enum |  | `"Z"` | one of `"X"`, `"Y"`, `"Z"` | World axis used by align_up. |
| `uv_layer` | string |  |  | minLength=`1`; maxLength=`63` | UV layer name. Default: active layer. |

Examples:

```json
{"object": "Body"}
{"object": "Wall", "align_up": true}
```

### `uv.pack`

Pack UV islands into 0-1 with padding given in pixels

* Mutates scene: **yes**
* Side effects: moves/rotates/scales islands of the UV layer
* Units: pixels
* Limitations: Uses Blender 4.5 uv.pack_islands (margin_method FRACTION = exact margin, which makes the CONVEX/CONCAVE shape methods very slow; default AABB wastes space around non-rectangular islands). The achieved gap is measured by rasterization and reported; it is approximate to about one pixel. Hidden faces are not packed. Non-square textures are not supported.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `texture_size` | integer |  | `2048` | minimum=`16`; maximum=`16384` |  |
| `margin_px` | number |  | `8.0` | minimum=`0` | Requested minimum gap between islands in pixels at texture_size (distance to the tile border is half of it). |
| `rotate` | boolean |  | `true` |  |  |
| `rotate_method` | enum |  | `"CARDINAL"` | one of `"ANY"`, `"CARDINAL"`, `"AXIS_ALIGNED"`, `"AXIS_ALIGNED_X"`, `"AXIS_ALIGNED_Y"` |  |
| `shape_method` | enum |  | `"AABB"` | one of `"AABB"`, `"CONVEX"`, `"CONCAVE"` | AABB packs bounding boxes (fast). CONVEX/CONCAVE pack tighter but took 3-40 s for six quads in tests with exact margins. |
| `scale` | boolean |  | `true` |  | Scale islands to fill the tile. |
| `merge_overlap` | boolean |  | `false` |  | Keep overlapping islands stacked (for declared mirrored UVs). |
| `uv_layer` | string |  |  | minLength=`1`; maxLength=`63` | UV layer name; created if missing. Default: active layer (or new 'UVMap'). |

Examples:

```json
{"object": "Body", "texture_size": 2048, "margin_px": 8}
```

### `uv.pack_pro`

Shape-aware UV packing (own raster/bitset packer): true island shapes, pixel margins, global scale search; several objects can share one atlas

* Mutates scene: **yes**
* Side effects: moves / rotates (multiples of 90 deg, or the min-bbox angle) / uniformly scales all islands of the UV layer(s) by ONE common factor
* Units: pixels
* Limitations: Give 'object' or 'objects'. Islands are rasterised on a working grid (512-1024 cells by default): every gap is guaranteed >= margin_px in the chessboard metric but is up to ~2 cells larger than requested, so the fill is slightly below a continuous optimum. Greedy bottom-left placement with a few orderings - not a global optimum. All islands get the same scale (relative texel density is preserved, not normalised - use uv.texel_normalize first, with the same 'objects' list for a shared atlas). With 'objects' every object uses its active UV layer unless uv_layer names a layer present on all of them; lock_overlapping only groups islands of the same object. Square tile only, no UDIM, no pinning; hidden faces are packed too. Runtime grows with islands x grid^2 (about 1-10 s for 30-300 islands). Fill and padding in the result are measured afterwards by the uv.analyze rasteriser (+/-1 raster pixel).
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string |  |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `objects` | array<string> |  |  | minItems=`1`; maxItems=`256`; items: minLength=`1`; maxLength=`128` | Several managed mesh objects handled as ONE atlas: all their islands share one 0-1 tile and one texel density (each object keeps its own mesh and UV layer). |
| `texture_size` | integer |  | `2048` | minimum=`16`; maximum=`16384` | Square texture size in pixels used to convert pixel margins / densities. |
| `margin_px` | number |  | `8.0` | minimum=`0` | Minimum gap between islands in pixels at texture_size, chessboard metric (the gap to the tile border is half of it). |
| `rotations` | enum |  | `4` | one of `1`, `2`, `4`, `8` | Orientations tried per island: 1 = keep, 2 = 0/90, 4 = 0/90/180/270, 8 = those plus the four quarter turns of the minimal-bounding-box angle. |
| `restarts` | integer |  | `3` | minimum=`0`; maximum=`32` | Extra placement orders tried after the area-sorted one (by longest side, by perimeter, then seeded random perturbations); the best fill is kept. |
| `time_budget_s` | number |  | `20.0` | maximum=`600`; exclusiveMinimum=`0` | Upper bound for the search. If it is hit the best layout found so far is used (budget_exhausted=true; such a result is not reproducible). |
| `grid` | integer |  |  | minimum=`128`; maximum=`2048` | Working grid (cells per tile side). Default: 1024 up to 96 islands, 768 up to 256, else 512; the scale search runs on half of it. |
| `lock_overlapping` | boolean |  | `false` |  | Keep islands that overlap in the current layout (declared mirrored / stacked islands) together as one rigid group. |
| `uv_layer` | string |  |  | minLength=`1`; maxLength=`63` | UV layer name. Default: active layer. |

Examples:

```json
{"object": "Body", "texture_size": 2048, "margin_px": 8}
{"objects": ["Body", "Screen", "Screws"], "texture_size": 2048, "margin_px": 8}
{"object": "Body", "texture_size": 1024, "margin_px": 4, "rotations": 8, "restarts": 8}
```

### `uv.smart_project`

Smart UV Project (angle-clustered planar islands)

* Mutates scene: **yes**
* Side effects: writes the UV layer
* Units: radians, UV units
* Limitations: Creates many islands and seams on curved surfaces; texel density is uniform only approximately. Hidden faces are skipped.
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `angle_limit` | number |  | `1.1519173063162575` | maximum=`1.5533430342749532`; exclusiveMinimum=`0` | Radians. |
| `island_margin` | number |  | `0.005` | minimum=`0`; maximum=`0.5` |  |
| `area_weight` | number |  | `0.0` | minimum=`0`; maximum=`1` |  |
| `correct_aspect` | boolean |  | `true` |  |  |
| `scale_to_bounds` | boolean |  | `false` |  |  |
| `uv_layer` | string |  |  | minLength=`1`; maxLength=`63` | UV layer name; created if missing. Default: active layer (or new 'UVMap'). |

Examples:

```json
{"object": "Crate"}
```

### `uv.straighten`

Rectify quad-grid UV islands to an axis-aligned grid with 3D-proportional spacing

* Mutates scene: **yes**
* Side effects: rewrites the UVs of every island that is a regular quad grid
* Units: UV units, degrees
* Limitations: Only islands made purely of quads whose UV connectivity is a regular grid (no poles inside the island, no wrap-around) are straightened; everything else is left untouched and listed with a reason. Column/row spacing is the average 3D edge length, so non-developable patches (torus, sphere bands) trade area distortion for straight lines - bounded by max_stretch. Island area and bounding-box centre are preserved; islands may overlap neighbours afterwards (pack afterwards).
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `max_stretch` | number |  | `0.4` | minimum=`0`; maximum=`8` | Skip an island if straightening would change a quad's relative area by more than this (\|log2\| of UV/3D area ratio; 0.4 = 32%). |
| `max_shear_deg` | number |  | `20.0` | minimum=`0`; maximum=`90` | Skip an island whose 3D quad corners deviate from 90 degrees by more than this on average (rectifying would shear it). |
| `faces` | array<integer> |  |  | maxItems=`100000`; items: minimum=`0` | Only islands containing one of these face indices (default: all). |
| `uv_layer` | string |  |  | minLength=`1`; maxLength=`63` | UV layer name. Default: active layer. |

Examples:

```json
{"object": "Pipe"}
{"object": "Belt", "max_stretch": 1.0}
```

### `uv.texel_normalize`

Scale every UV island (of one or several objects) to the same texel density

* Mutates scene: **yes**
* Side effects: scales islands about their bounding-box centres
* Units: px/m
* Limitations: Give 'object' or 'objects'. Equalises the density PER ISLAND (UV area / world-space 3D area, object scale included); stretch inside an island is not changed. Islands may overlap or leave 0-1 afterwards - pack afterwards (uv.pack_pro with the same objects keeps relative scale, so a target density is rescaled by the packer's global factor).
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string |  |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `objects` | array<string> |  |  | minItems=`1`; maxItems=`256`; items: minLength=`1`; maxLength=`128` | Several managed mesh objects handled as ONE atlas: all their islands share one 0-1 tile and one texel density (each object keeps its own mesh and UV layer). |
| `texture_size` | integer |  | `2048` | minimum=`16`; maximum=`16384` | Square texture size in pixels used to convert pixel margins / densities. |
| `target_px_per_m` | number |  |  | exclusiveMinimum=`0` | Target density in pixels per metre at texture_size. Default: the area-weighted average over all listed objects (total UV area kept). |
| `exceptions` | array<object> |  | `[]` | maxItems=`10000`; items: keys: `face`, `object`, `factor` | Documented density exceptions (e.g. a face plate at 2x, hidden undersides at 0.5x). 'object' = owner of the face (default: the first object). |
| `uv_layer` | string |  |  | minLength=`1`; maxLength=`63` | UV layer name. Default: active layer. |

Examples:

```json
{"object": "Body"}
{"objects": ["Body", "Screen", "Screws"], "texture_size": 2048}
{"object": "Head", "exceptions": [{"face": 12, "factor": 2.0}]}
```

### `uv.unwrap`

Unwrap along seams (angle based, conformal or minimum stretch)

* Mutates scene: **yes**
* Side effects: writes the UV layer; selects all faces; object stays in Object mode
* Units: UV units
* Limitations: A closed mesh without seams unwraps to a heavily distorted or collapsed island - mark seams first (uv.mark_seams or seams_sharp_angle_deg). Hidden faces are skipped. Uses bpy.ops.uv.unwrap in edit mode (works in background mode).
* Required params: `object`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `object` | string | yes |  | minLength=`1`; maxLength=`128` | Object reference: mf UUID or object name inside the MESH FORGE collection. |
| `method` | enum |  | `"ANGLE_BASED"` | one of `"ANGLE_BASED"`, `"CONFORMAL"`, `"MINIMUM_STRETCH"` |  |
| `seams_sharp_angle_deg` | number |  |  | maximum=`180`; exclusiveMinimum=`0` | If given, seams are first re-marked at edges with a face angle >= this (existing seams are kept). |
| `fill_holes` | boolean |  | `true` |  |  |
| `correct_aspect` | boolean |  | `true` |  |  |
| `margin` | number |  | `0.001` | minimum=`0`; maximum=`0.5` | Island margin used by Blender's built-in pack after unwrap (use uv.pack for pixel-accurate padding). |
| `uv_layer` | string |  |  | minLength=`1`; maxLength=`63` | UV layer name; created if missing. Default: active layer (or new 'UVMap'). |

Examples:

```json
{"object": "Body", "seams_sharp_angle_deg": 60}
```

## Category: workflow

### `asset.activate`

Set (or clear with asset=null) the active asset: new objects go to its collection MF_<asset>.

* Mutates scene: **yes**
* Side effects: sets scene active-asset property
* Units: meters, radians
* Required params: `asset`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `asset` | string/null | yes |  | pattern=`"[A-Za-z0-9_\\-]{1,60}"` |  |

### `asset.create`

Create an asset workspace folder (outputs/<asset>/) and record the brief and chosen profile.

* Mutates scene: **yes**
* Side effects: creates asset output folder with brief.json; makes the asset active so new objects go to collection MESHFORGE/MF_<asset>
* Units: meters, radians
* Required params: `asset`, `brief`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `asset` | string | yes |  | pattern=`"[A-Za-z0-9_\\-]{1,60}"` |  |
| `brief` | object | yes |  |  |  |
| `profile` | string |  | `"custom"` | one of `"small_prop"`, `"large_prop"`, `"hero_mech"`, `"stylized_character"`, `"environment_module"`, `"ps1"`, `"custom"` |  |
| `triangle_budget` | integer |  |  | minimum=`12`; maximum=`5000000` |  |
| `target_engine` | string |  | `"godot"` | one of `"godot"`, `"unreal"`, `"unity"`, `"generic"` |  |

### `asset.objects`

List objects of an asset collection (default: active asset), including objects in its sub-collections (env.layout / props / lights collections created while the asset is active).

* Mutates scene: **no**
* Side effects: none
* Units: meters, radians
* Required params: none

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `asset` | string |  |  | pattern=`"[A-Za-z0-9_\\-]{1,60}"` |  |

### `asset.save_file`

Save a text artifact (recipe.json, iteration_log.md, notes) into outputs/<asset>/.

* Mutates scene: **no**
* Side effects: writes a text file inside the asset workspace
* Units: meters, radians
* Limitations: Only .json/.md/.txt files, max 1 MB, inside the asset folder (no subfolders).
* Required params: `asset`, `filename`

| Param | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `asset` | string | yes |  | pattern=`"[A-Za-z0-9_\\-]{1,60}"` |  |
| `filename` | string | yes |  | pattern=`"[A-Za-z0-9_\\-][A-Za-z0-9_.\\-]{0,80}"` |  |
| `content` | string |  |  | maxLength=`1000000` |  |
| `json` | any |  |  |  | Alternative to content: any JSON value, written pretty-printed. |
| `overwrite` | boolean |  | `true` |  |  |
