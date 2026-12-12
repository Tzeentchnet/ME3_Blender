# Work done: `io_scene_me3`

**Updated:** 2026-12-11 · **Open work:** [ROADMAP.md](ROADMAP.md)

This page is the record of finished work. It was split out of the [roadmap](ROADMAP.md), which now lists only what is open. Sections 1 to 4 come from the review of commit `6a65f01` (branch `audit-fixes`, 2026-12-09) and keep its item names: 3.x for the findings of the 1.0.0 audit (its report, `docs/AUDIT.md`, was removed once every finding was closed; it is in the history at commit `056130b`), N1 to N7 for the findings of that review, and the release numbers. Section 5 is the Legendary Edition work. Effort: **S** = under a day, **M** = a few days, **L** = a week or more.

Where a finished item left something open, the roadmap carries it.

---

## 1. Audit findings

Every finding of the 1.0.0 audit (2026-12-09, of commit `19d25bf`) is closed.

| Audit item | Status | Notes |
| --- | --- | --- |
| 3.1 Virtual `BioT_*` texture imports | ✅ Fixed | Lazy object-path index over the level's hint packages; hints are part of the cache key |
| 3.2 Generic tint picks emissive/specular | ✅ Fixed | Non-diffuse names are skipped, and so are near-black tints over a texture |
| 3.3 Models import buries characters | ✅ Fixed | Static meshes go into an excluded `_EffectMeshes` collection |
| 3.4 SFAR uncompressed tail block | ✅ Fixed | |
| 3.5 Hard-coded install path | ✅ Fixed | Lookup order: scene → preference → auto-detect |
| 3.6 "Norm" in diffuse names | ✅ Fixed | Whole-word token matching |
| 3.7 DLC TFC reads decompress the whole TFC | ✅ Fixed | `SfarArchive.read_file_range` decodes only the blocks a read spans, with a 64-block LRU. Largest DLC TFC (`Textures_DLC_HEN_PR`, 69 MiB): 2.6 ms per texture read, was 1.37 s |
| 3.8 Silent errors | ✅ Fixed | The last three silent blocks (Level actor list, `FMaterialResource` tail, override vertex colours) now go to the issue log. None fire on `BioP_Nor`'s 112 levels or 633 sampled materials. The remaining `except` blocks are format probes that fall back to another layout |
| 3.9 Animation timing | ✅ Fixed in 1.0.1 | Keys are resampled onto whole scene frames from the 30 fps source and sped up by `RateScale`. Each Action has its own frame range, and the scene frame rate is left alone |
| 3.10 Duplicate assets, memory | ✅ Fixed | `BioP_Nor`: ~8 s / 1.6 GB (was 494 s / 6 GB). Sub-item 4 (clear `_RESOLVER_CACHE` on unregister) fixed in 1.0.1 |
| 3.11 d | ✅ Fixed | LZO decoder removed: all 3,580 ME3 PC packages use zlib. LZO packages and LZO texture data raise `NotImplementedError` |
| 3.11 h | ✅ Fixed | *Hidden Actors* option (sidebar and File → Import). Hidden instances go into an excluded `<level>_Hidden` collection. An actor's `bHidden` now also marks its components, which only carried `HiddenGame` before. Hidden meshes are common on the Normandy (most `BioA_Nor_*` rooms have some) |
| 3.11 j | ✅ No change needed | Checked 87 skeletal meshes (355,145 vertices): every vertex's byte weights sum to exactly 255, and no vertex lists a bone twice. Blender's Armature modifier also normalises at deform time |
| 3.11 k | ✅ Fixed | Instances keep the shared mesh; per-instance colours (override vertex colours and vertex light-maps) come from one point-only data mesh per import through a Geometry Nodes modifier. `BioP_Nor` with Baked Lighting: 843 meshes (was 7,765), saved file 91 MB (was 104 MB), reopening uses 1.83 GB (was 2.13 GB). Evaluated colours match the old copies on all 6,924 affected objects |
| 3.11 a, b, c, f, g | ✅ Fixed in 1.0.1 | Dead code and comments removed, `level.py` helpers merged, empty skeletal meshes skipped, the 4096 px option is labelled as a cap |
| 3.11 e, i | ✅ Fixed | |
| 3.12 Portable tests | ✅ Fixed | Tests read `ME3_ROOT` / `ME3_TEST_OUT` and skip without game data, and `tests/unit` runs without game data or Blender |

---

## 2. Review findings

### N1 [High] Imported animations are lost when the file is saved (verified) ✅ Fixed in 1.0.1

`blender_import/anim_builder.py` assigns each new Action to the armature, which unassigns the previous one. Nothing gives the earlier Actions a user, so Blender drops them on save.

**Evidence** (Blender 5.2.2, real operators): imported `BioH_Liara_00` models, then **Import Animations** with *Max Sequences = 3*:

```
actions (users, fake_user): {'CB_CoverNeutral': (0, False), 'CB_CoverNeutral.001': (1, False), 'CB_CoverNeutral_Nav': (0, False)}
after save + reload: ['CB_CoverNeutral.001']
```

Only 1 of 3 Actions survives. A user who imports a full AnimSet and saves keeps only the last sequence.

**Fix (S):** set `action.use_fake_user = True` on every imported Action. Optionally also push each Action to an NLA track (muted) so they can be browsed and blended.

### N2 [Medium] Action names collide and lose their AnimSet ✅ Fixed in 1.0.1

Actions are named after `SequenceName` only. The run above produced `CB_CoverNeutral` and `CB_CoverNeutral.001` from different AnimSets, and the user can't tell which is which.

