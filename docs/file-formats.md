# Mass Effect File Formats

This document specifies the binary file formats, archive containers, Unreal Engine 3 (UE3) serialization primitives, and asset layouts parsed by [`me3_io`](../me3_io/__init__.py). All multi-byte integers and floats are **little-endian** unless noted otherwise.

---

## 0. Games ([`me3_io/game.py`](../me3_io/game.py))

The importer reads four games. Everything below describes Mass Effect 3 (2012) unless it says otherwise; this section lists what the others change. Each difference is selected by the package's `GameProfile` (`pkg.game`), which `profile_for_versions` picks from the two version fields of the package header.

| Profile | Game | `version` / `licensee_version` | Compression | Install layout |
| --- | --- | --- | --- | --- |
| `ME3` | Mass Effect 3 (2012) | `684` / `194` | zlib | `<root>/BIOGame/CookedPCConsole` |
| `LE1` | Mass Effect 1, Legendary Edition | `684` / `171` | Oodle | `<root>/Game/ME1/BioGame/CookedPCConsole` |
| `LE2` | Mass Effect 2, Legendary Edition | `684` / `168` | Oodle | `<root>/Game/ME2/BioGame/CookedPCConsole` |
| `LE3` | Mass Effect 3, Legendary Edition | `685` / `205` | Oodle | `<root>/Game/ME3/BioGame/CookedPCConsole` |

Any other pair raises `UnsupportedGameError`; for the original Mass Effect 1 (`491` / `1008`) and Mass Effect 2 (`512` / `130`) the message names the game. Those are older engine versions with different table and asset layouts, and are not read.

| Where | `ME3` | Legendary Edition |
| --- | --- | --- |
| Package header | `uint32` `PackageTypeId` after `package_flags` | The same field in `LE3`; absent in `LE1` and `LE2` |
| Package chunks (`compression_flags`) | `0x1` zlib, block size `0x20000` | `0x400` Oodle, block size `0x40000` |
| Bulk data (texture mips) | `0x02` zlib | `0x1000` Oodle (`BULKDATA_COMPRESSED_OODLE`), also inside `.tfc` files |
| DLC | `Default.sfar` archives | Plain folders: `DLC/<name>/CookedPCConsole` |
| `Texture2D` | Mips follow the properties | `LE1`, `LE2`: an `FBulkData` (`SourceArt`, empty when cooked) comes before `mip_count` |
| Texture formats | DXT1/3/5, `PF_NormalMap_HQ`, V8U8, G8, ... | Adds `PF_BC7` (most colour maps) and `PF_BC5` |
| `Material` texture lookups | `FTextureLookup` is 16 bytes | 20 bytes |
| `AnimSequence` | Compressed keys follow the properties | `LE2`: a 16-byte (empty) bulk-data header comes first |
| Material instances | `MaterialInstanceConstant` | `LE1`, `LE2` also use `BioMaterialInstanceConstant`, with the same layout |
| Level names | `BioP_*` persistent, `BioA_*` art, `BioD_*` design | `LE2`, `LE3`: the same. `LE1`: see below |

