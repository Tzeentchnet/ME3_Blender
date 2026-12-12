# Mass Effect 3 Blender Importer (`io_scene_me3`)

`ME3_Blender` is a Blender 5.x extension (`blender_version_min = "5.0.0"`, built for Blender 5.2) that parses the Unreal Engine 3 packages (`.pcc`), DLC archives (`.sfar`), and texture file caches (`.tfc`) of Mass Effect 3 (2012) and of the three games in Mass Effect Legendary Edition in pure Python + NumPy, and constructs Blender meshes, armatures, Principled BSDF materials, layered animations, streaming levels, and cutscenes (cameras, actors and light rigs).

## Documentation

- [Usage Guide](../USAGE.md) — Every import and its options, baked lighting, cutscenes, conversations, conventions and limitations.
- [Materials](materials.md) — How materials are rebuilt: authored graphs (`ME3_GRAPH_MATERIALS`), hand-built masters, generic fallbacks and textures.
- [Development](development.md) — Development install, tests and their environment variables, building the extension zip, updating the material graph archives, project layout.
- [File Formats](file-formats.md) — What differs between the games (section 0), and binary layouts and serialization rules for `.pcc` packages, `.sfar` DLC archives, `.tfc` texture caches, UE3 primitives/tagged properties, `StaticMesh`, `SkeletalMesh`, `Texture2D`, `Material`/`MaterialInstanceConstant`, `AnimSet`/`AnimSequence`, `Level`/Actor structures, and Matinee (`InterpData`) cutscenes.
- [Roadmap](ROADMAP.md) — The work that is still open: findings, planned releases, the gaps in Mass Effect 1 and 2, and longer-term directions.
- [Work Done](workdone.md) — The record of finished work, moved out of the roadmap: audit and review findings, releases, cutscenes, and Legendary Edition support.
- [Importer Architecture & Structures](importer-architecture.md) — Extension registration, `me3_io` parser dataclasses and cross-package resolution (`AssetResolver`), `blender_import` coordinate conversions and scene builders, `ui` operators/panel, and test suite.

## End-to-End Pipeline

```mermaid
flowchart LR
    Files["Game Data (.pcc, .sfar, .tfc)"] --> IO["me3_io Parsers & AssetResolver"]
    IO --> Coords["blender_import/coords.py (LH cm -> RH m)"]
    IO --> MatB["blender_import/material_builder.py"]
    IO --> MeshB["blender_import/mesh_builder.py"]
    IO --> AnimB["blender_import/anim_builder.py"]
    IO --> LvlB["blender_import/level_builder.py"]
    IO --> CutB["blender_import/cutscene_builder.py"]
    Coords --> MeshB
    Coords --> AnimB
    Coords --> LvlB
    Coords --> CutB
    MatB --> MeshB
    MatB --> LvlB
    MeshB --> LvlB
    UI["ui/operators.py & ui/panels.py"] --> IO
    UI --> MeshB
    UI --> AnimB
    UI --> LvlB
    UI --> CutB
    LvlB --> Scene["Blender 5.2 Scene"]
    MeshB --> Scene
    AnimB --> Scene
    CutB --> Scene
```

## Repository Layout