**Fix (S):** name Actions `<AnimSet>.<SequenceName>` (or store the AnimSet in a custom property and in the action's slot name).

### N3 [Medium] Materials and textures are rebuilt on every import in the same session ✅ Fixed

`MaterialBuilder` and `MeshBuilder` are created per operator call, so their caches start empty every time. Importing two characters, or a level and then a sub-level, decodes and packs every shared texture again (`Image.001`, `Material.001`, …).

**Fix (M):** store the canonical object key (`ME3Package.canonical_object_key`) as a custom property on every Image, Material and Mesh, and look it up in `bpy.data` before building. That also makes re-imports into an existing `.blend` reuse assets.

**Outcome:** Done for Images, Materials (including placeholders) and static Meshes (`blender_import/reuse.py`). The `me3_key` property adds the settings that change the result: the texture cap for images, and textures on/off plus the cap for materials and meshes. Per-instance vertex colours no longer copy meshes (3.11 k). Re-importing `BioP_Cat002` with 5 sub-levels (948 instances) into the saved and reopened test file adds no meshes, materials or images. Skeletal meshes are still built per import: their armature sharing has its own rules, and a character is rarely imported twice.

### N4 [Medium] Light colours are not linearised, and attenuation is ignored ✅ Fixed (light colour, archetypes, cutoff distance)

- `level.py: _extract_light_from_component` divides `LightColor` (an 8-bit sRGB `FColor`) by 255 and uses it as linear RGB. UE3 converts it with the sRGB curve. Saturated light colours come out washed out.
- `Radius` only drives `shadow_soft_size`. It should set the light's cutoff distance (`use_custom_distance` / `cutoff_distance`) so lights stop where they stop in game. `FalloffExponent` is ignored.
- `SkyLightComponent` returns `None` and is dropped, so levels have no ambient term. That's one reason interiors look darker than in game.

**Fix (S-M):** sRGB→linear on `LightColor`; map `Radius` to the cutoff distance; turn `SkyLight` (`LightColor`, `Brightness`, `LowerColor`) into a World background colour.

**Outcome:** Fixed, with two corrections from a survey of 60 level packages:

- **SkyLight is not the cause of dark interiors.** There are only 4 `SkyLightComponent`s, and the sampled ones are disabled (`bEnabled = False`). Ambient light most likely comes from the baked lightmaps (most lights carry `bHasLightEverBeenBuiltIntoLightMap`), so the baked-lighting mode (1.2) is the likely fix. SkyLight import was dropped.
- **A larger bug turned up:** light settings were read from the component only. Components store just the values that differ from their archetype, so lights placed from a template lost colour, brightness and radius (20 of 20 lights in `BioA_Cat002_050Shuttle` use templates). In addition, the fallbacks did not match the engine (radius 500 instead of 1024, inner cone 20° instead of 0°), and `Brightness = 0` was read as 1.0. Settings now come from the component, then its archetype chain, then the `Engine.pcc` class defaults.

`LightColor` uses UE3's 2.2 curve. `Radius` sets the EEVEE cutoff distance. The 10 W minimum on point and spot lights is gone. Each light keeps its UE3 brightness, radius and falloff exponent as custom properties. `FalloffExponent` still has no Blender equivalent.

### N5 [Medium] All streaming sub-levels are imported at once ✅ Fixed

A `BioP_*` import takes every streaming sub-level (minus `_LOC_` and `BioS_*`), with only a BioD on/off switch. ME3 hubs stream sub-levels in and out by plot state, so some sub-levels are alternative versions of the same space and probably overlap when all are loaded. There's no way to pick a subset without importing BioA levels one by one.

**Fix (M):** after selecting a `BioP_*` level, list its streaming levels as a checklist in the sidebar, with their names and kinds, so users can pick them.

**Outcome:** Done. Selecting a `BioP_*` level fills a checklist of its streaming sub-levels (same exclusions as before: `_LOC_`, `BioS_*`, repeats), with a filter field and All / None / Invert. `BioD_*` entries start ticked according to *Design Levels*; packages missing from the install are greyed out and unticked. The selection logic is `level.select_streaming_levels`, shared by the importer and the list, and unit-tested.

### N6 [Low] Smaller gaps

Five of the six are fixed. Item c (game tangents) is open and on the [roadmap](ROADMAP.md).

| # | Location | Issue |
| --- | --- | --- |
| a | `anim_builder.py: _interp_*_at_frame` | Linear scan of all keys for every frame (O(frames × keys)) in pure Python. Use `bisect`, or vectorise with NumPy. |
| b | `anim_builder.py` | Per-frame samples are inserted with the default Bézier interpolation. Set `LINEAR` so curves match the sampled data exactly. |
| d | `blender_manifest.toml` | No `[permissions]` (the add-on reads the game folder directly, so it needs `files = "…"`), no `tags`, no `website`. Required or recommended before publishing on extensions.blender.org. |
| e | `ui/panels.py` | The level list shows lower-cased index keys (`biop_nor`) instead of the real file names. |
| f | `tests/test_blender_import.py` | Only one Action is ever built, which is why N1 went unnoticed. Fixed in 1.0.1: the multi-sequence step builds 4 Actions and checks them after save/reload. |

### N7 Baked lighting: first version

**Found:** ME3 has seven light-map types, not just UE3's `LightMap2D`: 1-2 are stock UE3 directional (vertex / texture), 3-6 are BioWare's ("vector" and "simple", vertex / texture). In 40 sampled levels, 44% of light-mapped components are vertex light-maps (types 1 and 3), and type 4 is the most common type. The old LODData walk gave up on types 3 and 4, which also lost the override vertex colours behind them (35% of the components that have any). Layouts and decoding are in [file-formats.md](file-formats.md) §3.6.

**Done:** `me3_io/lightmap.py` (parser, vertex decode; 9 unit tests), `blender_import/lightmap_builder.py`, the *Baked Lighting* option. `test_blender_import.py` covers it on `BioA_Nor_200` (both kinds, save/reload). Checked in Blender 5.2 on `BioA_Nor_100Cabin` (426 of 458 instances light-mapped), `BioA_Cat002_500Cathedral` (464 / 464) and `BioA_Cat002_600CathedralInt` (657 / 661): no black surfaces, save/reload keeps variants and light linking. Lights-only renders of these levels are mostly black.

**Lighting channels (done):** with Light-Maps on, Rendered shading still showed the converted lights on top of the light-maps. Most of those were character lights: UE3 lights a mesh only if their `LightingChannels` overlap, and on Thessia (`BioP_Cat002`) 102 enabled lights reach only `CompositeDynamic` (light environments of characters and props). The importer now reads the channels of lights (light, archetypes, then `Engine.Default__LightComponent`: BSP, Static, Dynamic, CompositeDynamic) and of meshes (Static when fixed, Dynamic when movable until `bInitialized`; skeletal props add CompositeDynamic), and light-links each light away from the meshes it misses. Property names now keep their FName number, so `Cinematic_1`..`_10` and `Unnamed_1`..`_6` stay apart. The *ME3 Baked Light* group also keeps light-map emission out of diffuse rays, so Cycles doesn't bounce it a second time. The README's *Getting the in-game look* lists the viewport settings (World strength 0, Standard view transform, EEVEE Rendered).

**Vertex light-map memory:** Done with 3.11 k: vertex light-mapped instances share their mesh (842 + 1 data mesh instead of 7,765 meshes in `BioP_Nor`). Memory right after import is about the same (2.58 GB vs 2.43 GB committed, as the copies were sharing arrays until saved); the file and reopening are where it saves

**Shading as in the game (done):** the open questions of the first version were answered from the game's own shaders. The base-pass pixel and vertex shaders of all seven light-map policies were disassembled from `RefShaderCache-PC-D3D-SM3.upk` with the shader-cache tools, and the maths is written up in [file-formats.md](file-formats.md) §3.6.

- *Type 4 direction:* the direction is in world space and the game uses `C * saturate(N . L)` with `L` unnormalised. Black texels are unused atlas space (0-2% of the texels inside triangles, with black colour too), not a fallback. The variants now use the direction atlas with the material's world normal. Type 4 surfaces come out darker than with the colour alone, and in 13 levels they now match neighbouring type 3 surfaces (median irradiance 0.0177 against 0.0165; 0.0221 before). In Blender, the decoded directions agree with the world face normals of `BioA_ProEar_200` / `_210` (mean cosine 0.55, 0.20 with Y unflipped).
- *Normal maps:* types 1-3 are shaded in tangent space, so the normal comes straight from the normal map's texel (`z` rebuilt as the game does), with no tangent frame needed. Vertex light-maps carry their second coefficient (type 1's max components, type 3's direction) in a new `me3_lightmap_dir` attribute. Type 4 uses the Normal Map node's world normal. The A/B renders of the Earth trial cutscene change at panel edges and bevels, and get slightly darker overall.
- *Byte order:* type 1 is confirmed as stock UE3 `FColor`s read as `D3DCOLOR`: in 173 levels, light-maps lit by lights of one saturated hue match that hue in this order for 329 components and in the other for 172 (control, type 2 atlases: 241 against 83). Type 3's colours are near grey, so the order makes no visible difference; type 5 occurs twice in those levels.
- Tests: 4 new unit tests (HL2 basis and weights, normal-mapped types 1 and 3, type 5); the Blender test checks the `me3_lightmap_dir` attribute. Both Blender suites pass on 5.2.2.

The open items (the brightness check, the specular term, the defaults) are on the [roadmap](ROADMAP.md) under N7.

### N8 [High] Float96NoW animations hold one wrong pose ✅ Fixed

**Found:** in the Earth trial cutscene (`BioD_ProEar_140Invasion`), Shepard snapped into a mid-air pose at frame 415 and held it, with only the root moving, until about frame 1100. In the 12.6 s sequence `proear_trial_reapers_11` (frames 718-1096) Shepard didn't move at all. Shepard's keys 5 to 12 play sequences stored as `ACF_Float96NoW`; the `ACF_BioFixed48` ones around them played correctly. The decoded variable key times of the Float96NoW tracks were not frame numbers (`61, 97, 135, 186, 157, 14` in a 31-frame sequence; `28075, 47866, …` in sequence 11), so Blender keyed them outside the sequence.

**Cause:** every multi-key rotation track starts with a 24-byte `mins` / `rngs` header, in every format ([file-formats](file-formats.md) §3.5). The reader skipped it for BioFixed48 and IntervalFixed32NoW only. For Float96NoW it read the header as two keys, which shifted every value by two keys and put the key times inside the values. In the Blender Actions, Shepard's Float96NoW sequences had 4 to 74 moving rotation curves out of 292, the BioFixed48 ones 216 to 241.

**Evidence:** the gap from one track's offset to the next fits `24 + num_keys x key size`, then the aligned key times, on every multi-key rotation track sampled: 6,301 in three ME3 packages, about 21,800 in 25 more, and about 40,000 in 45 packages of the Legendary Edition's three games. That covers both Float96NoW and BioFixed48, with constant and variable keys.

**Fix:** `_decode_rot_track` reads the header whenever a track has more than one key; IntervalFixed32NoW uses it, the others skip it. Every animation import with Float96NoW sequences was affected, not only cutscenes (Shepard's first and fourth sequences too, but they are near-still idles). Checked: the decoded key times count up from 0 in all 17 of Shepard's sequences. Re-imported, Shepard turns and runs at frame 415, dives at 560, gets up by 640 and lies in changing poses through 900 (side renders, before and after, in `E:\tests\ME3_Blender_20261210_pcanim`). Tests: the variable-key unit test carries the header, and a new one checks that a single key has none. Both Blender suites pass on 5.2.2.

---

## 3. Releases

### 1.0.1: Data safety and hygiene

Fixes that are small, local and protect user work. All items below shipped, plus N6 a and b and the sequence-timing item from 1.1. Verified with both test scripts against the game data on Blender 5.2.2: the Blender test builds 7 Actions from three packages, saves, reloads, and all 7 are still there.

| Item | Effort | Done when |
| --- | --- | --- |
| N1 fake user on Actions | S | Import 3 sequences, save, reload: 3 Actions present |
| N2 Action naming | S | No `.001` suffixes when importing a full `BioH_*` package |
| 3.9 Per-action frame range; stop overwriting scene fps/range; apply `RateScale` | S | `action.frame_range` set per Action; playback speed matches the game for `RateScale ≠ 1` sequences |
| 3.12 Tests read `ME3_ROOT` / `ME3_TEST_OUT` from the environment and skip if unset; use `PKG_NAME` | S | Tests run on a second machine without edits |
| Add a multi-action and save/reload check to `test_blender_import.py` | S | Test catches N1 if it regresses |
| 3.11 a, b, c: remove `unpack_packed_normal`, rewrite the `coords.py` comments, merge the duplicate `level.py` helpers | S | |
| 3.11 f: skip SkeletalMeshes with 0 vertices | S | `Camera_World_MDL` etc. produce nothing instead of empty objects |
| 3.10 item 4: clear `_RESOLVER_CACHE` in `unregister()` | S | |
| N6 d: manifest `permissions`, `tags = ["Import-Export"]`, `website` | S | `blender --command extension validate` passes |

### 1.1: Animation and characters

| Item | Effort | Notes |
| --- | --- | --- |
| Correct sequence timing | S | Done in 1.0.1. Every sampled sequence has `SequenceLength == NumFrames / 30`, so source frames are 1/30 s apart (not `SequenceLength / (NumFrames − 1)`). Keys are resampled onto whole scene frames |
| N6 a, b: faster sampling, linear interpolation | S | Done in 1.0.1 (`bisect`, `LINEAR` keys) |
| AnimSet picker | M | Done. The sidebar's **Animations** panel lists every sequence (frame count, RateScale, AnimSet) from headers only, with a search field and tick boxes; only ticked sequences are decoded |
| Push imported Actions to NLA (optional) | S | Done. *Push to NLA Tracks* option on both animation importers: one muted track per Action |
| Dedicated character master material builder(s) | M | Done. A survey of 84 character MICs found 29 masters, so builders are per family rather than per master: hair, eyelashes, eyes and visors get their own graphs; skin transmission becomes subsurface instead of a red tint; spec-map emissive masks emit from alpha only; global `GBL_ARM_ALL_*` placeholders no longer fill slots; and images use *Channel Packed* alpha (alpha-0 texels were rendering black, e.g. Tali's suit and Ashley's eyes). Checked by rendering Ashley, Garrus, Liara, James, Tali, EDI, Kaidan and the Prothean. |
| SkeletalMesh sockets as empties | S | Done. *Sockets* option on the Models importer (on by default): one empty per socket, parented to its bone at the game's transform. Heads repeat the body's sockets, so names are kept once per armature. The Blender test checks the transforms against the game data and that the empties follow their bones through an animation |
| Renormalise skin weights (3.11 j) | S | Not needed: the stored weights already sum to 255 (see 3.11 j) |
| Armour tint masters | M | Done: `TNT_MASTER_MAT` and `TNT_ARM_MASTER_MAT`, translated from their compiled pixel shaders (`RefShaderCache-PC-D3D-SM3.upk`, the SH-lit base pass). Two different graphs are cooked as `TNT_MASTER_MAT`, so `tint_master_kind` tells three apart by their texture parameters: **clothes** (`BIOG_Humanoid_MASTER_MTR_R`: casual outfits, 74 instances in the 2012 game), **armour** (`TNT_ARM_MASTER_MAT`: human, turian, salarian and krogan medium and heavy armour, 40) and **vehicle** (the Citadel levels' copy: hover cars, 6). In the 2012 game they are 2,741 materials in 188 packages, all built by the generic graph before, which showed the tint mask as colour (green and yellow armour). The tint masks select colours per channel (the clothes through `TNT_Param_0n` dot products), a stripe mask lerps to the stripe colour, and the diffuse stack packs the greyscale diffuse, the skin / cloth mask, the specular mask and the gloss; the armour's diffuse also fades with a facing term, `max(sat(N.V)^1.5, Fresnel_Clamp_Value)`. The graphs are in [importer-architecture](importer-architecture.md) 3.3. Every parameter is an `ME3 Param` node, so armour and clothes can be recoloured by hand. The Legendary Edition's three games use the same layouts (counted per package, as above: the first game 1,192 clothes materials; the second 708 clothes, 644 armour and 70 hover-car materials; the third 2,513, 1,482 and 168). **Checked** by baking: each graph's base colour, specular and roughness on a plane, against the shader formulas evaluated in NumPy on the decoded textures, within 0.006 (99th percentile) on 10 materials of the 2012 game and 0.008 on 12 of the Legendary Edition's first two games; renders before and after in `E:\tests\ME3_Blender_20261210_tnt` (`hvy_old_new.png`: the heavy armour white with red stripes instead of green; `cth_variants.png`). The open limits are on the [roadmap](ROADMAP.md) §1 |

Open on the roadmap: morph targets as shape keys, and the character materials left over (the multiplayer tint mask, EDI's visor, MP weapon masters).

### 1.2: Level fidelity

| Item | Effort | Notes |
| --- | --- | --- |
| N4 light colour, cutoff distance | S-M | Done. SkyLight dropped: almost unused in ME3 (see N4) |
| N5 streaming sub-level checklist | M | Done |
| N3 cross-import asset reuse via custom properties | M | Done (images, materials, static meshes) |
| 3.7 Block-level SFAR reads with a small LRU of decompressed blocks | M | Done: 2.6 ms per DLC texture read, was ~1.4 s |
| Baked lighting mode (light-maps), first version | L | *Light-Maps* option (off by default). All seven light-map types parse (5 and 6 are unseen so far); texture and vertex light-maps show as emission on material variants, baked lights are light-linked away from light-mapped meshes, and every light follows the game's lighting channels. See N7 above |
| Lighting channels | M | Done: lights skip the meshes whose channels they miss (102 character lights on Thessia) |
| Cinematic stages | S | Done: *Cinematic Stages* option (Hide by default, Skip, Import) for `BioStage` rigs, which come with their cameras and performer marks (§4, *Stage cameras*) |
| Expose `include_hidden` (3.11 h) | S | Done |
| Per-instance vertex colours without full mesh copies (3.11 k) | M | Done: Geometry Nodes modifier reading a per-import data mesh |
| Decals (`DecalActor` / `DecalComponent`) | M | Done, in all four games: the cooked receiver geometry, clipped as the game's decal shader clips it, with the decal's material and light-map. See *Decals* below |

Open on the roadmap: the rest of the baked lighting (N7), and what decals leave out (§1, *Limits left in finished work*).

#### Decals

The roadmap planned projected geometry or shrink-wrapped planes. The cook already stores what the game draws, so neither is needed: each `DecalComponent` keeps, per surface it touches, that surface's triangles inside the decal's box, in the surface's local space (*static receivers*). The format comes from LegendaryExplorer's `DecalComponent` binary converter, and the mapping from its level editor's `DecalProjection`. Both were checked against the game: the decal vertex and pixel shaders of the Legendary Edition's first and third games (`Stickers_MM`, `Stone_Bullet_Imp`, `RubbleDecal_MM`, the first game's `war40_potholesD`, dumped from `RefShaderCache-PC-D3D-SM5.upk`) compute the same UV, and discard outside the 0-1 UV square and past the far plane ([file formats](file-formats.md) 3.16).

- `me3_io/decal.py` parses the receivers and the projector frame. `decal_geometry` puts a receiver's triangles in world space, clips them to the shader's region (Sutherland-Hodgman on five planes, carrying normals, light-map coordinates and vertex light-map coefficients) and lifts them 0.1 unit along their normals in place of the game's depth bias. `parse_level` reads `DecalActor`s into `LevelData.decals` and pairs each receiver with the `StaticMeshInstance` whose component it names (`StaticMeshInstance.component_uid`, new).
- `blender_import/decal_builder.py` makes one object per receiver in `<level>_Decals`, with the decal's material, no shadow, and the receiver's lighting channels. Its mesh is reused on a later import into the same file (`me3_key`). With *Light-Maps*, a piece takes the decal's own vertex light-map, else the receiver's texture light-map at the decal's light-map coordinates, as LegendaryExplorer's `MeshStaticLighting.CreateDecal` does (`LightMapBuilder.apply` takes the clipped coefficients). The *Decals* option (on) is in the sidebar and the File > Import operator.
- **Materials.** Decal materials are `DecalMaterial`s or instances of them, and LegendaryExplorer's graph archives hold the root of every decal material in the sample, placed decals and run-time templates alike (35, 7, 14 and 39 distinct roots in the 2012 game and Legendary 1, 2, 3; none missing), so the translator builds them all. Their blend modes (translucent, modulate, masked, opaque) were already handled.

**Checked.** Over 150 sampled level packages per game (`E:\tests\ME3_Blender_20261211_decals\`: `survey.py`, `outliers.py`, `tiles.py`, `geomcheck.py`):

| | 2012 game | LE1 | LE2 | LE3 |
| --- | --- | --- | --- | --- |
| `DecalActor`s | 216 | 38 | 232 | 424 |
| with no receivers | 25 | 2 | 23 | 68 |
| receivers (all on `StaticMeshActor`s) | 398 | 133 | 513 | 550 |
| decals drawn after the clip | 189 | 18 | 82* | 340 |
| triangles kept / cut / dropped | 26,931 / 1,658 / 1,673 | 584 / 253 / 378 | 10,628 / 533 / 1 | 36,851 / 992 / 539 |

\* Without the map's hint packages; with them every LE2 material and receiver mesh resolves (`BioA_JunCvL_110WarViewing`: 5 unresolved materials and 64 receivers become 0).

Every component parses to the end of its export. Clipped vertices stay inside the region to 0.003 in UV. The geometry costs 0.2 s per 150 packages. The first game's 21 tiled pothole decals in `BIOA_WAR50_13_LAY` lie wholly outside the 0-1 square and are discarded, as the shader does.

Imports, with renders with and without decals (`decal_import.py`, `renders\`): the 2012 game's `BioA_ProEar_200` (54 decals in 56 pieces: grunge streaks, a blast mark, warning stickers, the Alliance emblem, a puddle), LE3's `BioA_CitHub_Persidium` with light-maps (26 decals in 34 pieces: burns, bullet holes, a blast mark, leaves, an arrow sticker), LE1's `BIOA_WAR50_13_LAY` and LE2's `BioA_N7Mmnt5`. One sticker (`Sticker10`, `DecalActor_15` on Earth) renders upside down. Its cooked frame is the other stickers' turned 180 degrees about the normal (`HitBinormal` points down), so the game draws it upside down too. Tests: `tests/unit/test_decal.py` (layouts, mapping, clipping, winding), a decal step per game in `tests/test_legendary_parsers.py`, `check_decals` in the Legendary Blender suite, and the 2012 suite's level import (decal objects counted apart from static meshes, none added on re-import).

### 1.4: Infrastructure

| Item | Effort | Notes |
| --- | --- | --- |
| Game-free pytest suite | M | Done: `tests/unit`, 50 tests on synthetic packages (plain and zlib-chunked), SFAR archives (LZMA, stored and raw blocks), tagged properties, BC1/BC3/BC5/V8U8 decoding, the DDS green flip (checked texel by texel against the decoder in both DXT1 modes), animation key codecs, material rules and the manifest. It found two decoder bugs: DXT3/DXT5 colour blocks were decoded in 3-colour mode when `c0 <= c1`, and decoded values were truncated instead of rounded. Neither affected imports, which hand the DDS to Blender. Coordinate maths needs `mathutils`, so it stays in the Blender test |
| CI (GitHub Actions) | S | Done: `.github/workflows/tests.yml` runs `tests/unit` on Python 3.11 and 3.13 on every push and pull request. `extension validate` is not in CI: download.blender.org refuses automated downloads, so CI can't fetch Blender reliably. The manifest is checked by a unit test instead |
| Remove the remaining silent `except Exception: pass` blocks (3.8) | S | Done |

Open on the roadmap: the game-data test tier and the release zip build in CI.

---

## 4. Longer-term directions

### Material graph translation: not feasible (checked)

The histogram this item asked for shows that cooking strips every expression except parameters: in 1,081 Materials across 10 packages, the only expression classes left are `ScalarParameter`, `VectorParameter`, `TextureSampleParameter2D`/`Normal`/`Cube` and `StaticSwitchParameter` (plus 2 others). Output pins keep a link only when wired straight to a parameter. The graph survives only as compiled shader bytecode. Material fidelity has to come from per-master or per-family builders driven by parameter names.

**Update:** that bytecode can be read by hand. `RefShaderCache-PC-D3D-SM3.upk` maps each material to its shader map and uniform expressions (which constant register holds which parameter, panners included), and `d3dcompiler_47.dll` disassembles the SM3 pixel shaders (see [file-formats](file-formats.md) 3.4). The smoke-card builder was translated this way and matches the game's maths, so a per-master builder no longer has to be guessed for a master that matters. Automatic translation of the bytecode to nodes is still out of scope.

### Cinematics: spike and the steps done

`InterpData` / Matinee groups hold camera tracks, actor movement and the animation sequence each actor plays. Importing a conversation or cutscene as a camera plus animated, placed characters would be a distinctive feature.

Authored cutscenes (129 non-LOC `BioD_*` packages) are baked in world space: characters' sequences carry their placement in the `God` bone, and each camera rides a `Camera_World` boom whose `Root` track is the camera's world transform (see [file-formats](file-formats.md) 3.7). `me3_io/matinee.py` parses cutscenes (groups, tracks, curves, director cuts, actor bindings, camera rigs). *File → Import → Mass Effect Cutscene* builds the cameras with FOV and depth-of-field keys and the director's cuts as camera markers, and the animated characters and skeletal props as armatures playing their keys on NLA strips, placed by their Move and `DrawScale3D` tracks (the player gets a stand-in Shepard). Checked on `BioD_ProEar_140Invasion` against the game data and by rendering the shots over `BioA_ProEar_200` / `_210`.

| Step | Effort | Notes |
| --- | --- | --- |
| Characters | M | Done: each group's bound actor (body, head, hair, headgear), its AnimControl keys as NLA strips at their start times, its Move / `DrawScale3D` tracks on the armature object; a casual-outfit stand-in for `HMM_PC_` / `HMF_PC_`; plot variants on one actor left to the first group |
| Skeletal props | S | Done with the characters: debris, desks, chairs and girders play their AnimSets the same way |
| Light rigs | M | Done: `BioEvtSysTrackLighting` keys and their `SFXLightRig` (a spherical-harmonic light environment) become a key, a fill and a rim sun lamp per character, light-linked to that character and stepped per key; level lights in the scene stop lighting rig-lit characters. 2,172 keys on 174 rigs in 61 `BioD_*` packages parse; checked on `BioD_ProEar_140Invasion`. |
| Move-track cameras | S | Done: camera groups keyed with their own `InterpTrackMove`, in world space (`IMF_World`), relative to the camera actor found by binding or tag (`IMF_RelativeToInitial`) or to the `SeqAct_Interp`'s `Anchor` actor (`IMF_AnchorObject`), with `IMR_LookAtGroup` aiming; cuts to the player or the director's `DirGroup` hand back to gameplay and get no marker. 369 of the 426 Move cameras in the `BioD_*` packages are placed; the rest are relative to the player (12), to an actor a prefab is only given at runtime (43) or to an Anchor in another package (2). Cutscene names are now unique per package (prefabs repeated `PrefabSequence_5.InterpData_0`). Checked against saved camera actors and by aim: 8 of 9 shots of the Normandy's arrival frame a group the cutscene moves |
| Effects and toggles | M | Done: groups that only place, show or switch an actor (`placed_groups`). Skeletal actors (the Normandy; characters that only play gestures, in their reference pose) and static-mesh `InterpActor`s (rockets, a fighter, a ledge) are built and keyed with their Move tracks; `InterpTrackVisibility` keys the objects' visibility; emitters and lens flares become empties whose `me3_emitter_on` and visibility step with `InterpTrackToggle`; actors attached to a moved one (`Base`, `BaseBoneName`) are parented to it; actors are found by tag across the map's packages; the level import's copies of the actors are hidden. In the 406 `BioD_*` cutscenes with cameras: 627 emitters, 19 lens flares, 227 static and 155 skeletal actors placed, 123 more animated groups found by tag. Checked on the Earth trial (27 emitters, the in-game desk swapped out at 14.9 s) and the Normandy's arrival. |
| Shepard's face and morph heads | M | Done ([`me3_io/morph_face.py`](../me3_io/morph_face.py), [file formats](file-formats.md) 3.9). The default stand-in wears the game's own iconic heads (`HMM_HED_PROSheppard_MDL`, `HMF_HED_PROShepard_MDL` with its hair), which are unique meshes, not morphs. *Shepard's Face From Save* reads the morph head of a `.pcsav` and builds it on `PROCustom`: LOD0 vertices, the final skeleton and the texture, colour and scalar overrides. The overrides go ahead of the material instance chain, under a material named after the save. The face bones' moves are skinned onto the morph (they are measured from the base skeleton), which puts the eyes in their sockets and the lip corners inside the mouth. NPCs' `SFXStuntActor.MorphHead` faces apply the same way, in cutscenes and level imports. Checked: the creator's base faces equal their heads vertex for vertex in all four games; on the Earth trial's 4 morph-headed NPCs, the eye bones land within 0.1 cm of the eyeballs' centres; a synthetic female save builds the same head as the level's guard who wears that face; renders in `E:\tests\ME3_Blender_20261210_face`. Only synthetic saves were at hand: see the [roadmap](ROADMAP.md) §1 |
| Keyed materials and lights | M | Done. The material builder gives each parameter it uses a node named `ME3 Param <parameter>` (RGB for a colour, Value for a number; colours that feed a clamp keep the raw value on the node); `MATERIAL_GRAPH_VERSION` 10. Masters translated from the shader cache for the keyed parameters: `Flicker_Club` and `LightOpac` scale the whole emissive of the club flicker masters, `LD_Hardsurfaces_MM_DUP` lerps `Emissive_Base_Color` / `_2` by `Emissive_Switch` and scales the panel by `Emiss_Intensity`, `Club_HardsurfacesFlicker_MM` lerps `Emissive_Base_Color_1` / `_2` by `Color_Change`; glow shells take `Opacity` and `Density`. `InterpTrackFloatMaterialParam` / `VectorMaterialParam` on a `MaterialInstanceActor` key that node on every material in the scene built from its `MatInst` (light-map variants included; one a mesh doesn't use is skipped, since Blender doesn't evaluate it and a save drops it). `InterpTrackFloatProp` / `ColorProp` on a light component's `Brightness` / `LightColor` and Toggle tracks key the level import's light (`me3_actor` / `me3_package` on each light): Power as the level import converts brightness, the colour as keyed (already linear), visibility. A group that binds several actors (a light and its fixture's material) keys all of them. In all packages, 196 light tracks and about 256 material tracks are bound to an actor. Checked on the Kro power switch (5 lights in `BioD_Kro001_605FourthPaths`, the switch panel's material) and the Afterlife club flicker (3,182 values on their curves, no miss), and by renders: the Kro spot lights its card at 0.24, 0.58, 0.24 mean red across its keys, the panel glows 0.036, 0.081, 0.036 |
| Depth of field | S | Done: the director's `BioEvtSysTrackDOF` ([file formats](file-formats.md) 3.7; 1,419 keys on 293 tracks in 114 `BioD_*` packages) keys every camera's focus distance, f-stop and *Depth of Field* switch on every frame, with each key's blend time. The game's blur is capped on both sides and a lens's is not, so the f-stop meets the game's far blur one in-focus radius past the focus, but never lets the lens blur more than the game's near maximum from half the focus distance (or 10 m) out to the focus (`dof_lens_blur`). Checked on `BioD_ProEar_140Invasion` (32 keys) against `dof_at` per frame and by rendering the shots: the close-ups keep Shepard's shoulder soft in front of Anderson, the wide shot focused at 76 m stays sharp where the game's near blur is 0.4. |
| Sidebar list | S | Done: the sidebar's **Cutscenes** panel lists a package's cutscenes (a `.pcc` path or a package name of the install, DLC included) with their length, cameras and cuts, from `list_cutscenes`; a search field and a *With Cameras Only* switch (on by default: 108 of the 111 in `BioD_Cat002_100Intro` have no camera) narrow it. *Import Cutscene* opens the File → Import options in a dialog for the picked cutscene, with its exact name, so the three `Shuttle…` cutscenes of that package no longer need typing. Tests: the list against `list_cutscenes` for a package by name and one by path, the filters, the panel's import button (drawn with a stub layout) and the import it runs |
| Stage cameras (conversations, slice 1) | S | Done ([`me3_io/stage.py`](../me3_io/stage.py), [file formats](file-formats.md) 3.14). A level import gives each `BioStage` rig, in all three games, a camera per entry of its camera list: on the bone the tag names, in the mesh's reference pose, looking down the bone's +X, with the entry's field of view, near plane and focus distance. The third game keeps the list on the stage (`m_aCameraList`); the first two on the stage's `BioStageType` (`m_CameraList`), with the stage's `m_CameraCustomList` FOV, near-plane and focus deltas added. Each `node*` / `pup*` bone gets an arrows empty. Both are children of the rig, in `<level>_Stages` with Hide. Checked: the Cat002 shuttle's six cameras equal the survey's prototype (0.00 cm, 0.00°) and frame the seats; a stage in each game aims within a median 10°, 14° and 31° of a mark (Legendary Blender suite). Depth of field stays off (the stage keeps no blur amounts), and the height, pitch and yaw deltas were kept, not applied (slice 3 applies them): see *Stage conversations* below, which has the survey of stages and conversations |
| Conversation import (conversations, slice 2) | M | Done ([`me3_io/conversation.py`](../me3_io/conversation.py), [`blender_import/conversation_builder.py`](../blender_import/conversation_builder.py), [file formats](file-formats.md) 3.15). *File → Import → Mass Effect Conversation* and the sidebar's **Conversations** panel take a level package and list its start actions (`SFXSeqAct_StartConversation`, the first game's `BioSeqAct_StartConversation`) with their conversation and stage. `BioConversation` is parsed in all three games; each node finds its `InterpData` through the `BioSeqEvt_ConvNode` whose node ID is its export ID. One line (`E<n>` / `R<n>`) or the default path (first choices, back to back, each line visible over its own frames) imports through the cutscene builders: a line with an empty `Anchor` sits on the stage, `BioEvtSysTrackSwitchCamera` keys cut to the stage's cameras (shared by the lines; DOF keys without a focus take the camera's), the director's other cuts to the line's own cameras; `Owner` / `NodeN` are bound by the start action (to the player stand-in when they name the player), the performers the line doesn't move stand on their stage marks, and gesture tracks' starting poses are held on an NLA track. Coverage: the third game's lines find 9,187 stage cameras and miss 128, the second's 14,218 / 571, the first's 9,855 / 1,320 (cameras its stage types lack). Checked (Legendary Blender suite): the shuttle's R0 stage cameras equal the level import's (0.00 cm, 0.000°) with the player seated on Node1; Jacob's relationship conversation plays 11 lines in 1,188 frames on 6 shared stage cameras; the first game's locker room E0 cuts to `Cam2_0_3`; renders of the shuttle and Aria's office. Squad mates and gestures came in slice 3; lip sync is not imported. See *Stage conversations* below |
| Squad mates, gestures, camera adjustments (conversations, slice 3) | M | Done ([`me3_io/gestures.py`](../me3_io/gestures.py), [`blender_import/conversation_builder.py`](../blender_import/conversation_builder.py), *Stage conversations* below, slice 3). Squad mates (`hench_*`, and `SFXSeqVar_Hench`'s `m_aRealPriorities`) that no package of the map has stand in with the pawn placed in their henchman package (`BioH_<Name>_00`), in cutscenes and conversations (`find_squad_member`, `ActorFinder.squad_member`). A character that a Move track places without AnimControl keys keeps its body's 88-unit offset below the actor, so it no longer floats 0.85 m up. Gesture tracks' `m_aGestures` keys play over the starting pose on NLA tracks *Poses* and *Gestures*: segments from `fStartOffset` to `fEndOffset` before the end at `fPlayRate`, with weight, fades and cross-fades as strip influence, and pose changes through their transitions. Chained segments match the times of their next keys to within a frame. `GesturesConfig` supplies the bone lists of sequences imported from unshipped `BIOG_*` packages. One gesture track per actor plays (the others are `ActiveCondition` alternatives). The stored stage-camera height, pitch and yaw deltas move and turn the cameras (`camera_frame`: units up, degrees added to the rotator), which brings the median aim at the marks from 14.0° to 11.9° (first game, 351 cameras) and from 12.3° to 11.8° (second, 887). Checks: `check_conversations` (Liara and Garrus from their henchman packages, Garrus's feet 3 cm from the floor, the player's 4 gesture strips) and `check_stage_cameras` (cameras raised by their height delta); unit tests `tests/unit/test_gestures.py` |
| Gesture tracks in cutscenes | S | Done ([`blender_import/gesture_builder.py`](../blender_import/gesture_builder.py), *Stage conversations* below, *Gestures in cutscenes*). The starting poses and keyed gestures of slice 3 moved into a builder the cutscene import shares (*Starting Poses*, *Gestures*). `Cutscene.gesture_groups` builds the characters whose own gesture tracks are all the cutscene gives them, where the level puts them, and the player where a Move track places it (289 of the third game's 450 unbuilt gesture tracks were the player's); a track that names another actor, by Tag or by a `SeqAct_Interp` link (`Owner`, the second game's usual way), plays on the group built for that actor (`gesture_actor_names`). Checked on the Wards bar (4 characters, 11 gestures), the Cat003 intro, the Normandy's arrival (Anderson 6 gestures, the player 7), and the second game's Kelly post-credits scene and an N7 outro. |
| Prefab copies (archetype inheritance) | S | Done ([`me3_io/properties.py`](../me3_io/properties.py) `export_properties_inherited`, [`me3_io/matinee.py`](../me3_io/matinee.py) `cutscene_datas`, [file formats](file-formats.md) 3.7, *Archetypes and prefabs*). A Kismet or Matinee object copied from another saves only its differences from its `ObjectArchetype`, and the reader took only those: a level's copy of a prefab's sequence came in with its groups named `InterpGroup_0` …, which matched no variable link, no length and no keys (`WeaponBench_Seq`: 0 s, no camera). Matinee and the conversation start actions now read each object with what it inherits along the chain, nearest first (17 links for the shuttle prefab in `BioD_Cat002_100Intro`). The prefab's own sequences, and the earlier versions the package keeps as their archetypes, are templates the game never plays and are no longer listed: 1,084 in 68 packages of the 2012 game (that package lists 92 cutscenes, not 111). Measured with the same survey before and after over the 697 `BioD_*` packages: the Move cameras listed fall from 426 to 402, the 24 gone being template copies; the weapon bench's cameras are now placed in its 10 level copies, on their anchor, aimed at the weapon (12° to 17° off the lens axis at 60 to 76 units, and rendered over `BioD_Nor_050WeaponBench`); the cameras "relative to an actor a prefab is only given at runtime" fall from 43 to 24, 23 of them the shuttle prefab's `Interior_Cam` in a test sequence that its 45 level copies start only from a `SeqEvent_Console` and that binds nothing; in cutscenes with cameras, groups with neither link nor tag fall from 76 to 56. Outside prefabs, 231 exports in 10 packages inherit too: `BioD_Nor_100Cabin`'s `Customize_Clothing` goes from 0 s with no keys to 3.9 s with 5 Move keys on 4 actors. None of the 338 groups of the 136 level copies binds a prefab archetype, so the `PrefabInstance`'s `ArchetypeToInstanceMap` isn't needed. The Legendary Edition is the same in all three games (no level copy binds an archetype); its packages hold 433, 194 and 1,087 template cutscenes, no longer listed, and the first game's level copies (154 camera groups, the `*_QAP` packages' `Metrv_Cam_Seq`) already saved their values and read as before. Tests: `merge_properties` (struct merge, arrays whole, explicit `None`), a synthetic two-version prefab with its level copy (names, length, keys, a variable cleared in the later version, the template not listed), and the Blender suite's `BioD_Cat002_100Intro` list |
| First-game squad mates (appearances) | S | Done ([`me3_io/appearance.py`](../me3_io/appearance.py), [file formats](file-formats.md) 3.17). The first game has no henchman packages: the game spawns its squad mates from pawn types cooked into `BIOG_<Name>_Hench_C` and builds their meshes from the type's appearance. `find_squad_member` now returns, in the first game, the pawn type a `hench_*` tag names (a place after the name falls away: `hench_asari_storage`, `hench_pilot_cockpit`), and the cutscene finder builds its body (mesh and materials named from the armour type, model and material config: `HMF_ARM_CTHh_MDL` with `_MAT_5a` for Liara), its head (the morph face's base head, or the head appearance's model, with the appearance's material config) and its hair, the morph's parameters over the appearance's materials. All eight types resolve with nothing missing; a lineup render shows Liara, Ashley, Kaidan, Jenkins, Wrex, Joker, Tali and Garrus as in the game (`E:\tests\ME3_Blender_20261211_me1squad\lineup_*.png`). A survey of the first game's 1,811 level packages found 146 cutscene-group and start-action tags no package of the map has, 33 of them squad mates: 28 now resolve (16 cutscene groups, 12 conversation owners); the 5 left are the `hench_away*` slots, the player's current squad. Squad mates the level places (the Normandy's crew, `BIOA_JUG20_08_DSG`) are still found there first. On the Citadel arrival (`BIOA_STA20_A_Arrival_CIN`) Ashley, Kaidan and Joker are built with body, head and hair. Tests: `tests/unit/test_appearance.py` (names, tag candidates, a synthetic type with its body, morph head, head materials and hair, the instances), the Legendary Blender suite's `check_me1_squad_mates` |
| First-game conversation characters | S | Done ([`blender_import/conversation_builder.py`](../blender_import/conversation_builder.py) `tagged_performer_groups`, [file formats](file-formats.md) 3.14 and 3.15). The first game's lines have no actor groups and its start action binds only `Owner` and `Stage`: the line's gesture tracks name the actors in `sActorTag` (now `InterpTrack.actor_tag`; an empty one on the `Conversation` group is the player). The stage's cameras show where the game stands them: `camN_*` aims at `NodeN` (`cam3_1_1` within 2° of `node3`). So the player stands on `Node1` and the owner on `Node2` in every line. Other characters take `node3`, `Node4` … in the speaker list's order, and squad mates the game spawns take `Pup1_1` and `Pup1_2` behind the player (1.2 m behind `Node1`, to either side, on stages without them). Characters past the stage's nodes or not in the list, squad mates the level places, and owners that aren't characters (a locker, a terminal) stay where the level puts them. A squad tag naming the squad mate the owner already is (`hench_humanmale_dining` and `hench_humanmale`) is that actor. The second and third games' start actions (`SFXSeqAct_StartConversation`) are untouched: the shuttle's line `R0` imports the same before and after. In Udina's line `E2` (`sta20_human_ambassador_enter_dlg`, the Presidium) the five characters stand on their marks, each in its starting pose. Udina is moved 1.9 m from where the level places him, and `cam3_1_1` frames Anderson in close-up, where before it showed the empty forcefield behind him (`E:\tests\ME3_Blender_20261211_me1conv\line_amb2_*.png`). Also checked on the Normandy (the locker, Kaidan by his owner tag), Avina and Wrex (four squad mates named: Ashley and Kaidan behind the player, Garrus where the level places him, Tali left out). Tests: `tests/unit/test_conversation.py` (`sActorTag` read apart, the start action's class), the Legendary Blender suite's `check_me1_conversation_characters` |
| Players from shared sequences (second game) | S | Done ([`me3_io/matinee.py`](../me3_io/matinee.py) `_sequence_outputs`, `_named_sources`, [`blender_import/cutscene_builder.py`](../blender_import/cutscene_builder.py), [file formats](file-formats.md) 3.7, *Sequence outputs and named variables*). A survey of how the second game's cutscene groups find their actors (1,687 level packages, `E:\tests\ME3_Blender_20261211_me2cut\survey_groups.py`) found 303 of the 1,583 animated groups in camera cutscenes with no binding. Their empty variables are the outputs of a shared sequence the cutscene plays through a `SequenceReference`: `PM` / `PF` copy `SeqVar_Player` for the male or female Shepard, `Player Pawn` and the squad slots come from the squad's member list at runtime. Bindings now follow a sequence's outputs (an external a `SeqAct_SetObject` writes inside it), `SeqVar_ScopedNamed` / `SeqVar_Named` variables, and a find-by-tag of `Player`. A group on `PM` or `PF` gets that Shepard's stand-in whatever its name (`Shep_`, `HMF_PCFem_`), and a cutscene whose player groups name one Shepard only plays them on the one asked for (`PerpWalk`'s `HMM_PC_` on a female Shepard). The female stand-in's head is spelled `HMF_HED_PROSheppard_MDL` in the first two games and was missing there. Measured with the survey before and after (camera cutscenes that don't loop): in the second game 103 groups become the player, 14 bind a placed actor through a named variable (`Varren_1`, `Mech1`) and 3 a squad tag; 183 stay unbound, 112 of them the runtime party's slots. The 31 groups placing the actor tagged `Player` are now the player's, which the game places. In the first game 31 groups become the player and 20 bind the gun the cutscene passes as `PG` (`PGM` / `PGF`; the gravity cutscene `BIOA_END80_01_CIN` now builds the female Shepard and her pistol, nothing before), and 7 `Player`-tag groups become the player. In the third game 11 `Player`-tag groups become the player, 7 get their squad tags (`End01_ShotDown`) and Wrex's companion binds in `Kro002_Cure_pt1`. `Breach_Int_1` (`BioA_Cit003_000LevelTrans`) writes its squad slots from several branches (a stunt actor, a placeholder `TargetPoint`): an actor found through outputs is marked (`from_outputs`) and gives way to the group's own `m_nmSFXFindActor`, so that cutscene builds the same 20 characters as before. The 2012 game's cutscene suite passes unchanged. Tests: `test_shared_sequence_outputs` (synthetic shared sequence: `PM` / `PF` with their gender, a squad slot and an input left unbound, a written actor marked, a scoped named variable, the `Player` tag), the Legendary Blender suite's `check_me2_cutscene_players` |

#### Stage conversations: the survey and the three slices

This section was the cutscene plan (`docs/cutscene-plan.md`) while the slices were planned. A survey of the stages and conversations of all three games split the conversations into three slices, all done; the limits they leave are on the [roadmap](ROADMAP.md) (§1, *Limits left in finished work*).

**How a stage conversation is wired.** In-level cinematics that play on a `BioStage` are conversations, in all three games:

- **The level package.** An `SFXSeqAct_StartConversation` action links `Stage` to the placed `BioStage`, `Node1` to `Node11` to the actors who stand on the stage (the player, stunt actors placed in the level, squad mates by tag or `SFXSeqVar_Hench`), and `Owner`, the `Puppet*` links and `Extras`. `Conv` points at the `BioConversation` in `<level>_LOC_INT`.
- **The stage.** Its mesh (`ST_*_mesh`) has one bone per camera and one per performer mark (`Node1`, `node11`, `pup1`, …). The camera list is on the stage in the third game (`m_aCameraList`), and on the `BioStageType` the stage names in `Type` in the first two (`m_CameraList`, adjusted per stage by `m_CameraCustomList`). Each camera has a tag, a field of view, a near plane and a focus ([file-formats](file-formats.md) 3.14).
- **The `_LOC_` package.** The conversation tree (entries and replies), with one `InterpData` per line under `<conversation>.Node_Data_Sequence`. A line picks its camera in one of two ways: `BioEvtSysTrackSwitchCamera` keys name a stage camera, or the director cuts to a camera with its own Move track, as in cutscenes. `BioEvtSysTrackGesture` names gestures (`nmGestureSet` / `nmGestureAnim`) from AnimSets that the game loads at runtime.

What the survey established (third game, English packages, unless stated):

| Question | Result |
| --- | --- |
| How many conversations and lines? | 1,592 conversations, 47,658 lines. 6,401 lines use only stage cameras, 7,286 only Move-track cameras, 3,513 both, and 30,458 set none (they keep the previous shot, or are ambient) |
| Does a stage camera sit on its bone, looking down +X? | Yes. Over the 495 placed stages with a mesh, the camera bones aim at a node with a median error of 6° (94% within 20°); 4,473 of 4,474 camera tags have a bone |
| What fills the empty `Anchor` link of 44k lines? | The conversation's stage. Composed on the stage, the `IMF_AnchorObject` keys of 447 paired conversations aim cameras at their targets (median 7°) and put actors 80 units above the floor, a pawn's half-height |
| How many start actions bind a stage? | 509 of 1,286. The rest are barks and ambient conversations with no cameras |
| The first two games? | The same scheme: 447 and 446 placed stages, 54k and 70k SwitchCamera tracks in their `_LOC_` packages. 436 and 402 stages find their cameras through `Type`; 34 of the second game's name a type in a package that isn't there |

The survey scripts are in `E:\tests\ME3_Blender_20261211_stages`, the slice 1 checks in `E:\tests\ME3_Blender_20261211_stagecams`.

**Slice 1: stage cameras.** With *Cinematic Stages* set to Hide or Import, each stage rig gets a camera per camera-list entry, on the bone its tag names, with the entry's field of view, near plane and focus distance, and an arrows empty per performer mark, all parented to the rig in its collection ([importer-architecture](importer-architecture.md) 3.5, step 4c). With Hide, ticking `<level>_Stages` in the Outliner shows them. Checked: on the Cat002 shuttle (third game), the six cameras equal the prototype's within 0.00 cm and 0.00°, and their renders frame the seats where these lines seat Liara; in the Legendary Blender suite, a stage in each game (`BIOA_NOR10_06locker_DSG`, `BioD_Nor_141aJacob`, `BioA_Cat002_050Shuttle`: 11, 19 and 6 cameras) aims within a median 10°, 14° and 31° of a mark 0.8 m up (the shuttle's lines are seated, so its marks sit lower than that). The stage keeps no blur amounts, so on a level import depth of field is off; slice 2 found the blur in the line's `BioEvtSysTrackDOF`.

**Slice 2: conversation import.** *File → Import → Mass Effect Conversation* and the sidebar's **Conversations** panel take a level package, list its start actions with their conversation and stage, and import one line (`E<n>` / `R<n>`) or the default path back to back ([file-formats](file-formats.md) 3.15, [importer-architecture](importer-architecture.md) 3.9):

- `BioConversation` is parsed in all three games (entries, replies, speakers, the starting list), and each node is matched to its `InterpData` through the `BioSeqEvt_ConvNode` whose node ID is the node's export ID.
- The cutscene builder does the work. A line with an empty `Anchor` sits on the stage; `SwitchCamera` keys become cuts to the stage cameras of slice 1, built once and shared by the lines of a play-through, and the director's cuts to groups go to the line's own cameras. The view rule (a stage camera is live while the director's last cut is to the `Conversation` group) is in file-formats 3.15.
- Depth of field on stage cameras: a line's DOF key without a focus distance takes the camera's own (its `tDOFData`).
- Actors: the line's groups, with `Owner` and `NodeN` bound by the start action (the player stand-in when they are bound to the player); the performers the line doesn't move stand on their stage mark (`Node1` …, location and yaw of the bone). Each gesture track's starting pose is held on an NLA track.

Coverage, from the `_LOC_` packages of all levels: the third game 1,460 start actions, 1,190 conversations, 643 of 643 stages loaded, 35,683 of 60,751 nodes with a line; 9,187 stage cameras named by lines are found and 128 missing. The second game 1,441 / 1,158 / 492 of 493 (28 stages with no cameras), 14,218 found, 571 missing. The first game 749 / 627 / 360 of 361, 9,855 found, 1,320 missing (its lines name cameras the stage type lacks).

Checked (Legendary Blender suite, `check_conversations`): the third game's shuttle line R0 cuts to stage cameras equal to the level import's (0.00 cm, 0.000°), with the player on Node1 in its starting pose; Jacob's relationship conversation in the second game plays through 11 lines in 1,188 frames sharing 6 stage cameras, each line shown only over its frames; the first game's locker room E0 cuts to `Cam2_0_3`. Renders of the shuttle (R0, E1) and Aria's office (performers Node1 to 4 and 8 on their marks, facing the right way) are in `E:\tests\ME3_Blender_20261211_conversations`.

**Slice 3: squad mates, gestures, camera adjustments.**

*Squad mates.* The game gives squad mates to a level at runtime. Each is placed alone in its own henchman package, `BioH_<Name>_00` (a small level the game streams in), as the pawn the cutscenes and conversations find by tag: `hench_liara` is the `SFXPawn_Liara` of `BioH_Liara_00`. The second game's pawns carry the tag; the third game's don't, so the package's one placed pawn is taken. A group or start-action link whose tag names a squad mate that no package of the map has gets that pawn, with its body, head, hair and headgear (`me3_squad_member` names the package). This works in cutscenes as well as conversations. `SFXSeqVar_Hench`, the third game's "squad mate by priority" variable, binds the tags in its `m_aRealPriorities`, and the first one with a package stands in. The first game has no henchman packages; its squad mates are built from their appearances since (*First-game squad mates* in the table above). A survey of the third game's start actions (every third level package): 178 `Owner` / `NodeN` links name a `hench_*` tag that no package of the map has, and 51 bind an `SFXSeqVar_Hench`.

*Placement.* A character that a Move track places without AnimControl keys (it only gestures, as squad mates do in conversations) is placed by its actor, 88 units above the floor, and its body hangs half its collision cylinder below (the mesh component's `Translation`). Before this slice such characters kept the AnimControl rule (the two cancel) and floated 0.85 m up. Performers on marks are placed by their feet. On the shuttle, Garrus's feet are now 3 cm from the floor. The same rule holds in cutscenes: Anderson, who only gestures in the Normandy's arrival over Earth, stood 0.92 m above the rubble and now stands 4.5 cm from it.

*Gestures.* A gesture track's `m_aGestures` are read with their `m_aTrackKeys` times ([file-formats](file-formats.md) 3.15) and laid out as clips (`me3_io/gestures.py`):

- A gesture plays its sequence from `fStartOffset` to `fEndOffset` before its end, at `fPlayRate`. Chained keys (`bChainToPrevious`) split one sequence into segments this way, and each segment's duration is the time to the next key to within a frame (Aria's guard: 0.41 s of `DL_StopTwoHand` at rate 0.09 lasts the 4.54 s to the next key).
- It blends over the pose by `fWeight`, fading in over `fStartBlendDuration` and out over `fEndBlendDuration`. The next gesture replaces it, cross-fading over its own start blend. A key with `bPlayUntilNext` repeats its segment until the next key.
- A pose change (`nmPoseSet` / `nmPoseAnim`) plays its transition (`nmTransitionAnim`, with the key's offsets and rate), then holds the new pose until the next change. With `bSnapToPose`, or without a transition, the pose blends in over `fTransBlendTime`.

The armature gets NLA tracks over *Starting pose*: *Poses* (transitions and held poses) and *Gestures*, as many of each as cross-fading clips need. Each strip's influence is keyed with its weight and fades. Sequences come from the `_LOC_` package's dynamic AnimSets (a race's copy first), else as cooked `<set>_<sequence>` or from `GesturesConfig`. `GesturesConfig` also holds the bone lists (`BioAnimSetData`) that conversation packages import from `BIOG_HMM_DL_A` and similar packages, none of which ships as a file. An actor with several gesture tracks plays the first: the others are alternatives the game picks by `ActiveCondition` (the player's pistol or rifle, `ETAC_BioSingleHandWeapon` / `ETAC_BioDualHandWeapon`).

Gesture keys over all `_LOC_` packages (English), and how many name a sequence in their package's dynamic AnimSets: the third game 41,791 gesture keys (37,005), 8,396 pose changes; the second 31,212 (18,429), 5,367; the first 37,872 (32,992), 2,619. The fallbacks find more (the generic `DL_Idle` is in `GesturesConfig`). Some sequences are imported from packages the Legendary Edition doesn't ship (`BIOG_HMM_AM_A`'s pistol weight shifts) and are reported as not found.

*Camera adjustments.* The stored height, pitch and yaw deltas (stage types and custom lists, the first two games) move and turn the stage cameras (`stage.camera_frame`), in the level import and in conversations alike; the third game's are all zero (4,201 cameras). The height delta is in units, up. The pitch and yaw deltas are degrees added to the camera's rotator. The game's rule is native code, so this reading was checked against the marks: over the cameras that have deltas, the view aims nearer a mark 80 units up with them than without, a median of 14.0° to 11.9° over 351 cameras in the first game and 12.3° to 11.8° over 887 in the second. Lowering instead, or pitching the other way, aims worse (17° in the first game). The sign of the yaw is not settled by this measure. The game's own height adjustment (`me3_no_height_adjust` turns it off) is not applied.

Checked (Legendary Blender suite): on the third game's shuttle, line R0 brings Liara (Node2, seated, `BioH_Liara_00`) and Garrus (the line's `Hench1`, `BioH_Garrus_00`) and the player's pistol gestures (4 strips, its rifle track left out). Jacob's stage in the second game raises 7 of its 19 cameras by their height delta, and its median aim goes from 14° to 13°. Renders are in `E:\tests\ME3_Blender_20261211_slice3` (`line_g2_*`).

**Gestures in cutscenes.** Cutscenes outside conversations play their gesture tracks the same way (`gesture_builder`, shared with conversations). Over the third game's packages, 774 cutscenes outside conversation lines have gesture tracks (605 with keyed gestures, 236 with cameras), and their sequences are nearly all in the cutscene's own package: 1,407 gesture keys in its dynamic AnimSets, 227 by import, 9 not found. Two things kept them from playing: a gesture track's actor binding was read only when it had a starting pose, and 450 tracks' groups were never built, 289 of them the player's (`placed_groups` leaves the player out even when a Move track places it). `Cutscene.gesture_groups` now gives the groups whose own actor gestures, built where the level puts them, or the player where its Move track does. A track that names another actor (`m_nmFindActor`: a Tag, or in the second game a `SeqAct_Interp` link such as `Owner`, 1,038 of its 1,238 tracks) plays on the group the cutscene built for that actor. The second game has 58 such cutscenes with cameras, the first 1 (its 1,108 others are camera-less vignettes).

Checked: the third game's Wards bar (`Drinking.InterpData_1`, 4 characters, 11 gestures, the player seated on the floor), the Cat003 intro (Cerberus and Alliance soldiers running, shooting and falling; the shuttle door opening through its pose change), the Normandy's arrival (Anderson 6 gestures, the player 7); the second game's post-credits scene with Kelly (both found through `Owner`, in their starting poses) and an N7 outro (the player's 8 gestures). The second game has no `DL_Idle` in its `GesturesConfig`, so its generic standing idle is found only where a level cooks it in. Scripts and logs are in `E:\tests\ME3_Blender_20261211_cutscene_gestures`.

**NLA strips at other frame rates (fixed).** At 24 fps a strip may end a hair past a whole frame (940.0009: the end is float32), and the check that moves the next strip clear of it allowed 0.001 of overlap, so `strips.new` refused the strip and the rest of the actor's keys were lost (the Earth trial's debris and `AndersonPt2ASH` from frame 940). The check is now strict. At 30 fps strips end on whole frames, which is why the cutscene tests didn't see it; the face test's second import runs at 24 fps and now checks every strip of those actors.

The limits these steps left open are on the [roadmap](ROADMAP.md) (§1, *Limits left in finished work*, and §4.1).

---

## 5. Mass Effect Legendary Edition

Before this work the add-on read only the 2012 Mass Effect 3, and the roadmap listed the Legendary Edition as a separate investigation. It turned out to fit the same reader. All three of its games now import: levels, models, materials and textures, animations, and cutscenes.

**How it is built.** A package's two header versions pick a game profile ([`me3_io/game.py`](../me3_io/game.py)): `ME3` (2012, 684 / 194), `LE1` (684 / 171), `LE2` (684 / 168), `LE3` (685 / 205). Parsers ask the profile for what differs, and the level code asks it how the game names its levels. [File formats](file-formats.md) section 0 lists every difference.

| Part | What was done |
| --- | --- |
| Install detection | A Legendary Edition folder holds up to three games; each gets its own resolver. The sidebar has a **Game** setting; File → Import reads a picked `.pcc` with the install that contains it |
| Oodle | Packages, texture mips and texture caches are Oodle-compressed. The game's own `oo2core_8_win64.dll` is loaded from the install through `ctypes` ([`me3_io/oodle.py`](../me3_io/oodle.py)); nothing is bundled |
| Packages | Oodle chunks (`0x400`); `PackageTypeId` only in the third game; a clear error for the 2007 / 2010 releases |
| Textures | `PF_BC7` decoder ([`me3_io/bc7.py`](../me3_io/bc7.py)); BC5 and BC7 are packed into the `.blend` still compressed (DX10 DDS), with the normal-map green flip done in the blocks; the `SourceArt` bulk data of the first two games; Oodle mips |
| Properties | Component classes whose names don't end in `Component`; the dominant lights' shadow-map array |
| Animations | The second game's 16-byte header ahead of the compressed keys |
| Materials | 20-byte texture lookups; `BioMaterialInstanceConstant` (first two games); `LAG_MM_FalloffSphere` as a glow shell; head masters whose mask is computed in the shader no longer clip |
| Levels | The first game's naming: `BIOA_<MAP><nn>` maps with `_ART` / `_LAY` geometry and `_DSG` / `_PLC` / `_CIN` design levels. `BioSnd_*` sound levels are skipped like `BioS_*` (the 2012 game too) |
| DLC | Read from the Legendary Edition's unpacked DLC folders |

**Checked** (Blender 5.2.2 and 5.3.0, 2026-12-10):

- `tests/unit`: 156 tests, with synthetic packages for each game's header, Oodle blocks, BC7 blocks and the per-game `Texture2D` layout.
- [`tests/test_legendary_parsers.py`](../tests/test_legendary_parsers.py): 34 checks over the three games (packages, textures, meshes, materials, animations, levels, one cutscene each).
- [`tests/test_blender_legendary.py`](../tests/test_blender_legendary.py): 22 checks per Blender version. Per game: scan, sub-level checklist, a level import with light-maps, Blender's read of the pass-through BC5 / BC7 files against the decoder (within 10/255), save and reload, models and animations, a cutscene.
- Whole maps: the first game's `BIOA_NOR00` (55 levels: 1,321 mesh objects of which 640 light-mapped, 1,634 lights, 117 armatures) imports in 11.5 s; the second game's `BioP_ProCer` (33 levels: 5,345 mesh objects, 265 lights) in 13.1 s.
- The 2012 game is unchanged: its three game-data suites pass, and renders of a character with an animation, a light-mapped level and three cutscene frames match the previous commit's pixel for pixel (one frame differs by 1/255).

**Name (L12).** With three games read, the add-on is now called **Mass Explorer** (manifest name, sidebar tab, README). The extension id `io_scene_me3`, the operator names, the `ME3 …` node groups and the `me3_*` custom properties keep their names, so installs, scripts and saved `.blend` files (and the asset reuse keyed on `me3_key`) keep working.

### Material names, shader caches and two masters (L4, L6, L5 in part)

| Item | What was done |
| --- | --- |
| L4 Material names | Every `BioMaterialInstanceConstant` of the first two games is named after its class (968 of 968 sampled in 150 Mass Effect 1 level packages, 513 of 513 in Mass Effect 2). They sit on actors: pawns, `BioInert`, `BioUseable`, `BioDoor` and their skeletal components. Such a material now takes its `Parent`'s name and its actor: `HMM_ARM_MEDa_MAT_1a.BioPawn_1`, `Computer_Console_01_MatInst.BioUseable_12`. The `Parent`'s name comes from the reference itself, so a visor whose package the game loads at run time still reads `HMM_VSR_HVYa_MAT_1a.BioPawn_1`. The third game's per-actor `MaterialInstanceConstant_<n>` overrides are named the same way. The object path is kept in `me3_object`, and every material now records its master in `me3_master` |
| L6 Shader caches | The Legendary Edition's `RefShaderCache-PC-D3D-SM5.upk` turned out to have the 2012 game's layout, with D3D11 bytecode that Windows' `D3DDisassemble` reads. Instances with static switches have shader maps of their own, keyed by their static parameter set. The differences are in [file formats](file-formats.md) 3.4. The tools (outside the repository, in `E:\tests\ME3_Blender_20261210_me12\shaders`) print a material's or instance's switches, uniform expressions and any of its shaders' disassembly, for all three games |
| `Opaque_MM` | The second game's most used level master, and the third game's Normandy (the same master in both: same parameters, same compiled default). Translated from the point-light and base-pass shaders of the switch combinations its instances use: `Material_Tile`, the diffuse tint, the Fresnel brightening, specular from the diffuse's red or alpha with the contrast power, emission from the diffuse alpha. Before, the generic graph ignored the tiling, the specular power and the switches, and tinted nothing (the Normandy's red `NorSprGun01_Gun_MatInst01_red` was black). 66 materials in the second game's deck 2, 8 in the 2012 game's `BioA_Nor_200` |
| `APL__MASTER__Mat`, `APL__Interactive__Mat` | The first game's most used masters (273 of 2,047 sampled instances; the second game uses them too). Specular colour and Phong power from their maps and scalars, the `OpacityMask` cut-out, and the emissive colour chain, which the generic graph didn't have: `Emissive` (default 0) switches a prop's glow off unless its instance sets it, and the interactive master picks its colour from `Toggle` / `ToggleEncrypt` |

**Checked:** unit tests (184), the parser suites of both installs, both Blender suites with new checks (the Normandy's `Opaque_MM` graphs in the 2012 game; no generic names, and the new families in the second game's Normandy), and close-up renders before and after (`E:\tests\ME3_Blender_20261210_me12`). The graph formulas are simple products and were not bake-checked.

### Terrain (L1)

`Terrain` actors import as one mesh each ([`me3_io/terrain.py`](../me3_io/terrain.py), [`blender_import/terrain_builder.py`](../blender_import/terrain_builder.py); format in [file formats](file-formats.md) 3.10). Mass Effect 1 has 36, on the uncharted worlds and on Eden Prime, Therum and Noveria; Mass Effect 2 has 32 on three maps; the Legendary Edition's third game 12 (several hidden: Rannoch's), and the 2012 game's Thessia bridge one.

| Part | What was done |
| --- | --- |
| Mesh | The height grid with its holes and flipped diagonals, placed by the actor matrix (`PrePivot` included, and the class's DrawScale3D (256, 256, 256) when the actor has none, which Mass Effect 2's `Unc1Explore` needed). Grids over 1.1M vertices take every second vertex unless **Full Detail** is on: `UNC52` (1025 x 1025, 2.1M triangles) is built whole in about a second. Shaded smooth; reused across imports like other meshes |
| Material | One per terrain: each weighted material's colour and normal texture, blended by the weight maps (four materials per `PF_A8R8G8B8` map, in B, G, R, A order; rows opposite to the heights). A layer is mapped through its `TerrainMaterial.LocalToMapping`, or in world space when its material is one of Mass Effect 1's 14 triplanar layers (`Texture Scale`, `Triplanar Blend Sharpness`), as their shaders do. An overlay texture listed first (`LAV60_Road`) is skipped, which had turned Therum white |
| UI | **Terrain** (on) and **Full Detail** in the sidebar and File > Import; the report counts terrains |

**Checked:** unit tests for the grid (winding after the Y flip, holes, flipped patches, decimation, weight UVs) and the layer rules (192 in all); every terrain of the three Legendary Edition games parses; a Legendary Blender check on Therum's layout level (`BIOA_LAV60_00_LAY`: 199,168 triangles facing up, two weight maps, a triplanar layer, no overlay colour, nothing built with **Terrain** off); the 2012 game's Thessia import counts its terrain. Props were dropped onto each terrain: the median gap between a mesh's lowest point and the ground is -3.0 m on Eden Prime (90 % of meshes below +0.3 m: rocks and trees sit in the ground), -1.3 m on Therum, -0.6 to -2 m on Mass Effect 2's `Unc1Explore` and within 0.2 m on Tuchanka's far camp (third game). Renders: `E:\tests\ME3_Blender_20261210_me12\terrain`. The weights matched the slopes: rock where the ground is steep, snow or sand where it is flat.

**Left out** (roadmap L1): terrain light-maps, the rest of the layer materials' graphs.

### Placement on terrain, and foliage (L1)

**Placement checked against the game.** Each `TerrainComponent` caches the game's collision vertices in world space ([file formats](file-formats.md) 3.10). Taken back through the importer's actor matrix, they land on the height grid within 0.2 units for every terrain of the three Legendary games and the 2012 game's. The props-on-the-ground measure used before (median -3.0 m on Eden Prime) mixed in the backdrop terrains under the playable one and props that stand on meshes or inside caves, so it couldn't tell. The collision check found one bug: four of Mass Effect 2's Firewalker terrains were up to 72 units (0.7 m) off. Their yaw is not a multiple of 4, and the engine floors every rotator component to a multiple of 4 (its `FRotationMatrix` reads a 16384-entry sine table). `compose_ue3_matrix` now does the same for integer rotators (`engine_rotator`). That moves every actor and component with such a rotation by up to 3/65536 of a turn, a few centimetres at 100 m. Matinee's fractional rotators are unchanged.

**Foliage** ([`me3_io/foliage.py`](../me3_io/foliage.py), [`blender_import/foliage_builder.py`](../blender_import/foliage_builder.py); format in [file formats](file-formats.md) 3.11). A survey of every package of the three Legendary games found no terrain decorations. It found two kinds of foliage, both now imported (**Foliage**, on by default):

| Kind | Where | How |
| --- | --- | --- |
| Terrain layer foliage (`TerrainMaterial.FoliageMeshes`) | 31 of the first game's 36 terrains, the second game's ten Firewalker terrains | The game makes the instances at run time from a seed, so the importer draws them anew by the same rules: `Density` per quad where the layer's weight (from the weight maps) reaches `AlphaMapThreshold`, tilted towards the slope by `SlopeRotationBlend`, scaled within the scale bounds, standing on the mesh as built (on the decimated surface when the terrain is decimated). A terrain gets at most a million instances unless **Full Detail** is on (the uncharted worlds have up to 6 million at full density) |
| `FoliageFactory` volumes (`FoliageComponent.LitInstances`) | The third game, Legendary and 2012: London, the Crucible, the Normandy's crash site, Rannoch, a multiplayer map | Stored per instance by the editor; imported exactly |

Each foliage mesh becomes one object of Geometry Nodes instances (a point per instance, the shared **ME3 Foliage** group), with the prototype carrying the foliage's material. In the viewport an object shows at most 100,000 instances; renders show all.

**Checked** (Blender 5.2.2, 2026-12-10; scripts and renders in `E:\tests\ME3_Blender_20261210_foliage`):

- The weight-map row order: layer weights read this way follow slope (rock layers +0.5 to +0.8 correlation with steepness on the uncharted worlds, about 0 when flipped).
- Eden Prime's `BIOA_PRO10_00_LAY`: 81,237 grass, fern, pollen and rock instances, every one evaluated, standing on the terrain within 0.4 mm. Therum (the Legendary suite): 5 meshes, 158,948 instances. `UNC20`: about 1M of 5.9M kept (17%), imported in 6.1 s, standing on the decimated mesh within 0.1 mm. Firewalker (`BioP_Unc1Explore`): 36,714 on 10 terrains, within 2.6 mm.
- The third game's foliage volumes: `BioP_End003_Crash` (Legendary, 4,383 plants) and London's `BioA_End001_900` (2012, 234 trees, bushes and fire cards). Where a downward ray from an instance reaches ground directly, the instance stands at 0.000 m.
- Renders `pro10_*.png`, `le3_end003_*.png` (with `le3_end003_2_1_nofoliage.png` for comparison), `me3_end001_*.png`, `unc20_*.png`, `unc1explore_*.png`.
- Tests: 10 unit tests (`tests/unit/test_foliage.py`: the rotator floor, the weight rows, density, threshold, holes, slope, the decimated surface, the Blender rotation, a synthetic `FoliageComponent`), 202 in all. The Legendary Blender suite checks Therum's foliage (on the ground, evaluated, off with the switch). It and the 2012 game's import and cutscene suites pass.

**Limits.** Terrain foliage is a new draw, not the game's pattern. The scale rule (a uniform scale, the product of the two ranges) is an assumption: the struct's documentation could not be reached. The game's draw distances (`MaxDrawRadius`, thinning), wind sway (`SwayScale`) and the instances' stored lighting are not used. Eden Prime's grass blades render dark, and on the crash site the level's own plant cards show solid green with or without the foliage: material matters, not placement; not looked into.

### Ambient poses

Before this work a level imported with its characters (**Ignore Characters** off) stood every one of them in its reference pose, a T-pose. **Ambient Poses** (on by default; [`me3_io/ambient.py`](../me3_io/ambient.py), [`blender_import/ambient_builder.py`](../blender_import/ambient_builder.py); format in [file formats](file-formats.md) 3.12) gives each placed skeletal actor the pose the game gives it.

**What poses them.** A survey of every package of the three Legendary games looked for what drives the characters standing about a level:

| Game | Placed characters | Driven by |
| --- | --- | --- |
| 3 | `SFXStuntActor` (1,739 in the levels), pawns | Ambient performances (`SFXAmbPerfGameData`, 550 in 112 packages), named by the actor's gesture module; Kismet changes them at run time (`SFXSeqAct_SetAmbientPerformance`, 1,929) |
| 3 | `SFXSkeletalMeshActor` (873: the Citadel's crowds) | The mesh's animation node (`AnimNodeSequence`: sequence, start time, rate, play and loop flags) |
| 2 | `SFXSkeletalMeshActorMAT` (674), `BioPawn` (567), `SkeletalMeshActor` (778) | Mostly looping Matinee (425 looping `SeqAct_Interp`s); a few animation nodes |
| 1 | `BioPawn` (2,769) | Action stations (`BPC_ActionStation`, prefabs such as `PF_AS_WI_ElbowTableTalk_ChairComfy02`); no ambient performances |

No class is called `BioScene`; the conversation and cutscene rigs are `BioStage`s (**Cinematic Stages**).

**How a pose is chosen.** A performance is a list of poses, each an idle loop with gestures and transitions. The importer takes one idle per actor from the data alone: the performance's pose whose idle is the actor's own default pose (a console worker whose performance starts standing types, as its default says), else the start pose, else the first one (start -1: the game picks). A character with no performance takes its gesture module's default pose. An actor without a gesture module plays its mesh's animation node, from the node's `CurrentTime`, at its `Rate`, looping when `bLooping`; a node that doesn't play holds its pose at `CurrentTime`. The game's random gestures and pose changes are left out.

**Findings.**

- The generic standing idle (`HMM_DL_StandingDefault` `DL_Idle`) is cooked into few maps (none of the Hollows' 57 packages has it). The game keeps it in `GesturesConfig.pcc`, which holds only that sequence; the importer reads it from there first (searching the map for it cost 4.5 s on the Citadel dock).
- The gesture sets are human male (`HMM_`) for every body. The game has race copies of a few (`HMF_`, the husks' `HSK_` copies of `HMM_2P`), cooked as `<RACE>_<set>_<sequence>`; the importer plays a copy when the package has one. There is no turian, krogan or salarian copy of the standing idle anywhere in the game, and the krogans' own default-pose set names the human sequence: the game plays human idles on other skeletons by bone name. Renders of krogan and husks in `DL_Idle` show them standing naturally.
- An armature in an excluded collection (hidden actors, stages) has no pose until Blender evaluates it, and assigning an action slot to it crashes Blender 5.2 (`foreach_action_slot_use_with_references`). `ensure_poses` links such armatures to the scene for one update first.

**Checked** (Blender 5.2.2, 2026-12-11; scripts and renders in `E:\tests\ME3_Blender_20261210_vignettes`):

- The Legendary third game: 2,619 of 3,277 placed skeletal actors in 446 packages get a pose, no errors: 1,719 of 1,739 stunt actors, 829 of 873 crowd actors, every pawn. By source: 1,599 default poses, 837 animation nodes, 153 start poses, 13 own default poses, 17 first poses; 1,134 take the idle from `GesturesConfig`. Left as they were: cutscene-only `SkeletalMeshCinematicActor`s (283, Matinee drives them), doors and props with anim trees. The second game: 67 of 2,561 (animation nodes). The first game: none.
- The Cerberus facility's `BioD_CerJcb_350FacilAmbs`: 12 characters (arms crossed, omni-tool scans, conspiring, crouching, urgent talk, standing); the same 12 in the 2012 game. Every posed rig leaves its reference pose and repeats exactly over its key range. Kro002's Hollows: 37 (husks and krogan). The Citadel dock with its art levels: 50, seated on the waiting-area chairs and leaning on counters (`overview_dock.png`, posed above, reference pose below).
- Time: posing adds about 50 ms a character (the Citadel dock's 40 in 2.3 s, the Hollows' 37 in 1.9 s). Characters with the same rig and idle share one build, copied with its keys moved.
- Tests: 7 unit tests (`tests/unit/test_ambient.py`: the pose choice, race codes, a synthetic performance with its start pose, own default pose and race copy, a synthetic animation node, the held pose), 209 in all; the Legendary Blender suite checks the facility's 12 characters, their loops, and the switch. The Legendary suite and the 2012 game's import and cutscene suites pass.

**Limits.** One idle per character, without the game's gestures and pose changes. The first two games' vignettes (action stations, looping Matinee) and the crowd actors' heads are open (roadmap L15 to L17).

### Mass Effect 2's background characters: lite pawns and looping vignettes (L16)

**Ambient Poses** posed 67 of the second game's placed skeletal actors (animation nodes). A survey of every Legendary second-game package found what drives the rest. The roadmap had assumed looping Matinee and its AnimControl keys; that is the smaller part:

| What | Count (placed, the Legendary second game) | Driven by |
| --- | --- | --- |
| Lite pawns (`SFXSkeletalMeshActorMAT`) | 845, of which 801 in design levels; 729 of those reached by no Kismet | The mesh's `AnimTreeTemplate`: 61 `BIOG_AnimTree_LitePawn` trees (`SuperLite_Talking`, `_Dead`, `_Standing`, `_Sitting`, `_Leaning`, `_Specialty`, `_Console`, the volus, hanar, elcor and keeper). The tree is a `BioAnimNodeBlendByAction` whose Posture child is a `BioAnimNodeRandom` ("AmbientTwitches") over the idle (chance 10) and its twitches (chance 1 each), or, for the dead, a lone `AnimNodeSequence` that doesn't play |
| Looping vignettes (`SeqAct_Interp` with `bLooping`) | 425 in 156 packages, 624 groups | 209 `BioEvtSysTrackGesture`s naming the pose the actor idles in (`nmStartingPoseSet` / `nmStartingPoseAnim`, `m_fStartPoseOffset`): rifles at the ready, asleep, typing, desks, bartenders, sitting on a knee. Only 54 groups have AnimControl keys (a hovering drone, monkeys, corpses, welders) |
| `BioPawn`s (734) | | Mostly action stations, as in the first game: `BIOG_ActionStation_O`, `m_eDefaultClassification` `BPC_ActionStation` (roadmap L15); 128 are put to work by a vignette |

**Lite pawns.** A skeletal mesh component without an animation node of its own (`Animations` empty; the engine's default is none) plays its `AnimTreeTemplate`'s idle (`tree_idle_node`). From the root, a random node passes on the child it picks most often (`RandomInfo`'s `Chance`), any other node its heaviest child (the template's saved `Weight`). The template's saved state is not a guide for the random node: `Sitting04`'s was playing a twitch. A sequence under a random node loops from a phase taken from the actor's name (every lite pawn of a tree shares the node's `CurrentTime`); a lone node keeps the animation-node rules (the dead hold their pose at `CurrentTime`). Some trees' main loop is a twitch by name (`Sitting03` plays `WI_RecliningTwitch01` with chance 10): that is what the game plays.

**Vignettes.** For each looping `SeqAct_Interp` of a package (`vignettes`, read once per package):

- a gesture track poses the actor its `m_nmFindActor` names: the `SeqAct_Interp`'s variable link of that name with `ActorTrack_UseObjectPinForActor` (113 of 209 use the pin `Owner`), else the actor of that Tag, else the group's own. The idle loops from `m_fStartPoseOffset`. Keyed gestures (`m_aGestures`, 55 tracks) are left out.
- 116 of the 209 gesture groups get their actor through a `SeqVar_External`: the vignettes are shared sequences (`Sequence_1195`) played by `SequenceReference`s, and the reference's variable link whose `LinkVar` names the external variable (`SeqVar_External_0`) holds the outside variable. The Matinee parser now follows these for every group binding, cutscenes included.
- an AnimControl group plays its first key, as the Matinee plays it: each pass lasts `InterpLength`, so the importer keys the span of the sequence that pass covers (`loop_clip`: from the key's start offset, `InterpLength` x play rate seconds; past the sequence's end its last frame holds, or a looping key starts over). Matinees under 0.25 s of sequence (0.07 s to 0.09 s in the game: corpses, collapsed weapons, a prop's state) hold the first pose.
- a keyed Move track on the same group places the actor at its time-0 key (`IMF_World`, or on top of the actor for `IMF_RelativeToInitial`): Samara's meditation 0.94 m below her placement, the Omega garage recruiter 11 m away, the prison beatings at the origin (their sequences carry the world placement).
- the gesture sequences are cooked as `<set>_<sequence>` (`HMM_WI_Asleep_WI_AsleepIdle`), often in the map's persistent level rather than the design level that plays them: the design level's import of that name leads there. Race copies apply as in the third game.

A vignette comes first, then a gesture module (the third game), then the mesh's node or tree. The armature's `me3_ambient_vignette` names the Kismet sequence; `me3_ambient_source` is `vignette gesture`, `vignette anim control` or `anim tree`.

**Checked** (Blender 5.2.2, 2026-12-11; scripts and renders in `E:\tests\ME3_Blender_20261211_me2loops`):

- The Legendary second game: 1,103 of 3,082 placed skeletal actors posed: 754 lite pawns from their trees, 205 animation nodes, 120 gesture vignettes, 24 AnimControl vignettes, none failing to decode. (The survey now loads each package with its persistent level as a hint, as an import does; loaded alone, as before, packages yield 2,561 actors, 67 of them posed by animation nodes.) 146 of the 147 actors bound to a looping vignette in their own package get its sequence; the miss is the Collector base's hatch (`EndGm2_OpenHatch_part1_2`, not cooked there).
- The third game: 2,664 of 3,287 (was 2,639): 16 lite pawns (dead krogan in Grunt's mission, a DLC gunship hovering) and 50 vignettes (distant Reapers, the news drones, the AA gun's firing loop, the London survivors, Legion at the orb), of which 25 were posed by their performance before. The first game: 13 vignettes (Kirrahe's salarians on Virmire standing idle, four collapsed weapons in `BIOA_NOR10_11_DS1`), 6,130 still in reference pose.
- Afterlife (`BioP_OmgHub`, the bar and its art level): 39 posed (38 lite pawns), leaning on the railing, seated at tables with elbows down, the bartender, talking and listening (`overview_bar.png`: posed above, reference pose below; `sheet_iso_bar.png`). Alone, `BioD_OmgHub_220DenBar` adds the 4 vignette pawns (the Eclipse guards' rifles, the bartender, arms crossed) in 6 s.
- The Normandy: Joker in his chair at the cockpit keyboard, Kelly typing at the yeoman's terminal (`ctx_joker.png`, `ctx_kelly.png`), the cook, Chakwas at her desk. Illium's spaceport with hidden actors: Detective Anaya seated at her desk, feet 6 mm above the floor; Samara in the lotus pose 6.8 cm above it, moved there by the vignette's Move track (`ctx_anaya.png`, `ctx_samara.png`).
- Reading a package's vignettes takes 8 ms to 130 ms.
- Tests: 3 unit tests (`tests/unit/test_ambient.py`: a lite pawn tree whose saved weight points at a twitch, and a dead pose; vignettes through a `SequenceReference`'s external variable, a 0.09 s AnimControl Matinee holding its pose where its Move track puts the actor, a cutscene that doesn't loop; `loop_clip`), 212 in all; the Legendary Blender suite checks Afterlife's bar. The Legendary suite and the 2012 game's import and cutscene suites pass.

**Limits.** One pose per actor: a vignette's later Move keys are not followed, so a vignette that walks or runs its actor along a path (the third game's distant Reapers, `AM_RunLoop` on the Normandy tour) loops in place at its start; AnimControl groups play their first key only (3 groups have more). The first vignette binding an actor wins; the game picks between plot variants (Kelly's cabin has several) by Kismet, which is not followed. Vignettes are read per package: one whose actor is in another package of the map is left out, and so are the player and actors spawned at run time. The second game's `BioPawn`s at action stations (most of its 734) stay in reference pose (roadmap L15).

### Five more of the first game's masters (L5)

Translated from the Legendary Edition's SM5 shader cache like `Opaque_MM` and the APL masters, at time 0 where the shaders animate. They are the first game's most used after the APL masters: 512 of the 2,047 instances in 150 sampled level packages. With the APL masters, 783 of the 2,047 now get their shader's graph.

| Master | What was done |
| --- | --- |
| `HMM_ARM_MASTER_MAT` (149, human armour and helmets) | Specular colour from the `SPwr_Stack`'s green, Phong power 100 S.r^0.45, the cube map's reflection (`CubeMap_Intensity_Scalar`, 0.1 to 0.5 on instances) masked by its alpha, and the glow `Diff_Stack`.a x `HMM_ARM_ALL_Emis_Vector` x the pulse at time 0 (0.454). Before, the generic graph used no specular map |
| `Blank`, `Blank_1sided` (126, hologram cards and screens) | Additive: the card's texture times the video lines and distortion pattern, `Color` and `Intensity`, at the flicker's low point (`Minimum_Intensity`). The generic graph was already close (renders differ by about 2/255 on average) |
| `ElevatorConsole02_Material01` (99) | Its textures are fixed in the master, not parameters: the generic graph had taken the `Damaged` detail texture for the normal map. Now the console's own normal map, Phong power 27, specular from the shade map's red, and the red lights the normal map's alpha marks (`N.a x (4, 0.01, 0)`). `Emissive` is 0 on all 99, so the toggle colours stay dark |
| `VI_ARM_NKD_Master_Mat` (76, Avina and the VI heads) | Additive. The VI's diffuse stack seen through the holo distortion, the scan pattern, the rim brightening n^10 and the fade toward the silhouette n^0.9 (n = N.V). Before, the stack's mask channels showed as green and blue lines on a red head. The shader's bump offsets along the view are left out |
| `Containment_Cells_Master_Mat` (62) | `DiffuseColour` tints only where the diffuse alpha marks it (stripes), instead of the whole prop; specular 1.7 S.rgb x tint, Phong power 70 S.a |

The `Damaged` layers (a detail normal and a darkening) are left out: `Damaged` is 0 on every instance seen.

**Checked:** a bake check (`E:\tests\ME3_Blender_20261210_l5b\check_l5_bake.py`) puts 18 instances of the five families on a plane, bakes the sockets feeding base colour, specular, roughness and emission with Closest sampling and compares them with the shader formulas in NumPy on the decoded textures: worst 99th-percentile error 0.009 (the VI hologram's distorted UVs were checked by render only). Before/after renders of armour (`BIOG_HMM_ARM_LGT_R`), the VI materials on a head, containment cells (`BIOA_UNC13`) and Noveria's holograms and elevator consoles (`BIOA_ICE60`) are in the same folder. The Legendary Blender suite now checks for `holo_card` materials in the first game's Normandy and `hmm_arm` on its armour models, and passes on Blender 5.2.2 and 5.3.0; the 2012 game's Blender suite (5.2.2) and the 192 unit tests pass.

### Eight more of the first game's masters (L5)

The same way, the next eight by use: 264 instances. With the earlier ones, 1,047 of the 2,047 sampled instances now get their shader's graph; most of the rest are head, eye, lash, scalp, visor and `TNT_*` masters, which have graphs of their own.

| Master | What was done |
| --- | --- |
| `GTH_TNT_MASTER_MAT` (62, geth) | The tint mask's blue lerps the plates to `TNT_Colour_03`, then the stripe colour; cube map from the specular stack's red, specular its green, Phong power 100 x blue, and the head lamp (`TNT_Emis`) from its alpha. Before, the generic graph left the plates white whatever the instance's colour |
| `HMM_HGR_MASTER_MAT` (52, helmets and breathers) | Four tint colours and a stripe, as the clothes tint master, with its own channels: albedo 2 tint x the stack's green, specular tint x `HGR_Spec_Control` + red x `HGR_Base_Spec`, Phong power from the tint mask and `SPwr_Parameter_01`-`_04`. Before, the helmets showed their tint mask (green and teal) as colour |
| `PTY_HMM_BRT_MASTER_Mat` (33, light breathers) | As the armour master, with its Phong power in the specular stack's blue and an amber glow (`Emis_Scalar` x `Emis_Colour_Vector`) |
| `HMM_CTH_MASTER_MAT` (33, clothes and uniforms) | The insignia layer (`HMN_Addn_Diff` / `_Norm`, clamped, at (uv + `Texture_Param_Vector`) x (4, 8)), skin areas (the specular stack's alpha at 0) tinted by `SkinTone`, and a grazing rim. Before, the uniforms came out black with their stripes misplaced |
| `VI_EYE_Master_Mat` (30) | Additive, like the VI holograms: the eye stack, the tron lines and the first frame of an 8 x 8 `TextureFlipBook`, which the parser now keeps apart from the 2D textures (`flipbook_textures`) |
| `CBT_TRT_MASTER_MAT` (20, combat drones) | Body and dark colours by the mask's red, the stripe by its green, specular and gloss from the diffuse stack. Before, the generic graph clipped the drones by an alpha that isn't their opacity, and they all but vanished |
| `KRO_ARM_MASTER_MAT`, `TUR_ARM_MASTER_MAT` (17 each) | As the human armour master with a specular colour vector, the rim term (`Rim_Control_Scalar` x `Rim_Vector` x (1 - N.V)^9, on a normal pulled towards the surface's by `Rim_Scalar`) and their pulses at time 0 (0.55, 0.85). Before, the krogan armour came out washed out |

Left out: the transmission terms of the clothes, krogan and turian masters (a wrap of the light, about 5% on the armour seen), the turian anisotropic highlight (black on all 17 instances), the VI eye's bump offset, and the drones' clip when dead.

**UV fix.** A sample at a scaled or offset UV has to allow for the V flip: meshes store 1 - v and images are bottom-up, so a scale pivots on the other edge. `_game_uv` does it. The VI holograms of the previous batch scaled and distorted their UVs in Blender's space; their bake error (mean over the texels) drops from 0.39 to 0.01 on Mira's hair, and their circuit pattern moves where the game puts it.

**Checked:** the bake check (`E:\tests\ME3_Blender_20261210_l5c\check_l5_bake.py`) now covers all thirteen families. It samples the transformed textures from the top-down image in the game's UVs, following each texture's address mode, and bakes at 120 pixels, so that texel centres don't fall on texture texel edges. The 99th-percentile error is under 0.01 for all but the two VI families (0.01 for the eye; up to 0.28, mean 0.01, for the holograms, where Closest sampling under the distortion lands on texel edges). Before/after renders of helmets, krogan and turian armour, clothes, breathers, drones, the geth and the VI heads are in the same folder (`cmp_*.png`). The Legendary parser test now checks that the VI eye's flipbook is kept apart and decodes, and the Legendary Blender suite checks for `hmm_hgr` on the first game's armour models; both pass, the Blender suite on 5.2.2 and 5.3.0. The 2012 game's Blender suite (5.2.2) and the 192 unit tests pass.

### Six more of the first game's masters (L5)

The next six by use: 76 instances, which brings the sampled instances that get their shader's graph to 1,123 of 2,047. Two of them are shared with the second game, which the family map now covers too: its `HMN_HAT_MASTER_MAT` compiles to the same shader, and its `Cargo_Container_02_MASTER_MAT` is a smaller variant with the same diffuse and specular.

| Master | What was done |
| --- | --- |
| `Crate_SM_Mat` (16, large crates) | The diffuse times `Diffuse_Multiplier` (about 0.07 on every instance), lerped to the red `Diffuse_Color` where the normal map's alpha marks it; specular colour from the diffuse alpha, Phong power 20, and a red light strip from the emissive map. Before, the crates came out grey |
| `HMN_HAT_MASTER_MAT` (15, caps) | Two tint colours by the stack's blue, shaded by its alpha; specular colour from its green, Phong power from its red. Before, the caps came out black |
| `CBT_RAD_MASTER_MAT` (14, rachni workers) | Green albedo from the stack's alpha and `RAD_Diff_Vector`, a strong green rim (the armour masters' rim term, cubed rather than to the 9th, in the emission), and the charge glow (`Charge`, 0 on every instance seen) |
| `Ore_Mat` (13, ore deposits) | The albedo is a reflection: three cube maps along the reflected view, tinted between `ColorBase` and `ColorSecond` by the diffuse map's blue and brightened at grazing angles; a tenth of it glows; specular colour `SpecColor` (up to 30) on the diffuse map's red. Before, the iridium showed its green diffuse; it now comes out gold |
| `Cargo_Container_02_MASTER_MAT` (10, cargo containers) | The diffuse's green times `PLC_Diffuse_Vector`, lerped to `Diffuse_Color` by its red; specular from its blue at Phong power 20; flickering lights and a faint blue rim in the emission. Before, the generic graph took the damage normal map for the colour, and the containers came out green |
| `RBT_HDR_MASTER_MAT` (8, geth assault and rocket drones) | Albedo from the stack's alpha and the diffuse and Phong colour vectors, cube map and specular from its green, a blue glow from its blue |

The crates and containers carry the `Damaged` layer that earlier batches left out, and it is on for half of the containers: a darkening and a detail normal from the `Damaged` texture's alpha, at 4 times the UVs and scaled by a speckle map in the first game, at the UVs in the second. Left out: the rachni workers' wrap lighting (a transmission term), and the geth drones' albedo highlight along the dominant light, which a Blender material can't see.

**Checked:** the bake check (`E:\tests\ME3_Blender_20261210_l5d\check_l5_bake.py`) now covers nineteen families: worst 99th-percentile error 0.011 on the six new ones in the first game (including a damaged container), 0.005 on the second game's containers and caps. The view-dependent terms (the ore's reflection, the rims) were checked by render: before/after renders of crates and containers (`BIOA_UNC13_02_DSG`, and in the level), the ore (`ore_render.py`), the rachni worker, the geth drone and the caps are in the same folder (`cmp_*.png`). The Legendary Blender suite passes on Blender 5.2.2 and 5.3.0, the 2012 game's Blender suite (5.2.2) and the 192 unit tests pass; neither suite asserts the six new families, so the bake check is their test.

### Four more of the first game's masters (L5)

The next four by use that reach an import: 32 instances, which brings the sampled instances that get their shader's graph to 1,155 of 2,047. The caps' badge master is shared with the second game, whose copy compiles to the same shader.

| Master | What was done |
| --- | --- |
| `WI_Mat` (12, the world-interaction marker `WI_Lying_MDL`) | Constant colours: a blue albedo (0, 0.2, 1) and glow (0, 0.1, 0.5), specular the same blue at Phong power 15, masked by 1 - `Invisible`. Level imports don't place the inert actors that carry it; a model import shows it |
| `CBT_RAC_MASTER_MAT` (7, rachni soldiers) | Albedo from the diffuse stack times `RAC_Diff_Colour_Vector`, plus the rim term to the 10th. Unlike the rachni workers' master, this one lights the rim as part of the albedo rather than adding it as a glow. Specular colour is the spec stack times `Rim_Vector`, at Phong power 100 |
| `HMM_HAT_Cap_Decal_MASTER_MAT` (7, the badges on the caps' fronts) | Grey albedo from the stack's red, specular from its green, Phong power 100 times its blue, masked by its alpha times `Cap_Opac_Scalar`. Before, the generic graph took the stack's colour, and the badges came out bright green; they are now dark, with sharp highlights |
| `Crate_LG_Mat` (6, extra-large crates) | The small crates' shader without the emissive map, so the crate builder takes both. Before, the crates came out crumpled red-brown; they now have orange frames and near-black panels, as the small crates do |

`Leaf_01_Mat` (8) was left out: only particle sprites use it (falling leaves), and particles are not imported. Left out from the rachni soldiers: the wrap lighting, and the share of the albedo (1.2 times the spec stack's green times the diffuse) that the shader lights evenly, not by the light's direction.

**Checked:** the bake check (`E:\tests\ME3_Blender_20261210_l5e\check_l5_bake.py`) now covers 22 families and also bakes the mask: worst 99th-percentile error 0.0075 on the new ones (ME1 and ME2), and the badges' mask matches exactly. Before/after renders of the rachni soldier, the extra-large crates and the caps' badges are in the same folder (`cmp_*.png`). The Legendary Blender suite passes on Blender 5.2.2.

### The alien heads and eyes (L5)

The krogan, turian and salarian head and eye masters (`KRO_`, `TUR_`, `SAL_HED_PRO_MASTER_MAT` and `_HED_EYE_MASTER_MAT`, in `BIOC_Materials`): 62 instances, which brings the sampled instances that get their shader's graph to 1,217 of 2,047. No head or eye graph took them before, so they had the generic one.

The six names are in all three games, but the shaders are not all the same. The second game's eyes compile to the first's shaders. Its turian head drops the x 100 on the Phong power, and its salarian head drops the spec map; the builders do both by game. Its krogan head, and the third game's six, differ more. A new table, `_MASTER_GAMES`, limits a family to the games whose shader was translated, so those still take the generic graph (see the [roadmap](ROADMAP.md), L5 b).

| Master | What was done |
| --- | --- |
| `KRO_HED_PRO_MASTER_MAT` (13) | Skin and helmet tints on the diffuse, then the face, shell and lips gradients from the second tint map, the `Addn` layer and the teeth. Specular from the tint map's green, plus a highlight on the shell that grows face-on (sat(N . V)^5), at Phong power 100 times the tint map's alpha. Before, the head came out brown with a grey brow; it is now the krogan's yellow, as `SkinTone` sets it |
| `TUR_HED_PRO_MASTER_MAT` (11) | Bone, socket, teeth and skin tints from the tint map, the second diffuse colour, the `Addn` layer and the clan tattoos (two masks, each picked by vectors and scalars). Before, the generic graph left the tattoos out: Nihilus came out grey, and now has his white markings. Masked by a value the shader computes, 1 - T.g (1 - `Mask`), which is 1 wherever `Mask` is 1, as in every sampled instance |
| `SAL_HED_PRO_MASTER_MAT` (7) | Skin tone on the diffuse, then the `Addn` layer, the second diffuse colour and the tattoos. The specular colour includes the albedo and a 1 - N . V term. Before, the salarians came out pale pink; they are now ochre |
| `KRO_` and `TUR_HED_EYE_MASTER_MAT` (13, 11) | The pupil parameter (`Krogan_Pupil` is 2 in every instance) widens the iris about the eye's middle: all textures but the mask are sampled at the warped UV. Albedo the masked, tinted diffuse plus a dim reflection of the master's cube map |
| `SAL_HED_EYE_MASTER_MAT` (7) | Iris and pupil colours from the spec map, two cube-map reflections, white specular and a faint glow. Before, the generic graph showed the spec map's blue iris ring; the eyes are now dark and glossy |

The heads add the `Addn` map's detail normal where its mask is set. Their normal maps (BC5) and `Addn` maps (BC7) are both flipped on import, so the sum is built in colour space, as for the crates' `Damaged` layer. A new check, `_green_flipped`, negates the detail's green if only one of the two is flipped. The eyes' lens glint, a sharp Blinn highlight the shaders add to the albedo along the dominant light, which a material can't see, is a clear coat on the lens normal. Left out: the heads' wrap lighting and transmission terms, as everywhere.

**Checked:** the bake check (`E:\tests\ME3_Blender_20261210_l5f\check_l5_bake.py`) covers 28 families and now also strips the labelled view-dependent specular terms (`Facing`, `Rim`). Worst 99th-percentile error on the six new families: 0.020 in the first game (`BIOA_UNC13_02_DSG`, `BIOA_STA20_10C_DSG`) and 0.028 in the second (`BioD_CitAsL_210FirstStop`, `BioD_CitHub_CouncilTower`), with the second game's power and spec-map differences. Before/after renders of the three species are in the same folder (`cmp_*.png`). The Legendary Blender suite, the 2012 game's Blender suite (the six take the generic graph there, as before) and the 192 unit tests pass on Blender 5.2.2.

### The alien heads and eyes in the other games (L5 b)

The six alien head and eye masters now get their graphs in all three games, the 2012 game's included. The two games' remaining shaders were dumped and compared: the Legendary Edition's (SM5) for the second and third games, and the 2012 game's (SM3, from `RefShaderCache-PC-D3D-SM3.upk`). The 2012 game and the Legendary Edition compile the third game's six to the same maths, apart from the cube maps noted below. The table that limited a family to some games (`_MASTER_GAMES`) is gone; the builders branch on the game where the shaders differ. In 150 sampled level packages of the Legendary Edition's third game: 29 turian heads and 29 eyes, 33 salarian heads and 33 eyes, 9 krogan heads and 13 eyes.

| Master | Second game | Third game |
| --- | --- | --- |
| `KRO_HED_PRO_MASTER_MAT` | Lit with the normal map alone; N + m A, the `Addn` detail normal, feeds only the shell's facing highlight (`_addn_normal(shade=False)`) | As the second game, with a three-channel normal map (the Normal Map node reads all three anyway) |
| `TUR_HED_PRO_MASTER_MAT` | No x 100 on the Phong power (done before) | The first game's x 100 again |
| `SAL_HED_PRO_MASTER_MAT` | No spec map (done before) | As the second game |
| `KRO_HED_EYE_MASTER_MAT` | As the first game | The iris and lens normals at the mesh's UVs, not the pupil's; the 2012 game's master has no cube map |
| `TUR_HED_EYE_MASTER_MAT` | As the first game | A slimmer shader with two textures (`Eye_Norm`, `EYE_Diff`) and new parameters: albedo sat(N . V)^2 (`CubeMap_Intensity` x the cube map + the tinted diffuse), plus, in the Legendary Edition only, a second, fixed cube map at the rim; white specular `Eye_Specular` at `EYE_Spec_Power`. New builder `_build_tur_eye_third` |
| `SAL_HED_EYE_MASTER_MAT` | As the first game | As the first game; the 2012 game's master has no cube maps |

Two fixes apply to every game. The krogan head's teeth are weighted by the diffuse map's red channel, not its alpha (`mul r6.xyzw, r5.xyzx` reads `x` into `w`); the first translation and its bake check both misread it. The heads' lerps no longer clamp their factor, because the shaders don't. Blender's Mix node clamps by default, and `TUR_HED_Diffuse02_Scalar` is 2 in 11 of the 29 sampled turian heads of the Legendary Edition's third game, so those heads lost half their second diffuse colour (`_lerp_free`).

Garrus's own head in the third game uses `CubeMapMask_MASTER_MAT`, not the turian head master, so only his eyes change. One salarian in the 2012 game (`global_salarian_alt`) has eyes whose instance is parented to the turian eye master; it is built as a turian eye, as the game draws it.

**Checked:** the bake check (`E:\tests\ME3_Blender_20261210_l5g\check_l5_bake.py`, with the new turian eye and the teeth fix). Worst 99th-percentile error on the six families: 0.0053 in the 2012 game (`BioD_KroGar_230TowerGate`, `BioD_Kro002_padok`, `BioD_Kro002_650rendezvous`, `BioH_Garrus_00`), and 0.016 or less for every other family in the first and second games and the Legendary Edition's third (the salarian heads' roughness is the largest of them). The exception is the turian head's base colour in the Legendary Edition, 0.011 to 0.036. That one is a limit of the check, not of the graph: its 4096² diffuse map (`TUR_HED_PRO_Diff_Stack`) loads into Blender equal to the decoder's within 1/255, but in about 2.7% of Cycles' bake texels the bake picks the texel next to the one the check samples. Taking the best of the nine neighbours, the error is 2e-7. Before/after renders of krogan, turian and salarian heads in the 2012 game and the Legendary Edition, and the second game's krogan, are in the same folder (`compare_sheet.png`, `*_before_*.png`, `*_after_*.png`). The 2012 game's Blender suite asserts the families and the krogan head's facing-only normal (3d); it, the Legendary Blender suite and the 192 unit tests pass on Blender 5.2.2.

### The first game's masters in the other games (L5 c)

The family map applied the first game's graphs by master name in every game, and most of the names are in the other games too. A scan of every package found them as Material exports in 471 packages of the second game, 699 of the Legendary Edition's third and 367 of the 2012 game, the main target: `Blank` (253 copies in the 2012 game, the Citadel's hologram screens), `Crate_SM_Mat` (96), `HMM_CTH_MASTER_MAT` (54), `Crate_LG_Mat` (25), the caps' badges (13), the VI holograms (12), krogan armour (10), and one or a few of nine others. Each name was dumped from the Legendary Edition's three caches (the same base pass, `TBasePassPixelShaderFNoLightMapPolicyNoSkyLight`, static and skinned) and compared with the first game's, and the 2012 game's VI masters with the Legendary Edition's.

| Master | Second game | Third game |
| --- | --- | --- |
| `HMN_HAT_MASTER_MAT`, `HMM_HAT_Cap_Decal_MASTER_MAT`, `PTY_HMM_BRT_MASTER_Mat`, `RBT_HDR_MASTER_MAT`, `VI_EYE_Master_Mat` | Same shader | Other shaders, except the VI eye (same in the Legendary Edition; the 2012 game's has a sixth texture and other defaults) |
| `HMM_ARM_MASTER_MAT` | Same maths: one more (unread) vector and scalar shift the registers | Another shader |
| `GTH_TNT_MASTER_MAT` | Same maths, reordered | Another shader |
| `ElevatorConsole02_Material01` | Same but one `-0` literal | Not present |
| `VI_ARM_NKD_Master_Mat` | Scales by `Color`.r in place of the facing term n^0.9 (handled) | Same maths in the Legendary Edition, panner speeds aside; the 2012 game's is another graph (`BaseNorm`, `Real_DIff_Tex`) |
| `Cargo_Container_02_MASTER_MAT` | The smaller variant handled before | Not present |
| `Blank`, `Crate_SM_Mat`, `Crate_LG_Mat`, `HMM_CTH_MASTER_MAT`, `HMM_HGR_MASTER_MAT`, `KRO_ARM_MASTER_MAT`, `TUR_ARM_MASTER_MAT`, `CBT_TRT_MASTER_MAT`, `Containment_Cells_Master_Mat`, `Ore_Mat` | Other shaders: fewer textures (no spec map or emissive on the crates, no cube map on the drones and krogan armour), no rim on the clothes, other colour slots on the helmets | Other shaders |

`_MASTER_GAMES` is back, keyed by profile (`LE1`, `LE2`, `LE3`, `ME3`) so that it can tell the 2012 game from the Legendary Edition: a family applies in the games listed, and in the first game alone when it is not listed. The rest take the generic graph, as they did before L5. `MATERIAL_GRAPH_VERSION` 19.

**Checked:** the bake check (`E:\tests\ME3_Blender_20261210_l5h\check_l5_bake.py`) on nine of the second game's packages: worst 99th-percentile error under 0.007 on the armour, geth, breathers, elevator console, cargo containers, geth drones and VI eyes, and 0.07 to 0.14 on the VI holograms, as in the first game (the check's sampling through the distortion). The 2012 game's Blender suite now asserts that its `Blank` instances and `Crate_SM_Mat` keep the generic graph; it, the Legendary Blender suite and the 192 unit tests pass on Blender 5.2.2. The dumps, the per-game scans and `cmp_games.py` (the comparison) are in `shaders\` there.

### Authored material graphs from LegendaryExplorer (L5 d)

LegendaryExplorer's Beta branch ships the authored expression graphs of the Legendary Edition's materials (format in [file formats](file-formats.md) 3.13). For the third game they recompile to the shipping shaders byte for byte. In 150 sampled level packages per game they cover all but a handful of materials. `me3_io/material_graph.py` reads them. `blender_import/material_graph_builder.py` (`GraphTranslator`) turns a material's graph into Blender nodes, with the instance chain's parameter values and static switches. It runs when an archive is installed. The add-on bundles all three in `material_graphs/`, repacked by `tools/convert_graph_archives.py` (README, *Authored material graphs*, with the attribution under *License*). In `auto` mode it takes every material with a graph except the shader-checked families. Those keep their builders: the third game's level masters, the `_FIRST_GAME_MASTERS` families in their `_MASTER_GAMES`, the tint masters, `Water_Cheap`, the smoke cards, and hair, faces and scalps.

The translator follows the engine's conventions:

- **Spaces.** UVs are flipped as in the hand-built graphs. The tangent frame is UE3's (binormal = −Blender's bitangent). World vectors are Blender's with y negated, in centimetres.
- **Parameters.** Every parameter is an `ME3 Param` node, so cutscene keys reach it. `Time` comes from the shared `ME3 Time` driver group.
- **Textures.** Normal maps are unpacked and their green flip undone. Cube maps become environment images.
- **Outputs.** The Phong power becomes roughness through `sqrt(2/(p+2))`, as before. Masked and translucent materials clip or blend. Additive and modulate materials become transparent-plus-emission shaders.

What has no Blender counterpart gives zero and is recorded on the material: per-light terms (`BioMaterialExpressionPhongSpec`, `BlinnSpec`, `AnisoSpec`) in `me3_graph_light_terms`, and scene reads (`SceneTexture`, `DestColor`) and custom HLSL in `me3_graph_unsupported`. `LightVector` is a light straight above, and `DepthBiasedAlpha` / `DepthBiasedBlend` drop the depth bias. A graph is refused, and the hand-built path taken, when the cooked master has a parameter the graph lacks (a 2012 copy that differs) or when its translation fails. `MATERIAL_GRAPH_VERSION` 21.

**Vertex colours.** A mesh drawn without a colour stream reads white in the engine but black through Blender's Color Attribute node. Meshes without colours whose materials read them (`me3_uses_vertex_color`) now get an all-white `Color` layer (`vertex_data.ensure_default_vertex_colors`). This happens when the mesh is built, after a level's material overrides, and for foliage with its own material.

**Checked:** `ab_bake.py` builds each material twice, once hand-built (`off`) and once translated (`all`), bakes the sockets feeding the BSDF on a plane and compares them. Where both builders model the same maths they agree to 0.000–0.003 mean error: the first game's masters, the third game's `Opaque_MM` and the second game's tint, armour, alien head and eye, hat and breather masters. The differences found were these:

- **The second game's turian heads.** The hand builder left out the ×100 on the Phong power "in the second game". The second game's shader dump has it, like the other two games (`mul r0.y, r0.y, l(100)` before the `log`/`exp`), and so do LegendaryExplorer's `BioMaterialExpressionSpecPower` and its graph. The builder and its bake check are fixed.
- **The second game's `Opaque_MM`.** It is a different graph from the third game's: it adds sparkle, detail-normal intensity, and a cube-map term blended by a Fresnel (`FresnelReflection_Blend`). The hand builder leaves out the cube term in both games, so `auto` now sends the second game's `Opaque_MM` to the translator and keeps the third game's on its builder.
- **Expected differences.** The face, scalp and hair builders keep specular tint at 1 and use strand roughness. The tint-armour builder carries the specular mask in Specular IOR Level where the translator uses Specular Tint (the same F0). The VI eye and hologram are additive.

The third game's Normandy bridge (`BioA_Nor_100Cabin`) was rendered both ways. Its volumetric spheres (`BioT_Volumetric.LAG_MM_FalloffSphere_1Sided`) glow much less with the graph. That matches the shader: opacity is `min(PixelDepth·0.0005/Distance, 1)·|N·V|^FalloffExponent·Opacity` and the emission is `Color.rgb·Color.a`. With the instance's values (alpha 0.2, exponent 10, opacity 0.2) the centre reaches about 0.016 orange, where the generic build gave a flat 0.2. A probe render of one sphere at 5 m measured alpha 0.08 at the centre, as computed. The scripts are in `E:\tests\ME3_Blender_20261211_graphs\`: `ab_bake.py`, `graph_import.py`, `render_views.py` and `coverage.py`. The Legendary Blender suite checks the routing when the archives are installed and the white vertex-colour fallback always. The unit tests read synthetic archives, plus the real ones when installed.

What is still open for the first two games is on the [roadmap](ROADMAP.md) (§3).

---

### Asset categories, hub levels and the cinematic panels' steps

- **Hub levels.** `BioP_CerJcb` imported as two directional lights: it streams only `BioA_CerJcb` and `BioD_CerJcb` (and `BioP_Global`, `BioSnd_CerJcb`), and those two are hubs whose own `LevelStreamingKismet` list the 61 real areas. A survey of every map found such hubs in 42 of 62 maps of the Legendary Edition's third game, 31 of 41 of the 2012 game's and 71 of 77 of the second game's (most of the extra levels there being `BioP_Global`'s squad, which is not followed), and in one of the first game's 43. The level import now follows a sub-level's own streaming list (`hub_streaming_levels`, offsets added); the sidebar lists hub levels' areas indented under them. Through the installed extension, `BioP_CerJcb` now imports 65 levels: 4,861 meshes, 323 lights and 62 skeletal actors in 28 s. Other maps that gain: the third game's ProMar (+49 levels), KroN7a (+39), ProEar (+31), Cat002 (+10); the second game's ArvLvl2 (+37).
- **Asset categories.** After a scan the sidebar browses the game's models by category (Characters, Weapons, Vehicles, Props, Architecture, Effects, Animations, Other), in groups, with options of their own (`me3_io/asset_index.py`, `ui/assets.py`). Packages are read tables only (7 ms each instead of 80 ms); building the index takes 12 s (first game) to 31 s (Legendary third game: 10,968 assets) and is cached per install. Weapons named in the game carry their name (`WPN_ASLi_MDL (Argus)`); squad mates', enemies' and player packages import whole.
- **Cutscenes and conversations** start from the picked map: the panels list the map's packages that hold cutscenes or start conversations (from the index), say whether the map is in the scene and offer to import it, and number their steps. The import dialogs group their options (*Timeline & Cameras*, *Cast*, *Shepard*, *Lighting & Materials*, *Textures*).

### A character's animations

- **Loose sets.** The third game cooks most character animation without its AnimSet: a pawn's package holds the AnimSequences it plays, named `<set>_<sequence>`, each pointing at its set's `BioAnimSetData` (the bone names). `SFXPawn_Brute` has no AnimSet export at all, so the Animations panel listed nothing for it. `list_anim_sets` now lists these as sets of their own (`RPR_BRT_CB_Brute`: 30 sequences on 63 bones), and they import like AnimSets. The Legendary third game has 526 of them across the install, against 217 AnimSet exports.
- **Indexed with their bones.** The asset index lists loose sets beside AnimSets (Legendary third game: 660 sets instead of 217), from the package holding most of their sequences, and reads every set's bone names in a second pass (184 distinct bone lists; the index build goes from about 27 s to 41 s; `INDEX_VERSION` 4, shipped indexes rebuilt).
- **An imported character lists its animations.** After a character import its armature is selected and the Animations panel lists the sets made for its skeleton: its own package's first, with their sequences ready to tick, then the install's other sets whose bones it has (`set_fit`: at least half the tracks on its bones, and at least 8 bones or half the rig), its race code's first. The panel follows the selection (a message-bus subscription to the active object): with several characters in the scene it lists the selected one's, from a kept list when it was listed before. Checked in a windowed Blender (`follow_gui.py`): selecting the Brute's armature or a mesh of Garrus switches the list, and a camera or nothing keeps it. A first selection takes 15 to 150 ms (a level's package read), and a later one 1 to 2 ms (`follow_timing.py`). Find Animations lists any armature again. Checked headless through the sidebar (`E:\tests\ME3_Blender_20261212_charanims\char_anims.py`): the Brute gets exactly its own set; Garrus his package's 23 sets, then the turian rifle set first of 451 more; the Atlas package picks the mech's armature (not the pilot's) with its 4 own sets and 2 more; Ashley's body, no set of its own, 473 sets with the human female ones first. Renders of the Brute, Garrus and the Atlas mid-sequence show the poses intact.
- The `.pcc` imports moved from the main panel to a closed **Import From Files** panel at the bottom of the sidebar.

### Previewing animations, and the parts a character is worn with

- **Click a sequence to see it.** Importing was the only way to see an animation, and an imported one played only after setting the frame range and pressing play. Clicking a sequence in the Animations panel now builds it on the armature as its preview Action (`ui/preview.py`; 0.04 s for a 98-frame sequence), fits the scene's range and starts playback; the next click replaces it. The panel shows play/pause, a jump to the start, the current frame, **Keep** (the preview becomes an imported Action) and **Stop** (the armature gets back its Action, the scene its range). Importing replaces the preview. A new list, *Actions on <armature>*, holds the Actions imported or kept onto it (tagged `me3_armature`): clicking one plays it. Checked headless through the sidebar (`E:\tests\ME3_Blender_20261212_preview_pairs\preview_pairs.py`: preview, replace, keep, stop and restore, import, the Actions list, the option off; `preview_aria_mid.png`) and in a windowed Blender (`play_gui.py`: playback running 1.5 s after the click, the frame moving, a kept Action playing again from the list).
- **Outfits.** A character part came in alone, and a head can't be matched to its body by name (Aria's body `ASA_ARM_ARA_MDL` wears `ARIA_HED_MDL`). The game puts a head, hair or headgear on a body through its component's `ParentAnimComponent`, so the asset index reads the components of the packages holding two character parts or more (a third pass, `read_outfits`: 819 packages, about 37 s; whole index builds now 73 to 98 s per game) and keeps each body with the parts worn on it, counted over the actors (`AssetIndex.outfits`; `INDEX_VERSION` 5, shipped indexes rebuilt). Importing a part brings its most worn outfit, bound to the body's armature (**With What It Is Worn With**, on by default; the sidebar names the parts). In the Legendary third game, 223 of 813 character parts have one. Reading only the packages each part is loaded from found 173; the install-wide survey of all 1,323 packages with two skeletal components or more 218 (`pair_survey*.py`). Most of the rest need no partner: one-piece armour, Reapers, geth, crowds, unused `_old` / `Review` meshes. Checked through the sidebar: Aria's body brings her head, her head her body, Kaidan's head his body, and with the option off the body comes alone.
- **Set order by race.** The third game has no asari or quarian character sets: they play the human female ones. An asari's list started with *Creatures* (Cannibal, Husk); the fitting sets are now ordered by the character's code, then the human sets its race plays (`_KIN_CODES`), then the rest.

### Splitting a model into parts

- **Split into Parts** (Models importer and the sidebar's asset options, off by default) builds a skeletal mesh as one object per bone, from its vertex groups: each face goes to the bone that weights it most (`split_by_dominant_bone`). The parts can be selected on their own in the Outliner and the viewport, and are named `<mesh>_<bone>`. Checked headless (`E:\tests\ME3_Blender_20261212_splitparts\split_check.py`) by importing the same packages whole and split, then rotating every bone: on the Atlas (38 parts), a human female body (51 and 62), its pilot (63) and the Avenger (11), the faces and per-face materials match the whole mesh, and every part vertex lands exactly where the whole mesh's vertex at the same rest position does (difference 0.0). The Mattock through the sidebar splits into 11 parts. Renders with a random colour per object: `atlas_parts.png`, `hmf_parts.png`, `mattock_sidebar_parts.png`.

## 6. Order the work was done in

1. Release 1.0.1 in full.
2. N4 (lights).
3. Character materials and the AnimSet picker (1.1).
4. Game-free tests and CI (1.4), apart from the release zip.
5. Cross-import asset reuse (N3), the sub-level checklist (N5) and SFAR block reads (3.7).
6. Baked lighting, first version (N7).
7. The spike on material graph translation: not feasible, cooked materials keep only parameter nodes.
8. Cinematics: the spike, then cutscene cameras (boom and Move-track), characters, skeletal props, light rigs, moved actors and effects.
9. Mass Effect Legendary Edition: all three games.
10. Cinematics: Shepard's face and the NPCs' morph heads.
11. The name: *Mass Explorer* (L12).
12. Cinematics: keyed materials and lights.
13. N8: the rotation header of Float96NoW animation tracks.
14. Cinematics: depth of field and the sidebar's cutscene list.
15. The armour tint masters (1.1).
16. Mass Effect 1 and 2: material names (L4), the Legendary Edition's shader caches (L6), `Opaque_MM` and the APL masters (L5).
17. Mass Effect 1 and 2: terrain (L1).
18. Mass Effect 1: five more masters (L5): armour, hologram cards, elevator consoles, VI holograms and containment cells.
19. Mass Effect 1: eight more masters (L5): geth, helmets, breathers, clothes, VI eyes, combat drones, krogan and turian armour; scaled UVs fixed.
20. Mass Effect 1: six more masters (L5): crates, caps, rachni workers, ore, cargo containers and geth drones, with the `Damaged` layer; caps and containers in Mass Effect 2 too.
21. Mass Effect 1: four more masters (L5): rachni soldiers, the caps' badges (Mass Effect 2 too), extra-large crates and the world-interaction marker.
22. Mass Effect 1 and 2: the krogan, turian and salarian heads and eyes (L5), limited to the games whose shaders were translated.
23. All three games: the krogan, turian and salarian heads and eyes in the second and third games (L5 b).
24. The first game's masters in the other games (L5 c): limited to the games whose shaders match; the VI holograms and eyes added to the Legendary third game.
25. Terrain placement checked against the game's collision data, the engine's rotator floor, and foliage: terrain layer foliage and the third game's foliage volumes (L1).
26. Ambient poses: the third game's characters loop the idle of their ambient performance or default pose; meshes with an animation node play it, in all three games.
27. The second game's background characters (L16): lite pawns loop their anim tree's idle, and the looping Matinee vignettes of all three games pose and place the characters they drive (Kismet external variables followed).
28. Cinematics: conversations, slice 1: stage cameras and performer marks on level import, in all three games.
29. Cinematics: conversations, slice 2: conversation import, one line or the default path, with stage cameras, performers on their marks and starting poses, in all three games.
30. Cinematics: conversations, slice 3 (squad mates, gestures, camera adjustments), and gesture tracks in cutscenes outside conversations.
31. Decals (1.2), in all four games.
32. Cinematics: prefab copies and other Kismet copies read through their archetypes; prefab templates no longer listed as cutscenes.
33. Cinematics: the first game's squad mates, built from their pawn types' appearances.
34. Cinematics: the first game's conversation characters, named by their gesture tracks, on the stage's marks.
35. Cinematics: the second game's players from its shared sequences (and the first and third games' sequence outputs and named variables).
36. Hub levels followed on level import; the sidebar's asset categories; the cinematic panels start from the map.
37. A character's animations: the third game's loose sets, the index's bone lists, the sets made for an imported character listed at once.
38. Previewing animations on click, the Actions list, character outfits from the game's components.