Two rules were added for all four games while reading the Legendary Edition's: component classes whose names don't end in `Component` (`_KNOWN_COMPONENT_CLASSES` in `properties.py`, from LegendaryExplorer's class tables) start with the component header, and `DominantDirectionalLightComponent` / `DominantSpotLightComponent` exports store a `uint16` array (`DominantLightShadowMap`: `int32` count, then the values) before that header.

**`LE1` level names.** The first game has no `BioP_` / `BioD_` packages. A map's persistent level is `BIOA_<MAP><nn>` (`BIOA_NOR00`, `BIOA_ICE20`), and its streaming levels add a suffix that says what they hold: `_ART` and `_LAY` are geometry; `_DSG`, `_DS1`, `_DS2`, `_PLC` and `_CIN` are design levels (props, characters, lights, cutscenes); `_SND` and `_QAP` have nothing to import. `GameProfile.is_persistent_level`, `is_sub_level`, `is_design_level`, `is_skipped_level`, `level_kind` and `map_name` answer these questions for each game, so the level code doesn't test name prefixes itself.

**Oodle** ([`me3_io/oodle.py`](../me3_io/oodle.py)). Legendary Edition data is compressed with Oodle (Kraken). The importer calls `OodleLZ_Decompress` in the game's own `oo2core_8_win64.dll` through `ctypes`: `<root>/Game/ME<n>/Binaries/Win64/oo2core_8_win64.dll`, registered when an install is found (`register_game_dir`) or looked up from the package's own path (`find_library_near`). The `OODLE_DLL` environment variable names another copy. When no DLL can be loaded, opening a Legendary Edition package raises `OodleUnavailableError`, which says where the file is expected. Oodle blocks use the same chunk and block tables as zlib ones.

---

## 1. Container & Archive Formats

### 1.1 `.pcc` Package Format ([`me3_io/package.py`](../me3_io/package.py))

Mass Effect 3 packages use Unreal Engine 3 package version `684` / licensee version `194`. The Legendary Edition's three games use other version pairs; see [section 0](#0-games-me3_iogamepy).

#### Package Header

| Field | Type | Notes |
| --- | --- | --- |
| `magic` | `uint32` | Must equal `0x9E2A83C1` (`PCC_MAGIC`). |
| `version` | `uint16` | Package format version (typically `684`). |
| `licensee_version` | `uint16` | BioWare licensee version (typically `194`). |
| `total_header_size` | `int32` | Byte size of package header tables. |
| `folder_name` | `FString` | Cooked folder name string. |
| `package_flags` | `uint32` | Bitfield; `0x02000000` (`PKG_STORE_COMPRESSED`) enables chunk compression. |
| `package_type_id` | `uint32` | Skipped. Present only in the third game (`ME3`, `LE3`); `LE1` and `LE2` headers go straight on to `name_count`. |
| `name_count`, `name_offset` | `int32`, `int32` | Count and uncompressed buffer offset of Name Table. |
| `export_count`, `export_offset` | `int32`, `int32` | Count and uncompressed buffer offset of Export Table. |
| `import_count`, `import_offset` | `int32`, `int32` | Count and uncompressed buffer offset of Import Table. |
| `depends_offset`, `unk_offset` | `int32`, `int32` | Dependency / auxiliary table offsets. |
| *(padding / unknown)* | `12 bytes` | 3 `int32`s skipped. |
| `guid` | `16 bytes` | Package GUID. |
| `gen_count` | `int32` | Number of generation entries (`FGenerationInfo`). |
| `generations` | `gen_count * 12 bytes` | Each entry: `ExportCount`, `NameCount`, `NetObjectCount` (`3 x int32`). |
| `engine_version` | `int32` | UE3 engine version. |
| `cooker_version` | `int32` | BioWare/UE3 cooker version. |
| *(source / unknown)* | `8 bytes` | Skipped before compression fields. |
| `compression_flags` | `uint32` | `0` = none, `1` = zlib. Console builds use `2` (LZO) and `4` (LZX); every ME3 PC package uses zlib. The Legendary Edition uses `0x400` (Oodle). Anything else raises `NotImplementedError`. |
| `chunk_count` | `int32` | Number of compressed chunk descriptors. |

#### Compressed Chunk Layout

When `(package_flags & 0x02000000)` is set and `chunk_count > 0`, the header is immediately followed by `chunk_count` chunk descriptors (`<IIII`):

```text
ChunkDescriptor (16 bytes):
  uint32 uncompressed_offset
  uint32 uncompressed_size
  uint32 compressed_offset
  uint32 compressed_size
```

At `compressed_offset` in the raw file, each chunk stores a `0x9E2A83C1` block header:

```text
CompressedChunkHeader (16 bytes + block table):
  uint32 signature          // 0x9E2A83C1
  uint32 block_size         // defaults to 0x20000 if 0
  uint32 sum_compressed
  uint32 sum_uncompressed
  BlockEntry[num_blocks]    // num_blocks = ceil(sum_uncompressed / block_size)
    uint32 comp_size
    uint32 uncomp_size
  byte[comp_size] payloads...
```

Each block payload is decompressed using `compression_flags` (`0` raw copy, `1` `zlib.decompress`) and written sequentially starting at `uncompressed_offset` into the reconstructed package buffer. All subsequent offsets (`name_offset`, `import_offset`, `export_offset`, `ExportEntry.serial_offset`) index into this decompressed buffer.

#### Package Tables & `uindex` Addressing

- **Name Table** (at `name_offset`): `name_count` sequential `FString` values.
- **Import Table** (at `import_offset`): `import_count` fixed 28-byte records (`<7i`):

  | Field | Type | Description |
  | --- | --- | --- |
  | `class_package_idx`, `_cp_num` | `int32`, `int32` | `FName` index/number of the class's package. |
  | `class_name_idx`, `_cl_num` | `int32`, `int32` | `FName` index/number of the object's class. |
  | `outer_index` | `int32` | Parent object `uindex` (`0` if top-level package). |
  | `object_name_idx`, `object_number` | `int32`, `int32` | `FName` index/number of the imported object. |

- **Export Table** (at `export_offset`): `export_count` variable-length records:

  | Field | Type | Description |
  | --- | --- | --- |
  | `class_index` | `int32` | `uindex` of class (`0` means `"Class"`). |
  | `super_index` | `int32` | `uindex` of superclass. |
  | `outer_index` | `int32` | `uindex` of outer container object. |
  | `object_name_idx`, `object_name_num` | `int32`, `int32` | Export object `FName`. |
  | `archetype_index` | `int32` | `uindex` of archetype/template export or import. |
  | `object_flags` | `uint64` | UE3 `EObjectFlags` (e.g., `RF_HAS_STACK = 0x0200000000000000`, `RF_CLASS_DEFAULT_OBJECT = 0x0000001000000000`). |
  | `serial_size` | `uint32` | Byte size of serialized export body. |
  | `serial_offset` | `uint32` | Offset of serialized export body in decompressed package buffer. |
  | `export_flags` | `int32` | Export flags. |
  | `gen_net_obj_count` | `int32` | Count of `int32` generation net-object entries immediately following (`gen_net_obj_count * 4` bytes). |
  | `package_guid` | `16 bytes` | Export package GUID. |
  | `package_flags` | `uint32` | Export package flags. |

- **`uindex` Convention**:
  - `uindex == 0`: `None` / null reference.
  - `uindex > 0`: 1-based Export index (`exports[uindex - 1]`).
  - `uindex < 0`: 1-based negative Import index (`imports[-uindex - 1]`).
  - Dot-separated object paths (e.g., `Group.Sub.Name`) are reconstructed by walking `outer_index` upward (capped at depth 64).

---

### 1.2 `.sfar` DLC Archive Format ([`me3_io/sfar.py`](../me3_io/sfar.py))

Mass Effect 3 DLC packages and TFCs are stored inside `Default.sfar` archives.

#### SFAR Header (32 bytes, `<8I`)

| Offset | Field | Type | Description |
| --- | --- | --- | --- |
| `0x00` | `magic` | `uint32` | `0x53464152` (`"SFAR"`). |
| `0x04` | `version` | `uint32` | Archive format version. |
| `0x08` | `data_offset` | `uint32` | Byte offset where compressed/raw file payloads begin. |
| `0x0C` | `entry_offset` | `uint32` | Byte offset of the file entry table. |
| `0x10` | `file_count` | `uint32` | Number of 30-byte `SfarEntry` records. |
| `0x14` | `block_table_offset` | `uint32` | Byte offset of the `uint16` block-size table. |
| `0x18` | `max_block_size` | `uint32` | Maximum uncompressed block size (typically `65536`). |
| `0x1C` | `comp_type` | `uint32` | Compression scheme identifier. |

#### Entry Table & Block Table

- **Entry Table** (at `entry_offset`, `file_count * 30` bytes):
  - `md5` (`16 bytes`): MD5 digest of the lowercase ASCII internal path.
  - `block_size_idx` (`int32`): Starting index into the `uint16` block-size table, or `< 0` if stored uncompressed as a single contiguous slice.
  - `uncompressed_size` (`5 bytes`, little-endian unsigned integer): Total uncompressed byte length.
  - `data_offset` (`5 bytes`, little-endian unsigned integer): Byte offset in the `.sfar` file where the entry's blocks begin.
- **Block Size Table** (from `block_table_offset` to `data_offset`): `(data_offset - block_table_offset) // 2` `uint16` compressed block sizes.
- **Internal File List**: Located via the fixed MD5 `b55019cbf9d3da65d55b321c0019697c`. Its decompressed UTF-8 text contains newline-separated internal paths; hashing each `path.lower().encode("ascii")` maps filenames back to their `SfarEntry`.
- **Decompression**:
  - If `block_size_idx < 0`: read `uncompressed_size` bytes directly from `data_offset`.
  - Otherwise, iterate in chunks of `expected_u = min(max_block_size, remaining)` using consecutive `csize = block_sizes[blk_idx]`:
    - `csize == 0` or `csize == max_block_size`: uncompressed block of `expected_u` bytes.
    - Otherwise: read `csize` bytes; ME3 SFAR omits the 8-byte uncompressed size from the LZMA header, so `_decompress_lzma_block` inserts an "unknown size" field (`raw[:5] + b"\xff" * 8 + raw[5:]`) and stream-decodes with `lzma.FORMAT_ALONE` up to `expected_u` bytes. That accepts streams with or without an end-of-stream marker.

---

### 1.3 `.tfc` Texture File Cache ([`me3_io/asset_resolver.py`](../me3_io/asset_resolver.py), [`me3_io/texture.py`](../me3_io/texture.py))

`.tfc` files (e.g., `Textures.tfc`, `CharTextures.tfc`, DLC `.tfc` files) are flat binary stores of high-resolution `Texture2D` mip payloads referenced by `TextureFileCacheName` on the texture export. When a `TextureMip` has `BULKDATA_STORE_IN_SEPARATE_FILE` (`0x01`), its `offset_in_file` and `size_on_disk` specify the byte slice to read from `<TextureFileCacheName>.tfc` (either on disk or extracted from a DLC `.sfar`).

---

## 2. UE3 Primitives, Bulk Data & Tagged Properties

### 2.1 Binary Primitives ([`me3_io/binary_reader.py`](../me3_io/binary_reader.py))

| Type | Binary Layout | Notes |
| --- | --- | --- |
| `FName` | `int32 index`, `int32 number` | Resolves to `names[index]`; formatted as `"{name}_{number - 1}"` when `number > 0`. |
| `FString` | `int32 length`, `bytes` | `length == 0` -> `""`; `length > 0` -> `length` bytes Latin-1 (NUL-trimmed); `length < 0` -> `(-length) * 2` bytes UTF-16LE (NUL-trimmed). |
| `FVector` | `3 x float32` (`<3f`) | `(X, Y, Z)` in UE3 cm (LH, Z-up). |
| `FVector2D` | `2 x float32` (`<2f`) | `(U, V)`. |
| `FVector4` / `FQuat` | `4 x float32` (`<4f`) | `(X, Y, Z, W)`. |
| `FRotator` | `3 x int32` (`<3i`) | `(Pitch, Yaw, Roll)` in UE3 angle units (`65536 = 360°`). |
| `FMatrix` | `16 x float32` (`<16f`) | Row-major 4x4 transformation matrix (translation in indices `12..14`). |
| `FBox` | `FVector min`, `FVector max`, `uint8 is_valid` | Axis-aligned bounding box (25 bytes). |
| `FBoxSphereBounds` | `FVector origin`, `FVector extent`, `float32 radius` | Bounding box + sphere (28 bytes). |
| `FLinearColor` | `4 x float32` (`<4f`) | `(R, G, B, A)` linear floats. |
| `FColor` | `4 x uint8` (`<4B`) | Stored in memory as `(B, G, R, A)` and reordered to `(R, G, B, A)`. |
| `FPackedNormal` | `uint32` | Lower 3 bytes `(X, Y, Z)` mapped via `(byte / 127.5) - 1.0`, then unit-normalized (falling back to `(0, 0, 1)` if length `<= 1e-6`). |

### 2.2 `FBulkData` & Block Decompression

Every `FBulkData` record starts with a 16-byte header (`<4i`):

| Field | Type | Description |
| --- | --- | --- |
| `flags` | `int32` | `BulkDataFlags` bitmask. |
| `element_count` | `int32` | Logical element count. |
| `size_on_disk` | `int32` | Byte size of stored payload. |
| `offset_in_file` | `int32` | External file offset (used for `.tfc` mips). |

Flags defined in [`me3_io/binary_reader.py`](../me3_io/binary_reader.py):
- `0x01` `BULKDATA_STORE_IN_SEPARATE_FILE` — Payload resides in external `.tfc` at `offset_in_file`.
- `0x02` `BULKDATA_COMPRESSED_ZLIB` — Payload is compressed with zlib (`0x9E2A83C1` chunk blocks or raw zlib).
- `0x10` `BULKDATA_COMPRESSED_LZO` — LZO compression flag (console builds; refused with `NotImplementedError`).
- `0x20` `BULKDATA_UNUSED` — Empty/stripped payload.
- `0x1000` `BULKDATA_COMPRESSED_OODLE` — Payload is Oodle-compressed `0x9E2A83C1` chunk blocks (Legendary Edition; `decompress_ue3_blocks(raw, oodle=True)`).
- `0x40` `BULKDATA_SEPARATE_DATA` — Separate data flag constant.

Inline payloads appear immediately after the 16-byte header when neither `BULKDATA_UNUSED` nor `BULKDATA_STORE_IN_SEPARATE_FILE` is set and `size_on_disk > 0`. Compressed bulk payloads starting with `0x9E2A83C1` are decoded by `decompress_ue3_blocks` using the same block table layout as `.pcc` chunks (falling back to raw `zlib.decompress` if `0x9E2A83C1` is absent).

### 2.3 Export Object Header & Tagged Properties ([`me3_io/properties.py`](../me3_io/properties.py))

Before an export's tagged property stream begins, `skip_object_header` advances past UE3 object-level pre-property fields:

1. **State Frame** (when `exp.object_flags & RF_HAS_STACK`):
   - `node` (`int32`), `state_node` (`int32`), `probe_mask` (`uint64`), `latent_action` (`int16`), `stack_count` (`int32`), `stack_count * 12` bytes of state frames, `offset` (`int32`).
2. **Component Template Header** (else if `is_component_class(exp.class_name)`—meaning `class_name` ends with `"Component"` or starts with `"Distribution"`—and not `RF_CLASS_DEFAULT_OBJECT`):
   - `template_owner_class` (`int32`).
   - If the export or any of its `outer_index` ancestors has `RF_CLASS_DEFAULT_OBJECT | RF_ARCHETYPE_OBJECT` (`0x08`) or a name starting with `"Default__"`, also reads `template_name` (`FName`).
3. **Net Index** (whenever not `RF_CLASS_DEFAULT_OBJECT`): `net_index` (`int32`).

#### Tagged Property Stream (`read_tagged_properties`)

Properties repeat sequentially until a property name `FName` resolves to `"None"`:

```text
FName  prop_name        // "None" terminates the property list
FName  prop_type        // e.g. IntProperty, StructProperty, ArrayProperty, ...
int32  prop_size        // byte size of payload (excluding type/enum metadata FNames below)
int32  array_index      // static array element index
[type metadata]         // StructProperty: FName struct_type; ByteProperty: FName enum_type
byte[prop_size] value
```

Type decoding rules:
- `StructProperty`: Reads `struct_type` (`FName`). Fixed-layout structs (`Vector`, `Rotator`, `Quat`, `LinearColor`, `Color`, `Matrix`, `Guid`, `Box`, `Vector2D`, `Vector4`, `IntPoint`, `Plane`) are decoded directly and aligned to `prop_size`; other structs with `prop_size >= 8` are parsed recursively as a `None`-terminated tagged property list, falling back to raw `bytes`.
- `ByteProperty`: Reads `enum_type` (`FName`). If `prop_size == 8`, reads an `FName` enum value; if `prop_size == 1`, reads `uint8`; otherwise reads raw `bytes`.
- `BoolProperty`: 1-byte `uint8 != 0` (note: `prop_size` is `0` in UE3).
- `IntProperty` (`int32`), `FloatProperty` (`float32`), `ObjectProperty` / `ComponentProperty` (`int32` `uindex`), `NameProperty` (`FName`), `StrProperty` (`FString`), `InterfaceProperty` (`int32` when `prop_size == 4`), `DelegateProperty` (`bytes`).
- `ArrayProperty`: Reads `int32 count`, then decodes elements using:
  1. `_KNOWN_PRIMITIVE_ARRAYS` (e.g., `Materials`, `StaticMeshComponents`, `LightComponents`, `Components`, `StreamingLevels`, `Sequences`, `PrefabArchetypes`, `Attached`, `Children` as 4B `ObjectProperty`; `TrackBoneNames`, `UseTranslationBoneNames`, `ForceMeshTranslationBoneNames` as 8B `NameProperty`; `CompressedTrackOffsets` as 4B `IntProperty`).
  2. `_KNOWN_STRUCT_ARRAYS` (`TextureParameterValues`, `VectorParameterValues`, `ScalarParameterValues`, `FontParameterValues`, `StaticSwitchParameterValues`, `StaticComponentMaskParameterValues`) or tagged-property lookahead (`_looks_like_tagged_property_start`).
  3. Exact stride fallback (`4` -> `int32`, `8` -> `FName`, `12` -> `FVector`, `16` -> `bytes[16]`), or raw `bytes`.

After `"None"`, `PropertyCollection.binary_offset` points to the start of class-specific binary data.

---

## 3. Asset Binary Formats

### 3.1 `StaticMesh` ([`me3_io/static_mesh.py`](../me3_io/static_mesh.py))

Immediately following tagged properties, `parse_static_mesh` reads:

1. `bounds`: `FBoxSphereBounds` (28 bytes) and `body_setup`: `int32` (`uindex`).
2. `kDOPTree`: `RootBound` (`24 bytes` / 6 floats), `Nodes` bulk array (`int32 elem_size, int32 count`, skipped), `Triangles` bulk array (`int32 elem_size, int32 count`, skipped).
3. `internal_version` (`int32`) and `lod_count` (`int32`, must be `> 0`).
4. **LOD0**:
   - `RawTriangles`: `FBulkData` (skipped).
   - `Elements`: `int32 elem_cnt`, followed by `elem_cnt` sections:
     - `10 x int32`: `material_uid`, `enable_collision`, `old_enable_collision`, `shadow_casting`, `first_index`, `num_triangles`, `min_vertex_index`, `max_vertex_index`, `material_index`, `frag_cnt`
     - `frag_cnt * 8` bytes (fracture fragments, if any)
     - `1 x uint8` flag.
   - `PositionVertexBuffer`: `5 x int32` (`stride`, `num_vertices`, `unk`, `elem_size`, `count`), then `elem_size * count` bytes of `float32` positions (`[:, :3]`).
   - `VertexBuffer`: `7 x int32` (`num_uv`, `stride`, `num_vertices`, `bUseFullPrecisionUVs`, `unk`, `elem_size`, `count`), then `elem_size * count` interleaved vertex bytes:
     - `0..3`: `TangentX` (`FPackedNormal`, `uint32`)
     - `4..7`: `TangentZ` (`FPackedNormal`, `uint32` -> vertex normal)
     - `8..`: `num_uv` channels of `(U, V)` (`float32` x 2 = 8 bytes if `bUseFullPrecisionUVs != 0`, else `float16` x 2 = 4 bytes).
   - `ColorVertexBuffer`: `2 x int32` (`stride`, `num_vertices`). If `num_vertices > 0`, reads `2 x int32` (`elem_size`, `count`) and `elem_size * count` bytes of BGRA vertex colors (reordered to RGBA `[0..1]`).
   - Second (shadow/legacy) buffer: `4 x int32` (`stride`, `num_vertices`, `elem_size`, `count`), skipping `elem_size * count` bytes if non-zero.
   - `num_vertices_lod`: `int32`.
   - `IndexBuffer`: `2 x int32` (`elem_size`, `count`), followed by `uint32` (`elem_size == 4`) or `uint16` (`elem_size == 2`) triangle indices.

---

### 3.2 `SkeletalMesh` ([`me3_io/skeletal_mesh.py`](../me3_io/skeletal_mesh.py))

Immediately following tagged properties, `parse_skeletal_mesh` reads:

1. `bounds`: `FBoxSphereBounds` (28 bytes).
2. `materials`: `int32 count`, followed by `count` `int32` material `uindex` references.
3. `origin`: `FVector` (12 bytes) and `rot_origin`: `FRotator` (12 bytes).
4. `RefSkeleton`: `int32 bone_cnt`, followed by `bone_cnt` bone entries:
   - `name` (`FName`), `flags` (`uint32`), `orientation` (`FQuat` XYZW), `position` (`FVector`), `num_children` (`int32`), `parent_index` (`int32`), `bone_color` (`uint32`).
5. `skeletal_depth` (`int32`) and `lod_cnt` (`int32`, must be `> 0`).
6. **LOD0**:
   - `Sections`: `int32 sec_cnt`, then `sec_cnt` records of `<HHii` (`material_index`, `chunk_index`, `base_index`, `num_triangles`).
   - `MultiSizeIndexContainer`: `int32 elem_size, int32 count`, then `uint32` or `uint16` indices.
   - `LegacyShadowIndices`: `int32 count` + `count * 2` bytes.
   - `ActiveBoneIndices`: `int32 count` + `count * 2` bytes.
   - `unk0`: `int32`.
   - `Chunks`: `int32 chunk_cnt`, each chunk containing:
     - `base_vertex_index`, `rigid_count`, `soft_count` (`3 x int32`)
     - `rigid_count * 48` bytes, `soft_count * 64` bytes (editor rigid/soft verts, typically 0 in cooked packages)
     - `bone_map_count` (`int32`) + `uint16[bone_map_count]` (`BoneMap` mapping chunk-local bone indices `0..len(BoneMap)-1` to `RefSkeleton` indices)
     - `num_rigid_verts`, `num_soft_verts`, `max_bone_influences` (`3 x int32`).
   - `size_bytes`, `num_verts`, `unk2`, `req_cnt` (`4 x int32`), followed by `req_cnt` `uint8` `RequiredBones`.
   - `RawPointIndices`: `FBulkData` (skipped).
   - `VertexBufferGPUSkin`:
     - `bUseFullPrecisionUVs` (`int32`), `bUsePackedPosition` (`int32`)
     - `mesh_extension` (`FVector`), `mesh_origin` (`FVector`)
     - `stride` (`int32`), `vcnt` (`int32`)
     - `stride * vcnt` bytes with per-vertex layout:

       | Byte Offset | Field | Format |
       | --- | --- | --- |
       | `0..3` | `TangentX` | `FPackedNormal` (`uint32`) |
       | `4..7` | `TangentZ` | `FPackedNormal` (`uint32` -> vertex normal) |
       | `8..11` | `InfluenceBones` | `4 x uint8` (chunk-local indices, remapped via `Chunk.BoneMap`) |
       | `12..15` | `InfluenceWeights` | `4 x uint8` (`weight / 255.0`) |
       | `16..23` *(if packed)* or `16..27` *(if unpacked)* | `Position` | Packed: `4 x int16` (`(p[:3] / 32767.0) * extension + origin`); Unpacked: `3 x float32` |
       | `pos_end..stride` | `UV[0..N-1]` | `(stride - uv_off) // uv_step` channels (`8` bytes `float32` x 2 if `full_uv`, else `4` bytes `float16` x 2) |

   `InfluenceWeights` sum to exactly 255 on every vertex, and no vertex lists a bone twice (checked on 87 meshes, 355,145 vertices), so the weights are used as stored.

#### Sockets (`parse_skeletal_mesh_sockets`)

The `Sockets` property is an array of `SkeletalMeshSocket` exports whose outer is the mesh. Each has tagged properties `SocketName`, `BoneName` (`NameProperty`), and `RelativeLocation` (`Vector`), `RelativeRotation` (`Rotator`) and `RelativeScale` (`Vector`), which default to zero, zero and one. The socket's transform is `Scale * Rotation * Translation` (UE3 row-vector order) in the bone's frame. Names are generic (`Socket_01` ...), and heads and headgear repeat the body's sockets, so the importer keeps the first socket of each name per armature.

---

### 3.3 `Texture2D` ([`me3_io/texture.py`](../me3_io/texture.py))

Relevant tagged properties: `Format` (`EPixelFormat`), `TextureFileCacheName` (`FName`), `CompressionSettings`, `SRGB`, `SizeX`, `SizeY`, and `AddressX` / `AddressY` (`TA_Wrap` when absent, `TA_Clamp`, `TA_Mirror`: how UVs outside 0-1 sample; `MaterialBuilder._add_tex_node` follows them).

Immediately following properties (and, in `LE1` and `LE2`, the `SourceArt` `FBulkData`, skipped with `skip_bulk_data`), `parse_texture2d` reads `int32 mip_count`, followed by `mip_count` mip records:

| Field | Type | Notes |
| --- | --- | --- |
| `FBulkData` header | `4 x int32` | `flags`, `element_count`, `size_on_disk`, `offset_in_file`. |
| `inline_data` | `byte[size_on_disk]` | Present inline if not `BULKDATA_UNUSED` (`0x20`), not `BULKDATA_STORE_IN_SEPARATE_FILE` (`0x01`), and `size_on_disk > 0`. |
| `width`, `height` | `int32`, `int32` | Mip dimensions in pixels. |

#### Mip Selection & Decompression

1. Usable mips exclude `BULKDATA_UNUSED` (`0x20`) and non-positive dimensions. `parse_texture2d` selects the first usable mip with `max(width, height) <= max_size` (falling back to the smallest usable mip `usable[-1]` if all exceed `max_size`).
2. Bytes come from `AssetResolver.read_tfc_slice(tfc_name, offset_in_file, size_on_disk)` when `BULKDATA_STORE_IN_SEPARATE_FILE` (`0x01`) is set, or from `inline_data` otherwise.
3. If `BULKDATA_COMPRESSED_ZLIB` (`0x02`) is set, `_load_mip_bytes` calls `decompress_ue3_blocks(raw)` (which handles `0x9E2A83C1` zlib blocks or raw zlib). `BULKDATA_COMPRESSED_OODLE` (`0x1000`, Legendary Edition) goes through `decompress_ue3_blocks(raw, oodle=True)`. `BULKDATA_COMPRESSED_LZO` (`0x10`) raises `NotImplementedError`.

#### Supported Pixel Formats (`decode_texture_pixels`)

| `EPixelFormat` | Encoding & Decoding Details |
| --- | --- |
| `PF_DXT1` | BC1 (4x4 blocks, 8 bytes/block, RGB565 endpoints + 2-bit palette indices, 1-bit alpha when `c0 <= c1`). |
| `PF_DXT3` | BC2 (4x4 blocks, 16 bytes/block: 8B explicit 4-bit alpha + 8B BC1 color). |
| `PF_DXT5` | BC3 (4x4 blocks, 16 bytes/block: 8B BC4 interpolated alpha + 8B BC1 color). |
| `PF_NormalMap_HQ`, `PF_BC5`, `PF_ATI2` | BC5 dual-channel normal map (16 bytes/block: two 8B BC4 channels for `X` and `Y`). Reconstructs `Z = sqrt(max(0, 1 - nx^2 - (-ny)^2))` with DirectX-to-OpenGL green flip (`ny_gl = -ny`) and `alpha = 1.0`. |
| `PF_BC7` | BC7 (16 bytes/block, eight block modes with 1-3 subsets, optional p-bits, channel rotation and a separate alpha index set in modes 4 and 5), decoded by [`me3_io/bc7.py`](../me3_io/bc7.py) `decode_bc7`. Legendary Edition only. |
| `PF_V8U8` | Uncompressed signed 2-channel `int8` (`nx = u/127`, `ny_gl = -v/127`, `nz` reconstructed). |
| `PF_G8` | 8-bit grayscale broadcast to `(g, g, g, 1.0)`. |
| `PF_A8R8G8B8`, `PF_B8G8R8A8` | 4 x `uint8` BGRA in memory, swizzled to RGBA. |
| `PF_R8G8B8` | 3 x `uint8` RGB with `alpha = 1.0`. |
| `PF_FloatRGBA` | 4 x `float16` HDR RGBA converted to `float32`. |

Normal maps are detected when `pixel_format` is in `("PF_NormalMap_HQ", "PF_BC5", "PF_ATI2", "PF_V8U8")`, `"Normalmap"` is in `CompressionSettings`, or `"norm"` is in `exp.object_name.lower()`. For `PF_DXT1`, `PF_DXT3`, `PF_DXT5`, `PF_BC7`, `PF_A8R8G8B8`, and `PF_B8G8R8A8` flagged as normal maps, the green channel is inverted (`1.0 - G`). Finally, all decoded arrays are vertically flipped (`out[::-1, :, :]`) to convert UE3 top-down rows into Blender bottom-up image coordinates.

#### `TextureCube`

A `TextureCube` export holds no pixels itself: `FacePosX`, `FaceNegX`, `FacePosY`, `FaceNegY`, `FacePosZ`, `FaceNegZ` are object references to six square `Texture2D` faces (`CubemapFace0`-`5`). Shaders sample it with a UE world-space direction (Blender's with Y negated), using Direct3D cube addressing: the face is the largest axis, and (s, t) are (-z, -y) on +X, (z, -y) on -X, (x, z) on +Y, (x, -z) on -Y, (x, -y) on +Z and (-x, -y) on -Z, divided by that axis and mapped from -1..1 to 0..1 with t downwards. `cube_to_equirect` resamples the faces into an equirectangular image laid out for Blender's Environment Texture.

#### DDS Output (`parse_texture2d(..., as_dds=True)`, `encode_mip_as_dds`)

The importer doesn't hand Blender decoded pixels. It wraps the chosen mip in a DDS file (128-byte header, single mip, top-down rows) and packs those bytes into the `.blend`:

- `PF_DXT1` / `PF_DXT3` / `PF_DXT5` pass through unchanged with FourCC `DXT1` / `DXT3` / `DXT5`. For normal maps the DirectX-to-OpenGL green flip is applied to the compressed blocks: inverting G (`63 - g`) in both RGB565 endpoints inverts it in every interpolated texel. In DXT1 the endpoint order selects the block mode (`c0 > c1` gives 4 colours, otherwise 3 colours + transparent). When the flip changes that order, the endpoints are swapped and the 2-bit indices remapped (`0<->1`, plus `2<->3` in 4-colour mode). DXT3/DXT5 colour blocks are always 4-colour, so they are never swapped.
- `PF_NormalMap_HQ` / `PF_BC5` / `PF_ATI2` and `PF_BC7` pass through too, in a DDS with the `DX10` header extension (20 more bytes: `DXGI_FORMAT_BC5_UNORM` = 83 or `DXGI_FORMAT_BC7_UNORM` = 98, 2D, array size 1), which Blender 5.2 and 5.3 read. BC5 is always a normal map: its green half-block (a BC4 channel) is inverted exactly by inverting and swapping its two endpoints and remapping each 3-bit code to the same place on the reversed ramp. Blender rebuilds the blue channel when it reads the file.
- A BC7 normal map's green is inverted in the blocks by `bc7.flip_green_blocks`, which XORs every green endpoint field with all ones. Modes without p-bits (2, 4, 5) invert exactly. In the others the p-bit is the endpoint's lowest bit and is shared by all channels, so it can't be inverted for green alone; green then differs from the exact flip by at most `2^(8 - bits)` (1/255 in mode 6, up to 8/255 in mode 0). When mode 4 or 5 has rotated green into the alpha slot, the alpha endpoints are the ones flipped.
- Every other format goes through `decode_texture_pixels` (same conventions as above) and is stored as uncompressed 32-bit BGRA (`DDPF_RGB | DDPF_ALPHAPIXELS`).

Blender's decode of these files matches `decode_texture_pixels` to within 1/255 on 558 Normandy textures (all formats, including flipped normal maps).

---

### 3.4 `Material` & `MaterialInstance*` ([`me3_io/material.py`](../me3_io/material.py))

`parse_material` handles `MaterialInstanceConstant`, `BioMaterialInstanceConstant` (the first two games), `MaterialInstanceTimeVarying`, `RvrEffectsMaterialUser`, `Material`, and `DecalMaterial`, walking `Parent` (or `m_pBaseMaterial` for `RvrEffectsMaterialUser`) recursively so child overrides take precedence over parent defaults.

An instance's parameter values count only when the root `Material` has a parameter of that name (`master_parameter_names`, case-insensitive), as in the game. This matters for per-actor appearance instances, the `Materials` overrides on `SFXStuntActor` / `BioPawn` skeletal components: every part's override (body, hair, head, eyes) carries the whole head set (`HED_Diff`, `HED_Norm`, `HAIR_Diff`, `SkinTone`, …), with the part's own MIC as `Parent`. Without the filter, `HED_Diff` and `HAIR_Diff` took the diffuse slot of a uniform and made it a hair material (HMF2_Judge1 in `BioD_ProEar_140Invasion`). When the master has no readable parameter list (a copy with no `Expressions`), every value applies.

- **Tagged Property Sources**:
  - `MaterialInstanceConstant` / `MaterialInstanceTimeVarying`: `TextureParameterValues`, `VectorParameterValues`, `ScalarParameterValues`, and `Parent`.
  - `Material` / `DecalMaterial`: `BlendMode`, `TwoSided`, `LightingModel`, `OpacityMaskClipValue`, direct expression inputs (`DiffuseColor`, `Normal`, `SpecularColor`, `EmissiveColor`, `Opacity`, `OpacityMask`), and `Expressions` array (`MaterialExpressionScalarParameter`, `MaterialExpressionVectorParameter`, `MaterialExpressionStaticSwitchParameter`, and `TextureSample*` nodes).
- **Cooked graphs**: cooking keeps only parameter expressions (`ScalarParameter`, `VectorParameter`, `TextureSampleParameter2D`/`Normal`/`Cube`, `StaticSwitchParameter`). Every other expression (Multiply, Lerp, TextureCoordinate, …) is removed, and an output pin (`DiffuseColor`, `Normal`, …) keeps its link only when it is wired straight to a parameter; otherwise its `Expression` is `0`. Some packages also carry a copy of a master with no `Expressions` at all, while the full parameter list sits in a `BIOG_*` package (for example `BIOG_HMF_HIR_PRO`, `BIOG_Humanoid_MASTER_MTR_R`). The shading network itself survives only as compiled shaders, so builders work from parameter names.
- **Cooked Binary Tail (`_parse_fmaterial_binary`)**:
  Reads `FMaterialResource` after properties:
  1. `err_cnt` (`int32`) + `err_cnt` `FString` error messages.
  2. `dep_cnt` (`int32`) + `dep_cnt * 8` bytes of texture/material dependencies.
  3. `max_dep` (`int32`), `guid` (`16 bytes`), `num_uv` (`int32`).
  4. `tex_cnt` (`int32`) + `tex_cnt` `int32` `uindex` values (`UniformExpressionTextures`), used to recover texture references on cooked `Material` exports whose `Expressions` were stripped.
  5. For MICs (`is_mic=True`): skips 28 bytes, reads `lookup_cnt` (`int32`), skips `lookup_cnt * 16 + 4` bytes, reads `base_guid` (`16 bytes`), and reads `sw_cnt` (`int32`) `FStaticParameterSet` switch entries (32 bytes each):
     - `param_name` (`FName`, 8 bytes)
     - `bValue` (`int32 != 0`)
     - `bOverride` (`int32 != 0`)
     - `ExpressionGUID` (`16 bytes`).
- **Compiled shaders (`RefShaderCache-PC-D3D-SM3.upk`)**: the add-on does not read this file, but it is where a stripped graph can be recovered by hand. It is a UE3 package (version 684/194) with UTF-16 names, no name flags and no extra header `int32` after the package flags; its one export, `CacheObject`, holds every compiled material. A material's shader map is found by searching for the `guid` of its `FMaterialResource` (step 3 above). There the layout is: 3 `int32` static-parameter counts, version `684`, licensee `194`, a skip offset, `0` material shaders, then per vertex factory a list of (`FName` shader type, `FGuid` shader id) and the factory's `FName`. After those come the material id, the friendly name (`FString`), the static parameter set, and the uniform expression set. That set holds the pixel vector and scalar expressions, then the 2D, cube, vertex vector and vertex scalar expressions. Each expression is a tree of `FMaterialUniformExpression*` nodes (`VectorParameter`, `ScalarParameter`, `Constant`, `Time`, `FoldedMath`, `Periodic`, `AppendVector`, `Clamp`, `Sine`, `Texture`, ...). Pixel vector *i* is constant register `UniformPixelVector_i`, scalars pack four to a `UniformPixelScalars_i` register, and texture *i* is sampler `Texture2D_i`, the *i*-th `UniformExpressionTextures` entry. Search the cache for a shader's `FGuid` to reach its record: the `FGuid`, an end offset, a frequency byte, the code size (`int32`) and Shader Model 3 bytecode (`ps_3_0` starts `00 03 FF FF`), which Windows' `d3dcompiler_47.dll` (`D3DDisassemble`) turns into assembly. The smoke-card builder was translated this way: `Smoke_Card_static` and `Smoke_Card_new` share one base-pass pixel shader.
- **Compiled shaders, Legendary Edition (`RefShaderCache-PC-D3D-SM5.upk`, one per game)**: the same layout, with these differences. The first two games' caches (684 / 171 and 684 / 168) are ordinary uncompressed packages with plain-ASCII names; the third game's (685 / 205) has UTF-16 names and, unlike its other packages, no `PackageTypeId` after the package flags. The shader map is found as above, with the version `684` or `685` after the static parameter set. An instance that sets static switches has a shader map of its own: its id is the instance's static parameter set (the `base_guid` and switch list at the end of its `FMaterialResource` tail, 3.4 step 5), so the search matches the base material's id followed by the same switches. The static parameter set's entries are 32 bytes per switch, 44 per component mask and 29 per normal parameter (`FName`, compression byte, override `int32`, `FGuid`); the first two games' instances have normal parameters where the 2012 game had none. A shader record holds D3D11 bytecode (`DXBC`, its total size at offset 24), which `D3DDisassemble` reads as `ps_5_0` / `vs_5_0`. Uniform parameters sit in `cb0`: in the point-light pass `cb0[15]` onwards, in the base pass `cb0[24]` onwards, pixel vectors first and then the scalars four to a register, in the order of the uniform expression set. Texture registers count only the textures the shader samples (`t0` is the light attenuation buffer in the light passes). The `Opaque_MM` and `APL__*` builders were translated this way (`TLightPixelShaderFPointLightPolicyFNoStaticShadowingPolicy` for the diffuse and specular maths, `TBasePassPixelShaderFNoLightMapPolicyNoSkyLight` for emission).

---

### 3.5 `AnimSet`, `BioAnimSetData`, & `AnimSequence` ([`me3_io/animation.py`](../me3_io/animation.py))

- **`AnimSet` / `BioAnimSetData`**:
  - `AnimSet` reads `TrackBoneNames`, `UseTranslationBoneNames`, and `Sequences` (`uindex[]`).
  - Because ME3 often moves bone-name arrays out of `AnimSet` into a shared `BioAnimSetData` export referenced by `m_pBioAnimSetData`, `parse_anim_set` resolves `m_pBioAnimSetData` whenever `TrackBoneNames` or `UseTranslationBoneNames` is empty on the `AnimSet`.
- **`AnimSequence`**:
  - Properties: `SequenceName`, `SequenceLength`, `NumFrames`, `RateScale`, `TranslationCompressionFormat`, `RotationCompressionFormat`, `KeyEncodingFormat` (`AKF_ConstantKeyLerp` vs `AKF_VariableKeyLerp`), and `CompressedTrackOffsets` (`4 x int32` per bone track: `trans_offset`, `num_trans_keys`, `rot_offset`, `num_rot_keys`).
  - Binary payload immediately after properties: `int32 byte_stream_len`, followed by `byte[byte_stream_len]` (`CompressedByteStream`).
  - `bIsAdditive` marks an additive sequence (`AnimSequenceData.additive`): its keys are offsets the game adds to the pose of another sequence, not a pose. Per bone, in its parent's space: **rotation = offset x pose** (the offset conjugated on every bone but the root, like any other track's keys), **translation = pose + offset**. The flag decides, not the name.

    The order comes from the planted feet, not from the game's code. In `CRB_ATA_CB_Atlas.ADD_CB_FireLoop` over `CB_Idle`, the Atlas's root moves 2.9 cm and its feet should stay where they are: they move at most 0.3 cm with offset x pose, and about 3 to 10 cm in the other orders tried. The Praetorian's worst claw moves 15 cm this way and 36 cm the other.

    Few sequences are additive, and in the Legendary Edition's packages (localized copies left out) the flag and an `ADD*` name always go together in the second and third games: 34 in the third (the Atlas, Banshee, Adjutant, Praetorian and Scion, and one for cover), 4 in the second (`HMM_AM_PistolWeightShift`: two noises for the eyes). The first has 10, all named `ADD_*`.

#### Track Keyframe Codecs

Keys for track `t_idx` are read from `CompressedByteStream` at `trans_offset` / `rot_offset`. When `"VariableKeyLerp"` is in `KeyEncodingFormat` and `num_keys > 1`, the cursor aligns up to a 4-byte boundary (`(pos + 3) & ~3`) after the key values and reads `num_keys` frame indices (`uint16` if `num_frames > 255`, else `uint8`). Otherwise keys are evenly spaced over the whole sequence: key `k` sits at source frame `k * (num_frames - 1) / (num_keys - 1)`.

Source frames are `1/30 s` apart: every sampled sequence has `SequenceLength == NumFrames / 30`. `RateScale` (1.0-1.7 across four sampled character and level packages, where 101 of 237 sequences are not 1.0) multiplies playback speed.

**Translation Codecs (`_decode_trans_track`)**:

| Format | Per-Track Header | Per-Key Payload | Decoding |
| --- | --- | --- | --- |
| `None`, `ACF_None`, `ACF_Float96NoW`, `""`, or `num_keys == 1` | None | `12 bytes` (`<3f`) | Direct `(x, y, z)`. |
| `ACF_IntervalFixed32NoW` | `24 bytes` (`mins` `<3f`, `rngs` `<3f`) | `4 bytes` (`uint32`) | Bitfields `10 / 11 / 11`: `mins[0] + (ix/1023)*rngs[0]`, `mins[1] + (iy/2047)*rngs[1]`, `mins[2] + (iz/2047)*rngs[2]`. |
| `ACF_Identity` | None | `0 bytes` | `(0.0, 0.0, 0.0)` for all keys. |

**Rotation Codecs (`_decode_rot_track`)**:

All `NoW` codecs reconstruct `w = sqrt(max(0, 1 - (x^2 + y^2 + z^2)))` (normalizing `(x, y, z, 0)` if `x^2 + y^2 + z^2 >= 1`).

**Every rotation track with more than one key starts with a 24-byte header** (`mins` `<3f`, `rngs` `<3f`), whatever its format. Stock UE3 writes it for `ACF_IntervalFixed32NoW` only; BioWare's compressor writes it for `ACF_Float96NoW` and `ACF_BioFixed48` too, and only `ACF_IntervalFixed32NoW` uses the values. A track with one key is stored as `ACF_Float96NoW` without the header. Checked from the gaps between `CompressedTrackOffsets` on about 68,600 multi-key rotation tracks sampled in the 2012 game and the Legendary Edition's three games: every one fits `24 + num_keys x key size` (then the key times, for `AKF_VariableKeyLerp`), for both formats and both key encodings. Translation tracks have no header unless their format is `ACF_IntervalFixed32NoW` (`ACF_None` tracks are exactly `12 x num_keys` bytes). Read as keys, the header shifts every value by two keys and puts the variable key times inside the values: Float96NoW sequences then hold one wrong pose (fixed; see [workdone.md](workdone.md) N8).

| Format | Per-Track Header (`num_keys > 1`) | Per-Key Payload | Decoding |
| --- | --- | --- | --- |
| `ACF_Float96NoW`, or any format when `num_keys == 1` | `24 bytes` (unused); none for a single key | `12 bytes` (`<3f`) | `(x, y, z)` + reconstructed `w`. |
| `None`, `ACF_None` | `24 bytes` (unused; not seen in the data) | `16 bytes` (`<4f`) | Direct `(x, y, z, w)`. |
| `ACF_BioFixed48` | `24 bytes` (unused) | `6 bytes` (`<3H`) | BioWare 15-bit smallest-three quaternion: `shift = ((u0 >> 15) << 1) \| (u1 >> 15)` selects omitted largest component (`0=X, 1=Y, 2=Z, 3=W`); remaining 3 components decoded via `((u & 0x7FFF) / 32767.0 * 2.0 - 1.0) / sqrt(2)`. |
| `ACF_Fixed48NoW` | `24 bytes` (unused; not seen in the data) | `6 bytes` (`<3H`) | `(u - 32767.0) / 32767.0` for `x, y, z` + reconstructed `w`. |
| `ACF_IntervalFixed32NoW` | `24 bytes` (`mins` `<3f`, `rngs` `<3f`) | `4 bytes` (`uint32`) | Unsigned `11 / 11 / 10` bitfields scaled into `[mins, mins + rngs]` + reconstructed `w`. |
| `ACF_Fixed32NoW` | `24 bytes` (unused; not seen in the data) | `4 bytes` (`uint32`) | Signed `11 / 11 / 10` bitfields: `(ix - 1023)/1023`, `(iy - 1023)/1023`, `(iz - 511)/511` + reconstructed `w`. |
| `ACF_Identity` | `24 bytes` (unused; not seen in the data) | `0 bytes` | `(0.0, 0.0, 0.0, 1.0)` for all keys. |

---

### 3.6 `Level`, Streaming Levels & Actors ([`me3_io/level.py`](../me3_io/level.py))

- **Streaming Sub-Levels**: `BioWorldInfo` / `WorldInfo` exports list `StreamingLevels` (`uindex[]` of `LevelStreaming*` objects), each providing `PackageName` (`FName`) and `Offset` (`FVector`).
- **Level Actor List**: `Level` exports store `self_uid` (`int32`), `count` (`int32`), and `count` `int32` actor `uindex` entries immediately after tagged properties. `parse_level` supplements this list with exports of classes `StaticMeshCollectionActor`, `StaticLightCollectionActor`, `StaticMeshActor`, `InterpActor`, `SkeletalMeshActor`, and `SkeletalMeshActorMAT`.
- **Collection Actors**:
  - `StaticMeshCollectionActor` (`StaticMeshComponents` property) and `StaticLightCollectionActor` (`LightComponents` property) store a trailing array of 64-byte row-major `FMatrix` (`16 x float32`) transforms after tagged properties—one per component (or per non-zero component entry if nulls are omitted).
  - Each `StaticMeshComponent` may also have a local `Translation`/`Rotation`/`Scale`/`Scale3D` matrix pre-multiplied onto the collection matrix (`mul_ue3_row_matrices(comp_local, l2w)`).
- **`StaticMeshComponent` Binary `LODData[0]`** ([`me3_io/lightmap.py`](../me3_io/lightmap.py), `parse_smc_lod_data`):
  Immediately after the tagged properties:
  1. `lod_cnt` (`int32`; `0` = no LOD data), then for LOD 0: `ShadowMaps` (`int32 cnt` + `cnt * 4` bytes), `ShadowVertexBuffers` (`int32 cnt` + `cnt * 4` bytes).
  2. `LightMapType` (`int32`) and, for types 1-6, `LightGuids` (`int32 cnt` + `cnt * 16` bytes: the `LightmapGuid` of every light baked in). Then by type:

     | Type | Kind | Layout after `LightGuids` |
     | --- | --- | --- |
     | 0 | none | nothing (no `LightGuids` either) |
     | 1 | vertex, directional (stock UE3) | owner `uindex`, samples `FBulkData` (8 bytes each), 3 x `FVector` scale, an empty `FBulkData` |
     | 2 | texture, directional (stock UE3) | 3 x (`uindex` texture, `FVector` scale), `FVector2D` CoordinateScale, `FVector2D` CoordinateBias |
     | 3 | vertex, "vector" (BioWare) | `int32` (0), samples `FBulkData` (8 bytes each), 2 x `FVector` scale |
     | 4 | texture, "vector" (BioWare) | 3 x (`uindex` texture, 4 floats scale RGB1, 4 floats bias RGB1), CoordinateScale, CoordinateBias |
     | 5 | vertex, simple (BioWare) | `int32`, samples `FBulkData` (4 bytes each), 1 x `FVector` scale |
     | 6 | texture, simple (BioWare) | as type 4 |

     Survey of 40 levels (7,935 components): types 0-4 occur (119 / 926 / 837 / 1,732 / 2,403 of the non-empty ones); every parse ends exactly at the end of the export. Vertex sample counts equal the mesh's LOD0 vertex count. The layouts agree with LegendaryExplorer's `StaticMeshComponent` binary converter.
  3. `bLoadVertexColorData` (`uint8`): if non-zero, `FColorVertexBuffer` (`stride=4`, `num_v`, then `elem_size=4`, `count` and `count * 4` BGRA bytes when `num_v > 0`), swizzled to RGBA `[0..1]`. 35% of the components with override colours have a type 3 or 4 light-map, so the light-map has to be parsed to reach them.

- **Light-map decoding** (all results are linear RGB irradiance; the material multiplies it by the diffuse colour):
  - Texture atlases are `LightMapTexture2D` exports (DXT1 colour atlases, sRGB; type 4's direction atlas `LightMapVector_Dir` is `A8R8G8B8`, `SRGB = False`, half resolution). Texture names: type 2 `NormalizedAverageColor` + `DirectionalMaxComponent`; type 4 `LightMapVector_Colour` + `LightMapVector_Dir`. Each component's region is `uv * CoordinateScale + CoordinateBias` on the mesh's `LightMapCoordinateIndex` UV channel (1 in every mesh checked). A coefficient decodes as `texel * scale + bias`.
  - The maths below is the game's: the base-pass pixel and vertex shaders of each light-map policy, disassembled from `RefShaderCache-PC-D3D-SM3.upk` (3.4) for `Opaque_MM`. The policies are UE3's `FDirectionalVertexLightMapPolicy` (type 1), `FDirectionalLightMapTexturePolicy` (2), `FSimpleLightMapTexturePolicy`, and BioWare's `FCustomVectorVertexLightMapPolicy` (3), `FCustomVectorLightMapTexturePolicy` (4), `FCustomSimpleVertexLightMapPolicy` (5) and `FCustomSimpleLightMapTexturePolicy` (6). In each, `n` is the material's normal in tangent space: the normal map's texel with `z = sqrt(1 - x^2 - y^2)`, normalised.
  - Type 1 / 2 (stock UE3 directional): colour `C` (normalised average colour) and per-basis maximum components `M_i` for the three HL2 basis vectors in tangent space, `B_0 = (0, sqrt(2/3), 1/sqrt(3))`, `B_1 = (-1/sqrt(2), -1/sqrt(6), 1/sqrt(3))`, `B_2 = (1/sqrt(2), -1/sqrt(6), 1/sqrt(3))`. Irradiance is `C * sum_i M_i * max(1e-6, saturate(n . B_i)^2)`; for an unperturbed normal every weight is 1/3, giving `C * mean(M)`.
  - Type 3 ("vector", vertex): colour `C` and a dominant light direction `L` in tangent space, interpolated and then normalised in the pixel shader; irradiance `C * saturate(n . normalize(L))`.
  - Type 4 ("vector", texture): colour `C` and a light direction `L` in UE3 world space, not normalised. The vertex shader passes the world X and Z axes in tangent space (`color`, `color1`; the pixel shader rebuilds Y from their cross product and the tangent sign), which turns `L` into tangent space for `saturate(n . L)`. `|L|` is about 0.4-0.5 on average, so `C * saturate(n . L)` is darker than `C` alone. With the colour atlas linearised, it agrees with neighbouring type 3 surfaces: medians over 13 levels with both types 0.0177 (type 4) and 0.0165 (type 3), against 0.0221 for `C` alone. Black direction texels lie almost all in unused atlas space: of the texels sampled inside triangles, 0-2% are black, and their colour is black too. Sampled at triangle centres, the mean cosine between `L` and the mesh normal is 0.39-0.41 under the plain UE3 axes and 0.31 or less with X, Y or both flipped (0.55 against 0.20 when checked in Blender on `BioA_ProEar_200` / `_210`).
  - Types 1-4 also add a specular term, `C * pow(saturate(R . L), SpecularPower) * specular colour`, using the master's own specular inputs. The importer leaves it out.
  - Type 5 / 6 (simple): colour only, `max(1e-6, |C|)` for both.
  - Vertex samples are decoded in the vertex shader as `max(1e-6, |v|) ^ 2.2 * scale` for colours, and as `v * 2/255 - 1` for type 3's direction (an unnormalised `UBYTE4` stream: `xyz = bytes 4-6 / 127.5 - 1`, z in byte 6, which is >= 127 in all 214,000 lit samples of four levels). Type 1 samples are two stock `FColor`s (memory order B, G, R, A): colour, then max components. UE3 streams them as `D3DCOLOR`, which reads them as R, G, B, and the light colours agree: in 173 levels, the mean colour of a type 1 light-map whose lights share one saturated hue matches that hue in byte order 2, 1, 0 for 329 components and in 0, 1, 2 for 172 (type 2 atlases, as a control: 241 against 83). Type 3's colour is read as bytes 0-2. Its order can't be told from the light colours (median difference 0.000 over 1,663 components): these colours are close to grey, so the order makes no visible difference. Type 5 follows type 3; it occurs in 2 components in those 173 levels.

- **Individual Actors & Lights**:
  - Actor world matrix (`_actor_matrix`) composes `location`/`Location`, `Rotation` (`FRotator`), `DrawScale`, and `DrawScale3D` using `ue3_rotator_to_matrix4x4` (`FRotationMatrix` row-vector convention). An integer rotator is first floored to a multiple of 4 units (`engine_rotator`), as the engine does: `FRotationMatrix` takes its sines and cosines from a 16384-entry table indexed by `rot >> 2`. Fractional rotators (Matinee curves, look-at aims) are used as they are. If `PrePivot` is non-zero, a translation matrix `-PrePivot` is pre-multiplied (`mul_ue3_row_matrices(pre_mat, base_mat)`).
  - `LightComponent` (`PointLightComponent`, `SpotLightComponent`, `DirectionalLightComponent`) reads `bEnabled`, `LightColor` (`FColor`), `Brightness`, `Radius`, `FalloffExponent`, `InnerConeAngle`, and `OuterConeAngle`. A component stores only the values that differ from its archetype, so missing keys come from the archetype chain (often a template component in the same package) and then from the native class defaults. The `Engine.pcc` CDOs (whose tagged properties start 4 bytes into the export) give `Brightness = 1.0`, `LightColor = (255, 255, 255)`, `bEnabled = True`, `Radius = 1024`, `FalloffExponent = 2`, `OuterConeAngle = 44`; `InnerConeAngle` is unset (0).
  - `LightmapGuid` (the component's own, never inherited) identifies the light in light-maps' `LightGuids`. Every light component in the levels checked has one.
  - `LightColor` is converted to linear RGB as `(c / 255) ^ 2.2`, the curve UE3 uses for `FColor` -> `FLinearColor`. UE3 attenuation is `(1 - (d / Radius)^2) ^ FalloffExponent`, with no light beyond `Radius`.
  - `SkyLightComponent` is rare in ME3 levels: 4 in 60 sampled `BioA`/`BioP` packages, and the sampled ones have `bEnabled = False`. It is not imported.
  - `DecalActor`s are read into `LevelData.decals` (3.16). Their receivers name `StaticMeshComponent`s, so every static mesh instance keeps its component's `uindex` (`component_uid`), and `parse_level` pairs the two once every actor is read; a receiver whose mesh was left out (hidden, or not resolved) is counted in `missing_receivers`.

### 3.7 Matinee Cutscenes (`InterpData`) ([`me3_io/matinee.py`](../me3_io/matinee.py))

Matinee data is all tagged properties; no binary tail is needed.

- **Wiring**: a Kismet `SeqAct_Interp` plays an `InterpData`. Its `VariableLinks` (structs of `LinkDesc` + `LinkedVariables`) hold one link that points at the `InterpData` (`LinkDesc` `Data`) and one per group, matched to the group's `GroupName` case-insensitively. A group's link leads to `SeqVar_Object` (`ObjValue`: the actor), `BioSeqVar_ObjectFindByTag` (`m_sObjectTagToFind`) or `SeqVar_Player`. A variable left empty in the package (no `ObjValue`, no tag) is filled at runtime by a `SeqAct_SetObject`, whose `Target` link names the variable and whose `Value` link names the source: `SeqVar_Player` for the player groups `HMM_PC_` / `HMF_PC_`, or another variable. Chains may loop back on themselves. Several groups can bind the same actor (plot variants: `AndersonPt2ASH` and `AndersonPt2Kai` both drive `SFXStuntActor_0`). Groups without a link may name an actor in `m_nmSFXFindActor`, looked up by tag at runtime (the camera booms; camera actors such as `shuttle_cam1`, which `find_tagged_actor` finds among the actors whose outer is a `Level`, though most live in another package of the map). An extra link named `Anchor` holds the actor that anchored Move tracks are relative to: a `TargetPoint`, `SFXPointOfInterest`, `BioStage`, `BioPathPoint` or skeletal actor, or the player.
- **Sequence outputs and named variables** (the second game): most cutscenes don't bind the player themselves. Their sequence plays a shared sequence through a `SequenceReference` (`oSequenceReference`), and the reference's variable links take its outputs back into the cutscene's empty `SeqVar_Object`s. A link is an output when, inside the shared sequence, a `SeqAct_SetObject` writes the `SeqVar_External` its `LinkVar` names. The outputs are labelled by the external's `VariableLabel`. `PM` and `PF` copy `SeqVar_Player`, and a `BioSeqAct_PMCheckConditional` (the player's gender) picks which one is set, so a group on `PM` is the male Shepard's and one on `PF` the female's whatever its name (`Shep_`, `HMF_PCFem_`). `PGM` / `PGF` copy the `PG` input, the player's gun, so they lead to the gun the cutscene passes in (the first game's `Pistol_female_`). `Player Pawn` is taken from the squad's member list at runtime (`BioSeqAct_GetSquadInfo`), as are `First Henchman` / `Second Henchman`, `H1M` / `H1F` / `H2M` / `H2F` and `Henchmen` (copied through a nested reference that sorts them by gender), whose `Set_Unique_Tag` gives them the tags `hench_1` / `hench_2`. No data names the party. A `SeqVar_ScopedNamed` (`FindVarName`) stands for the variable whose `VarName` matches, in its own sequence or the nearest enclosing one (`oBoss`; `SeqVar_Named` searches the whole level). A `BioSeqVar_ObjectFindByTag` for the tag `Player` is the player. A sequence may write an output in several branches (the third game's `Pawn_Setup` in `BioA_Cit003_000LevelTrans` writes a squad slot from `Hench_1`, a stunt actor or a placeholder `TargetPoint`), so an actor found that way gives way to the group's own `m_nmSFXFindActor` (`hench_ashley`) when that finds one. Survey of the Legendary Edition's second game (1,687 level packages, the cutscenes with cameras that don't loop): 303 of the 1,583 groups that animate an actor had no binding. 103 of them are the player through these outputs, 14 a placed actor through a named variable (`Varren_1`, `Mech1`) and 3 a squad tag. Of the 183 left, 112 are the runtime party's slots (`HMM_Hench1_`, `Hench2`). The 31 groups that place the actor found by the tag `Player` are the player's, which the game places
- **Names**: the cutscene is named after the Kismet sequence that holds the `InterpData` (`ANIMCUTSCENE_proear_trial_reapers`). A sequence with several gets the `InterpData`'s name appended (`Seq_Anderson_Finds_Corpse.InterpData_3`). Where names still repeat (`BioD_ProMar_110Shuttle` holds two copies of one prefab's sequence, under `Initialize_And_Enter_ProMar.Prefabs` and `Main_Sequence.Prefabs`), outer names are prepended until they differ (export indices as a last resort). With this rule the cutscenes of every `BioD_*` package have unique names (92 in `BioD_Cat002_100Intro`).
- **Archetypes and prefabs**: a Kismet or Matinee object copied from another saves only the properties that differ from its `ObjectArchetype` (the export table's archetype); the rest are its archetype's, and so on up the chain. `export_properties_inherited` ([`properties.py`](../me3_io/properties.py)) reads them that way, nearest value first: a property is matched by name and array index, an array is replaced whole, a struct is merged field by field, and an explicit `None` stays `None`. Matinee and the conversation start actions read every Kismet object through it.
  - A `Prefab` holds its archetype actors (`PrefabArchetypes`) and its Kismet sequence (`PrefabSequence`). The package also keeps the prefab's earlier sequences, each the archetype of the next: `AlliDropShip_Full` in `BioD_Cat002_100Intro` has 17 (`PrefabSequence_13` → `_12` → `_11` → `_9` … → `Shuttle_CineInterior`'s `PrefabSequence_0`). A level's `PrefabInstance` (`TemplatePrefab`, `SequenceInstance`) has its own copy in `Main_Sequence.Prefabs.<prefab>_Seq`, whose objects have the prefab's current sequence as archetype, so a group's `GroupName`, the `InterpLength`, a track's keys and a variable's object can be many links away. Where the editor rebound a variable to the level's actor, the copy saves it: none of the 338 groups of the 136 copies in the 2012 game binds a prefab archetype. The `PrefabInstance`'s binary tail is its `ArchetypeToInstanceMap` (`int32` count, then pairs of archetype and instance object indices; an archetype the level deleted maps to 0), then a second count (a 4-byte 0 in every placed instance of the four games). The importer doesn't need it: a survey of every placed `PrefabInstance` in the four games (2012: 821, Legendary third: 1,240, second: 6,392, first: 674) found every map entry either an actor placed in the level (67,715) or 0 (21,380: actors the level deleted, or cooked into collection actors), so a level import already builds every prefab the game places, as ordinary actors.
  - A prefab's template actors are placed in the prefab's own frame: a level's copy of one is the template's transform moved by its `PrefabInstance`'s `location` and `Rotation` (the weapon bench's `SFXPointOfInterest` template at (−0.04, 7.02, 132.0), turned by the instance's −90° yaw and moved to (6006.7, 294.0, −3742.3), is the copy's (6013.72, 294.07, −3610.29)). The four games hold 74 (2012), 102, 598 and 523 distinct prefabs (Legendary third, second, first), most cooked into several packages, identical in all of them; 17, 26, 226 and 437 are never placed in a level (mostly the first two games' effect prefabs).
  - The sequences inside a `Prefab` are templates the game never plays (a level plays its copy), so they are not listed (`in_prefab`, `cutscene_datas`): 1,084 in 68 packages of the 2012 game, 859 of them earlier versions. Where a package holds a template and no copy, the level's copy was emptied (`BioD_GthLeg_100Landing`'s `Seamless_Shuttle_Landing_Seq` has no objects) or converted to plain actors.
  - Survey of the 2012 game: 13,777 Kismet and Matinee exports in 103 packages inherit from a prefab's, and 231 in 10 packages from another sequence (`BioD_Nor_100Cabin`'s `Customize_Clothing`: its group's name, its 3.9 s and its 5 Move keys are all on the archetype). The 45 copies of the shuttle prefab `AlliDropShip_Full` are started only by a `SeqEvent_Console` (a debug console command) and bind nothing: their variables are empty in the prefab's current version.
- **`InterpData`**: `InterpGroups` (`uindex[]`), `InterpLength` (seconds).
- **`InterpGroup`** / **`InterpGroupDirector`**: `GroupName`, `InterpTracks` (`uindex[]`), `GroupAnimSets` (`uindex[]`, the AnimSets the group's AnimControl plays from), `m_nmSFXFindActor`.
- **Tracks** used by the importer:

  | Class | Properties |
  | --- | --- |
  | `InterpTrackAnimControl` | `AnimSeqs`: `AnimSeqName`, `StartTime`, `AnimStartOffset`, `AnimEndOffset`, `AnimPlayRate` (default 1), `bLooping`, `bReverse` |
  | `InterpTrackMove`, `BioInterpTrackMove` | `PosTrack`, `EulerTrack` (`InterpCurveVector`), `LookupTrack`, `MoveFrame` (`IMF_World`, the default that cooking leaves out; `IMF_RelativeToInitial`; `IMF_AnchorObject`, ME3's own), `RotMode` (`IMR_LookAtGroup` with `LookAtGroupName`; 99 of the 8,165 Move tracks in the `BioD_*` packages) |
  | `InterpTrackFloatProp` / `InterpTrackVectorProp` / `InterpTrackColorProp` | `PropertyName` (`FOVAngle`, `DrawScale3D`, ...), `FloatTrack` / `VectorTrack`. On a light, `<component>.Brightness` (a float) and `<component>.LightColor` (a ColorProp with a vector curve); the component part names a light component (`PointLightComponent0`, `SpotLightComponent0`). In all packages 174 Brightness and 20 LightColor tracks are bound to a light, 47 more to nothing (2 key `BloomTint`). The LightColor keys are linear: UE3 writes the FColor with a 1/2.2 power and the light reads it back with 2.2, so a key of (0.148, 0.259, 0.349) is the level light's bytes (107, 138, 158) |
  | `InterpTrackFloatMaterialParam` / `InterpTrackVectorMaterialParam` | `ParamName` plus `FloatTrack` / `VectorTrack`; the group's actor is a `MaterialInstanceActor`, whose `MatInst` is the instance keyed. About 256 tracks are bound to one; about 246 more sit in sub-sequences (the Geth Consensus) whose `SeqVar_External` variables the parent sequence fills in |
  | `InterpTrackToggle` | `ToggleTrack`: `Time`, `ToggleAction` (`ETTA_Off`, `ETTA_On`, `ETTA_Toggle`, `ETTA_Trigger`). Switches the group actor's particle system (or lens flare) on and off; `ETTA_Trigger` fires a one-shot burst. The 1,201 tracks in the `BioD_*` packages hold 711 Off, 596 On and 856 Trigger keys, no Toggle |
  | `InterpTrackVisibility` | `VisibilityTrack`: `Time`, `Action` (`EVTA_Hide`, `EVTA_Show`, `EVTA_Toggle`), `ActiveCondition` (always `EVTC_Always`). Sets the actor's `bHidden`; 170 tracks, 144 Hide and 166 Show keys |
  | `InterpTrackDirector` | `CutTrack`: `TargetCamGroup` (a group name), `Time`, `TransitionTime`. The director group's own `GroupName` is UE3's default `DirGroup`, left out by cooking; a cut to it (36 cuts) or to the player's group (112 rigs) hands the view back to the game's camera |
  | `BioEvtSysTrackDOF` | `m_aTrackKeys` (`KeyName` `DOF`, `fTime`) gives the key times and `m_aDOFData` one `BioDOFTrackData` per key, in the same order: `bEnableDOF`, `fFocusDistance`, `fFocusInnerRadius`, `fMaxNearBlurAmount`, `fMaxFarBlurAmount`, `fBlurKernelSize`, `fFalloffExponent`, `fInterpolateSeconds` (the time a key blends in over), `vFocusPosition`, `cModulateBlurColor`. The values are UE3's depth of field: a pixel at depth d is blurred by `min(saturate(abs(d - FocusDistance) / FocusInnerRadius) ^ FalloffExponent, MaxNear / MaxFarBlurAmount)` times the kernel. The non-LOC `BioD_*` packages hold 1,419 keys on 293 tracks in 114 packages (237 cutscenes); 290 tracks sit on the director group, the other 3 on plain groups (`DOF` and `DOF1` in `BioD_Kro001_702AtlasIntro`). 970 of the 1,397 keys on director tracks fall within 0.05 s of a cut. `vFocusPosition` is zero and `cModulateBlurColor` (128, 128, 128) in every key; 113 keys switch DOF off; `fFalloffExponent` is 2 in 1,404 keys; the kernel is 2.9 in 1,007; `fInterpolateSeconds` is 0 in 1,110 and at most 7 |

  Every track may carry `TrackTitle` and `bDisableTrack`. BioWare adds many classes of its own (`BioEvtSysTrack*` gesture, subtitle and look-at tracks, `SFXInterpTrack*`), which are not read yet, apart from `BioEvtSysTrackDOF` (above) and `BioEvtSysTrackLighting` (3.8). Also not read: `InterpTrackEvent`, FaceFX and sound tracks.
- **Curves** (`InterpCurveFloat` / `InterpCurveVector`): `Points` of `InVal` (time), `OutVal`, `ArriveTangent`, `LeaveTangent`, `InterpMode`. Cooking omits fields equal to the struct default (0, `CIM_Linear`). Evaluation follows `FInterpCurve::Eval`: clamped outside the keys; `CIM_Constant` holds the segment's start value; `CIM_Linear` lerps; the curve modes are a Hermite spline with tangents multiplied by the segment length. Cooked tangents are final, so no auto-tangent pass is needed.
- **AnimControl timing** (`InterpTrack.anim_at`): the last key with `StartTime <= t` plays (before the first key, its start pose shows), at position `(t - StartTime) * AnimPlayRate` seconds, wrapped (`bLooping`) or clamped to `SequenceLength - AnimEndOffset - AnimStartOffset`, then offset by `AnimStartOffset` (or counted down from the end with `bReverse`). Key times are float32 (4.9 is stored as 4.900000095), so times within `TIME_EPS` (0.1 ms) count as equal. Positions map to keys 1/30 s apart (`source_frame`), as for character animation: in the 90 cutscenes with camera rigs, 466 shots last exactly `NumFrames / 30` and 54 last `(NumFrames - 1) / 30`.
- **Authored cutscenes are baked in world space** (the 129 non-LOC `BioD_*` packages with AnimControl tracks; 90 cutscenes have camera booms). Each shot has its own AnimSequence per actor (`proear_trial_reapers_1`, `_2`, ...); sequence numbers are per actor, so match shots by `StartTime`, not by name.
  - Characters (`SFXStuntActor`, usually at the origin and scaled to 0.0002 until a `DrawScale3D` track shows them) play sequences whose top `God` bone holds the world placement. Skeletal props (`Trial_Debris2`, chairs, a girder) are skeletal actors that work the same way. Their `Root` track is authored divided by the prop's `DrawScale3D`: `Trial_Debris2` is keyed at 4x and scaled to 0.25.
  - Actor transform: component world = component local x actor matrix. The actor matrix comes from the group's `InterpTrackMove` (`MoveFrame` `IMF_World`: the keys are world space; `IMF_RelativeToInitial`: on top of the actor's `Location` / `Rotation`), or from the actor's own properties without one, scaled by `DrawScale x DrawScale3D`. Property tracks named `DrawScale` / `DrawScale3D` override those. `EulerTrack` is degrees (X roll, Y pitch, Z yaw). Stunt actors' body components sit at `Translation (0, 0, -88)`, half a pawn's collision cylinder, and that offset must not be applied to a character in a cutscene: Matinee places a character by its feet, so with the `God` track alone the feet stand on the trial room's floors (158.33 m and 185.33 m) to within 2 cm, and with the offset they sink 88 cm into them. Props have no such offset.
  - Move tracks hide actors that are done: `HMM_Anderson_` drops 250 units under the floor at 26.05 s, when `AndersonPt2ASH` takes over, and `HMF2_Judge1_` drops 400 units at 18.09 s.
  - Cameras: the director cuts to a camera group (`Cam0Camera`, which holds the `FOVAngle` track, horizontal degrees). Its transform comes from the boom group with the same prefix (`Cam0Boom`), whose AnimControl plays the one-bone `Camera_World` AnimSet. The `Root` bone's track is the camera's world transform, one key per frame, with the raw (not conjugated) root quaternion. The bone looks down its local -Z with -Y up in UE3 space (a Maya camera with Y flipped). In `BioD_ProEar_140Invasion`, cameras in every shot have under 6 degrees of roll, and the wide court shot frames Anderson, the three judges and the guard.
  - Cutscenes made in the editor key the camera group itself with an `InterpTrackMove` instead (402 camera groups in the cutscenes of the `BioD_*` packages, never mixed with booms in one cutscene). The keys are the camera actor's `Location` and `Rotation` (the `EulerTrack` as above); a UE3 camera looks down its own +X with +Z up, so in Blender the camera sits in the actor's frame with its x = -Y, y = +Z, z = -X (Y is the mirrored axis). By `MoveFrame`: `IMF_World` (267: the keys are world space); `IMF_AnchorObject` (103: on top of the `Anchor` actor's location and rotation, `key x anchor` in UE3's row-vector order; 90 in the package, 12 on the player, 1 elsewhere) and `IMF_RelativeToInitial` (32: on top of the camera actor's own placement; 8 bound or tagged in the package, 23 the shuttle prefab's `Interior_Cam`, whose variable is empty, and 1 given at runtime). The camera actor's `FOVAngle` is the field of view without an `FOVAngle` track; some store 0, which means none. Checked against the data: of the 8 world-space camera actors saved exactly on one of their keys, 7 match that key's rotation on all three axes to within 1 degree (the odd one turns on the spot, so another key shares its position); and in the Normandy's arrival (`BioD_ProEar_440Escape`, `Seq_Last_StandNormandyArrival.InterpData_2`) 8 of 9 shots have a group the cutscene moves inside the frame: Anderson at 2 m, the Normandy 390 m out, a shuttle, the husks.
- **Placed actors and effects** (`Cutscene.placed_groups`): a group without AnimControl keys that has a keyed Move track, a Visibility track or a Toggle track places, shows or switches its actor. In the 406 cutscenes with cameras in the `BioD_*` packages those groups drive 627 emitters, 19 lens flares, 227 static-mesh actors (`InterpActor`: rockets, doors, a fighter flying past) and 155 skeletal actors (133 characters that only play gestures, 22 props such as the Normandy), with 630 Toggle and 67 Visibility tracks.
  - **Finding the actor**: by the group's variable link, else by `Tag` (`m_nmSFXFindActor` or a `BioSeqVar_ObjectFindByTag`) among the actors of every loaded level. An actor is an export directly inside a `Level`; `level.actor_index` reads each package's once (`Tag`, `Location`, `Rotation`, `DrawScale`, `DrawScale3D`, `bHidden`, `Base`, `BaseBoneName`). The tagged actor is often in another package of the map: 167 of those groups resolve only there (the Earth trial's in-game desk, `cine_deskbase`, is in `BioA_ProEar_200`; the arrival's rifle effects in `BioD_ProEar_400`), and so do 123 animated groups. The map's packages are found by name (`BioA_<map>*`, `BioD_<map>*`), since a `BioP_*`'s streaming list can be indirect (`BioP_ProEar` streams `BioD_ProEar`, which streams the rest). 206 placed groups name a tag no package has: the game spawns those actors (squad mates `hench_*`, the arrival's `cutscene_shuttle1` and `Proear_Escape_Husk4`). Another 80 have neither link nor tag in the package, most of them in prefab sequences, whose variables bind the prefab's archetype actors (outer `Prefab`, not a `Level`) and are re-bound per instance at runtime.
  - **Emitters**: an `Emitter` actor's `ParticleSystemComponent` (a `LensFlareSource`'s `LensFlareComp`) names the effect in `Template` and starts on unless `bAutoActivate` is false, which cutscene emitters usually set. A track of nothing but Trigger keys drives a one-shot effect (an explosion, a muzzle flash).
  - **Visibility**: Kismet usually shows or hides the actor just before the cutscene (the Normandy is `bHidden` in the level and has no Show key), so the state before the first key is taken from that key: shown before a Hide, hidden before a Show.
  - **Attachments**: an actor with `Base` set follows that actor, on bone `BaseBoneName` of `BaseSkelComponent` when given; the base lists them in `Attached`. `RelativeLocation` / `RelativeRotation` repeat what `Location` / `Rotation` already give for the saved pose. Cutscene-moved actors carry 1,007 attached actors between them: the Normandy has four `Nor_Engines` emitters and four `ME_Flare_Nor_Engines` lens flares on its `RENDERMESH_Normandy2` bone, each rocket it fires a `Nor_Projectile` smoke emitter.
- **Conversations** (`_LOC_` packages, one `InterpData` per dialogue line, under `<conversation>.Node_Data_Sequence`) work differently: the camera is keyframed relative to the conversation's stage (`BioStage`), and `BioEvtSysTrackGesture` names gestures (`nmGestureSet` / `nmGestureAnim`, e.g. `HMF_DL_StandingDefault` / `DL_Attraction01`) from AnimSets loaded at runtime.

### 3.8 Cinematic Light Rigs (`BioEvtSysTrackLighting`, `SFXLightRig`) ([`me3_io/light_rig.py`](../me3_io/light_rig.py))

A cutscene lights each character through its own light environment (`BioDynamicLightEnvironmentComponent`), not with the level's lights. All of it is tagged properties.

- **`BioEvtSysTrackLighting`** sits on the character's group (`TrackTitle` `Lighting -- Group Actor`, `m_eFindActorMode` `UseGroupActor`). `m_aTrackKeys` (`KeyName`, `fTime`) gives the key times and `m_aLightingKeys` one `BioConvLightingData` per key, in the same order. A key holds until the next one. The non-LOC `BioD_*` packages hold 2,172 keys on 628 tracks in 61 packages.

  | Field | Meaning |
  | --- | --- |
  | `LightingType` | `ConvLighting_Cinematic` (2,169 keys: light from the rig), `ConvLighting_Exploration`, `ConvLighting_Dynamic` (light from the level, worked out at runtime) |
  | `LightRig` | The `SFXLightRig` (always an export of the same package; 165 cinematic keys have none) |
  | `LightRigOrientation` | Degrees: the rig turned about the vertical axis, world space (yaw from +X towards +Y). Cutscenes change it from shot to shot to put the key light where the camera wants it |
  | `KeyLight_Scale_Red` / `_Green` / `_Blue`, `FillLight_Scale_*` | Per-channel scales of the rig's key and fill lights (0 to 3 in the Earth trial) |
  | `RimLightColor` (`FColor`), `RimLightScale` | An extra light of the key's own: the Earth trial flashes it orange at 10x for the Reaper beam, then keeps it orange at -10 degrees for the fires below |
  | `RimLightYaw`, `RimLightPitch`, `RimLightControl` | Degrees. `RLCT_Key` (2,154 keys): yaw round from the key light; `RLCT_Camera` (18): from the camera. Pitch is up from the horizon |
  | `TargetBoneName` | Bone the environment is centred on (`Chest2`; `None` on two thirds of the keys) |
  | `bCastShadows`, `bLockEnvironment`, `bUseForNextCamera`, `bTriggerFullUpdate`, `BouncedLightingIntensity` | Shadow on or off (off on 273 keys); the rest are runtime update controls. `bUseForNextCamera` is never set in these packages |

  Cooked keys carry every field. The struct defaults (from `SFXGame.pcc`) are scales of 0, a black rim, `bCastShadows` true, `BouncedLightingIntensity` 0.3, `RLCT_Key` and `ConvLighting_Cinematic`.
- **`SFXLightRig`** (174 objects, 125 names such as `Anderson_trial_Rig`) is a snapshot of a UE3 light environment:
  - `LightEnvironment`: an `SHVectorRGB`, structs `R`, `G`, `B` of type `SHVector`, each a static array of nine floats `V[0..8]` (nine properties named `V` with array indices): third-order spherical harmonics. `NonShadowedLightEnvironment` has the same layout (lights that cast no shadow; 48 rigs have one).
  - `ShadowDirection` (unit `Vector`, towards the light) and `TotalShadowIntensity` (`LinearColor`): the intensity-weighted mean direction and the summed colour of the lights that cast shadows.
  - `KeyLightModifier`, `FillLightModifier`, `AmbientLightModifier` (`LinearColor`, default white; 101 rigs change one).
- **The SH convention** is stock UE3's (`SHBasisFunction`): real harmonics, index `L * (L + 1) + M`. For a unit direction `(x, y, z)`: `0.282095`, `-0.488603 y`, `0.488603 z`, `-0.488603 x`, `1.092548 xy`, `-1.092548 yz`, `0.315392 (3z^2 - 1)`, `-1.092548 xz`, `0.546274 (x^2 - y^2)`. A light of colour `C` from direction `d` adds `C * basis(d)`; nothing is integrated over the sphere. Two checks on `Runner_Trial_Rig`, where every light casts a shadow: the band-1 direction `(-V[3], -V[1], V[2])` of the luminance (weights 0.3, 0.59, 0.11) equals `ShadowDirection` to four digits, and `V[0] / 0.282095` equals `TotalShadowIntensity`.
- **Key, fill, ambient.** The game splits the environment in native code; the properties of `BioDynamicLightEnvironmentComponent` (`KeyLightScale`, `FillLightScale`, `AmbientLightScale`, `MinPolarAngle` 90, `SHAmbientScale` 0.2, `ForcePolarKeyFill`, `RimLight*`, `CinematicLightRig`, `LightRigOrientation`) name the parts. The importer rebuilds the split from stock UE3's light-environment maths:
  1. The colour of the light along `d` is `dot(environment, basis(d)) / dot(basis(d), basis(d))` per channel (`GetLightIntensity`; the divisor is `9 / 4pi` for any `d`), cut off at black.
  2. The key light comes from `ShadowDirection` (every rig has one; without it, the band-1 direction, where UE3 puts its synthesized directional light). Its colour is taken out of the environment.
  3. The fill light is the brightest direction of the rest plus `NonShadowedLightEnvironment`, at least `MinPolarAngle` from the key. Over the 174 rigs the two end up 90 to 180 degrees apart, 119 on average.
  4. What is left is ambient, scaled by `SHAmbientScale`.

  Both Earth-trial rigs come out as a warm key from 50 to 60 degrees up and a cooler fill from the far side, which is how a cinematographer would set them, and supports step 2: the brightest direction of `Anderson_trial_Rig` is its fill side, and its band-1 direction points between the two lights. The split is still a reconstruction. Three bands blur lights that sit close together, and a third of a light leaks into the direction straight behind it.
- **Not known from the data:** whether `LightRigOrientation` turns with or against UE3 yaw, what `RimLightYaw` is measured from under `RLCT_Key` (taken as the key light's azimuth), and how the game blends between keys (`BlendTime` 0.3 s on the component).

### 3.9 Morph Heads (`BioMorphFace`, a save's `MorphHead`) ([`me3_io/morph_face.py`](../me3_io/morph_face.py))

A morph head is a base head mesh with new vertex positions, new local positions for the face bones, and material parameters. The game applies it at run time: the cooked head component holds only the base head. In the third game, 920 `BioMorphFace` objects sit in 193 packages, most of them NPC faces (`BioChar_*.Faces.*`); `BIOG_MORPH_FACE.pcc` holds the character creator's (`CharacterCreation_Base_Male` / `_Female`, `Player_Base_Male` / `_Female`, `Player_Iconic_Female`) and a few presets.

**Who uses one.** `SFXStuntActor.MorphHead` (usually on the actor's archetype, `<name>_Con`), `SFXSkeletalMeshActor.MorphHead`, and `SFXSeqAct_SetMorphHead` (Kismet, for decorator crowds; not read). The head component's mesh is the morph's `m_oBaseHead` (`HMM_HED_PROAverage_MDL`, `HMF_HED_PROBase_MDL`), and its `Materials` are instances cooked from the morph's parameters. The game puts `m_oHairMesh` on the hair component, which is often empty in the package.

**`BioMorphFace`:**

| Field | Meaning |
| --- | --- |
| `m_oBaseHead` | The head `SkeletalMesh` |
| `m_oHairMesh` | The hair `SkeletalMesh` (optional) |
| `m_aFinalSkeleton` | `{nName, vPos}` per face bone (33 of the head's 42): the bone's local position after morphing. Rotations don't change |
| `m_oMaterialOverrides` | A `BioMaterialOverride`: `m_aTextureOverrides {nName, m_pTexture}`, `m_aColorOverrides {nName, cValue}` (`LinearColor`), `m_aScalarOverrides {nName, sValue}`. The values replace the head's and hair's material parameters of those names; a master without the parameter ignores it |
| `m_aMorphFeatures` | `{sFeatureName, Offset}`: the creator's sliders. Already in the vertices |
| `m_nInternalMorphFaceContentVersion` | 20 |

Binary, after the properties: `int32` LOD count (3), then per LOD a bulk array (`int32` element size 12, `int32` count, `count` `FVector`s). LOD 0's positions are in the base mesh's vertex order: the creator's `Player_Base_*` faces equal their base heads exactly, and NPC faces move vertices by up to 3 cm. The first two games use the same layout, with more vertices in the lower LODs.

**Applying it.** The positions are for the base skeleton: vertices bound to the face bones (eyes, lids, lips, tongue) still have to move with them. Each bone's transform moves by a pure translation (only local positions change): the change of its mesh-space origin, chained as `P = P_parent + R_parent . local`, `R = R_parent . R(local orientation)`. A vertex then moves by its skin weights times those translations, as the game's skinning does with the base skeleton's inverse bind pose and the moved bones. The bones move by up to about 0.7 cm. Without this step the eyeballs sit out of their lids and the inner lip corners show through the mouth. Checked with the same chain on the base heads: each `Eye_Left` / `Eye_Right` bone lands within 0.1 cm of its eyeball's centre (the 121 or 127 vertices bound to it alone).

**Default Shepards don't use one.** The default male and female Shepard have their own heads, `BIOG_HMM_HED_PROMorph.Sheppard.HMM_HED_PROSheppard_MDL` (2,413 vertices) and `BIOG_HMF_HED_PROMorph_R.PROShepard.HMF_HED_PROShepard_MDL` (2,406), with the female's hair `BIOG_HMF_HIR_PRO.Hair_PROShepard.HMF_HIR_PROShepard_MDL`. A custom Shepard is a morph on the creator's base head, `HMM_HED_PROCustom_MDL` (2,392 vertices) or `HMF_HED_PROCustom_MDL` (2,390). The Legendary Edition's third game has the same heads and faces (the creator's base heads are named `..._MDL_CC`).

**In a save,** the player record has `bool HasMorphHead` (`int32`) and then the `MorphHead` struct:

| Field | Type |
| --- | --- |
| `HairMesh` | string (full object path, or `None`) |
| `AccessoryMeshes` | string[] |
| `MorphFeatures` | `{string, float}[]` |
| `OffsetBones` | `{string, FVector}[]` (as `m_aFinalSkeleton`) |
| `Lod0Vertices` .. `Lod3Vertices` | four `FVector[]` |
| `ScalarParameters` | `{string, float}[]` |
| `VectorParameters` | `{string, FLinearColor}[]` |
| `TextureParameters` | `{string, string}[]` (name, full texture path) |

Strings are `int32` length then Latin-1 with a terminating zero (a negative length means UTF-16 characters); arrays are `int32` count then items. The save names no base head: the importer picks it by LOD 0's vertex count. The fields ahead of the player record vary in size, so `read_save_morph_head` finds the struct from its vertex arrays (four `FVector` arrays with falling counts, then three parameter lists that parse) and walks back to a front half that parses and ends exactly there, after a true `HasMorphHead`. This layout follows the community save editors' description; it is checked only on synthetic saves built from `BioMorphFace` objects, as no real save was at hand.

### 3.10 `Terrain` ([`me3_io/terrain.py`](../me3_io/terrain.py))

A `Terrain` actor is a height field on a regular grid. Mass Effect 1 has 36 terrains (most of them on the uncharted worlds), Mass Effect 2 has 32 and the Legendary Edition's third game 12; the three games share the layout below. The actor's `TerrainComponent`s are render patches cut from the same data, each with its own light-map (**Sections and light-maps** below).

**Properties.** `NumVerticesX` / `NumVerticesY` (the grid; `NumPatchesX/Y` is one less), `Location`, `Rotation`, `DrawScale3D`, `PrePivot`, `Layers` (`TerrainLayer` structs: `Name`, `Setup`, `AlphaMapIndex`, `Hidden`, `Highlighted`, `HighlightColor`), `LightingChannels`, `TerrainComponents`, `StaticLightingResolution` (light-map texels per quad; 4 in `Default__Terrain`), `bEnableSpecular` and `NormalMapLayer`. A terrain that keeps the class default has no `DrawScale3D`: `Engine.Default__Terrain` sets (256, 256, 256) in all three games (Mass Effect 2's `Unc1Explore` relies on it). `PrePivot` is in grid units, applied before the scale (Mass Effect 1's `LAV60` sets (0, 389, 0)).

**Binary, after the properties:**

| Field | Layout |
| --- | --- |
| Heights | `int32` count (= X * Y), then `uint16` per vertex, row by row (Y outer) |
| InfoData | `int32` count, then a byte per vertex: bit 0 hides the patch whose corner is this vertex (a hole), bit 1 splits that patch along the other diagonal |
| AlphaMaps | `int32` count, then per map an `int32` count and a byte per vertex: the layers' painted alphas, already folded into the weight maps |
| WeightedTextureMaps | `int32` count, then object references to `TerrainWeightMapTexture`s |
| Cached materials, display orientation, ... | not read |

A vertex's local position is (x, y, (height - 32768) / 128); the actor's matrix (with `DrawScale3D`) takes it to the world. Mass Effect 1's `UNC52` is 1025 x 1025 at (256, 256, 34), 2.6 km square; `LAV60` uses (512, 512, 512), where one grid step of height rises 4 m, so its cliffs come out as near-vertical walls (the art sub-levels cover them with meshes).

**Weights.** Each `TerrainWeightMapTexture` is a `PF_A8R8G8B8` texture the size of the grid. Weighted material *k* is in map *k* / 4, byte *k* % 4 of the texel (B, G, R, A in memory). The decoded image's rows run opposite to the height rows: the weight of vertex (x, y) is at texel (x, Y - 1 - y). In the sampled levels each vertex has weight 1 for exactly one material, so layers blend only across a grid cell.

**Weighted materials** are numbered over the layers in reverse order (hidden layers skipped), then each layer's `TerrainLayerSetup.Materials` (`TerrainFilteredMaterial` structs) in order, a `TerrainMaterial` already numbered with the same `Highlighted` flag merged into its first entry (Eden Prime's `BIOA_PRO10_11_LAY`: two layers share `PRO10_GrassMatEND`, two weighted materials, not three), as `ATerrain::CacheWeightMaps` does; each entry's `Material` is a `TerrainMaterial` with `Material` (the surface `Material` or instance), `MappingType`, `MappingScale`, `MappingRotation` and `LocalToMapping`. `LocalToMapping` is a row-major matrix applied to the row vector (x, y, 0, 1) of grid coordinates: its columns 1 and 2 give the texture's u and v. Every `TerrainMaterial` in Mass Effect 1 uses the default XY mapping.

**Triplanar layers.** Fourteen of Mass Effect 1's layer materials (`lav60_riveredge01`, `JUG40_BASEBLEND01_Dup`, `pro10_rockywall01`, ...) ignore that mapping: they have the scalars `Texture Scale` and `Triplanar Blend Sharpness`, and their pixel shaders (Legendary Edition cache, `FLocalVertexFactory`) sample each texture at the world position * 2 / `Texture Scale` on the YZ, XZ and XY planes, weighted by pow(|component|, sharpness) normalised, where the components are the z of the tangent frame's three rows (close to the world normal on a height field). Some add height and noise blends of further textures, and `lav60_riveredge01` a lava glow; with the authored graphs (below) those are translated too.

**The compiled terrain material.** The game compiles one material per terrain from all its weighted materials (LegendaryExplorer's `MaterialShaderCompiler.Terrain.cs`, `CompileTerrainProperty`). Each layer input (normal, emissive, diffuse, diffuse power, specular, specular power) is the sum over the weighted materials of weight × that material's input. Specular is zero unless `bEnableSpecular` (33 of the first game's 36 terrains set it). `NormalMapLayer`, when set, takes that weighted material's normal alone. Inside a layer's graph a `TextureCoordinate` becomes the layer's mapping, u = dot((x, y), (M11, M21)) + M41 and v likewise with M12, M22, M42 of `LocalToMapping`. A highlighted layer adds its `HighlightColor` to the emissive. The compiled shaders are in the level package's own `ShaderCache` export (`FTerrainVertexFactory`, with D3D reflection names): Therum's `BIOA_LAV60_00_LAY` holds 1,394, and its base-pass vertex shader gives the light-map formula below.

**Sections and light-maps.** Each `TerrainComponent` covers `TrueSectionSizeX` × `TrueSectionSizeY` quads from (`SectionBaseX`, `SectionBaseY`). Its binary, after the properties:

| Field | Layout |
| --- | --- |
| CollisionVertices | `int32` count, then `FVector`s (below) |
| BVTree | `int32` count, then 41 bytes per node: a box (two `FVector`s and a byte), `bIsLeaf` (`int32`), four `uint16`, a `float` |
| PatchBounds | `int32` count, then three `float`s each |
| LightMap | an `FLightMap` as a static mesh LOD stores it (3.6, from `LightMapType`) |

Every component of the three Legendary games parses to its export's end. Their light-maps are type 2 (directional texture) or none. The vertex shader maps a vertex's grid position relative to its section into the section's slot of the atlas: uv = (local + expand) × s with s = res / ((TrueSize + 2 × expand) × res + 1) and expand = max(1, 4 / res) quads (integer division), then atlas = uv × `CoordinateScale` + `CoordinateBias` (`TerrainLightmapCoordinateScaleBias` holds (sx, sy, expand × sy, expand × sx)). That slot size matches every texture light-map (28,689 in the first game, 96 in the second, 100 in the third), and across sections' seams the decoded light is continuous (mean step 0.0003 on Therum, 0.0002 on Tuchanka's far camp; without the padding, 0.3). Sections without a light-map are few (0.16 % of `ICE25`) except Firewalker's `Unc1Base2_150`, 64 % (a terrain without materials). Scripts: `lm_survey.py`, `layout_check.py` and `seam_check.py` in `E:\tests\ME3_Blender_20261212_terrain`.

**Collision vertices.** Each `TerrainComponent`'s binary starts with its collision vertices: an `int32` count, then that many `FVector`s in world space, one per vertex of its section at the collision tessellation (17 x 17 for a 16 x 16 section). They are the game's own placement of the terrain, so they check the importer's: taken back through the actor's matrix, they land on the height grid within 0.2 units for every terrain of the three Legendary games and the 2012 game's. Before the rotator floor above, four of Mass Effect 2's Firewalker terrains, rotated by a yaw that is not a multiple of 4 (-15359, -4095, 41473), were up to 72 units off. A terrain with `bNoPhysCollision` (Eden Prime's two backdrop terrains) stores only its sections' four corners, in grid units. Script: `collision_check.py` in `E:\tests\ME3_Blender_20261210_foliage`.

### 3.11 Foliage ([`me3_io/foliage.py`](../me3_io/foliage.py))

Two kinds of foliage reach a level. None of the three games has the older terrain decorations (`Terrain.DecoLayers` is empty everywhere) or instanced foliage actors.

**Terrain foliage.** A `TerrainMaterial` (3.10) lists `FoliageMeshes`, `TerrainFoliageMesh` structs: `StaticMesh`, `Material` (replaces the mesh's materials; 0 keeps them), `Density`, `MaxDrawRadius`, `MinTransitionRadius`, `MinThinningRadius`, `MinScale`, `MaxScale`, `MinUniformScale`, `MaxUniformScale`, `Seed`, `SwayScale`, `AlphaMapThreshold`, `SlopeRotationBlend`. The engine makes the instances at run time around the viewer (`MaxDrawRadius` is 40 to 400 m), from `Seed`; nothing is stored per instance. 31 of Mass Effect 1's 36 terrains have some (Eden Prime's grass, ferns and pollen; Therum's scatter rocks and grass; small rocks on the uncharted worlds), and so do the ten terrains of Mass Effect 2's `Unc1Explore` (grass clumps and leaves). The third game's terrains have none.

`scatter_terrain_foliage` follows the documented rules: `Density` meshes per terrain quad, at random points of it, where the material's weight (bilinear over the quad's vertices) reaches `AlphaMapThreshold`, with that weight as each one's chance. Hole quads get none. Each stands on the terrain mesh as built (on the decimated surface when the terrain is decimated), its Z axis turned from up towards the ground's normal by `SlopeRotationBlend`, at a random yaw. Its scale is uniform: a random value between `MinScale` and `MaxScale` times one between the uniform bounds. That rule is an assumption, because the struct's documentation could not be reached. The game's random sequence isn't reproduced, so the pattern differs from the game's while the density, coverage and sizes follow its data. Counts at full density reach 0.1 million on story maps (Eden Prime 81,000) and up to 6 million on a 2049 x 2049 uncharted world; `terrain_foliage` thins a terrain's foliage evenly to `FOLIAGE_BUDGET` (1,000,000) unless the import keeps every vertex.

**FoliageFactory.** The third game's `FoliageFactory` volumes (60 in the Legendary Edition: London `BioA_End001_*`, the Crucible, the Normandy's crash site `BioP_End003_Crash`, Rannoch's `BioA_GthN7A_*`, a multiplayer map) list `Meshes`, each with its `Component`, a `FoliageComponent` whose instances the editor stored: `InstanceStaticMesh`, `Material`, `LitInstances` (structs: `location` and `XAxis` / `YAxis` / `ZAxis`, the instance's world axes already scaled, three `StaticLighting` colours and `DistanceFactorSquared`). The 2012 game has the same. They import exactly: in London the instances stand on the meshes under them at 0.000 m.

### 3.12 Ambient Poses (`SFXModule_Gestures`, `SFXAmbPerfGameData`, `AnimNodeSequence`, `AnimTree`, looping `SeqAct_Interp`) ([`me3_io/ambient.py`](../me3_io/ambient.py))

**Gesture modules (the third game).** An `SFXStuntActor` or pawn lists its modules in `Modules`; one is an `SFXModule_Gestures` (`GestMod01`, archetype `<race>_ARC_MTR_Ambient.GestMod01` and the like). Its properties: `m_pPerfGameData` (an `SFXAmbPerfGameData`, mostly `BIOG_GesturesConfig.<name>`: `Working_on_Console`, `ArmsCrossed_Talking`, `OmniTool_Scan`), `m_nmDefaultPoseAnim` (a sequence name: `WI_OmniIdle`) and `m_pDefaultPoseSet` (a `BioDynamicAnimSet` holding it), `m_pAnimSetMgr`. A placed actor's module sets only what differs from its archetype's: the archetype's default is usually `DL_Idle`.

**`SFXAmbPerfGameData`.** `m_aPoses`: structs, one per pose, with `nmAnimSet` / `nmAnimSeq` (the pose's idle loop), `aGests` (gestures: `nmAnimSet`, `nmAnimSeq`, `nPlayChance`, `fPlayRate`, `fPlayWeight`, `bOneShot`), `aTrans` (transitions: `nDestPoseIndex`, `nmAnimSet`, `nmAnimSeq`, `nPlayChance`, `fBlendTime`), `nPoseChangeChance`, `nPlayGestureChance`, `fChoiceTimeDelay`. `m_nStartPoseIndex` (absent: 0; -1: the game picks), `m_aAnimsets` (the `BioDynamicAnimSet`s holding every sequence named), `m_bUseDynamicAnimsets`.

**`BioDynamicAnimSet`.** An `AnimSet` whose `m_nmOrigSetName` is the gesture set it stands for (`HMM_DP_ArmsCross`) and whose `Sequences` are the `AnimSequence`s used from it, named `<set>_<sequence>` (`BIOG_HMM_DP_A.HMM_DP_ArmsCross_DP_ArmsCrossedIdle`), with `m_pBioAnimSetData` for the bone names. They may be imports of sequences the map doesn't cook: the generic `HMM_DL_StandingDefault_DL_Idle` is in `GesturesConfig.pcc` (9 exports: that sequence, its set data and set, and the gesture runtime data). Race copies of a set (`HMF_`, `HSK_`) are cooked as `<RACE>_<set>_<sequence>`.

**Animation nodes (all three games).** A `SkeletalMeshActor`'s (and `SFXSkeletalMeshActor`'s) `SkeletalMeshComponent` names its `AnimSets` and, in `Animations`, an `AnimNodeSequence` with `AnimSeqName`, `CurrentTime` (seconds), `Rate`, `bPlaying` and `bLooping` (the engine's defaults: 0, 1, false, false; the crowd archetypes set both flags). The Citadel's crowds pose this way (`DP_RifleIdle`, `AM_Shopping`), with `CurrentTime` spreading them apart; shuttles (`Shuttle_Door_Anims` `state_closed`) and vehicles hold their states.

**Anim trees: lite pawns (the second game).** An `SFXSkeletalMeshActorMAT` (archetypes such as `biochar_omghub_litepawns.Skel_Asaris.Skel_Asari_Sitting04`) has no `Animations` node; its component's archetype names an `AnimTreeTemplate` (`BIOG_AnimTree_LitePawn.SuperLite_Sitting.BIOG_SuperLitePawn_O_Sitting04`, cooked into the level) and `AnimSets` (one `BioDynamicAnimSet` per gesture set it uses). The `AnimTree`'s `Children` (structs: `Name`, `Anim`, `Weight`, `bMirrorSkeleton`, `bIsAdditive`) lead to a `BioAnimNodeBlendByAction` (`Posture`, `Mount`, `DEAD!`, `Matinee`, `Gestures`, ...; the template's saved `Weight` is 1 on `Posture`) and then a `BioAnimNodeRandom` named `AmbientTwitches`: `RandomInfo` (one struct per child: `Chance`, `LoopCountMin` / `LoopCountMax`, `PlayRateRange`, `BlendInTime`, `bStillFrame`), `ActiveChildIndex` (the editor's last pick). Its children are `AnimNodeSequence`s or `BioAnimNodeSequence`s: the idle with chance 10 (a few trees 3 or 0.6) and the twitches with about 1. The dead (`SuperLite_Dead`) are a lone `AnimNodeSequence` (`DeadPose01`) that doesn't play. The 61 trees of the second game have four shapes: tree, action node, random node, sequence (55); tree, action node, sequence (3); tree, random node, sequence (3).

**Looping vignettes.** A Kismet `SeqAct_Interp` with `bLooping` plays its `InterpData` over and over, from the level's start. Two kinds of track put the actor to work:

- `BioEvtSysTrackGesture`: `nmStartingPoseSet` / `nmStartingPoseAnim` (the idle the actor holds: `HMM_WI_Asleep` / `WI_AsleepIdle`), `m_fStartPoseOffset` (seconds into it), `eStartingPose` / `ePoseFilter`, `m_aGestures` (keyed gestures, see 3.15) with `m_aTrackKeys` (`KeyName`, `fTime`), and the actor: `m_nmFindActor` with `m_eFindActorMode`. `ActorTrack_UseObjectPinForActor` takes the `SeqAct_Interp`'s variable link named `m_nmFindActor` (mostly `Owner`); without the mode (the enum's first value) the name is a Tag (`nor_yeoman_dancer`), `Player` the player. The sequence is cooked as `<set>_<sequence>` (`BIOG_HMM_WI_A.HMM_WI_Asleep_WI_AsleepIdle`), often in the persistent level only.
- `InterpTrackAnimControl`, as in cutscenes, on the group's actor (`GroupAnimSets` name its sets). The Matinee's `InterpLength` is the pass: 0.07 s to 0.09 s for the vignettes that only set a pose.

**Kismet external variables.** A sequence takes an outside variable through a `SeqVar_External` (`VariableLabel`, `ExpectedType`, `ParentSequence`). The holder of that sequence carries a variable link whose `LinkVar` is the external variable's object name (`SeqVar_External_0`) and whose `LinkedVariables` are the outside ones: the `Sequence` itself, or, for the second game's shared vignettes, a `SequenceReference` whose `oSequenceReference` is the sequence (the sequence's own link is then empty). 116 of the second game's 209 looping gesture tracks reach their actor this way.

**Race codes.** The body mesh's first name token (`HMM_ARM_CTHb_MDL`: `HMM`), the second for the Reapers' creatures (`RPR_HSK_NKDa_MDL`: `HSK`), `HMF` for asari.


---

### 3.13 Material graph archives (LegendaryExplorer) ([`me3_io/material_graph.py`](../me3_io/material_graph.py))

Cooking strips a `Material`'s expressions (3.4), but [LegendaryExplorer](https://github.com/ME3Tweaks/LegendaryExplorer) (Beta branch, GPL-3.0) ships the authored graphs of the Legendary Edition's materials: `LegendaryExplorerCore/Embedded/LE{1,2,3}MaterialGraphArchive.zip`. Its own renderer recompiles them, and for the third game they reproduce the shipping shaders byte for byte (4,017 of 4,019 ordinary materials, all 1,861 effects materials). The reader is a port of its `MaterialGraph{Archive,Columns,Payload,PropertyCodec}.cs`.

- **Zip.** `LE<n>Graphs-v4/index.br` and `graphs.br`, both Brotli. Blender's Python has no Brotli, so `tools/convert_graph_archives.py` repacks them once as `LE<n>.graphs.xz`: LZMA over `b"ME3GRAPH"`, `u32` version (1), `u32` index length, the index, then `graphs`.
- **Integers.** .NET 7-bit varints (`u7`). Signed values are zig-zag (`signed`), and `i7` is a varint cast to `int32`.
- **Index.** `u7` block count. Then, per block: its source package, then `u7` path count and the material paths (`Materials.Opaque_MM`). Each string is prefix-coded against the previous one of its kind (`u7` shared prefix length, `u7` length, bytes). Consecutive blocks with the same package are numbered 0, 1, …; a material's full path is `<package>.<path>`.
- **Columns (`graphs`).** `u7` block count, `u7` channel count, then per channel a field byte (`MaterialGraphColumns.Field`, 39 values) and a class-name string. Next, per channel, the blocks it occurs in (`u7` count, then gaps), then each occurrence's byte length. The data follows, channel by channel. One block is a small Unreal package of up to 64 graphs from one source package. Its names, imports (package file, class, outer, name) and exports (class, parent, descriptor bits `Public`/`ExtendedHeader`/`RawData`/`AbsoluteParent`/`ExplicitName`, name, archetype, super, flags) each read from their own field's column, and so do the tagged properties. A property stream is a sequence of `MaterialGraphPropertyCodec.Kind` values (34: `Int`, `Float`, `Object`, `Name`, `Enum`, `Struct`, `LinearColor`, arrays, and `ExpressionReference` / `ExpressionMask` for expression inputs), with the property name, static index and value in their own columns.
- **Graphs.** The `Material` (or `DecalMaterial`) export's properties hold its inputs (`DiffuseColor`, `Normal`, …) as `ColorMaterialInput`-style structs: `Expression` (an export reference) and `Mask`/`MaskR`…`MaskA`. Its expression exports are its children, with the authored properties (`ParameterName`, `DefaultValue`, `Texture`, `Coordinates`, …). Their class names are the engine's (`MaterialExpressionMultiply`) and BioWare's (`BioMaterialExpressionSpecPower`, which multiplies by 100).
- **Coverage.** Materials in 150 sampled level packages per game whose root master is in the archive (the run-time `CombinedEffect` variants left aside): 3,192 of 3,195 in the first game, 3,548 of 3,550 in the second and 15,849 of 15,850 in the third. In the 2012 game, 17,192 of 17,226 match the third game's archive by path. A material instance is matched to its graph by its root `Material`'s full path (`MaterialData.root_path`). The match is refused when the cooked master has a parameter the graph lacks, which can happen when the 2012 copy differs.

---

### 3.14 Cinematic Stages (`BioStage`, `BioStageType`) ([`me3_io/stage.py`](../me3_io/stage.py))

A `BioStage` is the rig a conversation plays on. Its skeletal mesh (`ST_*_mesh`, through the stage's mesh component) has one bone per camera and one per performer mark: `Node1`, `node11`, … for the actors a conversation's Node links bind, `pup1`, … for its puppets. A camera sits on the bone its tag names, in the mesh's reference pose, and looks down the bone's +X with +Z up, as a UE3 camera actor does. Composed with the stage's placement, this puts the camera in the world.

**Third game.** The camera list is on the placed stage (or its archetype): `m_aCameraList`, an array of `BioStageCamera`:

| Field | Type | Meaning |
| --- | --- | --- |
| `nmCameraTag` | Name | The camera's bone (`cam2_1_1`: the FName `cam2_1` with number 2) |
| `fFov` | Float | Horizontal field of view, degrees |
| `fNearPlane` | Float | Near clip plane, UE3 units |
| `tDOFData` | Struct | `bEnable`, `fFocusDistance`, `fFocusInnerRadius`: the focus alone, no blur amounts |
| `fHeightDelta`, `fPitchDelta`, `fYawDelta` | Float | Adjustments: units up, degrees added to the camera's pitch and yaw (`camera_frame`); zero on all 4,201 cameras of the Legendary third game |
| `bDisableHeightAdjustment` | Bool | Turns off the game's height adjustment for the camera |

**First two games.** The stage names a `BioStageType` in `Type` (own or its archetype's). The type holds `m_Mesh` and `m_CameraList`, whose `BioStageCamera` entries have `sCameraTag`, `fFov`, `fNearPlane` and `tDOFData` as above. The stage adjusts them in `m_CameraCustomList`, an array of `BioStageCameraCustom`: `m_sCameraName` (a string, matched to the tag case aside) and `m_fCameraHeightDelta`, `m_fCameraPitchDelta`, `m_fCameraYawDelta`, `m_fCameraFOVDelta`, `m_fCameraNearPlaneDelta`, `m_fCameraFocusInnerRadiusDelta`, `m_fCameraFocusDistanceDelta`, `m_bDisableHeightAdjust`.

**The first game's marks.** Its 34 stage meshes (every third level package) all have `Node1` and `Node2`; three- and four-person stages add `node3` and `Node4`, and most add `Pup1_1`, `Pup1_2` (about 1 to 1.6 m behind `Node1`, facing the same way) and `Pup2_1`, `Pup2_2` (behind `Node2`). The cameras are named for the mark they frame: `camN_*` aims at `NodeN` (on `sta20_human_ambassador_enter`'s stage every `cam3_*` is within 9° of `node3` at head height, `cam3_1_1` within 2°; `cam1_*` frame `Node1` with the `Pup1` marks behind it). An NPC owner usually stands on `Node2` in the level already (Avina, the Wards hanar: 3 and 9 units off), not always (Udina, owner of `sta20_human_ambassador_enter`, is placed 1.9 m from it, for the other stage in the room).

`stage_cameras` returns `StageCamera`s with the FOV, near-plane and focus deltas added, and the height, pitch and yaw deltas summed (type and custom list). `camera_frame` applies those to the camera's bone frame: the height delta raises it along the stage's up axis, in units, and the pitch and yaw deltas are degrees added to its rotator. The game applies them in native code, so this reading was checked against the marks, not the game. Over the cameras with deltas (351 in the first game, 887 in the second), the view aims nearer a mark 80 units up with them (median 14.0° to 11.9°, and 12.3° to 11.8°). Lowering instead, or pitching the other way, aims worse; the sign of the yaw is not settled by this measure. The game's own height adjustment (off with `bDisableHeightAdjustment` / `m_bDisableHeightAdjust`) is not applied. In the Legendary Edition, 436 of the first game's 447 placed stages and 402 of the second game's 446 find their cameras through `Type` (34 of the second game's name a type in a package that isn't there).

### 3.15 Conversations (`BioConversation`, `SFXSeqAct_StartConversation`, `BioEvtSysTrackSwitchCamera`) ([`me3_io/conversation.py`](../me3_io/conversation.py))

A conversation is started in a level package and stored in the level's `_LOC_` package (`<level>_LOC_INT` for English).

**Start action.** `SFXSeqAct_StartConversation` (the first game: `BioSeqAct_StartConversation`) is a Kismet action. `Conv` is an object reference to the `BioConversation`, an import in the level package (`cat002_shuttle_ride_m_d.cat002_shuttle_ride_m_dlg`). Its variable links bind the cast:

| Link | Binds |
| --- | --- |
| `Stage` | The placed `BioStage` (a `SeqVar_Object`, or a `BioSeqVar_ObjectFindByTag` naming its Tag) |
| `Owner` | The conversation's owner: a placed actor, or a squad mate by tag (`hench_liara`) or by `SFXSeqVar_Hench`, given at runtime |
| `Node1` to `Node11` | The actors standing on the stage's marks of the same name: the player (`SeqVar_Player`), placed actors, squad mates. The owner is usually on one of them too |
| `Puppet*`, `Extras` | Puppets and background actors |

**The conversation.** `BioConversation`'s properties:

| Property | Type | Meaning |
| --- | --- | --- |
| `m_StartingList` | Array of Int | Entry indices the conversation can open with |
| `m_EntryList` | Array of struct | What the other characters say: `ReplyListNew` (`nIndex` into `m_ReplyList`, a `Category`, a paraphrase), `nSpeakerIndex` (-1 the owner, -2 the player, else an index into the speaker list), `nListenerIndex`, `srText` (a string reference into the talk tables), `nExportID`, `nCameraIntimacy`, `bAmbient`, `bNonTextLine`, conditions and plot transitions |
| `m_ReplyList` | Array of struct | What the player says: `EntryList` (entry indices), `ReplyType`, `srText`, `nExportID`, the same flags |
| `m_aSpeakerList` | Array of Name | Speaker tags (third game). The first game's `m_SpeakerList` is an array of structs with `sSpeakerTag`; the second game's conversations keep no speaker list |
| `MatineeSequence` | Object | The Kismet sequence of the lines (`Node_Data_Sequence`). The first game: `m_pEvtSystemSeq` |

`nExportID` ties a node to its line: the sequence holds a `BioSeqEvt_ConvNode` per line, whose `m_nNodeID` is that id and whose output links start the line's `SeqAct_Interp` (directly, or through a `SeqAct_Delay`), and so its `InterpData`. Nodes without an event (most replies on the wheel, and `bNonTextLine` entries) take no time. Events of other conversations in the same package carry other ids; the reader only follows those inside the conversation's sequence.

**A line's `InterpData`** is a Matinee like the cutscenes (3.7), with these differences:

- Groups find their actors by name at runtime in `m_nmSFXFindActor` (and gesture tracks in `m_nmFindActor`): `Owner`, `Player`, `Node1` …, squad mates (`hench_*`), or a level actor's Tag (cameras placed in the level as `shuttle_cam1`). The first game's gesture tracks name theirs in `sActorTag`, a string (`BioEvtSysTrackLookAt` and `BioEvtSysTrackSetFacing` in `m_sActorTag`): its lines have no actor groups, only the `Conversation` group with a gesture track per actor (`Owner`, `hench_humanmale`, a level actor's tag; at most one track per line has no tag, the player). Over every third `_LOC_INT` package: 3,890 `Owner`, 3,094 empty, 2,918 squad mates. The reader keeps it in `InterpTrack.actor_tag`, apart from `find_actor`; only conversation lines use it (outside them, in level packages, it names `Owner` or `Actor01`, never the track's own group, and is left alone).
- The `SeqAct_Interp`'s `Anchor` link is empty: anchored Move keys (`IMF_AnchorObject`) sit on the conversation's stage.
- `BioEvtSysTrackSwitchCamera` picks the stage camera. It keeps the cameras in `m_aCameras` (`nmStageSpecificCam`, the stage camera's tag, with `bForceCrossingLineOfAction` and `bUseForNextCamera`) and their times in `m_aTrackKeys` (`fTime`), paired by index. In a sample of the third game's English packages (every 15th), 756 of the 779 such tracks sit on the group named `Conversation`.

- `BioEvtSysTrackGesture` keys gestures and pose changes in `m_aGestures`, paired by index with `m_aTrackKeys` (`fTime`); see *Gestures* below. An actor can have several gesture tracks, alternatives the game picks by the track's `ActiveCondition` (the player's `ETAC_BioSingleHandWeapon` pistol or `ETAC_BioDualHandWeapon` rifle variant).

**The first game's cast** (`conversation_builder.tagged_performer_groups`). Its start action (`BioSeqAct_StartConversation`, `StartConversation.first_game`) binds only `Owner` and `Stage`, so the line's gesture tracks are what names its actors, and the game stands them on the stage's marks (3.14). Over every second design package (168 conversations on a stage, 10,050 lines), the tracks name the owner 5,123 times, the player 4,321, squad mates 2,311 and other characters 1,385. Of these, 1,294 are in the conversation's speaker list (`m_SpeakerList`: 732 its first non-squad speaker, 362 its second), and 893 are placed in the start action's own package. The importer stands the player on `Node1`, the owner on `Node2`, and the other characters on `node3`, `Node4` … in speaker-list order, squad mates left out. That order is inferred, not read: `sta20_captain`, the ambassador conversation's first speaker, is who its `cam3_*` shots frame, and its second, the quarian, speaks over `cam4_*`. Squad mates the game spawns go on `Pup1_1` and `Pup1_2`. 55 lines name three or more (all the squad mates who might be in the party, Wrex's line four), and the first two named are taken.

**What the view shows** (`view_cuts`). Every line that both cuts and switches cameras (235 sampled in the third game) starts with a director cut. The stage camera is live while the director's last cut went to the `Conversation` group (or to any group carrying a SwitchCamera track), and from the start in a line with no cuts. While it is live, each SwitchCamera key cuts to its camera. A cut to another group shows that group's camera. A key at the same time as a cut is taken with it.

Coverage in the Legendary Edition (all level packages, English):

| | Third game | Second game | First game |
| --- | --- | --- | --- |
| Start actions | 1,460 | 1,441 | 749 |
| Conversations found (no start's conversation missing) | 1,190 | 1,158 | 627 |
| Stages linked / found | 643 / 643 | 493 / 492 | 361 / 360 |
| Lines (nodes with a Matinee) / nodes | 35,683 / 60,751 | 26,488 / 39,183 | 27,158 / 40,625 |
| Stage cameras the lines use / found on their stage | 9,187 / 9,059 | 14,218 / 13,647 | 9,855 / 8,535 |

The cameras not found are named by lines the stage has no camera for (a conversation's lines can be shared by stages), or sit on stages whose type is in a package that isn't there.

**Gestures** (`matinee.GestureKey`, `me3_io/gestures.py`). Each `m_aGestures` entry is a struct:

| Field | Meaning |
| --- | --- |
| `nmGestureSet`, `nmGestureAnim` | The gesture played (a sequence of the set, `<set>_<anim>` in the dynamic AnimSets) |
| `fStartOffset`, `fEndOffset`, `fPlayRate` | The part played: from `fStartOffset` seconds in to `fEndOffset` seconds before the end, at the rate. A gesture lasts (length − start − end) / rate; chained keys meet their next key to within a frame |
| `fWeight`, `fStartBlendDuration`, `fEndBlendDuration` | Blend over the pose, and its fades |
| `nmPoseSet`, `nmPoseAnim` | A pose change: the idle the actor holds from here |
| `nmTransitionSet`, `nmTransitionAnim`, `fTransBlendTime` | The transition into the new pose (with the key's offsets and rate), or the blend time when `bSnapToPose` |
| `bChainToPrevious`, `aChainedGestures` | The key continues the previous one's sequence (indices of the chained keys) |
| `bPlayUntilNext`, `bOneShotAnim`, `bTerminateAllGestures`, `bInvalidData` | Repeat until the next key; play once; stop the others; an editor's broken key (left out) |
| `ePose`, `ePoseFilter`, `eGesture`, `eGestureFilter` | Editor categories |

Over the `_LOC_` packages (English): the third game 50,424 keys on 28,234 of 47,611 tracks (41,791 gestures, 8,396 pose changes), the second 36,841 (31,212, 5,367), the first 40,451 (37,872, 2,619). The gesture sets' sequences are full-body (every bone of the set's `BioAnimSetData`), and wander gestures carry root motion on `Root`. A sequence imported from a gesture package the Legendary Edition doesn't ship (`BIOG_HMM_DL_A`) finds its bone list in `GesturesConfig`.

**Squad mates.** A start action or a group names a squad mate by tag (`hench_<name>`), and the third game's `SFXSeqVar_Hench` by priority (`m_aRealPriorities`: `hench_garrus`, `hench_kaidan`, …; empty for the squad's first or second slot, `m_bFirst` / `m_bSecond`). No level package has them. The game streams in the henchman package `BioH_<Name>_00` (`BioH_Liara_00`, the second game's `BioH_Vixen_00` for Miranda), a small level with the squad mate's pawn placed in it (`SFXPawn_Liara`), whose body, head, hair and headgear come through its archetype (`char_henchmen.Archetypes.Liara.VariantA.LiaraA_Combat`). The second game's pawns carry the `hench_*` tag; the third game's don't. Other variants of the package (`_01` …, `_Explore`, `_NC`) dress the squad mate for a mission. The first game has no henchman packages: its squad mates are pawn types built from their appearance (3.17).

### 3.16 Decals (`DecalActor`, `DecalComponent`) ([`me3_io/decal.py`](../me3_io/decal.py))

A `DecalActor`'s `Decal` property names its `DecalComponent` (archetype: the class default). The component's properties hold the cooked projector frame and the mapping: `HitLocation`, `HitNormal` (towards the projector; the actor's X axis is `-HitNormal`), `HitTangent`, `HitBinormal`, `Width` / `Height` (default 200), `TileX` / `TileY` (1), `OffsetX` / `OffsetY` (0), `NearPlane` / `FarPlane` (0 / 300), `BlendRange` (89.5°, 180°), `SortOrder`, `DecalMaterial` (a `DecalMaterial` or an instance of one), `DecalReceivers` / `Filter` (editor lists), `LightingChannels`. The actor's `location` property is not the decal's place: `HitLocation` is.

After the properties comes the binary, as LegendaryExplorer's `DecalComponent` converter reads it:

| Field | Type | Notes |
| --- | --- | --- |
| `StaticReceivers` | `TArray` | One entry per surface the decal was cooked onto |
| ↳ `Component` | `int32` | The receiving `PrimitiveComponent` (an export of the same package) |
| ↳ `Vertices` | bulk array (element size, count) | 28 bytes: `Position` (3 floats, the receiver's local space), `TangentX`, `TangentZ` (packed normals), `LightMapCoordinate` (2 floats). The original first two games used 52 bytes, adding `ProjectedUVs` after the normals and `NormalTransform1` / `2` at the end; every Legendary game uses 28 |
| ↳ `Indices` | bulk array of `uint16` | Triangle list |
| ↳ `NumTriangles` | `uint32` | |
| ↳ `LightMap` | as a static mesh component's (3.6) | The decal's own light-map: none, or a vertex light-map (types 1 and 3 seen) |
| ↳ `ShadowMap1D` | `TArray<int32>` | 28-byte layout only |
| ↳ `Data`, `InstanceIndex` | `int32`, `int32` | 28-byte layout only |

Checked over 150 sampled level packages per game (`E:\tests\ME3_Blender_20261211_decals\survey.py`): every component parses to the end of its export. The `DecalActor`s are 216 (2012 game), 38, 232 and 424 (Legendary 1, 2, 3). Every cooked receiver is the `StaticMeshComponent` of a `StaticMeshActor`, never a collection's component, terrain or BSP. 25, 2, 23 and 68 decal actors have no receivers. The other `DecalComponent`s are run-time templates (`SFXPhysicalMaterialDecals`, `BioParticleModuleCollisionDecal`).

**Mapping.** The decal vertex factory (`FLocalDecalVertexFactory`; the base-pass shaders of a decal material in the Legendary Edition's `RefShaderCache-PC-D3D-SM5.upk`, the same in the first and third games) computes, for a vertex at P:

    UV    = 0.5 + (OffsetX, OffsetY) - ((P - HitLocation) . HitTangent * TileX / Width,
                                        (P - HitLocation) . HitBinormal * TileY / Height)
    depth = (HitLocation - P) . HitNormal
    fade  = saturate((N . HitNormal - a) / (b - a)),  (a, b) = the cosines of BlendRange, ordered

and the pixel shader discards a pixel where `u (1 - u) < 0`, `v (1 - v) < 0` or `depth > FarPlane`. Translucent and modulate decal materials multiply by `fade` (modulate as a lerp towards 1); opaque and masked ones ignore it. The cooked receiver triangles already lie inside the decal's box (`|(P - HitLocation) . HitTangent| <= Width / 2`, and likewise for the binormal, with a median overshoot of 0.000), so the discard matters only for receivers moved since the cook (a few percent; up to 120 box half-widths off) and for decals whose `Tile` / `Offset` move the 0-1 square: the first game's `BIOA_WAR50_13_LAY` has 21 pothole decals with `TileX` 0.35 and `OffsetX` 0.68, whose UVs (1.005 to 1.355) lie wholly outside it, so its shader draws none of them. In the other three games 96 to 100% of decals use tile 1 and offset 0 (in the first, 13 of the 38 sampled).

### 3.17 First- and second-game appearances (`BioPawnType`, `Bio_Appr_Character*`) ([`me3_io/appearance.py`](../me3_io/appearance.py))

The first game's placed pawns are cooked with their meshes and material instances on their own components (`BioPawn` `Mesh`, `m_oHeadMesh`, hair). A pawn the game spawns, its squad mates first of all, is built at runtime from a pawn type (`BioPawnType`, `BioPawnChallengeScaledType`) and its appearance. Each squad mate's type is cooked, with its appearance objects, into `BIOG_<Name>_Hench_C`: `hench_asari` (Liara), `hench_humanfemale` (Ashley), `hench_humanmale` (Kaidan), `hench_jenkins`, `hench_krogan` (Wrex), `hench_pilot` (Joker), `hench_quarian` (Tali), `hench_turian` (Garrus). The tags the cutscenes and conversations use are the type's name, sometimes with a place after it (`hench_asari_storage`, `hench_pilot_cockpit`); the three `hench_away*` tags name the player's current squad.

| Object | Properties read |
| --- | --- |
| Pawn type | `m_oAppearance` (`Bio_Appr_Character`), `m_oAppearanceSettings` (`Bio_Appr_Character_Settings`), `m_oMorphFace` (`BioMorphFace`, 3.9; optional) |
| `Bio_Appr_Character` | `Body` (`Bio_Appr_Character_Body`), `Head` (array of `Bio_Appr_Character_Head`) |
| `Bio_Appr_Character_Body` | `AppearancePrefix` (`HMF_ARM`); `Armor`: an entry per armour type, in the order `NONE`, `CLOTHING`, `LIGHT`, `MEDIUM`, `HEAVY`, with `ArmorType`, `m_meshPackageName`, `m_materialPackageName` and `Variations` (one per model: `NumVariations` material configs of `MaterialsPerVariation` materials, `m_bHasHeadGear`); `m_oHeadGearAppearance` |
| `Bio_Appr_Character_Settings` (a component) | `m_oBodySettings`: `m_eArmorType`, `m_nModelVariant`, `m_nMaterialConfig` (absent: the first), `m_oHeadGearSettings`, `m_bIsHeadGearLoaded` / `Hidden`; `m_oHeadSettings`: `m_nHairAppearance` |
| `Bio_Appr_Character_Head` | `m_oModelMesh`, `m_aMaterialConfig` (per config, `m_aMaterials` by slot; empty: the mesh's own), `m_aHairAppearance` |
| `Bio_Appr_Character_Hair` | `m_oModelMesh` (absent for Kaidan, whose morph has the mesh), `m_aMaterials` |

The body's mesh and materials are named, not referenced. With the armour type's code `T` (`NKD`, `CTH`, `LGT`, `MED`, `HVY`), the model letter `v` (model variant 0 is `a`) and the 0-based material config `c`:

    <m_meshPackageName>.<T><v>.<AppearancePrefix>_<T><v>_MDL
    <m_materialPackageName>.<T><v>.<AppearancePrefix>_<T><v>_MAT_<c + 1><a, b, … one per material>

Liara: `biog_hmf_arm_cth_r.CTHh.HMF_ARM_CTHh_MDL` with `HMF_ARM_CTHh_MAT_5a` (clothing, model 7 of 8, whose `NumVariations` is 7, config 4). Tali: `BIOG_QRN_ARM_LGT_R.LGTa.QRN_FAC_ARM_LGTa_MDL`, two materials (`_MAT_1a`, `_MAT_1b`), her suit and mask in one mesh with no head. Every name the eight types give resolves, and the placed pawns' cooked components use the same names (`BIOG_HMM_ARM_CTH_R.CTHb.HMM_ARM_CTHb_MDL`). The body hangs 88 units below the actor, as the placed pawns' body components (`Translation`).

The head: a type with a morph face takes the morph's base head (its vertices and material parameters, 3.9) and hair mesh. Otherwise the head appearance's model is the head: Ashley's own `HMF_HED_PRO_Ashley_MDL_LOD0`; Garrus's turian base head with his `TUR_HED_PROGarrus_MAT_1a`, his visor as hair (`TUR_HIR_VSRb_MDL`). The head appearance whose model is the morph's base head (else the first) gives the head's materials (Wrex's `KRO_HED_PROWrex_MAT_1a` on the base krogan head) and the hair appearance (`m_nHairAppearance`: Joker's is his cap). The morph's parameters apply over these materials and the hair's, as they do over a base head's own.

Headgear (`Bio_Appr_Character_HeadGear`: `m_aArmorSpec` per armour type, with `m_nmPackage`, `m_nmPrefix` (`TUR_HGR`) and per model `m_bIsHeadHidden` / `m_bIsHairHidden`; the mesh is named as the body's) is left out. The game shows it where the level asks for it (hostile atmospheres), and a turian's or krogan's medium or heavy headgear replaces the head (`m_bIsHeadHidden`).

**A model the game doesn't have.** A few types ask for a model variant or an armour type no package holds a mesh for (Matriarch Benezia, the ERCS guards, the zombie husks, the League of One, some krogan and quarians). The armour type's first model is used instead, then the first model of the appearance's other types.

### 3.18 Character templates and armour pieces (`SFXModule_Armour`) ([`me3_io/characters.py`](../me3_io/characters.py), [`me3_io/attachments.py`](../me3_io/attachments.py))

**Templates.** The third game spawns a character from an actor archetype saved in a package folder (`Char_Enemies.Archetypes.Cerberus.Atlas` in `SFXPawn_Atlas`, class `SFXPawn_Atlas`; `BioChar_CitHub.Archetypes.cithub_kasumi_Con`, a `SFXStuntActor`), with its mesh components, their material instances and its modules inside it. The first two games spawn one from a pawn type (3.17).

**Armour pieces.** An actor's `Modules` may hold an `SFXModule_Armour` with up to eight `ActiveArmour` entries (`SFXArmourPiece`). The game attaches each piece's mesh to the body when the actor spawns, and no component of the actor names it, so an actor read from its components alone lacks them: the Atlas its canopy, the canopy's glass and five plates, the Guardian its shield, the Phantom its sword, the Engineer its turret pack, the Brute its plates.

| Property | Meaning |
| --- | --- |
| `Mesh` | A `StaticMesh`, or a `SkeletalMesh` rigged on the body's skeleton |
| `DestroyedMesh` | What replaces it once shot off (the shattered canopy) |
| `AttachSocket` | The body mesh's socket it sits on, or: |
| `BoneName`, `RelativeBoneLocation` / `Rotation` / `Scale` | The bone it follows, and where on it |
| `bStartsDetached` | Not worn at first (armoured Husks and Cannibals) |
| `bMeshStartsHidden` | Never seen: a shape to shoot at (the Ravager's sacks) |

A placed actor's module, its pieces and each piece's properties come from the archetype chain where the copy sets none, element by element for the array. Components an actor shows only once damaged or shielded are named by its own properties: `PSC_BrokenCockpit`, `InvisShieldMesh`.

**Level names.** The save-game list names a place by its map: the third game's `Coalesced.bin` and the second's `Coalesced_INT.bin` hold it as `AreaData` in `[SFXGame.SFXSFHandler_Save]` (map name and string id), the first game's `Engine.pcc` in the 2DA tables `AreaMap_AreaMap`, `GalaxyMap_Map` and `GalaxyMap_Planet`; the strings are in the `.tlk` talk tables (the first game: `BioTlkFile` exports). [`tools/build_level_names.py`](../tools/build_level_names.py) reads all of them.