| Path | Purpose |
| --- | --- |
| [blender_manifest.toml](../blender_manifest.toml) | Blender extension manifest (`id = "io_scene_me3"`, `version = "1.0.0"`, `blender_version_min = "5.0.0"`). |
| [__init__.py](../__init__.py) | Extension entry point (`ME3AddonPreferences`, File > Import menu hooks, class/property registration). |
| [me3_io/](../me3_io/__init__.py) | Blender-independent UE3/ME3 binary readers, archive/package parsers, property deserializer, and asset resolver. |
| [me3_io/binary_reader.py](../me3_io/binary_reader.py) | Little-endian `BinaryReader`, UE3 primitive types (`FName`, `FBulkData`), block decompression, and packed normal decoding. |
| [me3_io/package.py](../me3_io/package.py) | `.pcc` (ver `684` / `194`) package header, chunked zlib decompression (parallel, thread pool), and Name/Import/Export tables. |
| [me3_io/sfar.py](../me3_io/sfar.py) | DLC `Default.sfar` archive reader with MD5 filelist indexing and LZMA block decompression. |
| [me3_io/properties.py](../me3_io/properties.py) | UE3 object header skipping (`skip_object_header`) and tagged property stream parser (`read_tagged_properties`). |
| [me3_io/asset_resolver.py](../me3_io/asset_resolver.py) | Indexes `CookedPCConsole` and `DLC` packages/TFCs, caches open `ME3Package` instances (by count, or by decompressed size during level imports), and resolves cross-package `uindex` references. |
| [me3_io/static_mesh.py](../me3_io/static_mesh.py) | `StaticMesh` LOD0 geometry, UVs, packed normals/tangents, vertex colors, and material sections parser. |
| [me3_io/skeletal_mesh.py](../me3_io/skeletal_mesh.py) | `SkeletalMesh` `RefSkeleton`, GPU-skin vertex buffers, chunk bone-map remapping, `ParentAnimComponent` hierarchy resolution, and character-rig detection (`head` + `pelvis` bones). |
| [me3_io/texture.py](../me3_io/texture.py) | `Texture2D` mip metadata, `.tfc` streaming, vectorized NumPy BC1/BC2/BC3/BC5/V8U8/uncompressed decoders, and DDS output (DXT passthrough with block-level normal-map green flip). |
| [me3_io/material.py](../me3_io/material.py) | `Material`, `MaterialInstanceConstant`, `FMaterialResource`, and `FStaticParameterSet` parser with parent-chain inheritance. |
| [me3_io/animation.py](../me3_io/animation.py) | `AnimSet`, `BioAnimSetData`, and `AnimSequence` parser and keyframe track decompressor. |
| [me3_io/level.py](../me3_io/level.py) | World `StreamingLevels`, `Level` actor list, `StaticMeshCollectionActor`, `StaticLightCollectionActor`, actor/component transforms, lights, and optional character-actor filtering (`ignore_characters`). |
| [me3_io/matinee.py](../me3_io/matinee.py) | Matinee cutscenes: `SeqAct_Interp` / `InterpData` groups and tracks (AnimControl, Move, float/vector properties, director cuts), UE3 curve evaluation, actor bindings (following `SeqAct_SetObject`, Kismet sequences' inputs, outputs and named variables), actor groups, camera rigs (boom or Move-track cameras, resolved with `resolve_move_camera`), lighting tracks, and the groups that only place, show or switch an actor (Toggle / Visibility keys, actors found by tag across the map's packages). |
| [me3_io/light_rig.py](../me3_io/light_rig.py) | Cinematic light rigs: `SFXLightRig` spherical-harmonic light environments, their split into key and fill lights and an ambient rest, and `BioEvtSysTrackLighting` keys (rig, orientation, key / fill scales, rim light). |
| [blender_import/](../blender_import/__init__.py) | Blender 5.2 scene construction layer. |
| [blender_import/coords.py](../blender_import/coords.py) | Coordinate system, quaternion, triangle winding, and 4x4 matrix conversions (UE3 LH Z-up cm to Blender RH Z-up m). |
| [blender_import/mesh_builder.py](../blender_import/mesh_builder.py) | `MeshBuilder` for cached `bpy.types.Mesh` datablocks, shared skeletal-prop armatures/meshes, unified armatures, and bone weights. |
| [blender_import/material_builder.py](../blender_import/material_builder.py) | `MaterialBuilder` for DDS-packed `bpy.types.Image`s and ME3 shader-specialized Principled BSDF node graphs. |
| [blender_import/anim_builder.py](../blender_import/anim_builder.py) | `build_action_on_armature` creating Blender 5.2 Layered Actions from `AnimSequenceData`, and `push_action_to_nla`. |
| [blender_import/level_builder.py](../blender_import/level_builder.py) | `import_level_package` assembling persistent and streaming sub-levels into Blender Collections. |
| [blender_import/cutscene_builder.py](../blender_import/cutscene_builder.py) | `build_cutscene_cameras`: a cutscene's cameras keyed per frame from their Camera_World booms or their own Move tracks (world, relative, anchored, look-at), lens keys from `FOVAngle`, director cuts as camera-bound timeline markers. `build_cutscene_actors`: the characters and skeletal props the cutscene animates, their keys as NLA strips and their Move / `DrawScale3D` tracks on the armature object, with a stand-in for the player. `build_cutscene_lights`: a key, fill and rim sun lamp per lit character, light-linked to it and stepped per lighting key. `build_cutscene_effects`: the static meshes the cutscene moves, emitters and lens flares as empties switched by its Toggle keys, Visibility keys, and the actors attached to moved ones; `ActorFinder` finds the actors and hides the level's copies. |
| [ui/](../ui/__init__.py) | Blender UI operators and View3D sidebar panel. |
| [ui/operators.py](../ui/operators.py) | Install scanner and File > Import operators (`me3.scan_install`, `me3.import_selected_level`, `import_scene.me3_*`). |
| [ui/panels.py](../ui/panels.py) | `ME3SceneProperties`, `ME3_UL_level_list`, `ME3_UL_anim_list`, `ME3_UL_cutscene_list`, `VIEW3D_PT_me3_importer` (`Mass Explorer` N-Panel tab) and its `VIEW3D_PT_me3_animations` and `VIEW3D_PT_me3_cutscenes` child panels. |
| [tests/test_me3_parsers.py](../tests/test_me3_parsers.py) | Standalone parser and regression verification script against a local ME3 install. |
| [tests/test_blender_import.py](../tests/test_blender_import.py) | Headless Blender 5.2 end-to-end integration tests. |
| [tests/test_blender_cutscene.py](../tests/test_blender_cutscene.py) | Headless Blender 5.2 test of the cutscene import: cameras, characters, props, light rigs and effects (`BioD_ProEar_140Invasion`), Move-track cameras (`BioD_ProEar_210Child`, `BioD_Cat002_100Intro`, `BioD_ProEar_440Escape`) and placed actors with their attachments (`BioD_ProEar_440Escape`). |
