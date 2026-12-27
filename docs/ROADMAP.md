# Roadmap: `io_scene_me3`

**Updated:** 2026-12-27 (add-on version 1.5.0) · **Finished work:** [workdone.md](workdone.md)

This roadmap lists the work that is still open. Finished work, with its evidence, is in [workdone.md](workdone.md); item names are the same in both (3.x for the findings of the 1.0.0 audit, N1 to N7 for the findings of the 2026-12-09 review, A1 to A7 and S1 to S6 for the audit of 1.4.0, the planned groups 1.1 to 1.4 of §2, and L1 to L18 of §3). Every finding of the 1.0.0 audit is closed, and so are N1 to N5; of the 1.4.0 audit's, A1, A3, A4, A7, S1 and S2 are fixed and the rest are open. Effort: **S** = under a day, **M** = a few days, **L** = a week or more.

---

## 1. Open findings

### The audit of 1.4.0 (2026-12-24)

The add-on was read through, then one asset of each category (no animation set in the first game: none fits its character), one large map (with characters and Light-Maps), one cutscene and one conversation line were imported and profiled in each Legendary Edition game. The 2012 game's data was not at hand, so nothing here was checked on it. The scripts, logs, renders and imported `.blend` files are in `E:\tests\ME3_Blender_20261224_audit`. A1, A3, A4, A7, S1 and S2 are fixed since ([workdone](workdone.md#fixes-from-the-audit-of-140)). A fix named below as tried is a prototype in the audit's `proto` folder, not in the add-on.

**Missing or wrong results**

| # | Finding | Games | Effort | Evidence and fix |
| --- | --- | --- | --- | --- |
| A2 | 37 of the first game's 125 listed prefabs build nothing | 1 | S | Their `BioInert` / `BioUseable` templates name no mesh (probably set through `m_oAppearanceType`). Until that is read, `_prefab_rows` should leave them out. The other two games' empty and incomplete prefabs were A1's doing and are fixed |
| A5 | Too many light-linking groups for Blender in the largest levels | 2, 3 | M | Blender supports 64 light-linking collections and 64 distinct sets of them per scene. In EEVEE, lights past the 64th light everything. `BioP_OmgHub` makes 126 collections and 193 sets; by a model of the limits, about 21,300 of the 106,600 light and mesh pairs in reach are lit wrongly. `BioP_Kro001`: 69 and 74, 243 of 190,000 pairs. `BIOA_LAV00`: 20 and 21, none. Fix tried offline: merge groups that agree on the meshes within the lights' reach, down to 48 collections and 56 sets: 0.8% wrong in `BioP_OmgHub`, none in `BioP_Kro001` |
| A6 | Two packages of the same file name are taken for one | all | S | `AssetResolver.get_package` keys its cache by the file name, so a mod's loose `BioH_Liara_00.pcc` returns the install's copy when that is cached, and the reverse. Reproduced. Fix: key picked files by their full path |

Smaller ones: the third game's cube map `ICE50_cubemap02` fails to load (a face isn't found); the preview and the *Actions* list know an armature by its name, so renaming it loses them; the game folder is looked for in the default Steam, Origin and EA App folders only, not in other Steam libraries; a few assets are in the wrong category (`Normandy2_World` in *Other*); nine unused imports and one unused variable.

**Speed and memory**

With S1 and S2 fixed and the files already in Windows' cache, on a computer busy with other work: `BIOA_LAV00` 29 s and 4.4 GB, `BioP_OmgHub` 80 s and 6.7 GB, `BioP_Kro001` 27 s and 4.0 GB. The figures below are the audit's, from an idle computer. Timed once each, without controlling the cache: single assets 0.1 to 4 s, a scan 2.5 to 3.3 s, a cutscene or a conversation line 2 to 4 s.

