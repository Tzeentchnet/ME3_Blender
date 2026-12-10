# Importer Architecture & Structures

This document describes the module organization, data structures, cross-package resolution, coordinate math, and Blender 5.2 scene-building pipeline of `ME3_Blender`.

---

## 1. Extension Entry Point & Registration

- **[`blender_manifest.toml`](../blender_manifest.toml)**: Declares extension ID `io_scene_me3` (version `1.0.0`, `type = "add-on"`, `blender_version_min = "5.0.0"`, `SPDX:GPL-3.0-or-later`).
- **[`__init__.py`](../__init__.py)**:
  - Defines `ME3AddonPreferences` with `me3_root` (`DIR_PATH`, default `""`).
  - Registers `_CLASSES` in order: `ME3AddonPreferences`, `ME3LevelListItem`, `ME3SubLevelItem`, `ME3AnimSequenceItem`, `ME3SceneProperties`, `ME3_UL_level_list`, `ME3_UL_sublevel_list`, `ME3_UL_anim_list`, `ME3_OT_scan_install`, `ME3_OT_import_selected_level`, `IMPORT_SCENE_OT_me3_level`, `IMPORT_SCENE_OT_me3_models`, `IMPORT_SCENE_OT_me3_animset`, `IMPORT_SCENE_OT_me3_cutscene`, `ME3_OT_list_anim_sequences`, `ME3_OT_select_anim_sequences`, `ME3_OT_import_anim_sequences`, `ME3_OT_select_sublevels`, `ME3_OT_list_sublevels`, `VIEW3D_PT_me3_importer`, `VIEW3D_PT_me3_animations`.
  - Attaches `bpy.types.Scene.me3_props` (`PointerProperty(type=ME3SceneProperties)`) and appends four entries (`Level`, `Models`, `Animations`, `Cutscene`) to `bpy.types.TOPBAR_MT_file_import`.

---

## 2. `me3_io` Layer (Parsing & Resolution)

All modules in `me3_io/` depend only on Python standard library and NumPy (`bpy`-free).

### 2.1 Core Data Structures

| Module | Dataclass / Class | Key Fields |
| --- | --- | --- |
| [`binary_reader.py`](../me3_io/binary_reader.py) | `FName` | `index: int`, `number: int`, `name: str` |
| [`binary_reader.py`](../me3_io/binary_reader.py) | `FBulkData` | `flags`, `element_count`, `size_on_disk`, `offset_in_file`, `data: Optional[bytes]` |
| [`package.py`](../me3_io/package.py) | `ImportEntry` | `uindex` (`< 0`), `class_package`, `class_name`, `outer_index`, `object_name`, `object_number` |
| [`package.py`](../me3_io/package.py) | `ExportEntry` | `uindex` (`> 0`), `class_index`, `super_index`, `outer_index`, `object_name`, `object_number`, `archetype_index`, `object_flags`, `serial_size`, `serial_offset`, `export_flags`, `package_flags`, `class_name` |
| [`package.py`](../me3_io/package.py) | `ME3Package` | `path`, `name`, `names`, `imports`, `exports`, `_buffer` (`buffer_size`), `_exports_by_class`, `_exports_by_path`, `_path_cache` |
| [`sfar.py`](../me3_io/sfar.py) | `SfarEntry` | `md5`, `block_size_idx`, `uncompressed_size`, `data_offset`, `path` |
| [`properties.py`](../me3_io/properties.py) | `PropertyItem` | `name`, `prop_type`, `value`, `array_index`, `struct_type`, `enum_type` |
| [`properties.py`](../me3_io/properties.py) | `PropertyCollection` | `items`, `by_name`, `binary_offset` |
| [`static_mesh.py`](../me3_io/static_mesh.py) | `MeshSection`, `StaticMeshData` | `sections` (`material_uid`, `first_index`, `num_triangles`, `material_index`); `positions`, `normals`, `tangents`, `uvs`, `colors`, `indices`, `lightmap_uv_index` |
| [`lightmap.py`](../me3_io/lightmap.py) | `LightMap`, `SmcLodData` | `kind` (0-6), `light_guids`, `textures` / `scales` / `biases`, `coordinate_scale` / `coordinate_bias`, raw vertex `samples`; `vertex_irradiance()` decodes vertex light-maps |
| [`skeletal_mesh.py`](../me3_io/skeletal_mesh.py) | `RefBone`, `SkelChunk`, `SkeletalMeshData` | `bones` (`name`, `parent_index`, `position`, `orientation`); `materials`, `positions`, `normals`, `tangents`, `uvs`, `bone_indices`, `bone_weights`, `indices`, `sections` |
| [`texture.py`](../me3_io/texture.py) | `TextureMip`, `Texture2DData` | `width`, `height`, `pixel_format`, `tfc_name`, `srgb`, `is_normal_map`, `rgba` (`float32 (H, W, 4)` bottom-up, `decode=True`), `dds` (DDS file bytes of the chosen mip, `as_dds=True`) |
| [`material.py`](../me3_io/material.py) | `TextureRef`, `MaterialData` | `blend_mode`, `two_sided`, `unlit`, `root_material`, `opacity_mask_clip`, `diffuse_tex`/`normal_tex`/`specular_tex`/`emissive_tex`/`opacity_tex`, `all_textures`, `vectors`, `scalars`, `static_switches`, `referenced_textures` |
| [`animation.py`](../me3_io/animation.py) | `BoneTrack`, `AnimSequenceData`, `AnimSetData`, `SequenceInfo`, `AnimSetInfo` | `track_bone_names`, `use_translation_bones`, `sequences` (`length`, `num_frames`, `rate_scale`, `tracks` of `pos_keys` and `rot_keys`). `list_anim_sets` returns `AnimSetInfo` (`name`, `uindex`, sequence headers) without decoding keys; `parse_anim_set(..., only=names)` decodes only the named sequences |
| [`level.py`](../me3_io/level.py) | `StaticMeshInstance`, `SkeletalMeshInstance`, `LightInstance`, `StreamingLevelRef`, `LevelData` | `package_name`, `streaming_levels`, `static_instances` (`local_to_world`, `material_overrides`, `override_vertex_colors`, `light_map` / `light_map_pkg`), `skeletal_instances` (`component_uid`, `parent_component_uid`, `actor_class`, `stage`, `actor_uid`, `component_local`: the component's transform relative to its actor, which cutscenes need to re-place the actor), `lights`, `skipped_characters`; `LightInstance.lightmap_guid`; `lighting_channels` on lights and on both instance types |
| [`matinee.py`](../me3_io/matinee.py) | `Cutscene`, `InterpGroup`, `InterpTrack`, `InterpCurve`, `AnimKey`, `CutKey`, `GroupBinding`, `CameraRig`, `CutsceneInfo` | `Cutscene`: `name` (the Kismet sequence holding the `InterpData`), `interp_uindex`, `seq_act_uindex`, `length`, `groups`, `director`, `cuts` (sorted), `camera_rigs()`, `actor_groups()` (groups with AnimControl keys and a bound actor or the player, camera booms left out). `InterpGroup`: `name`, `class_name`, `tracks`, `anim_sets`, `find_actor` (`m_nmSFXFindActor`), `binding` (`actors`, `tags`, `player` from the `SeqAct_Interp` variable link named after the group, following `SeqAct_SetObject` into variables left empty in the package), `anim_track`, `move_track`, `float_prop(name)`, `vector_prop(name)`. `InterpTrack`: `anim_keys`, `pos_curve` / `euler_curve` / `move_frame`, `property_name` + `float_curve` / `vector_curve`, `cuts`; `anim_at(t, seq_length)`. `euler_to_rotator` turns a Move track's Euler degrees into a fractional `FRotator`. `list_cutscenes` returns `CutsceneInfo` (`name`, `interp_uindex`, `length`, `groups`, `cameras`, `cuts`); `find_cutscene` picks one by name |

### 2.2 `AssetResolver` ([`me3_io/asset_resolver.py`](../me3_io/asset_resolver.py))

`AssetResolver(me3_root, max_cached_packages=48)` manages package discovery, caching, TFC streaming, and cross-package `ImportEntry` lookup:

1. **Installation Indexing (`_scan_installation`)**:
   - Accepts either the ME3 root folder (containing `BIOGame/`) or `BIOGame/` directly.
   - Indexes `.pcc` and `.tfc` files by lowercase stem in `CookedPCConsole/` (`("disk", full_path)`).
   - Walks `BIOGame/DLC/` (skipping directories starting with `"__"`) to index unpacked `.pcc`/`.tfc` files (overwriting base entries via direct assignment) and opens `.sfar` archives via `SfarArchive` (inserting `.pcc`/`.tfc` entries with `setdefault` as `("sfar", (sfar, internal_path))`).
   - `register_extra_dir(directory)` registers `.pcc` and `.tfc` files from the directory of any user-opened `.pcc` using `setdefault`.
2. **LRU Package Cache (`get_package`)**:
   - Maintains an `OrderedDict` capped at `max_cached_packages = 48`, evicting least-recently-used packages.
   - Level imports run inside `large_cache()`, which bounds the cache by decompressed size (1 GiB) instead of count, then trims it back to 48 packages afterwards. A level import touches each sub-level twice (once to index it for hint lookups, once to import it). With the count cap, `BioP_Nor` (116 packages, ~450 MiB) parsed every package twice.
   - `ME3Package` decompresses a package's zlib blocks on a shared thread pool (zlib releases the GIL) and memoises `get_full_object_path` (each path is its outer's path plus one name).
