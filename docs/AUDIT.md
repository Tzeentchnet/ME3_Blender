# Audit & Review: `io_scene_me3` 1.0.0

**Date:** 2026-12-09 · **Commit reviewed:** `19d25bf` (initial commit) · **Reviewer:** Claude (automated code review plus live import testing)

**Test environment:** Windows 11, Blender **5.2.2 LTS** and **5.3.0**, Python 3.12 + NumPy 2.5 (for standalone parser runs), Mass Effect 3 PC install at `I:\ARCHIVEPAGE\ME3` (base game plus `DLC_HEN_PR` and `DLC_OnlinePassHidCE`).
**Artifacts:** `E:\Tests\ME3_Blender_Audit_20261209\`: `.blend` files, preview renders, and JSON reports for every run cited below.

---

## 1. Summary

The add-on is in good shape for a first commit. The binary parsing layer is unusually robust: it parsed hundreds of thousands of exports across a random sample of the game with almost no failures. Geometry, skinning, multi-part character rigs and DLC loading all work. The bundled test suites pass on both Blender 5.2 and 5.3.

The weak spots are in **turning parsed data into good-looking scenes**:

1. **Level textures often fail to resolve.** Texture imports that point to "virtual" `BioT_*` packages are looked up without the level's own packages as hints. On the Normandy bridge, **40 of 97 materials import untextured**, including every wall and trim material.
2. **The generic material fallback picks the wrong tint.** It can multiply diffuse by an *emissive* or *specular* colour vector. Liara's face imports **pure black** because of this.
3. **"Import Models" buries characters.** With default options, a character package imports all of its power-VFX meshes at the origin and hides the character inside them.
4. **The DLC `.sfar` reader has a decompression bug** for blocks stored uncompressed. Reproduced on a real file.
5. **A developer's install path is hard-coded as the default.** Because of how it's wired, it silently overrides the add-on preference for every other user.
6. **Large level imports build every shared asset about three times.** The caches are keyed per package instead of per object path, and ME3 copies shared assets into every sub-level. A full Normandy (`BioP_Nor`) import builds 2,122 textures where 724 are unique, and reaches 6 GB and 8 minutes with no progress feedback.

None of these need architectural changes. Items 1, 2, 4, 5 and 6 are small, local fixes.

| Area | Verdict |
| --- | --- |
| Package / property parsing | ✅ Excellent |
| Static & skeletal geometry | ✅ Correct (winding, normals, UVs, skinning verified) |
| Character part attachment | ✅ Works (Garrus, Kaidan, EDI, Liara, DLC Garrus) |
| Textures (decode) | ✅ Correct, with one naming heuristic bug |
| Materials (appearance) | ⚠️ Specialised graphs are good; generic fallback and level texture resolution are weak |
| Animation | ✅ Imports and plays; ⚠️ timing ignores `RateScale` |
| Levels | ⚠️ Transforms and instancing correct; textures often missing; ~3× duplicated assets make whole-hub imports slow (8 min) and memory-heavy (6 GB) |
| DLC (`.sfar`) | ⚠️ Works; one decompression bug; very slow texture reads |
| UX / error reporting | ⚠️ Errors swallowed silently; no progress feedback |
| Tests / portability | ⚠️ Pass, but tied to one machine's paths |

---

## 2. What was tested

| Run | Result |
| --- | --- |
| `tests/test_me3_parsers.py` (repo suite) | **16/16 PASS** |
| `tests/test_blender_import.py` (repo suite; copy with output redirected to `E:\Tests`) | **9/9 PASS** on Blender 5.2.2 **and** 5.3.0 |
| Parser sweep: 142 packages (random base game + characters + 10 from DLC SFARs), every export | see §2.1 |
| Character import via operators: `BioH_Liara_00` (+3 animations) | ✅ 1.0 s import; see §3.2, §3.3 |
| DLC character from SFAR: `BioH_Garrus_02` (`DLC_HEN_PR`) | ✅ 4.8 s import, textured, animated |
| Level: `BioA_Nor_205Bridge` (single sub-level) | ✅ 743 instances, 81 lights, 1.5 s; ⚠️ 40/97 materials untextured |
| Level: `BioA_Nor_210CIC` (profiled) | ✅ 950 instances in 3.0 s; no single hotspot |
| Level: `BioP_Nor` with all 111 streaming sub-levels | ✅ completes: 12,344 instances, 494 s, 6.0 GB; ⚠️ ~3× duplicate assets (see §3.10) |
| Skin-weight build on largest sampled body (11,765 verts) | 0.1 s, so not a bottleneck |

### 2.1 Parser sweep results (`parser_sweep_report.json`)

| Parser | OK | Failed | Notes |
| --- | ---: | ---: | --- |
| Packages | 141 | 1 | `GuidCache.pcc` is not a normal package (expected) |
| Tagged properties (all exports) | 383,441 | 3 | All 3 are `Core.Default__*` class defaults, which are irrelevant |
| StaticMesh | 2,427 | 0 | Index ranges, finiteness and section/index consistency checked |
| SkeletalMesh | 394 | 0 | Plus 8 meshes that are genuinely empty in the game data (0 vertices, e.g. `CBT_DRN_NKDa_MDL`, `Camera_World_MDL`, `Cinematic_Helper_MDL`) |
| Texture2D (decoded at ≤256 px) | 2,303 | 0 | Formats seen: DXT1, DXT5, V8U8, A8R8G8B8, G8 |
| Material / MIC | 2,665 | 0 | 28% have no identifiable diffuse (mostly VFX) |
| AnimSet | all | 0 | Rotation formats: `ACF_BioFixed48` (dominant), `ACF_Float96NoW`. Keys: `AKF_VariableKeyLerp` |

The whole sweep ran in 38 s.

---

## 3. Findings

Severity: **High** means visibly wrong output in a common workflow, or a crash. **Medium** means wrong in some cases or a significant UX/performance problem. **Low** means code quality or polish.

### 3.1 [High] Level textures from "virtual" packages don't resolve

`me3_io/asset_resolver.py` → `resolve_object`; `blender_import/level_builder.py`.

Cooked ME3 levels reference many textures through imports such as `BioT_Normandy_Int.Wall01_Diff`. No file called `BioT_Normandy_Int.pcc` exists. The objects are stored as exports inside the level's persistent package and sibling sub-levels (`BioP_Nor`, `BioA_Nor_300`, …). `resolve_object` only searches the import's root package name plus a fixed list (`Startup_INT`, `Startup`, `SFXGame`, `Engine`, `BioP_Global`), and the level importer never passes `hint_packages`.

**Evidence:** In `BioA_Nor_205Bridge`, the `Wall01*`, `Wall02*`, `Trims*`, `Floor01` and other materials all resolve to `None` (40 of 97 materials untextured). The same lookup succeeds immediately with `hint_packages=["BioP_Nor"]`. See `BioA_Nor_205Bridge_overview.png`: geometry is correct but mostly grey.

There is a second problem: `_resolve_cache` is keyed on `(package, uindex)` and ignores the hints. A failed lookup is cached as `None` for the rest of the session, even if a later call would have passed the right hints.

**Fix:** When importing a level, pass `[root BioP name] + all streaming package names` (and, for a single sub-level, its `BioP_*` parent) as hints. Include hints in the cache key, or don't cache misses. A more general option is a lazily built "object path → package" index covering packages that are loaded together.

### 3.2 [High] Generic material fallback multiplies diffuse by emissive/specular colours

`blender_import/material_builder.py` → `_build_generic_pbr` (around lines 637-645).

If none of the explicit tint names match, the code takes the **first** vector parameter whose name contains `diff`, `color`, `tint` or `albedo`. That matches `Emis_Color`, `Spec_Color`, `Phong_Spec_Color` and so on.

**Evidence:** Liara's head material (`ASA_HED_PROLiara_Mat_1a`, root `KRO_Grunt_MASTER_MAT`) has `Emis_Color = (0,0,0,0)`. That becomes the diffuse tint, so the face renders solid black (`liara_head_front.png`), even though the diffuse texture decodes correctly (`debug_liara_head_diff_stack.png`). Across 82 unique character MICs in 25 `BioH_*` packages, 4 end up near-black this way. All 82 go through this generic path, because none of the specialised builders cover character shaders.

**Fix:** Exclude names containing `emis`, `spec`, `phong`, `fresnel`, `rim` or `fog`. Ignore tints that are (near) black or have alpha 0. Consider a dedicated builder for the common character masters, which use `Diffuse_Map`/`Normal_Map`/`Specular_Map`.

### 3.3 [High] "Import Models" buries characters under VFX meshes

`ui/operators.py` → `IMPORT_SCENE_OT_me3_models`.

`BioH_*` character packages contain dozens of power/VFX static meshes (`Singularity_EventHorizon`, `Half_Sphere_Shockwave`, `Shield_Object_*`, …). With the default **StaticMeshes = on**, all of them import at the origin. Several are metres across and fully enclose the character (`liara_rest.png`). The tests never notice this because they disable static meshes.

**Fix:** Default `import_static` to off when the package contains skeletal meshes, or move static meshes into a separate, excluded sub-collection, or only import static meshes referenced by the package's own components.

### 3.4 [High] SFAR reader fails on uncompressed tail blocks

`me3_io/sfar.py` → `_read_entry_bytes`, line 103.

A block counts as stored (uncompressed) only if `csize == 0 or csize == max_block_size`. ME3 also stores a block raw when `csize == remaining_uncompressed_size` for the final partial block. In that case the code passes raw bytes to the LZMA decoder.

**Evidence:** In `DLC_HEN_PR\Default.sfar`, `ConditionalsDLC_Shared.cnd` fails with `LZMAError: Input format not supported by decoder`. It's the only such entry in the two installed DLCs, but any DLC `.pcc`/`.tfc` with an incompressible tail block would fail the same way.

**Fix:** `if csize == 0 or csize == self._max_block_size or csize == expected_u: raw read`.

### 3.5 [High] Hard-coded personal path overrides the add-on preference

`__init__.py:30`, `ui/panels.py:21`, `ui/operators.py:24-37`, both test files.

`I:\ARCHIVEPAGE\ME3` is the default for both the add-on preference and the per-scene `ME3 Directory` property, and it's also the final fallback. `get_me3_root` checks the scene property first and returns it whenever it's non-empty. Since that property always has the default, **the add-on preference is never consulted**. A user who sets the path in Preferences still gets `I:\ARCHIVEPAGE\ME3`, and imports fail with "Could not load ME3 package".

**Fix:** Default both to `""`. In `get_me3_root`, use scene → preferences → error. Optionally auto-detect common Steam/Origin/EA App install locations.

### 3.6 [Medium] Diffuse textures with "Norm" in the name are treated as normal maps

`me3_io/texture.py:279` (`"norm" in exp.object_name.lower()`); `me3_io/material.py:68`.

Any texture whose name contains `norm` is flagged as a normal map. It's loaded as Non-Color with its green channel inverted, and on the name-only path (FMaterialResource textures) it's also put in the normal slot. That catches `Normandy_*` (the player ship!).

**Evidence:** `Normandy_Door02_Diff` and `Normandy_Door02_Top_Diff` (in `BioD_Nor_200`, `BioA_Gth001_000LevelTrans`) get `is_normal_map=True, srgb=False`, and `_classify_texture_slot("Normandy_Door02_Diff", …) == "normal"`.

**Fix:** Match tokens (`_norm`, `norm_`, `normal`, `_n` suffix) instead of substrings, check `diff` before `norm`, and treat a `_Diff` suffix as authoritative.

### 3.7 [Medium] DLC texture reads decompress the whole TFC every time

`me3_io/asset_resolver.py:143-147` (`read_tfc_slice` → `sfar.read_file`).

For textures in a DLC TFC inside an `.sfar`, every mip read decompresses the **entire** TFC and then slices it. `Textures_DLC_HEN_PR.tfc` is 73 MB and takes **1.4 s per read**, with nothing cached.

**Fix:** Decompress only the LZMA blocks covering `[offset, offset+size)` (the block table already gives you the offsets), or cache decompressed blocks or TFCs in an LRU.

### 3.8 [Medium] Errors are swallowed silently

`except Exception` appears **27 times** in `me3_io`, `blender_import` and `ui`, almost always followed by `pass`/`continue`. It covers the models operator (mesh failures), level builder (every instance and skeletal actor), material builder (materials, images, overrides), resolver DLC scan, and material binary parsing. Imports report `FINISHED` with parts missing and nothing in the console. `IMPORT_SCENE_OT_me3_level` / `ME3_OT_import_selected_level` *don't* catch `FileNotFoundError`, so a bad path shows a raw traceback.

**Fix:** Collect `(object, exception)` pairs in the import stats, print them to the console, and `self.report({"WARNING"}, f"{n} items failed, see console")`. Catch top-level errors in operators and report them cleanly.

### 3.9 [Medium] Animation timing

`blender_import/anim_builder.py`, `ui/operators.py`.

- `RateScale` is parsed but never used. Of 306 sequences in 4 character packages, **136 (44%) have RateScale ≠ 1** (mostly 1.15-1.6), so they play noticeably slower than in game.
- FPS is a fixed operator setting (default 30). Implied rates `(NumFrames-1)/SequenceLength` are ~30 for most sequences, but some are 15 or 25 fps.
- Every imported action overwrites the scene's `fps`, `frame_start` and `frame_end`, so after a batch import the frame range only fits the last action. Set `action.use_frame_range` / `frame_range` per action instead.

### 3.10 [High] Large level imports duplicate every shared asset (memory and time)

`blender_import/material_builder.py` (`_image_cache`, `_mat_cache`), `blender_import/mesh_builder.py` (`_static_cache`).

**What happened:** The first full import of `BioP_Nor` (all 111 streaming sub-levels, 12,344 static instances) was followed by an EEVEE preview render in the audit script. Memory kept climbing toward the machine's 31 GB, and the process was killed by hand. Re-running with a memory watchdog and per-sub-level logging (`mem_blender.log`) split the problem in two:

| Phase | Result |
| --- | --- |
| Parsing only (`me3_io`, no Blender) | **0.3 GB**, 2.7 s. The package LRU stays at its 48-package cap; the resolver is not the leak. |
| Blender import (`import_level_package`) | **6.0 GB** private memory, **494 s**. Grows steadily with no spikes, and closely tracks image count: 2,602 images / 518 megapixels, 2,166 meshes / 2.3M vertices, 14,228 objects. |
| EEVEE render of the result | Where the run-away happened. See the note below. |

**Root cause of the import size:** ME3 cooks a private copy of shared assets into every sub-level package that uses them (for example, `BioT_LevelMaster.Tech_Norm01` exists as an export in many `BioA_Nor_*`/`BioD_Nor_*` files). All three builder caches are keyed by `(package name, export index)`, so each copy is decoded and stored again:

| `BioP_Nor` | Built (cache keys) | Unique object paths |
| --- | ---: | ---: |
| Static meshes | 1,724 | 742 |
| Materials | 1,959 | 597 |
| Textures | 2,122 | 724 |

`HoloMod_05_Tex` is decoded 24 times, `FX_Distort` 22, `WarningSigns_Diff` 18. Each image is also `pack()`-ed, which keeps a PNG-encoded copy next to the pixel buffer.

**Fix:**

1. Key `_image_cache`, `_mat_cache` and `_static_cache` by **lower-cased full object path + class**, for example `biot_levelmaster.tech_norm01|Texture2D`, instead of `(package, uindex)`. This removes ~⅔ of images, materials and meshes, and with them most of the memory and time.
2. Add a progress bar (`wm.progress_begin/update`) and a per-sub-level console line. During the 8-minute import there is currently no feedback at all.
3. Consider not packing images by default (or packing on save), and offer a "skip BioD design levels" option more prominently for whole-ship/hub imports.
4. `_RESOLVER_CACHE` (module global) keeps up to 48 decompressed packages plus every resolve result alive for the whole session. It's small (~0.3 GB here), but it's never released, not even on unregister.

**The run-away (render/viewport phase):** I re-ran the same import, saved it (`BioP_Nor_full.blend`, 1.15 GB; memory unchanged at 6.05 GB), then started an EEVEE render under an external watchdog. Private memory went from **6.05 GB to over 12 GB** within seconds of `render.render()` starting, and the watchdog killed the process there. In the original run, with no limit, the same phase climbed toward the full 31 GB.

The import's ~2,000 materials and ~2,600 images all have to be turned into compiled EEVEE shaders and GPU textures at once. Two thirds of them are the duplicates described above. Users will hit the same thing by switching a large imported level to **Material Preview** or **Rendered** viewport shading. Deduplicating by object path (fix 1) is the main mitigation. Beyond that, consider exposing a lower default texture cap for whole-hub imports, and document that huge levels should be inspected in Solid shading first.

### 3.11 [Low] Smaller issues

| # | Location | Issue |
| --- | --- | --- |
| a | `binary_reader.py:206-219` | `unpack_packed_normal` computes `x, y, z` and throws them away; leftover "Wait: …" reasoning comments. The function is unused (the vectorised version is used). Delete it. |
| b | `coords.py:46-57` | Long stream-of-consciousness derivation comments ("Wait: let's check…"). The maths is correct (verified by winding/normal tests); replace with a 2-line explanation. |
| c | `level.py:159-184`, `279-317` | Duplicate helpers: `_component_local_matrix` vs `_component_local_matrix_from_dict`, `_resolve_material_overrides` vs `_resolve_material_overrides_scoped`. |
| d | `package.py:21-147` | Hand-written LZO1X decompressor is untested (no LZO package exists in ME3 PC; no sampled package used it), and the trailing-literal logic at line 141 looks suspect. Unit-test it against known vectors or remove it and raise `NotImplementedError`. |
| e | `mesh_builder.py:104` | Unresolved materials create a new placeholder `bpy.data.materials.new(...)` every time instead of a cached one, which produces duplicate `.001` materials. |
| f | `skeletal_mesh.py` / models operator | Empty skeletal meshes (0 verts) produce empty mesh objects and 1-bone armatures. Skip them. |
| g | `operators.py:53` | "Full Resolution" option actually caps at 4096 px. |
| h | `level_builder.py` / UI | `include_hidden` and a separate "textures" toggle exist in `LevelImportOptions` but aren't exposed in the UI. |
| i | `material_builder.py:743` | `mat.use_nodes = True` is deprecated in Blender 5.x (materials always have node trees). Harmless today. |
| j | `skeletal_mesh.py:157` | Bone weights are `uint8/255`, not renormalised. Fine in practice, but tiny rounding residues remain. |
| k | `level_builder.py:102-104` | Each instance with `OverrideVertexColors` gets a full mesh copy. This is correct, but memory-heavy on large maps (136 such instances in `BioA_MPNov_100Exterior`). Consider a per-object colour attribute via geometry nodes, or accept the cost and document it. |

### 3.12 [Low] Tests are not portable

- Both test files hard-code `I:\ARCHIVEPAGE\ME3`.
- `test_blender_import.py` saves to `C:\Users\KENP\.gemini\antigravity\brain\…\scratch`, a scratch folder left over from a different AI tool. It hard-codes the import name `ME3_Blender` even though it computes `PKG_NAME`.
- There is no test runner (pytest) and no game-free unit tests. Several components could be tested without game data: BC1/BC3/BC5 decoders, coordinate conversion, quaternion/matrix maths, the LZO decoder, SFAR block logic and property-tag parsing with synthetic bytes.

**Fix:** Read `ME3_ROOT` / output path from environment variables (skip if unset), use `PKG_NAME` consistently, and add a small game-free pytest suite that can run in CI.

---

## 4. Strengths worth keeping

- **Clean layering:** `me3_io` has no `bpy` dependency, so the parsers are testable and reusable outside Blender. That's how this audit could sweep 142 packages in 38 s with plain Python.
- **Vectorised NumPy** texture decoding and vertex-buffer unpacking. Texture decode is not a bottleneck.
- **Correct coordinate handling:** the Y-mirror and matrix conjugation are right, winding is verified (mean face/vertex-normal dot 0.88-0.99), and negative-determinant (mirrored) instances are handled.
- **Thoughtful ME3 specifics:** chunk bone-map remapping, `ParentAnimComponent` rig unification, archetype property inheritance for components, `StaticMeshCollectionActor` matrices, `OverrideVertexColors`, MIC parent chains with static-switch parsing.
- **Regression tests based on real assets** (Garrus/Kaidan/EDI attachment, MPNov transforms, archetype ammo crates) document the tricky cases well.
- Works unchanged on **Blender 5.3**.

---

## 5. Suggested fix order

1. §3.5 path defaults (one-line changes; unblocks every other user)
2. §3.4 SFAR tail block (one-line fix)
3. §3.1 level hint packages + cache key
4. §3.10 cache builders by object path (biggest memory/time win)
5. §3.2 tint heuristic
6. §3.3 models operator default
7. §3.6 "norm" heuristic
8. §3.8 error reporting, plus the §3.10 progress bar
9. §3.7 SFAR TFC block-level reads
10. §3.9 animation timing
11. §3.11 / §3.12 cleanup and portable tests