| # | Finding | Effort | Evidence and fix |
| --- | --- | --- | --- |
| S3 | Action building in plain Python | M | A NumPy version is faster only for long sequences (`BioP_OmgHub`'s dances: level 55.6 s instead of the 61 to 68 with S1 and S2 alone) and up to twice as slow below about 100 frames. Worth it only as a second path for long sequences |
| S4 | Textures are read from disk one at a time | M | The first import from an external hard disk waits for it: `BIOA_LAV00` 94.6 s, 53 of them reading textures. Reading the same textures uncached with 8 threads instead of one took 12.8 s instead of 39.5 (first game), 15.3 instead of 25.0 (second) and 11.4 instead of 32.1 (third). Fix: collect a level's texture reads and fetch them ahead on a thread pool |
| S5 | Smaller costs per level | S | Laying out the translated graphs' nodes (`_layout`): 1.6 to 3.8 s. `_armature_edit_mode`: 7 s for the 620 armatures of `BioP_OmgHub` |
| S6 | Evicted packages stay in memory | S | `_resolve_cache` holds the packages its answers came from. After `BioP_OmgHub`, a cutscene and a conversation line, 1,315 MB of packages were alive against 493 MB in the cache, and 12 packages had been read twice. Fix: store package names in it, not packages |

Looked at and dropped: building the hint list, and the resolver's file checks, cost almost nothing.

### N6 c [Low] Game tangents are discarded

`static_mesh.py`, `skeletal_mesh.py`: Tangents are parsed and then discarded, along with the bitangent sign in `TangentZ.w`. Blender recomputes MikkTSpace tangents, which can show seams on mirrored UVs. Low priority, but worth a visual check on a mirrored character.

### N7 Baked lighting: open items

The first version and the shading pass are done (the *Light-Maps* option, shaded as the game's shaders do it, normal maps included; see [workdone.md](workdone.md), N7). Open:

| Item | Notes |
| --- | --- |
| Brightness check | Compare against in-game screenshots; the shared *Strength* value is the knob. The shaders also add `DiffuseColor * AmbientColorAndSkyFactor`, a per-primitive value set at run time that may brighten light-mapped surfaces |
| Specular | Types 1-4 add `C * pow(saturate(R . L), SpecularPower)` times the master's specular colour. Needs each master's specular inputs; the generic graph could use its Specular input |
| Default on? | Once the above is settled; also consider turning off shadows on baked lights (226 shadowed lights overflow EEVEE's shadow buffer in `BioA_Cat002_600CathedralInt`) |
| World on import? | The in-game look needs the World's strength at 0. The import could do it with Light-Maps on, but the World belongs to the scene, not the level, so it is left to the user for now |
| Mesh channels across actors | Movable meshes are told apart by actor class (`interp`, `kactor`, ...). Precise would be UE3's `HasStaticShadowing` per component |

### Limits left in finished work

| Item | Left open |
| --- | --- |
| Character materials (1.1) | Armour tint masks (`MultiPlayer` tint `B` channel), EDI's visor, MP weapon masters. Garrus's head in the third game uses `CubeMapMask_MASTER_MAT`, not the turian head master, and takes the generic graph (his eyes have their graph) |
| Tint masters (1.1) | Translated from the 2012 game's shaders; the Legendary Edition's (SM5) can now be read ([workdone.md](workdone.md) §5, L6) but have not been compared, so its extra parameters are left out (`CubeMap_Intensity_Scalar` on clothes and armour, `SkinLightScattering` on clothes; the second game's hover cars add `APL_VEH_CitadelCar_Mask` and a window pattern). The hover cars' cube-map reflection is left out. The game's Phong highlight has no Fresnel: in Blender, dark glossy cloth (black fatigues, Phong power about 70) reads as more like latex at grazing angles. Clothes take the instance's `SkinTone`; whether the game hands them the wearer's morph-head skin tone was not checked. Compare with in-game captures |
| Asset reuse (N3) | Skeletal meshes are still built on every import. Their armature sharing has its own rules, and a character is rarely imported twice |
| Lights (N4) | `FalloffExponent` has no Blender equivalent; each light keeps it as a custom property |
| Decals (1.2) | Only the surfaces the cook stored are drawn: the decal actors with none (25, 2, 23 and 68 of 216, 38, 232 and 424 sampled in the 2012 game and Legendary 1, 2, 3) are left out. They may be on terrain, BSP or meshes moved since the cook, which the game would project onto at run time; projecting them in the importer would need the receivers' triangles in the decal's box. The angle fade (`BlendRange`) is left out (no sampled decal sets it, and at its default it is 1 on every cooked surface). The depth bias is a 0.1-unit lift, so a decal seen at a grazing angle may show the gap. A piece whose receiver has only a vertex light-map, and no light-map of its own, is lit by the level's lights. The first game's tiled pothole decals on Feros (`BIOA_WAR50_13_LAY`) are discarded as the Legendary Edition's shader discards them: check in the game whether they really don't show. Run-time decals (impacts, `SFXPhysicalMaterialDecals`, particle collision decals) are not imported. Compare with in-game captures |
| CI (1.4) | `extension validate` is not in CI: download.blender.org refuses automated downloads, so CI can't fetch Blender reliably |
| Cutscene light rigs (§4.1) | The key / fill split is rebuilt from the data (the game's is native code), the ambient rest is left out, the 18 camera-relative rims (`RLCT_Camera`) are placed from the key light, the 165 cinematic keys with no rig get only their rim light, and changes cut where the game blends over 0.3 s |
| Morph heads (§4.1) | A save's morph head is found and read as the community save editors describe it, but only synthetic saves were at hand: check on real saves of both games' Shepards. The face masters' make-up, scars and `HED_Addn` stubble layer are not built, and the female base heads show a lighter patch on the right cheek with or without a morph (in the face graph, not the morph). Accessory meshes and `SFXSeqAct_SetMorphHead` (Kismet-set faces of decorator crowds) are not read. Normals stay the base head's |
| Keyed materials and lights (§4.1) | A keyed parameter drives the graph only where a builder uses it: masters translated from the shader cache (the club flicker masters' `Flicker_Club` / `LightOpac`, `LD_Hardsurfaces`' `Emissive_Switch` and `Emiss_Intensity`) and the parameters the family builders already read. Others get an unwired node (`Mechanized_MASTER_MAT`'s `Emissive_Scalar`, whose default of 10 would change the static look; the hologram `Glitch_Depth`). About 246 material tracks are bound through `SeqVar_External` in sub-sequences (the Geth Consensus), which isn't followed. Two cutscenes that key one material or light: the later import's Action replaces the earlier one. Moving lights' Move tracks, fog, bloom and post-process tracks are not keyed |
| Depth of field (§4.1) | A lens has one aperture and no cap on its blur, so the game's sharp band around the focus (the falloff) and its near / far caps are approximated (see [workdone.md](workdone.md) §4); the kernel's size in screen pixels (`fBlurKernelSize`) is assumed (a quarter-size buffer at 1280 wide, k / 320 of the image width), not measured; key blends (`fInterpolateSeconds`) are linear; cutscenes with several director groups (20 of the 237 with DOF) follow the first, and DOF tracks on other groups are reported and left out. The blur and its colour modulation (`cModulateBlurColor`, always grey) are not compared with in-game captures yet |
| Cutscene runtime actors (§4.1) | The gap that shows most: the shots that depend on these actors show empty sky. 286 groups drive actors the game spawns or binds at runtime. 206 name a tag no package of the map has: squad mates (`hench_*`), which now stand in with their henchman package's pawn, and the Normandy arrival's shuttles and husks. The rest have neither link nor tag. Prefab copies are now read through their archetypes ([workdone.md](workdone.md) §4, *Prefab copies*), which binds their groups to the level's actors: 56 such groups are left in the `BioD_*` cutscenes with cameras (76 before), 23 of them the shuttle prefab's console-only test sequence (`AlliDropShip_Full_Seq`'s `NewGroup`), the others variables that something else fills at runtime (`OldPlayer` / `AltPlayer`, `Hench_1` / `Hench_2`, effects). 37 of the 402 Move-track cameras are not placed: 12 are relative to the player, 23 are that test sequence's `Interior_Cam`, 1 is given at runtime (`BioD_Nor_200`'s `SecurityScan`) and 1 is relative to an Anchor in another package |
| Cutscene effects and toggles (§4.1) | Emitters and lens flares are empties, the particles themselves are not built; a one-shot trigger shows for a fixed 0.5 s; an actor hidden in the level and shown by Kismet, not by a Visibility track, shows for the whole cutscene (the Earth trial's fighter waits in the sky for a minute before its flyby); moved actors get no light environment and render dark away from level lights |
| Conversations (§4.1) | Stage cameras with depth of field look softer than the game's: the focus is right (the shuttle's 2.29 m on Shepard at 1.7 m), but the lens has no sharp band (see *Depth of field*). Lines that name a camera the stage lacks keep the previous shot (128, 571 and 1,320 in the third, second and first games). The second game has no speaker list; its speakers are shown as `Speaker<n>`. Lines imported one by one each build their own actors and stage cameras (`.001`); a play-through shares the stage cameras. Characters whose room is in another level (Aria's office is in `BioA_CitHub_Afterlife`) need that level imported too. The first game's lines build the characters their gesture tracks name (`sActorTag`; [file formats](file-formats.md) 3.15), on the stage's marks. Who stands on `node3` and `Node4` is inferred from the speaker list's order, and only checked on the ambassador conversation's cameras. Speakers past the stage's nodes (141 names in the sample), and characters the list doesn't name, stand where the level puts them. The party isn't known: of the squad mates a line names, the first two stand on `Pup1_1` / `Pup1_2` and the rest are left out (55 lines name three or more). Squad mates the level places (the Normandy's crew) stay where it puts them. A character the line doesn't name (a squad mate silent in it) isn't built for that line, so in a play-through the squad mates come and go between lines and may swap marks |
| Ambient poses (§5) | A placed actor whose default idle doesn't fit its rig (under half of the sequence's tracks on its bones: the Atlases, Reapers, gunships, shuttles and weapons the generic conversation archetypes give the human idle) plays its mesh's own animation node if it has one, else stands in its reference pose; these are printed after the import, not posed |
| Asset categories (§5) | Categories and groups come from BioWare's package naming, so a mesh in an oddly named package lands in *Other*. The shipped indexes cover unmodded Legendary Edition installs only: the 2012 game and modded installs are read on their first scan (30 to 90 s) |
| A character's animations (§5) | The sets offered beyond the character's own package are those whose tracks fit its bones (`set_fit`), not those the game plays on it, so the list is long (Garrus: 23 own sets, then 451 more). Additive sequences (`ADD_*`) are imported as ordinary poses (see §2, 1.1) |
| Outfits (§5) | Read from the packages holding two character parts or more: 223 of the Legendary third game's 813 character parts have one, against 218 pairs in an install-wide survey of every package with two skeletal components. A part brings its most worn outfit only; other combinations the game puts together are not offered |
| Split into Parts (§5) | Faces go to their most weighting bone, so skinned characters split along jagged lines into many small parts (a human female body: about 50). Vertices on a cut are doubled, and stay doubled after a Join |
| Prefabs (§5) | Only prefabs with a mesh or a light are listed (some of those still build nothing: A2); their particle effects, triggers and path nodes are not built. Templates the prefab's Kismet shows during play are in an excluded `_Hidden` collection, and its Kismet isn't run |
| Gestures and squad mates (§4.1) | Gestures are this reading of the data, not the game's native blending. Wander gestures carry root motion (the `Root` bone walks up to 5 m), so the character steps while the gesture plays and steps back when it fades out; the game's pawn may stay where it walked. Poses, the starting pose and new ones, are held at a frame where the game loops their idles, and a character with gestures but no starting pose gestures over its reference pose between them. `ActiveCondition` isn't evaluated: the first of an actor's alternative gesture tracks plays. Squad mates wear their `_00` package's outfit (the mission's `_01` …, `_Explore` and `_NC` variants are not chosen); one a cutscene places in its reference frame without a Move track stands where its henchman package puts it. The first game's squad mates are built from their pawn types' appearances ([workdone.md](workdone.md) §4): they wear the type's default outfit (Ashley's heavy armour, Liara's clothes), not what the player has given them, and no headgear (the game shows it in hostile atmospheres); the `hench_away*` slots (5 groups), the player's current squad, stay unresolved |


---

## 2. Planned groups

The numbers 1.1 to 1.4 are the groups the work was planned under after the 1.0.0 audit. They are labels, not version numbers: the add-on's releases (1.1.0, 1.1.1, 1.3.0, 1.4.0, 1.5.0) shipped work from several groups and from §3 and §4. Only open items are listed; a group whose items are all done (1.0.1) is in [workdone.md](workdone.md).

### 1.1: Animation and characters

The character workflow (model, then animations) is the most common use. Picking a character, its outfit and its animations from the sidebar, and previewing them, are done ([workdone.md](workdone.md) §5); what is left is below.

| Item | Effort | Notes |
| --- | --- | --- |
| Morph targets as shape keys | L | `MorphTargetSet` on heads; prerequisite for facial animation |
| What a character carries | M | A whole character has no weapon in hand and the Atlas no pilot: neither is among the template's meshes. The pilot is a character of its own (*Assault Trooper Pilot* in *Cerberus*) |
| Characters not yet named well | S | A few keep a package's word or a place in their name (*Atlas (Enemies Citadel)*); some first- and second-game characters use a mesh's own material where the game has none of the name their settings give |
| Additive animations | M | The sets' `ADD_*` sequences (`CRB_ATA_CB_Atlas.ADD_CB_BasePose`) are imported as ordinary poses, so on their own they bend the character oddly. Build them as offsets from their base pose, for an NLA layer in *Add* mode |
| Character materials left over | M | Armour tint masks, EDI's visor, MP weapon masters, Garrus's head (see §1) |

### 1.2: Level fidelity

| Item | Effort | Notes |
| --- | --- | --- |
| Baked lighting, the rest | M-L | The open items under N7 |
| What level imports leave out | S-L | Counted in the 1.4.0 audit's three maps (`BIOA_LAV00` / `BioP_OmgHub` / `BioP_Kro001`): emitters 374 / 249 / 380, lens flares 0 / 79 / 76, height fog 2 / 5 / 1, and the first game's sun sprites (`BioSunActor`) 83. Cutscenes already bring emitters and lens flares in as empties, which would be a first step for levels too. Sky lights are L2 |

### 1.3: Geometry completeness (≈ 1-2 weeks)

| Item | Effort | Notes |
| --- | --- | --- |
| Optional LOD1+ import | M | Separate collection, or as an alternative mesh on the object |
| Simple collision | M | `BodySetup` convex elements, or the kDOP tree triangles already skipped in `parse_static_mesh`, as hidden wireframe objects |
| BSP / `Model` geometry | L | Not worth it on the maps looked at: `BIOA_LAV00`, `BioP_OmgHub` and `BioP_Kro001` hold 6, 8 and 0 `ModelComponent`s, about 2 KB in all. A survey of every map would settle it |
| Use game tangents (N6 c) | M | Only if the visual check shows seams |

### 1.4: Infrastructure

| Item | Effort | Notes |
| --- | --- | --- |
| Optional game-data test tier | S | Same tests as today, gated on `ME3_ROOT`; record timings for `BioP_Nor` to catch performance regressions. Add the 1.0.0 audit's parser sweep: every export of a fixed sample of packages (it used 142, DLC included: 38 s in plain Python) through the package, property, mesh, texture, material and AnimSet parsers, failures counted per parser |
| Legendary Edition test tier | S | See §3, L10 |
| Release zip build in CI | S | Attach `io_scene_me3-<version>.zip` to tags. Blocked on getting Blender into CI (see §1, CI); build locally for now |

---

## 3. Mass Effect 1 and 2 (Legendary Edition)

The first two games import (see [workdone.md](workdone.md) §5), but they were added on a reader and on material graphs built for Mass Effect 3. This section lists what they still lack. Most of it doesn't touch Mass Effect 3; where an item does, the *Games* column says so.

The counts come from two surveys of the Legendary Edition install on 2026-12-10. Export classes were counted over every non-localisation package: 2,313 for Mass Effect 1 (1,811 with a level) and 2,267 for Mass Effect 2 (1,860 with a level). Material figures are from 150 random sub-level packages per game, classified with the material builder's own rules.

### Levels

| # | Item | Games | Effort | Notes |
| --- | --- | --- | --- | --- |
| L1 | Terrain: what is left | 1, 2, 3 | S | Terrain imports with its foliage, its sections' light-maps and its layers' authored graphs blended as the game compiles them (see [workdone.md](workdone.md) §5). Left out: the foliage instances' own `StaticLighting` colours (unread; foliage takes the scene's lamps), and the layer graphs' per-light terms (`me3_graph_light_terms`, as elsewhere, L18). Without the graph archives a layer keeps one colour and one normal texture (triplanar where its shader is). Next: compare a terrain render with an in-game capture (Therum, Eden Prime) |
| L2 | Sky lights | 1, 2 | S-M | Sky-light import was dropped because Mass Effect 3 disables its few sky lights (see [workdone.md](workdone.md), N4). The first two games use them: Mass Effect 1 has 167 `SkyLightComponent`s in 120 packages, 48 of 52 sampled enabled, median brightness 0.5; Mass Effect 2 has 334 in 188 packages, 70 of 76 sampled enabled, median 0.35. Their levels come in without that ambient light. A sky light belongs to a level and Blender's World to the scene, so it needs a decision: a World colour when one level is imported, or a shadowless sun pair per level |
| L3 | Mass Effect 2's baked shadows | 2 | M-L | Mass Effect 2 lights its levels with lights whose shadows are baked, not with light-maps: its 267,697 static mesh components carry 174,920 `ShadowMap1D` (per-vertex) and 85,321 `ShadowMap2D` objects, against 5,718 light-map textures. Mass Effect 1 has 30,584 and 27,434 for 128,444 components (9,642 light-map textures); the Legendary Edition's Mass Effect 3 has 29,769 and 35,951 for 347,999 (16,590). Neither shadow-map class is read. The lights cast Blender's own shadows instead, and **Light-Maps** changes little (`BioP_ProCer`: 175 of 5,345 mesh objects are light-mapped). The look therefore rests on the light conversion, which is rough, and on EEVEE's shadow limits. First step: compare an imported level with in-game screenshots, then decide whether the shadow maps should mask each light |
| L15 | Action stations | 1, 2 | M | **Ambient Poses** (see [workdone.md](workdone.md) §5) poses 13 of the first game's 2,769 placed `BioPawn`s (looping vignettes). Its background characters stand at action stations: `m_eClassification` `BPC_ActionStation`, the `BIOG_ActionStation_O` anim tree, and prefabs such as `BIOG_ActionStations_Q.Prefabs.PF_AS_WI_HMM_ElbowTableTalk_ChairComfy02`. The second game's `BioPawn`s are the same (`BIOG_ActionStation_O`, `m_eDefaultClassification` `BPC_ActionStation` on the pawn type): 128 of 734 are put to work by a vignette, the rest stand in reference pose. Next step: find where a pawn's station and its animations are named (the station actor or prefab, or its waypoint). The first game's station prefabs can now be imported on their own (the Prefabs category's *ActionStations* group, [workdone.md](workdone.md) §5), which makes a small place to start |
| L16 | Vignettes: what is left | 1, 2, 3 | S-M | The second game's lite pawns and the three games' looping Matinee vignettes are posed (see [workdone.md](workdone.md) §5, L16). One pose per actor: a vignette's Move track places its actor at its first key only, so a vignette that walks or runs its actor along a path (the third game's distant Reapers, `AM_RunLoop` on the Normandy tour) loops in place; keying the track over the loop would follow it. AnimControl groups play their first key (3 groups have more). Plot variants of a vignette (Kelly's cabin) are not told apart: the first binding an actor wins. A vignette whose actor is in another package of the map, the gesture tracks' keyed gestures (`m_aGestures`, 55 tracks), and the lite pawns' twitches are left out |
| L17 | Crowd actors' heads (assigned at run time) | 3 | S-M | The Citadel's `SFXSkeletalMeshActor` crowds (873 in the third game) come in without heads, with or without **Ambient Poses**. Their `HeadMesh0` / `HairMesh0` / `GearMesh0` components carry only `ParentAnimComponent`: no `SkeletalMesh` in the placed actor (`BioD_CitHub_Dock` `SFXSkeletalMeshActor_0`), its archetype (`BioChar_CitHub_Deco.TUR.Archetypes.TUR_MEDa`), the race's decorator archetype (`BIOG_TUR_Appr_L.Turian_ARC_MTR_Decorator`) or `SFXGame.Default__SFXSkeletalMeshActor`, and the actor has no morph-head property. So the game assigns the heads at run time. To look at: `SFXSkeletalMeshActor`'s script (a random pick from a pool per race or archetype?), the `BioChar_*_Deco` packages for head and hair lists, and Kismet in the crowd levels that might set them. The bodies' materials name their race (`biog_tur_arm_med_r`). The asset index's outfits (each body with the parts the game's actors put on it, [workdone.md](workdone.md) §5) could list which heads appear with these bodies elsewhere, as a fallback if the pool can't be found |

Decals import in both games, as in the third (see [workdone.md](workdone.md), 1.2 *Decals*): 2,553 `DecalActor`s in Mass Effect 1 and 2,745 in Mass Effect 2.

### Materials

| # | Item | Games | Effort | Notes |
| --- | --- | --- | --- | --- |
| L5 | Graphs for the first two games' masters | 1, 2 | M per family | The hand-built master graphs were written for Mass Effect 3 and matched almost nothing here: 4 of 3,159 sampled materials in Mass Effect 1 and 147 of 2,975 in Mass Effect 2 (`Placeable_MM`), against about 10% in Mass Effect 3. The generic graph took 81% in both games. Head, hair, eye and lash masters are shared with the third game and get their own graphs, and so do the `TNT_*` tint masters (see [workdone.md](workdone.md) 1.1). Translated from the Legendary Edition's shader caches since: `Opaque_MM` (the second game's most used, also the third game's Normandy), and in the first game `APL__MASTER__Mat` / `APL__Interactive__Mat`, `HMM_ARM_MASTER_MAT` (armour), `Blank` / `Blank_1sided` (hologram cards), `ElevatorConsole02_Material01`, `VI_ARM_NKD_Master_Mat` (VI holograms), `Containment_Cells_Master_Mat`, the geth, helmets, breathers, clothes, VI eyes, combat drones, krogan and turian armour, crates, caps, rachni workers, ore, cargo containers, geth drones, rachni soldiers, the caps' badges, extra-large crates, the world-interaction marker, and the krogan, turian and salarian heads and eyes ([workdone.md](workdone.md) §5): 1,217 of 2,047 instances in 150 sampled Mass Effect 1 level packages; most of the rest are human head, eye, lash, scalp, visor and `TNT_*` masters, which have graphs of their own. The 25 parameterless masters (144: doors, trims, grates) are translated from their authored graphs and checked against their shaders and a NumPy evaluation ([workdone.md](workdone.md) §5, L1 and L5); without the archives the generic graph reads their textures. `Leaf_01_Mat` (8) is only on particle sprites (falling leaves), which are not imported. The masters' transmission (wrap-lighting) terms are left out everywhere. Each can be translated the same way ([file formats](file-formats.md) 3.4). The names shared with the other games were compared ([workdone.md](workdone.md) §5, L5 c) and a family applies only where the shader matches (`_MASTER_GAMES`). Variants that could be translated next the same way: the second game's clothes (166 copies), helmets (107) and crates (206), and the third game's crates (2012 game: 121) and `Blank` holograms (253); compare a new master's dumps across the games first. With LegendaryExplorer's graph archives installed, every material with an authored graph is translated from it instead (L18), so hand translation now matters where the archives aren't installed, and for families whose hand graphs were checked against the shaders |
| L18 | Authored graphs: what is left | 1, 2, 3 | S-M each | The authored-graph translator ([workdone.md](workdone.md) §5, L5 d) leaves these out. Per-light terms (`BioMaterialExpressionPhongSpec` / `BlinnSpec` / `AnisoSpec`) give zero, and the BSDF's own specular stands in for them. Scene reads (`SceneTexture`, `DestColor`) and custom HLSL give zero, and `DepthBiasedAlpha` drops its depth bias (all recorded on the material). The `.a` of a vector parameter is folded as a constant, so a cutscene key on a colour's alpha doesn't reach it. The tangent-frame sign (`BITANGENT_SIGN`) follows the engine's convention but hasn't been checked on a mirrored-UV mesh. 34 of the 2012 game's 17,226 sampled materials have no graph at the third game's path. The archives are bundled as taken from LegendaryExplorer's Beta branch on 2026-12-11; `tools/convert_graph_archives.py` refreshes them (README). Next: compare renders of the translated masters with in-game captures, starting with the commonest of the newly covered families |
| L7 | BC7 green flip | 1, 2, 3 | S | A BC7 normal map's green channel is flipped in the compressed blocks. Block modes with p-bits can't flip exactly: up to 8/255 off in mode 0, 1/255 in mode 6 ([file formats](file-formats.md) 3.3). Not visible in shading so far. If it ever is, decode only those blocks and re-encode them in an exact mode |

### Cutscenes

| # | Item | Games | Effort | Notes |
| --- | --- | --- | --- | --- |
| L8 | Cutscene characters | 1, 2 | M | Surveyed in the three games ([workdone.md](workdone.md) §4, *Players from shared sequences*). Squad mates come from their henchman packages (second game) or appearances (first game), and the player from the second game's shared sequence (`PM` / `PF` / `Player Pawn`). What is left is mostly the runtime party: in the second game's camera cutscenes, 112 of the 183 animated groups still unbound are the squad's slots (`HMM_Hench1_`, `Hench2`), filled from `BioSeqAct_GetSquadInfo`, plus 168 that name a tag no package has (`hench_1` / `hench_2`, which the slots' `Set_Unique_Tag` gives them, the prologue's `pronor_*` crew, `holoscreen*`). Next step: a *Squad* choice (two squad mates) that fills the party slots in cutscenes and conversations of all three games, then the tags spawned by Kismet (`pronor_*`) |
| L9 | Cinematic lighting | 2 | M | Mass Effect 1 has no `BioEvtSysTrackLighting`, so there is nothing to import. Mass Effect 2 has 818 tracks in 118 packages, but no `SFXLightRig` class: all 323 keys sampled are cinematic keys without a rig, so **Light Rigs** gives its characters only a rim light. Find where the second game keeps the key and fill light |

Conversations (§4.1) are as common here as in the third game: 762 `BioSeqAct_StartConversation` actions in Mass Effect 1 and 1,460 conversation actions in Mass Effect 2. Morph targets apply as well. `BioMorphFace` (760 and 972 objects) has the third game's layout there: the creator's base faces equal their heads in both games, so the morph-head code reads them, but no cutscene of theirs has been checked with one, and their actors name it differently (no `SFXStuntActor`; see L8).

### Tests and packaging

| # | Item | Games | Effort | Notes |
| --- | --- | --- | --- | --- |
| L10 | Legendary Edition test tier | 1, 2, 3 | S | A few whole maps per game have been imported in Blender (`BIOA_NOR00`, `BIOA_LAV00`, `BioP_ProCer`, `BioP_OmgHub`, `BioP_CerJcb`, `BioP_Kro001`), and parts of others. Import every persistent level headless (43 maps in Mass Effect 1, 77 `BioP_*` in Mass Effect 2), record failures and timings, and keep the list as a regression run |
| L11 | Blender 5.0 and 5.1 | 1, 2, 3 | S | BC5 and BC7 textures are packed as DDS files with the DX10 header. Blender 5.2.2 and 5.3.0 read them; the manifest allows 5.0, which is untested |
| L13 | Oodle outside Windows | 1, 2, 3 | S | The game's `oo2core_8_win64.dll` loads on Windows only. `OODLE_DLL` can name another library; no Linux or macOS build has been tried |
| L14 | `GuidCache` packages | 3 | S | The Legendary Edition's 14 `GuidCache*.pcc` files of Mass Effect 3 fail to open (`EOFError` in the header). No import uses them; find out what they are before deciding |

**Out of scope:** the original 2007 and 2010 PC releases of the first two games (package versions 491 / 1008 and 512 / 130). They are older engine builds with other table and asset layouts.

---

## 4. Longer-term directions

These are bigger bets. Each needs a short spike before it's scheduled.

1. **Cinematics.** ◐ Cutscenes and stage conversations are picked from lists in the sidebar. Cutscene cameras with their depth of field, the stages' cameras, characters (with Shepard's face, the NPCs' morph heads and squad mates from their henchman packages, or in the first game from their appearances), skeletal props, light rigs, moved actors and effects, keyed material parameters and level lights are imported, and cutscenes and conversation lines play their gesture tracks (see [workdone.md](workdone.md) §4). The conversations' three slices are done: stage cameras on level import (with their stored height, pitch and yaw deltas), conversation import, and squad mates with keyed gestures.

   No step is planned. The finished steps, the survey of stages and conversations and the three slices are in [workdone.md](workdone.md) §4, and their limits are the cutscene rows of §1. Not read yet, with no step planned: BioWare's `BioEvtSysTrack*` classes for subtitles and look-ats, the `SFXInterpTrack*` classes, `InterpTrackEvent`, and FaceFX and sound tracks; lip sync and voice are out of scope. For the first two games see also §3, L8.
2. **Facial animation.** FaceFX (`FaceFXAnimSet`) drives morph targets and face bones. It depends on morph-target import and is a large reverse-engineering job.

Automatic translation of compiled material shaders to node graphs was checked and is not feasible; single masters can be translated by hand from the shader cache, in the 2012 game and the Legendary Edition (see [workdone.md](workdone.md) §4 and §5).

**Non-goals:** writing back to game files, and exporting to `.pcc`. The README already says the add-on is import-only, and this roadmap keeps that scope.

---

## 5. Suggested order

1. The rest of the 1.4.0 audit's small fixes: A6 (packages of the same name), S6 (packages kept in memory) and A2 (the first game's empty prefabs).
2. A5 (light linking in the largest levels) and S4 (reading textures ahead).
3. Baked lighting: the brightness check and the defaults under N7 (the shading itself is done).
4. Cinematics (§4.1): the cutscene rows of §1 (runtime actors, held idles).
5. Mass Effect 1 and 2: in-game comparisons of the translated masters and terrains (L18, L1); the second game's clothes, helmets and crates (L5) where the archives aren't installed.
6. Characters (1.1): additive animations, now that characters list and preview their sets; then morph targets, which facial animation waits on.
7. The rest of 1.2 and 1.3 as needed.