3. **Cross-Package Object Resolution (`resolve_object`)**:
   - Positive `uindex` resolves directly in the local `pkg`.
   - Negative `uindex` caches lookups by `(pkg.name.lower(), uindex, hints)`, where `hints` is the explicit `hint_packages` plus any set by an enclosing `hint_scope(...)`. It splits `pkg.get_full_object_path(uindex)` to obtain `root_pkg_name` and `sub_path`, then searches (skipping `pkg` itself):
     1. The real package `root_pkg_name`, if one exists.
     2. The hint packages, through a lazy index: hint packages are loaded and indexed one at a time (`object path -> package`, and `(name, class) -> packages`) until the object is found. Exact paths are matched against every package indexed in the session; name-only matches count only within the current hints.
     3. The shared packages `"Startup_INT", "Startup", "SFXGame", "Engine", "BioP_Global"`.
   - Level imports wrap everything in `hint_scope([BioP_*, *streaming sub-levels])`. For a single `BioA_*`/`BioD_*` level the `BioP_*` parent is found by name. This is what resolves "virtual" imports such as `BioT_Normandy_Int.Wall01_Diff`, which exist only as exports cooked into the level packages.
   - `collect_issues()` attaches an `IssueLog` (`me3_io/diagnostics.py`) to the resolver for the duration of an import; parsers and builders record failures there through `note_issue(...)`.
   - Within each real or shared candidate package, matching tries:
     1. Exact full dot-separated path (`find_export_by_path(full_path)`).
     2. Sub-path without the root package name (`find_export_by_path(sub_path)`).
     3. First export matching both `imp.class_name` and `obj_name`.
4. **Level Listing (`list_level_packages`)**:
   - Returns sorted `(biop_names, sublevel_names)` from `pcc_index`, excluding localization packages (`"_loc_"`), grouping `biop_*` as persistent levels and `bioa_*` / `biod_*` as sub-levels.

### 2.3 Character Attachment & Level Archetype Resolution

- **Character Attachment Hierarchy ([`resolve_skeletal_mesh_parents`](../me3_io/skeletal_mesh.py#L218))**:
  - Scans `SkeletalMeshComponent` exports in a package for `ParentAnimComponent` links and resolves each component's `SkeletalMesh` (walking up to 5 `archetype_index` hops if inherited).
  - Follows `ParentAnimComponent` chains (with cycle detection) to produce a `Dict[int, int]` mapping child `SkeletalMesh.uindex` -> parent body `SkeletalMesh.uindex` (e.g., Head and Headgear -> Body).
- **Level Parsing ([`parse_level`](../me3_io/level.py#L358))**:
  - Collects actors from `Level` binary actor lists plus explicit actor classes (`StaticMeshCollectionActor`, `StaticLightCollectionActor`, `StaticMeshActor`, `InterpActor`, `SkeletalMeshActor`, `SkeletalMeshActorMAT`).
  - Skips world/volume/camera/prefab actors (`BioWorldInfo`, `WorldInfo`, `BlockingVolume`, `TriggerVolume`, `WwiseEnvironmentVolume`, `CameraActor`, `PrefabInstance`) and hidden actors (`bHidden`, `bHiddenEd`, `bOnlyOwnerSee`) and components (`HiddenGame`) unless `include_hidden=True`. With it, their instances are kept with `hidden=True` (an actor's flag carries to all its components).
  - Discovers actor components from `StaticMeshComponent` / `SkeletalMeshComponent` properties, the `Components` array, and `outer_index` child indexing.
  - Resolves missing `StaticMesh`, `SkeletalMesh`, `Materials`, `Translation`, `Rotation`, `Scale`, `Scale3D`, and `HiddenGame` properties up to 4 levels along `archetype_index` (`_resolve_component_props_with_archetype`).
  - With `ignore_characters=True`, drops every mesh component of character actors before their materials are resolved, and counts them in `LevelData.skipped_characters`. An actor is a character if its class name contains `pawn` (`BioPawn`, `SFXPawn_*`), or if one of its SkeletalMeshes has a character rig: both a `head` and a `pelvis` bone (`skeletal_mesh.is_character_skeleton`, which reads only the RefSkeleton via `parse_skeletal_mesh_bone_names`). In Normandy this catches every `SFXStuntActor`/`BioPawn` character and its attached head, hair and headgear. Doors, vehicles, cloth, datapads, glasses and cinematic helpers have no such rig and are kept. Results are cached per mesh across sub-levels (`character_cache`).

---

## 3. `blender_import` Layer (Scene Builders)

### 3.1 Coordinate Conversions ([`blender_import/coords.py`](../blender_import/coords.py))

UE3 uses a **left-handed Z-up centimeter** coordinate system; Blender uses a **right-handed Z-up meter** coordinate system. Conversion applies scale `UE3_TO_BLENDER_SCALE = 0.01` and reflection across the Y axis $S = \operatorname{diag}(1, -1, 1)$:

| Quantity | Conversion | Function |
| --- | --- | --- |
| Positions / Vectors | $(0.01 x,\; -0.01 y,\; 0.01 z)$ | `ue3_positions_to_blender`, `ue3_vec_to_blender` |
| Normals | $(n_x,\; -n_y,\; n_z)$ | `ue3_normals_to_blender` |
| Triangle Indices | Preserved as `(i0, i1, i2)` (no swap; Y-reflection flips Direct3D CW into Blender CCW) | `ue3_indices_to_blender` |
| Quaternions | UE3 `(x, y, z, w)` -> Blender `(w, -x, y, -z)` normalized | `ue3_quat_to_blender` |
| 4x4 Transform Matrix | $S \, M_{\text{row}}^T \, S$ with translation column scaled by `0.01` | `ue3_matrix_to_blender` |
| Texture UVs | `(u, 1.0 - v)` | [`MeshBuilder._populate_mesh_geometry`](../blender_import/mesh_builder.py#L115-L120) |

### 3.2 `MeshBuilder` ([`blender_import/mesh_builder.py`](../blender_import/mesh_builder.py))

- **Static Meshes (`get_or_create_static_mesh`)**:
  - Caches `bpy.types.Mesh` datablocks in `_static_cache` keyed by `pkg.canonical_object_key(uindex)` (lower-cased object path + class; package-qualified only for objects not nested under a `Package` export). The copies of a shared asset cooked into many sub-levels are therefore built once. `MaterialBuilder` keys its image and material caches the same way.
  - Uses vectorized `foreach_set` for vertices, triangle loops and `material_index` per section. Faces are smooth by default (no `sharp_face` attribute).
  - Creates UV layers `UVMap`, `UVMap_1`, ..., corner `FLOAT_COLOR` attribute `"Color"` if vertex colors are present, runs `mesh.validate()` / `mesh.update()`, and sets custom split normals per vertex via `mesh.normals_split_custom_set_from_vertices` (the game stores one normal per vertex).
  - `apply_vertex_colors(mesh, colors)` writes per-instance `OverrideVertexColors` onto the `"Color"` corner attribute.
- **Skeletal Meshes & Unified Armatures (`build_skeletal_mesh`)**:
  - Builds a `bpy.types.Armature` from `RefSkeleton` bone local transforms (`Translation(ue3_vec) @ ue3_quat.to_matrix().to_4x4()`), computing bone tails toward averaged child heads (or local X-axis / `+0.04m` fallback) and aligning roll to the bone's local Z axis (`_compute_bone_tail_and_roll`).
  - Stores `"me3_bone_names"` and `"me3_ref_bones_json"` custom properties on the Armature object so animation retargeting always has the exact UE3 rest-pose transforms.
  - When `target_armature` is supplied (for attached head/hair/headgear parts), `_append_missing_bones_to_armature` adds any new bones in Edit Mode without altering existing bones, updates `"me3_ref_bones_json"`, and binds the child mesh to the shared Armature.
  - Edit Mode is entered through `_armature_edit_mode`, inside a throwaway scene holding only the armature (`context.temp_override(scene=..., view_layer=...)`). `bpy.ops` re-evaluates the context view layer around every operator call, and in the user's scene that rebuilds depsgraph relations for every object just imported: ~0.5 s per call at 12k objects, which made skeletal props 90% of a `BioP_Nor` import.
  - **Sockets (`add_sockets`, Models importer)**: each `SkeletalMeshSocket` becomes an `ARROWS` empty with `parent_type = "BONE"`. Its transform is the bone's game rest frame (rebuilt from `"me3_ref_bones_json"`, `_ref_bone_world_mats`, since Blender bone rolls and tails are chosen for display) times the socket's relative matrix. `matrix_parent_inverse` cancels the bone's Blender rest matrix plus the tail offset that bone parenting adds, so the empty follows the bone's motion. Empties carry `me3_socket` and `me3_bone`; a socket name the armature already has is skipped.
  - With `share_data=True` (level imports, for rigs nothing attaches to), repeated SkeletalMeshes reuse the first build's Armature and Mesh datablocks; only new objects are created. Vertex groups live on the mesh, so the shared skinning carries over. An attachment to a shared armature copies it first.
  - Assigns skinning weights via per-bone `vertex_groups`, with one `VertexGroup.add()` call per (bone, uint8 weight) pair (`_assign_vertex_weights`).

### 3.3 `MaterialBuilder` ([`blender_import/material_builder.py`](../blender_import/material_builder.py))

- **Image Caching (`get_or_create_image`)**:
  - Caches `bpy.types.Image` by `(canonical_object_key, force_non_color)`.
  - Calls `parse_texture2d(..., as_dds=True)` and packs the returned DDS bytes as the image's file (`img.pack(data=...)`, `source = "FILE"`, `filepath_raw = "//me3_textures/<name>.dds"`), then sets `colorspace_settings.name` to `"Non-Color"` (if `force_non_color` or `not tdata.srgb`) or `"sRGB"`, and `alpha_mode = "CHANNEL_PACKED"`: ME3 packs masks into alpha, and Blender's default would blacken colour wherever alpha is 0. DXT textures stay block-compressed in the `.blend`, and Blender decodes packed images lazily on first display, so importing never holds decoded pixels or encodes PNGs (see [file formats §3.3](file-formats.md)).
- **Texture Slot Classification ([`me3_io/material.py`](../me3_io/material.py#L42-L99))**:
  - `_classify_texture_slot` identifies packed/utility textures (`msk3`, `spec_stack`, `detail_spec`, `detail_msk`, `spec_rgb`, `spec_img` -> `"specular"`; `tint_map`, `stripe_map`, `ice_mask`, `falloff`, `cubemap`, etc. -> `"mask"`) before matching `"normal"`, `"emissive"`, `"opacity"`, `"specular"`, and `"diffuse"` tokens.
  - `_is_secondary_param` prevents `ice_`, `detail_`, `det_`, `overlay_`, or `snow_` parameters from overwriting primary diffuse/normal slots.
  - A texture whose own `Format` / `CompressionSettings` mark it as a normal map (`is_normal_map_format`: `PF_V8U8`, `PF_BC5`, `PF_ATI2`, `PF_NormalMap_HQ`, `TC_Normalmap*`) goes to the normal slot whatever its name, and the colour fallback skips it: Thessia's tree trunks use `DreamTree01_NormDreamTree01_Diff`, a V8U8 normal map named like a diffuse.
  - `TextureCube` entries of the compiled texture list go to `cube_textures` (by object name), never to a 2D slot.
  - `is_placeholder_texture` keeps the global stand-ins (`GBL_ARM_ALL_White`, `_Black`, `_Norm`, `_NormHQ`) out of every slot; they stay in `all_textures`.
- **Master Material Builders (`get_or_create_material`)**:
  `build_tag` adds `MATERIAL_GRAPH_VERSION` to the reuse keys of materials and meshes; bump it when a graph changes so imports into older files rebuild them. Volumetric materials are dispatched first, on `volumetric_kind(mdata)` (parameter layout, then master name); the result is stored as the `me3_volumetric` custom property (`shell`, `sheet` or `other`). Everything else dispatches on `mdata.root_material.lower()` to build a Principled BSDF node graph:

  | `root_material` | Builder Method | Key Behavior |
  | --- | --- | --- |
  | `me3_opaque_mm` | `_build_me3_opaque` | Base/detail UV tiling (`Base_Mat_Tile*`, `Det_Norm_Tile*`), `Diff_Tint_Switch`, detail normal overlay (`Detail_Norm`), specular routing (`Spec_Alpha_Switch`, `Spec_RBG_Switch` dot `Spec_RGB_Chooser`, `SpecIMG_Switch`), roughness map range from `Spec_Pwr`, `Emis_Switch`. |
  | `vertexblend_surface2ice_mm` | `_build_vertex_blend_ice` | Blends `Surface_Diff`/`Surface_Norm` with `Ice_Diff`/`Ice_Norm` using `(1 - VertexColor.R) * Ice_Mask` and per-layer UV tiling/tints. |
  | `placeable_mm` | `_build_placeable` | `Simple Diffuse` + tint, `NormalMap`, and `MSK3` channel split (`R` -> Specular IOR Level, `B` -> Roughness). |
  | `ld_hardsurfaces*` (`is_ld_hardsurfaces`: the name, or `Mat_Tint_White` with an `LD_Hardsurfaces_Sheet*` texture) | `_build_ld_hardsurfaces` | `LD_Hardsurfaces_Sheet01` is a packed mask: R greyscale surface, G picks `Mat_Tint_Black` (0) / `Mat_Tint_White` (1), B = 0 takes `Mat_Accent_Tint` (with `Mat_Tint_Specific_Switch`); `Mat_Tint_General` (with its switch); `Detail_Msk` tiled by `Detail_Tile` mixes in `Detail_Diff_Tint` (with `Detail_Diff_Switch`) and roughens grime; `Emis_Sheet` B * `Emissive_Base_Color` + R * `Emis_Hotspot_Color` (with `Emis_Switch`). The mapping is read from the sheets and instance values; the cooked master has only its parameter nodes. |
  | `framewindow_mat` (`is_frame_window`: or a `lightson` vector) | `_build_frame_window` | `Building_Face01`: R greyscale facade, G window mask (glossy, specular tinted by the hue of `ReflectionColor`), B * G * `lightson` emission. |
  | `smoke_card_static`, `smoke_card_new` (`is_smoke_card`) | `_build_smoke_card` | Translated from the masters' shared compiled pixel shader (see [file-formats](file-formats.md) 3.4), not guessed. Unlit plume: `env_smoke_trail` R/G read twice at `(1.8u - 0.4, v)` (the narrow core, x `sat(Thickness) * Thickness`) and twice at `uv` (the wide haze), blended by `Gradient_Clamped` (0 at the top of the card, 1 at its base), x `sat(2v)`, gives the alpha. Emission = `lerp(Color_1, Color_2, v)` x `lerp(Smoke_Fractal, Smoke_Tile.R, gradient)` x (`(1 - gradient)^10` + `sat(max(0.06, 3u - 1))`). Tiling from `Tile_U/V`; the panners are frozen at `Offset_Time` and height fog is left out (`BLENDED`). |
  | `water_cheap` (`is_cheap_water`: opaque, `Water_Norm` + `Water_Mask`, no diffuse; Thessia's water) | `_build_cheap_water` | Translated from the compiled shader. Normal = `Water_Norm` at UV x (50, 100) and x 250 averaged, blended with x (100, 300) by `Water_Mask.R` at x (25, 50). Base colour = F x (0.2 `Tint` + 20 `CubeMap(R).r`^1.1 `Sun`) with F = (1 - N·V)^3 and R the reflection vector; emission = base x (0.081, 0.027, 0.032); roughness for spec power 1500, specular tint `Sun`, IOR 1.33. The cube map is read through an Environment Texture (`get_or_create_cube_image`: the six faces resampled to an equirectangular image by `cube_to_equirect`, packed as an uncompressed DDS). Other levels' `Water_Cheap` is a pool master with `PoolBottom_Diff` and stays on the generic path. |
  | *(translucent, `water` in the master name: `is_water`)* | `_build_water` | The diffuse sheet packs ripple masks, not colour, so it is not used. Base colour = `Tint`, roughness 0.1, IOR 1.33, `Water_Norm` at strength 0.6, alpha = Fresnel mapped from `Tint.a` (face-on) to 1 (`BLENDED`). Distortion, `CubeBright` and `Sun` are not reproduced. |
  | *(no textures or parameters: `flat_material_kind`)* | `_build_flat` | Opaque/masked only. `emissive` (only `EmissiveColor` connected): black base, white emission. `glossy` (a cube-map parameter): near-black base, roughness 0.08. Connected inputs are read from the root material's input structs, which keep an `Expression` key when cooking zeroes it. |
  | `multiplayer_master_mat`, `mp_tnt_master_mat` | `_build_multiplayer_master` | `Diffuse_Stack_Map` tinted via `Tint_Map` RGB/Alpha masks (`Tint_Color01`, `Tint_Color02`, `SkinTone`), `Normal_Map`, and `Spec_Stack_Map` (`R` Specular, `G` Roughness, `A` Emissive mask). |
  | `snow_pile_01_mm`, `snow_pile_bg_01_mm` | `_build_snow_pile` | Separate diffuse/normal UV tiling (`Snow_Diff_Tile`, `Snow_Norm_TileX/Y`), `Diffuse_Tint`, fixed `0.65` roughness. |
  | *(volumetric `shell`: `Volumetric_MM`, `Volumetric_1SIDE_MM`, `Volumetric_MM1sided` and their Afterlife variants)* | `_build_volumetric_shell` | Emission-only `Color`; alpha = `Opacity` * `Density` * `\|N·V\|^Falloff`, times the `Multiply Texture` channel (UV x `TextureScaleX/Y`, eased by `TextureContrast`) and the `Falloff Mask` channel, each only when its static switch is on (`BLENDED`). Panning, `FadeNear`/`FadeFar` and depth-biased alpha are not reproduced. |
  | *(volumetric `sheet`: `fogsheet_mm`, `LAG_MM_Volumetric`)* | `_build_fogsheet` | Emission-only fog color with `FalloffTexture` dot `Falloff_Mixer (R G B)` (`FalloffTexture_Mixer`) * `MultiplyTexture1.R` * `0.15` alpha (`BLENDED`). |
  | *(others, by `character_family`)* | `_build_hair`, `_build_lash`, `_build_eye`, `_build_visor` | See below. The family is stored as the `me3_material_family` custom property. |
  | *(all others)* | `_build_generic_pbr` | Generic PBR graph using resolved `diffuse_tex`, `normal_tex`, `specular_tex`, `emissive_tex`, `opacity_tex` (for `BLEND_Masked` without one and without diffuse alpha: `opacity_mask_source`, the first `*mask*`/`*msk*`/`*opac*` texture, read in the channel recorded on the root's `OpacityMask` input (`MaskR` -> R), and only when one is recorded; that texture then stops feeding specular), tint vector heuristics, `Spec_Pwr`/`Phong_Spwr`, a `*Spwr*Stack` green channel as roughness, and skin transmission. |

- **Character families (`character_family`)**: cooked masters keep only their parameter nodes (links to the output pins are stripped), so character masters are recognised by name and parameter names, not by translating their graph:
  - `hair` (master name contains `hair`, or a `HAIR_Diff`/`Hair_Stack` texture): base colour = `HED_Hair_Colour_Vector`/`Hair_Color` x texture green x 2, alpha = texture alpha, `Highlight1Color`/`Aniso_Color_1` as specular tint, `DITHERED`, no backface culling.
  - `lash` (`lash` master, or `HED_Lash_Diff`): dark base colour (`HED_Lash_Diff_Vector`), alpha = texture red x `HED_Lash_Opac_Scalar`, `DITHERED`, two-sided.
  - `eye` (`EYE_Mask` texture and `EYE_Iris_Colour_Vector`): `EYE_Diff` with the iris (mask red) tinted by `2 x EYE_Iris_Colour_Vector`, `EYE_Iris_Norm` as the base normal, a glossy coat with `EYE_Lens_Norm` as the coat normal.
  - `visor` (`VSR_Colour_01` vector): `VSR_Colour_01` glass, alpha = `VSR_Opacity`, glossy coat, `BLENDED`.
- **Generic-path character rules**: skin transmission vectors (`TMIS_COLOR`, `HED_TClr_Vector`, `Tmission_Color`) are never used as a diffuse tint; they set a light subsurface term (weight `0.25 x TMis_Scalar`, radius from the colour, scale 1 cm). `emissive_texture_use` decides what the emissive texture does. A mask (param name contains `mask`, or the same texture as the spec map) emits from its alpha (red if the format has no alpha), remapped from 0.5-1 to 0-1, in the master's emissive colour or white. The exception is a texture named as a spec map (`*_Spec`) and reused under a non-mask name (`Emissive_Dup_Map` -> `CBT_AGS_Spec` on the Cerberus gunship): that emission went through stripped expressions, and its alpha marks large hull areas, not lights, so it emits nothing.
- **Generic-path colour fallback** (`fallback_colour_texture`): with no diffuse slot (and no `Texture_Name`), the colour is the first referenced texture that fills no other slot and whose name does not say normal map or distortion (`distort`, `distortion`, `refract`, `refraction`). Cooking strips the expressions, and a UV-warp texture is often listed first: the Thessia temple force shield (`Temple_ForceSheild`: `distort_06`, `water_caustic_01`) showed its distortion map before. The parser's single-texture fallback skips distortion textures as well.

- **Blend Modes (`_apply_blend_mode`)**:
  - `BLEND_Additive`: `Transparent BSDF` + `Emission` via `Add Shader`, `surface_render_method = "BLENDED"`.
  - `BLEND_Masked`: `Alpha > opacity_mask_clip` threshold, `surface_render_method = "DITHERED"`.
  - `BLEND_Translucent`, `BLEND_AlphaComposite`: alpha socket or volumetric/translucent fallback (`0.08` / `0.25`), `surface_render_method = "BLENDED"`.
  - `unlit`: routes base color into `Emission Color` (`Strength = 1.0`), removes any link into `Base Color` and sets it to black, `Roughness = 1.0` and `Specular IOR Level = 0`, so lamps and light-maps add nothing (`MLM_Unlit`). Every unlit material is tagged `me3_unlit`.
- **Texture addressing (`_add_tex_node`)**: each Image Texture follows its texture's `AddressX` / `AddressY`: `TA_Wrap` -> `REPEAT`, `TA_Clamp` -> `EXTEND`, `TA_Mirror` -> `MIRROR`. When only one axis clamps (`env_smoke_trail`: U clamps, V wraps), that UV coordinate is clamped before the lookup, because a Blender image has one extension mode for both axes.

### 3.4 `anim_builder` ([`blender_import/anim_builder.py`](../blender_import/anim_builder.py))

`build_action_on_armature` targets Blender 5.2's **Layered Action** API (`action.slots.new("OBJECT", arm_obj.name)` -> `action.layers.new("Base")` -> `layer.strips.new(type="KEYFRAME")` -> `strip.channelbag(slot, ensure=True)`):

1. Reconstructs UE3 rest-pose local (`ue_rest_mat`) and world (`ue_world_mats`) transforms in Blender space from `ref_bones` or `arm_obj["me3_ref_bones_json"]`.
2. Computes the per-bone EditBone-to-UE3 coordinate conversion matrix $D = M_{\text{UE world}}^{-1} \, M_{\text{bone local}}$.
3. Maps scene frames to source frames with `sequence_timing`: ME3 sequences are sampled at 30 fps (`SequenceLength == NumFrames / 30`), so scene frame `k` shows source frame `k * 30 * RateScale / scene_fps`, clamped to the last key. `apply_rate_scale=False` ignores `RateScale`; `fps` defaults to the scene frame rate.
4. For each `BoneTrack` matching a `PoseBone` (switching `rotation_mode = "QUATERNION"`):
   - Interpolates translation (linear) and rotation (shortest-path slerp) at each of those source positions, finding the bracketing keys with `bisect`.
   - Applies translation keys only when `use_translation_bones` is `None`, the bone is root (`index == 0`), or the bone is listed in `use_translation_bones`.
   - Conjugates non-root raw UE3 quaternions `(-x, -y, -z, w)` before `ue3_quat_to_blender` (matching ME3's conjugated `AnimSequence` storage relative to `RefSkeleton`).
   - Converts the animated local transform into a Blender `PoseBone` delta:
     $$M_{\text{pose}} = D^{-1} \, M_{\text{UE rest}}^{-1} \, M_{\text{anim local}} \, D$$
   - Enforces frame-to-frame quaternion hemisphere continuity (`pq.dot(prev_q) < 0 -> -pq`) and writes `.location` (3 F-Curves) and `.rotation_quaternion` (4 F-Curves) on whole scene frames via `keyframe_points.foreach_set("co", ...)`, with `LINEAR` interpolation.
5. Names the Action `<AnimSet>.<SequenceName>` (`action_name`), sets `use_fake_user` so Actions that are not assigned survive saving, sets its own frame range (`use_frame_range`), and stores `me3_anim_set`, `me3_sequence`, `me3_rate_scale` and `me3_sequence_length` custom properties.
6. Assigns `arm_obj.animation_data.action` and `action_slot`. The scene frame rate is never changed; `set_scene_range=True` sets the scene frame range to the Action's.

`push_action_to_nla` puts an Action on its own NLA track (named after the Action, muted by default) with a strip starting at the Action's first frame and bound to its slot.

### 3.5 `level_builder` ([`blender_import/level_builder.py`](../blender_import/level_builder.py))

- **Configuration & Stats**:
  - `LevelImportOptions`: `import_streaming_levels`, `include_design_levels`, `include_hidden`, `import_static_meshes`, `import_skeletal_meshes`, `import_lights`, `ignore_characters` (default `True`), `cinematic_stages` (`"IMPORT"`, `"HIDE"` (default) or `"SKIP"`), `import_materials`, `import_textures`, `max_texture_size` (default `1024`), `baked_lighting` (default `False`), `hide_volumetrics` (default `True`), `hide_lights` (default `False`), `mesh_names` (default `True`), `max_streaming_levels` (`0` = all).
  - `LevelImportStats`: `sublevels_loaded`, `unique_static_meshes`, `static_instances`, `lightmapped_instances`, `skeletal_instances`, `lights`, `lights_hidden`, `volumetrics_hidden`, `skipped_characters`, `missing_packages`.
- **Assembly Pipeline (`import_level_package`)**:
  1. Creates a root Collection named after the root package and shares one `MaterialBuilder` and `MeshBuilder` across the root level and all sub-levels.
  2. Iterates `root_lvl.streaming_levels` (optional cap `max_streaming_levels`), skipping already-visited packages, `"_loc_"` packages, `"bios_*"` packages, and `"biod_*"` packages when `include_design_levels=False`; records unresolved names in `stats.missing_packages`.
  3. Places each sub-level in its own child Collection and shifts world matrices by `StreamingLevelRef.offset` prior to `ue3_matrix_to_blender`.
  4. **Static Mesh Instancing**: Every instance uses the shared `bpy.types.Mesh`. The object is named after the mesh export (`mesh_names`) or the instance's actor/component name (`<name>_<uindex>`); the latter is always kept in the `me3_actor` custom property. Per-instance vertex data (`override_vertex_colors` when its length matches the mesh's vertex count, as UE3 requires, and vertex light-maps) goes through the import's `VertexDataStore` (see 3.7). Applies `material_overrides` with `slot.link = "OBJECT"`, then `LightMapBuilder.apply` (see 3.6).
  4b. **Hidden instances** (`include_hidden`): objects of instances flagged `hidden` go into a `<pkg>_Hidden` child collection, created on first use and excluded from the view layer (`exclude_from_view_layer`).
  4c. **Cinematic stages** (`cinematic_stages`): the parser flags skeletal instances of `BioStage` actors (`is_cinematic_stage`: class `BioStage`, or `BioStage` in the actor name) as `stage`, and `stage_component_uids` adds everything attached to one through `ParentAnimComponent`. With `HIDE` they go into an excluded `<pkg>_Stages` collection (ahead of `_Hidden`); with `SKIP` they are not built. Counted in `stages_hidden` / `stages_skipped` (stage rigs only, not their attachments).
  5. **Skeletal Mesh Instancing**: Topologically orders instances by `parent_component_uid` -> `component_uid` so parent body armatures are built first and child attachments share the parent `Armature` (skipping redundant `matrix_world` assignment on child armatures).
  6. **Lights**: Creates `<pkg>_Lights` child collections; maps `DIRECTIONAL` -> `SUN` (`energy = brightness * pi`, since Blender shades with `albedo / pi * strength` where UE3 uses `albedo * brightness`), `POINT` / `SPOT` (`energy = brightness * 100`), converts `outer_cone_deg * 2` to `spot_size` and `(1 - inner/outer)` to `spot_blend`, sets `use_custom_distance` / `cutoff_distance = radius * 0.01` (EEVEE only) and `shadow_soft_size` from `radius * 0.01 * 0.05`, stores `me3_brightness`, `me3_radius`, `me3_falloff_exponent` custom properties, and hides disabled lights in viewport/render.
  7. **Light linking** (`LightLinks`): every light and receiver mesh of the import is collected; after all sub-levels each light is excluded from the meshes it doesn't light in the game. A mesh is left out when its lighting channels don't overlap the light's, and (with `baked_lighting`) every light-mapped object is left out when the light's `LightmapGuid` appears in an imported light-map's `LightGuids` (the light gets `me3_baked`). Lights with the same channels and baked state share one `<root>_LightLink` collection (not linked to the scene, link state `EXCLUDE`, `me3_light_channels` / `me3_baked` on the collection). Counted in `stats.lights_linked`.
  - **Lighting channels** (`level.py`): the property reader keeps FName numbers (`PropertyItem.name_number`, `full_name`), so `Cinematic_1`..`_10`, `Unnamed_1`..`_6` and `Gameplay_1`..`_4` stay apart. A light's `LightingChannels` stores only the fields that differ from its template, so `light_lighting_channels` takes each field from the light, then its archetype chain, then `Engine.Default__LightComponent` (`BSP`, `Static`, `Dynamic`, `CompositeDynamic` on). Meshes (`primitive_lighting_channels`): until `bInitialized`, UE3 adds `Static` to meshes that don't move and `Dynamic` to movable ones (actor class contains `interp`, `kactor`, `mover`, `pawn`, `stunt`, `skeletal` or `stage`); skeletal props also take `CompositeDynamic` (their light environment). On Thessia (BioP_Cat002) 102 of the enabled lights are `CompositeDynamic`-only character lights.
  - The **ME3 Baked Light** group multiplies its Strength by `1 - Is Diffuse Ray` (node *No Diffuse Bounce*, added to older groups when they are reused), so light-map emission doesn't bounce onto other surfaces in Cycles or EEVEE ray tracing.
  8. **Viewport hiding**: `hide_volumetric_objects` (`hide_volumetrics`) and `hide_lights` (`hide_lights`: point and spot lights) call `Object.hide_set(True)` after assembly, so only the Outliner eye changes; render visibility is untouched.

### 3.6 `lightmap_builder` ([`blender_import/lightmap_builder.py`](../blender_import/lightmap_builder.py))

- `LightMapBuilder.apply(obj, inst, own_mesh)` replaces each material slot with a variant (`<material>_LM`, keyed in `me3_key` by base material, light-map mode, UV map and atlas images, so later imports reuse it). The variant links the Principled BSDF's Base Color source and an irradiance socket into the shared **ME3 Baked Light** group (`Emission(base * irradiance * Strength)`), and inserts an Add Shader after every link out of the BSDF. When the BSDF's Alpha is linked or below 1, the base colour is multiplied by that alpha first: the Add Shader sits outside the BSDF's transparency, so see-through parts would glow otherwise. Unlit materials (`me3_unlit`) keep their slot unchanged; the game lights them with nothing.
- **Vertex types (1, 3, 5)**: `vertex_irradiance` (flat normal) reaches the instance as the `me3_lightmap` `FLOAT_COLOR` point attribute through `VertexDataStore` (see 3.7), read by a Geometry Attribute node.
- **Texture types (2, 4, 6)**: an Image Texture per used atlas (`get_or_create_image`, sRGB), sampled at `UVMap_<LightMapCoordinateIndex> * me3_lm_uv_scale + me3_lm_uv_bias` (object attributes; V flipped as `v * sy + (1 - sy - by)`). Decoded as `texel * me3_lm_scaleN + me3_lm_biasN`. Type 2: `colour * dot(max components, 1/3)`. Type 4: colour only. Type 6: `max(1e-4, |colour|)`.
- Meshes record their light-map UV channel in the `me3_lightmap_uv` custom property (`MeshBuilder.get_or_create_static_mesh`).

### 3.7 `vertex_data` ([`blender_import/vertex_data.py`](../blender_import/vertex_data.py))

Per-instance vertex colours on shared meshes. A mesh copy per instance costs little in memory (Blender shares the unchanged arrays) but is written to the `.blend` in full, and reloaded copies no longer share anything.

- `VertexDataStore(name)` is created once per `import_level_package`. `add(obj, attr, rgba)` appends the instance's `(N, 4)` values to the slice list for `attr` and gives `obj` a `NODES` modifier named `ME3 <attr>` with inputs *Data* (the attribute's data object), *Offset* (where the slice starts) and *Attribute* (`attr`). `finish()` writes each attribute's slices into one point-only mesh (`<root>_VertexData_<attr>`, positions at the origin, a `FLOAT_COLOR` `POINT` attribute).
- The shared **ME3 Vertex Data** node group (`me3_key = me3_vertex_data_group_v1`) does `Store Named Attribute(POINT, Attribute) = Sample Index(Object Info(Data).Geometry, Named Attribute(Attribute), Index + Offset)`. It replaces a corner attribute of the same name, such as the mesh's own `Color`.
- Data objects are not linked to a scene; the modifiers are their users, so they are saved with the file and dropped with the last object that uses them.
- Blender 5.x sets modifier inputs through `modifier.properties.inputs.<identifier>.value`, not ID properties.
- `instance_vertex_colors(obj, attr)` reads an instance's slice back (tests and tools).
- `BioP_Nor` with Baked Lighting (10,434 light-mapped instances): 843 meshes instead of 7,765, import 13.5 s (was 14.9 s), saved file 91 MB (was 104 MB), opening it 2.0 s / 1.83 GB (was 2.4 s / 2.13 GB). The evaluated colours of all 6,924 affected objects equal the old per-copy attributes, and Cycles renders of `BioA_Nor_200` and `BioA_Nor_100Cabin` are pixel-identical.

---

### 3.8 `cutscene_builder` ([`blender_import/cutscene_builder.py`](../blender_import/cutscene_builder.py))

`build_cutscene_cameras(pkg, cs, resolver, scene=, frame_start=0, fit_scene_range=True, add_markers=True)` builds a parsed `Cutscene`'s cameras:

1. Creates a collection named after the cutscene (custom properties `me3_cutscene`, `me3_package`, `me3_length`, `me3_frame_start`) and samples every whole scene frame from `frame_start` to the cutscene's end (`t = (frame - frame_start) / scene_fps`; the scene frame rate is never changed).
2. For each `CameraRig` of kind `"anim"`, decodes the boom group's sequences from its `GroupAnimSets` (`_load_sequences`, the first AnimSet holding a name wins), then per frame takes the AnimControl key live at `t` (`InterpTrack.anim_at`), converts its position to a source frame (`source_frame`) and samples the `Root` bone (`_sample_positions` / `_sample_rotations` from `anim_builder`). The raw root quaternion goes through `ue3_quat_to_blender` unchanged: the bone looks down local -Z with -Y up in UE3 space, which the Y-flip turns into a Blender camera's -Z forward, +Y up. Rigs of kind `"move"` are counted in `skipped_cameras`.
3. Each camera (`sensor_fit = "HORIZONTAL"`, 36 mm sensor, clip 0.1-10000 m) gets two layered Actions keyed with `LINEAR` interpolation through `_bake`: the object's `location` / `rotation_quaternion` (hemisphere-continuous) and the camera data's `lens` (`fov_to_lens` of the rig's `FOVAngle` track; 90 degrees without one).
4. Each director cut becomes a timeline marker `<cutscene>.<group>` bound to the camera (`cut_frame`: the first frame at or after the cut, with the same `TIME_EPS` tolerance as `anim_at`, since key times are float32), so `frame_set` and renders switch `scene.camera`. The first cut's camera becomes `scene.camera`.
5. `fit_scene_range` sets the scene range to the cutscene. Returns `CutsceneImportStats` (`cameras`, `markers`, `frames`, `skipped_cameras`, `missing_sequences`, `collection`, `camera_objects`).

`build_cutscene_actors(pkg, cs, resolver, mesh_builder, collection=, scene=, frame_start=0, characters=True, props=True, player="MALE")` builds the actors of `cs.actor_groups()` into a `<cutscene>_Actors` child collection:

1. Parses the cutscene package as a level (`parse_level(..., include_hidden=True, ignore_characters=False)`) and maps its skeletal instances by `actor_uid`. A group drives the first of its bound actors found there; a later group bound to the same actor is listed in `alternates` (plot variants). Characters (stunt actor or pawn classes) and props are filtered by the `characters` / `props` options.
2. Player groups (`SeqVar_Player`) get the `PLAYER_STAND_INS` meshes for their gender (`HMF` prefix) when `player` matches, with the pawn mesh offset (`PAWN_MESH_OFFSET`, 88 units down). Other groups use the actor's skeletal components, ordered parents first (`order_skeletal_instances`, shared with `level_builder`), with the level's material overrides. `_build_parts` builds the body first and binds head, hair and headgear to its armature (`target_armature`). The armature carries `me3_group` (and `me3_stand_in`).
3. `_play_keys_on_nla` adds one NLA track named after the cutscene with one strip per AnimControl key. Each sequence is built once per armature with `build_action_on_armature(..., apply_rate_scale=False)`. The strip starts at the key's time (`_snap_frame`: whole frames within `TIME_EPS`, fractional starts via `frame_start_ui`), with `scale = 1 / AnimPlayRate`, the start/end offsets as its action range, `repeat` for looping keys, `use_reverse`, and is trimmed where the next key starts. The first strip is `HOLD` (its first pose shows before it starts), the rest `HOLD_FORWARD`.
4. `_key_actor_transform` keys the armature object with `component_local x actor`. The actor matrix comes from the group's Move track (`IMF_World` keys are world space; `IMF_RelativeToInitial` keys go on top of the actor's own placement), or from the actor's `Location` / `Rotation` without one, and is scaled by `DrawScale x DrawScale3D`, overridden by property tracks of those names. Tracks that only step get `CONSTANT` keys at their key times; smooth ones are baked per frame with `LINEAR` keys.

Returns `CutsceneActorStats` (`characters`, `props`, `stand_ins`, `alternates`, `skipped`, `missing`, `strips`, `armatures`).

## 4. `ui` Layer (Operators & View3D Panel)

### 4.1 Operators ([`ui/operators.py`](../ui/operators.py))

`get_me3_root` resolves the ME3 directory in order: `context.scene.me3_props.me3_root` -> `ME3AddonPreferences.me3_root` -> `detect_me3_root()` (standard Steam/Origin/EA App folders) -> `""`. Scan and sidebar import report an error when it is empty. Resolved `AssetResolver` instances are cached in `_RESOLVER_CACHE` by normalized path; `clear_resolver_cache()` empties it on unregister. `TEX_SIZE_ITEMS` provides `"512"`, `"1024"`, `"2048"`, and `"4096"`.

| `bl_idname` | Label | Behavior |
| --- | --- | --- |
| `me3.scan_install` | Scan ME3 Installation | Rebuilds `AssetResolver` for `me3_root` and populates `scene.me3_props.level_items` with `BioP`, `BioA`, and `BioD` entries. |
| `me3.import_selected_level` | Import Selected Level | Imports the active item from `level_items` using `scene.me3_props` toggles via `import_level_package`. |
| `import_scene.me3_level` | Import Mass Effect 3 Level (.pcc) | File-browser importer (`ImportHelper`) calling `import_level_package` on a chosen `.pcc`. |
| `import_scene.me3_models` | Import Mass Effect 3 Models (.pcc) | Imports `StaticMesh` and `SkeletalMesh` exports into `<pkg>_Models` (with `name_filter` and `link_attachments` topological parent-armature linking via `resolve_skeletal_mesh_parents`). |
| `import_scene.me3_animset` | Import Mass Effect 3 Animations (.pcc) | Imports `AnimSet` sequences onto the active `ARMATURE` (or the parent armature found via `active_object.find_armature()` if a `MESH` is active), supporting `name_filter`, `max_sequences`, `apply_rate_scale`, `fit_scene_range` (sets the scene frame range to the last imported Action) and `push_to_nla`. |
| `import_scene.me3_cutscene` | Import Mass Effect 3 Cutscene (.pcc) | Lists the package's cutscenes in the console, picks one with `find_cutscene` (`cutscene`: exact or unique substring; empty picks the only cutscene with cameras), parses it and calls `build_cutscene_cameras` with `fit_scene_range` and `camera_markers`, then `build_cutscene_actors` when `characters` or `props` is on (`player`: `MALE` / `FEMALE` / `NONE`; `import_materials`, `max_texture_size`). Prints stand-ins, alternates and missing groups to the console. |
| `me3.list_anim_sequences` | List Sequences | Opens `anim_package` (a `.pcc` path or an indexed package name) and fills `anim_items` from `list_anim_sets`. |
| `me3.select_anim_sequences` | Select Sequences | Ticks (`ALL`), unticks (`NONE`) or flips (`INVERT`) the items that match `anim_filter`. |
| `me3.import_anim_sequences` | Import Ticked Sequences | Imports the ticked items (grouped by AnimSet export index) onto the target armature with `anim_apply_rate_scale`, `anim_fit_scene_range` and `anim_push_to_nla`. |

The three animation importers share `_import_sequences` and `_target_armature`.

### 4.2 View3D Panel & Scene Properties ([`ui/panels.py`](../ui/panels.py))

- `ME3LevelListItem`: `name` (`StringProperty`) and `kind` (`"BioP"` / `"BioA"` / `"BioD"`).
- `ME3AnimSequenceItem`: `name` (`<AnimSet>.<Sequence>`), `anim_set`, `anim_set_uindex`, `sequence`, `num_frames`, `length`, `rate_scale`, `selected`.
- `ME3SceneProperties`: Stores `me3_root`, `level_items`, `active_level_index`, level import toggles (`import_streaming_levels`, `include_design_levels`, `import_static_meshes`, `import_skeletal_meshes`, `ignore_characters`, `include_hidden`, `cinematic_stages`, `import_lights`, `hide_lights`, `mesh_names`, `import_materials`, `baked_lighting`, `hide_volumetrics`, `max_texture_size`), and the animation picker state (`anim_package`, `anim_package_loaded`, `anim_items`, `active_anim_index`, `anim_filter`, `anim_apply_rate_scale`, `anim_fit_scene_range`, `anim_push_to_nla`).
- `ME3_UL_level_list`: `UIList` displaying indexed levels with `WORLD` (`BioP`) or `OUTLINER_COLLECTION` (`BioA`/`BioD`) icons.
- `ME3_UL_anim_list`: `UIList` of sequences with a tick box, frame count, RateScale and AnimSet; `filter_items` uses `anim_filter`.
- `VIEW3D_PT_me3_importer`: View3D sidebar panel under category `"ME3"` exposing install scanning, level list + options, and direct `.pcc` import buttons.
- `VIEW3D_PT_me3_animations`: collapsed child panel with the animation picker.

---

## 5. Test Suite

- **[`tests/unit/`](../tests/unit/)**: game-free pytest suite (run `python -m pytest tests/unit`; it has its own `pytest.ini` because the repository root is the add-on package). [`synth.py`](../tests/unit/synth.py) writes synthetic `.pcc` packages (plain and zlib-chunked), tagged properties and `.sfar` archives. Tests cover package tables and canonical keys, property types, SFAR block kinds, BC1/BC3/BC5/V8U8 decoding and the DDS green flip, animation key codecs, Matinee parsing (curves, AnimControl timing, director cuts, camera-rig pairing, actor bindings including `SeqAct_SetObject` chains, `actor_groups`, `euler_to_rotator`), material rules (`character_family`, `pick_generic_tint`, slot classification) and the manifest. CI runs it on Python 3.11 and 3.13.
- **[`tests/test_me3_parsers.py`](../tests/test_me3_parsers.py)**: Standalone Python script validating `AssetResolver`, `SfarArchive`, property parsing across `BioA_Cat002_050Shuttle` / `BioP_CitHub` / `Asari_Adept_MP`, `Texture2D` + TFC decoding, `MaterialInstanceConstant`, `StaticMesh`, `SkeletalMesh`, `AnimSet`/`AnimSequence`, `Level` parsing, outward Blender winding alignment, `BioA_MPNov_100Exterior` transform/mirror/vertex-color regressions, `BioD_MPNov` archetype inheritance, `FMaterialResource`/`StaticSwitch`/shader regressions, and `ParentAnimComponent` links (Garrus, Kaidan, EDI, `BioD_Nor_134RomGarrus`).
- **[`tests/test_blender_import.py`](../tests/test_blender_import.py)**: Headless Blender 5.2 integration test verifying extension registration/unregistration, `me3.scan_install`, `StaticMesh` + packed TFC textures, `SkeletalMesh` + Blender 5.2 Layered Action evaluation, `import_scene.me3_models` + `import_scene.me3_animset` unified Garrus rig animation, the AnimSet picker (filter, tick, import onto muted NLA tracks), `BioD_Nor_134RomGarrus` level character skipping (default) and skeletal attachment (`ignore_characters=False`), `BioP_Cat002` streaming sub-level assembly (hidden volumetrics, mesh names, cinematic stages hidden and skipped, lighting-channel light linking), the Thessia material families (including the gunship and the temple force shield), `BioA_Nor_200` light-maps and baked-light linking, and `.blend` serialization.
- **[`tests/test_blender_cutscene.py`](../tests/test_blender_cutscene.py)**: Headless Blender 5.2 test of `import_scene.me3_cutscene` on `BioD_ProEar_140Invasion`: two cameras and 18 camera markers that switch `scene.camera`, camera transforms equal to the `Camera_World` Root keys at shot starts, the wide court shot framing Anderson, the three judges and the guard (from their own `God` tracks), no shot rolled, lens keys following `FOVAngle`; then the actors: one armature per animated group (the Shepard stand-in, the Kaidan variant left out), one NLA strip per key at its start time, Anderson's `God` bone on its sequence's keys, Anderson's Move track sinking him at 26 s, the debris' 0.25 `DrawScale3D`, Shepard and Anderson in shot on the upper level after the floor gives way; and `.blend` save/reload with the strips.
