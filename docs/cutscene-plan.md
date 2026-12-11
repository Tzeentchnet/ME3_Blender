# Remaining Cutscene Work

This page collects what is still planned for the cutscene import (*File → Import → Mass Effect Cutscene*). It gathers the open items from the [roadmap](ROADMAP.md) (§4.1, Cinematics) into one place; [workdone.md](workdone.md) (§4) is the record of what is done. Effort uses the roadmap's scale: **S** = under a day, **M** = a few days, **L** = a week or more. Counts are for the non-LOC `BioD_*` packages unless stated.

## Where the import stands

A cutscene comes in with:

- its cameras, whether they ride a `Camera_World` boom or are keyed with their own Move track, with field-of-view and depth-of-field keys and the director's cuts as camera markers;
- the characters and skeletal props it animates, playing their sequences on NLA strips, with a stand-in for the player wearing the default Shepard's head or a save's face, squad mates from their henchman packages, and the NPCs' morph heads;
- the gesture tracks: the characters they drive in their starting poses, playing their gestures and pose changes over them;
- a key, fill and rim lamp per character from the cinematic light rigs;
- the ships, props, emitters and lens flares it moves, shows or switches, with the actors attached to them;
- the material parameters and level lights it keys.

A level import gives each cinematic stage (`BioStage`) its cameras and performer marks (see *Slice 1* below), and *File → Import → Mass Effect Conversation* imports a stage conversation's lines, one or the default path back to back, with the stage's cameras, the performers on their marks, squad mates among them, and the gestures they play over their starting poses (see *Slices 2 and 3*).

The data layouts are in [file-formats](file-formats.md) 3.7, 3.8, 3.14 and 3.15, and the builders in [importer-architecture](importer-architecture.md) 3.5, 3.8, 3.9 and 3.10.

## Planned steps

A survey of the stages and conversations of all three games (below) split the conversations into three slices, all done. What is left is in the limits of each slice and in *Open items in the finished steps*.

| Step | Effort | Depends on |
| --- | --- | --- |
| Conversations, slice 1: stage cameras on level import | S | Done |
| Conversations, slice 2: conversation import | M | Done |
| Conversations, slice 3: squad mates, gestures, camera adjustments | M | Done |

### How a stage conversation is wired

In-level cinematics that play on a `BioStage` are conversations, in all three games:

- **The level package.** An `SFXSeqAct_StartConversation` action links `Stage` to the placed `BioStage`, `Node1` to `Node11` to the actors who stand on the stage (the player, stunt actors placed in the level, squad mates by tag or `SFXSeqVar_Hench`), and `Owner`, the `Puppet*` links and `Extras`. `Conv` points at the `BioConversation` in `<level>_LOC_INT`.
- **The stage.** Its mesh (`ST_*_mesh`) has one bone per camera and one per performer mark (`Node1`, `node11`, `pup1`, …). The camera list is on the stage in the third game (`m_aCameraList`), and on the `BioStageType` the stage names in `Type` in the first two (`m_CameraList`, adjusted per stage by `m_CameraCustomList`). Each camera has a tag, a field of view, a near plane and a focus ([file-formats](file-formats.md) 3.14).
- **The `_LOC_` package.** The conversation tree (entries and replies), with one `InterpData` per line under `<conversation>.Node_Data_Sequence`. A line picks its camera in one of two ways: `BioEvtSysTrackSwitchCamera` keys name a stage camera, or the director cuts to a camera with its own Move track, as in the cutscenes imported now. `BioEvtSysTrackGesture` names gestures (`nmGestureSet` / `nmGestureAnim`) from AnimSets that the game loads at runtime.

What the survey established (third game, English packages, unless stated):

| Question | Result |
| --- | --- |
| How many conversations and lines? | 1,592 conversations, 47,658 lines. 6,401 lines use only stage cameras, 7,286 only Move-track cameras, 3,513 both, and 30,458 set none (they keep the previous shot, or are ambient) |
| Does a stage camera sit on its bone, looking down +X? | Yes. Over the 495 placed stages with a mesh, the camera bones aim at a node with a median error of 6° (94% within 20°); 4,473 of 4,474 camera tags have a bone |
| What fills the empty `Anchor` link of 44k lines? | The conversation's stage. Composed on the stage, the `IMF_AnchorObject` keys of 447 paired conversations aim cameras at their targets (median 7°) and put actors 80 units above the floor, a pawn's half-height |
| How many start actions bind a stage? | 509 of 1,286. The rest are barks and ambient conversations with no cameras |
| The first two games? | The same scheme: 447 and 446 placed stages, 54k and 70k SwitchCamera tracks in their `_LOC_` packages. 436 and 402 stages find their cameras through `Type`; 34 of the second game's name a type in a package that isn't there |

The survey scripts are in `E:\tests\ME3_Blender_20261211_stages`, the slice 1 checks in `E:\tests\ME3_Blender_20261211_stagecams`.

### Slice 1: stage cameras (done)

With *Cinematic Stages* set to Hide or Import, each stage rig gets a camera per camera-list entry, on the bone its tag names, with the entry's field of view, near plane and focus distance, and an arrows empty per performer mark, all parented to the rig in its collection ([importer-architecture](importer-architecture.md) 3.5, step 4c). With Hide, ticking `<level>_Stages` in the Outliner shows them. Checked:

- on the Cat002 shuttle (third game), the six cameras equal the prototype's within 0.00 cm and 0.00°, and their renders frame the seats where these lines seat Liara;
- in the Legendary Blender suite, a stage in each game (`BIOA_NOR10_06locker_DSG`, `BioD_Nor_141aJacob`, `BioA_Cat002_050Shuttle`: 11, 19 and 6 cameras) aims within a median 10°, 14° and 31° of a mark 0.8 m up. The shuttle's lines are seated, so its marks sit lower than that.

Left open in this slice:

- The stage keeps no blur amounts, so on a level import depth of field is off. The focus distance is on the camera, and whether the game focuses the shot is in `me3_dof_enabled`. Slice 2 found the blur in the line's `BioEvtSysTrackDOF`, whose keys leave the focus distance to the camera.
- The height, pitch and yaw adjustments were kept on the camera, not applied. Slice 3 applies them (see below); the third game's are all zero (4,201 cameras).

### Slice 2: conversation import (done)

*File → Import → Mass Effect Conversation* and the sidebar's **Conversations** panel take a level package, list its start actions with their conversation and stage, and import one line (`E<n>` / `R<n>`) or the default path back to back ([file-formats](file-formats.md) 3.15, [importer-architecture](importer-architecture.md) 3.9):

- `BioConversation` is parsed in all three games (entries, replies, speakers, the starting list), and each node is matched to its `InterpData` through the `BioSeqEvt_ConvNode` whose node ID is the node's export ID.
- The cutscene builder does the work. A line with an empty `Anchor` sits on the stage; `SwitchCamera` keys become cuts to the stage cameras of slice 1, built once and shared by the lines of a play-through, and the director's cuts to groups go to the line's own cameras. The view rule (a stage camera is live while the director's last cut is to the `Conversation` group) is in file-formats 3.15.
- Depth of field on stage cameras: a line's DOF key without a focus distance takes the camera's own (its `tDOFData`).
- Actors: the line's groups, with `Owner` and `NodeN` bound by the start action (the player stand-in when they are bound to the player); the performers the line doesn't move stand on their stage mark (`Node1` …, location and yaw of the bone). Each gesture track's starting pose is held on an NLA track.

Coverage, from the `_LOC_` packages of all levels: the third game 1,460 start actions, 1,190 conversations, 643 of 643 stages loaded, 35,683 of 60,751 nodes with a line; 9,187 stage cameras named by lines are found and 128 missing. The second game 1,441 / 1,158 / 492 of 493 (28 stages with no cameras), 14,218 found, 571 missing. The first game 749 / 627 / 360 of 361, 9,855 found, 1,320 missing (its lines name cameras the stage type lacks).

Checked (Legendary Blender suite, `check_conversations`): the third game's shuttle line R0 cuts to stage cameras equal to the level import's (0.00 cm, 0.000°), with the player on Node1 in its starting pose; Jacob's relationship conversation in the second game plays through 11 lines in 1,188 frames sharing 6 stage cameras, each line shown only over its frames; the first game's locker room E0 cuts to `Cam2_0_3`. Renders of the shuttle (R0, E1) and Aria's office (performers Node1 to 4 and 8 on their marks, facing the right way) are in `E:\tests\ME3_Blender_20261211_conversations`.

Left open in this slice:

- Stage cameras with depth of field look softer than the game's: the focus is right (the shuttle's 2.29 m on Shepard at 1.7 m), but the lens has no sharp band (see *Depth of field* in workdone.md).
- Lines that name a camera the stage lacks keep the previous shot (numbers above).
- The second game has no speaker list; its speakers are shown as `Speaker<n>`.
- Lines imported one by one each build their own actors and stage cameras (`.001`); a play-through shares the stage cameras.
- Characters whose room is in another level (Aria's office is in `BioA_CitHub_Afterlife`) need that level imported too.

### Slice 3: squad mates, gestures, camera adjustments (done)

**Squad mates.** The game gives squad mates to a level at runtime. Each is placed alone in its own henchman package, `BioH_<Name>_00` (a small level the game streams in), as the pawn the cutscenes and conversations find by tag: `hench_liara` is the `SFXPawn_Liara` of `BioH_Liara_00`. The second game's pawns carry the tag; the third game's don't, so the package's one placed pawn is taken. A group or start-action link whose tag names a squad mate that no package of the map has gets that pawn, with its body, head, hair and headgear (`me3_squad_member` names the package). This works in cutscenes as well as conversations. `SFXSeqVar_Hench`, the third game's "squad mate by priority" variable, binds the tags in its `m_aRealPriorities`, and the first one with a package stands in. The first game has no henchman packages, so its squad mates stay unresolved.

A survey of the third game's start actions (every third level package): 178 `Owner` / `NodeN` links name a `hench_*` tag that no package of the map has, and 51 bind an `SFXSeqVar_Hench`.

**Placement.** A character that a Move track places without AnimControl keys (it only gestures, as squad mates do in conversations) is placed by its actor, 88 units above the floor, and its body hangs half its collision cylinder below (the mesh component's `Translation`). Before this slice such characters kept the AnimControl rule (the two cancel) and floated 0.85 m up. Performers on marks are placed by their feet. On the shuttle, Garrus's feet are now 3 cm from the floor. The same rule holds in cutscenes: Anderson, who only gestures in the Normandy's arrival over Earth, stood 0.92 m above the rubble and now stands 4.5 cm from it.

**Gestures.** A gesture track's `m_aGestures` are read with their `m_aTrackKeys` times ([file-formats](file-formats.md) 3.15) and laid out as clips (`me3_io/gestures.py`):

- A gesture plays its sequence from `fStartOffset` to `fEndOffset` before its end, at `fPlayRate`. Chained keys (`bChainToPrevious`) split one sequence into segments this way, and each segment's duration is the time to the next key to within a frame (Aria's guard: 0.41 s of `DL_StopTwoHand` at rate 0.09 lasts the 4.54 s to the next key).
- It blends over the pose by `fWeight`, fading in over `fStartBlendDuration` and out over `fEndBlendDuration`. The next gesture replaces it, cross-fading over its own start blend. A key with `bPlayUntilNext` repeats its segment until the next key.
- A pose change (`nmPoseSet` / `nmPoseAnim`) plays its transition (`nmTransitionAnim`, with the key's offsets and rate), then holds the new pose until the next change. With `bSnapToPose`, or without a transition, the pose blends in over `fTransBlendTime`.

The armature gets NLA tracks over *Starting pose*: *Poses* (transitions and held poses) and *Gestures*, as many of each as cross-fading clips need. Each strip's influence is keyed with its weight and fades. Sequences come from the `_LOC_` package's dynamic AnimSets (a race's copy first), else as cooked `<set>_<sequence>` or from `GesturesConfig`. `GesturesConfig` also holds the bone lists (`BioAnimSetData`) that conversation packages import from `BIOG_HMM_DL_A` and similar packages, none of which ships as a file. An actor with several gesture tracks plays the first: the others are alternatives the game picks by `ActiveCondition` (the player's pistol or rifle, `ETAC_BioSingleHandWeapon` / `ETAC_BioDualHandWeapon`).

Gesture keys over all `_LOC_` packages (English), and how many name a sequence in their package's dynamic AnimSets: the third game 41,791 gesture keys (37,005), 8,396 pose changes; the second 31,212 (18,429), 5,367; the first 37,872 (32,992), 2,619. The fallbacks find more (the generic `DL_Idle` is in `GesturesConfig`). Some sequences are imported from packages the Legendary Edition doesn't ship (`BIOG_HMM_AM_A`'s pistol weight shifts) and are reported as not found.

**Camera adjustments.** The stored height, pitch and yaw deltas (stage types and custom lists, the first two games) now move and turn the stage cameras (`stage.camera_frame`), in the level import and in conversations alike. The height delta is in units, up. The pitch and yaw deltas are degrees added to the camera's rotator. The game's rule is native code, so this reading was checked against the marks: over the cameras that have deltas, the view aims nearer a mark 80 units up with them than without, a median of 14.0° to 11.9° over 351 cameras in the first game and 12.3° to 11.8° over 887 in the second. Lowering instead, or pitching the other way, aims worse (17° in the first game). The sign of the yaw is not settled by this measure. The game's own height adjustment (`me3_no_height_adjust` turns it off) is not applied.

Checked (Legendary Blender suite): on the third game's shuttle, line R0 brings Liara (Node2, seated, `BioH_Liara_00`) and Garrus (the line's `Hench1`, `BioH_Garrus_00`) and the player's pistol gestures (4 strips, its rifle track left out). Jacob's stage in the second game raises 7 of its 19 cameras by their height delta, and its median aim goes from 14° to 13°. Renders are in `E:\tests\ME3_Blender_20261211_slice3` (`line_g2_*`).

**Gestures in cutscenes.** Cutscenes outside conversations play their gesture tracks the same way (`gesture_builder`, shared with conversations). Over the third game's packages, 774 cutscenes outside conversation lines have gesture tracks (605 with keyed gestures, 236 with cameras), and their sequences are nearly all in the cutscene's own package: 1,407 gesture keys in its dynamic AnimSets, 227 by import, 9 not found. Two things kept them from playing: a gesture track's actor binding was read only when it had a starting pose, and 450 tracks' groups were never built, 289 of them the player's (`placed_groups` leaves the player out even when a Move track places it). `Cutscene.gesture_groups` now gives the groups whose own actor gestures, built where the level puts them, or the player where its Move track does. A track that names another actor (`m_nmFindActor`: a Tag, or in the second game a `SeqAct_Interp` link such as `Owner`, 1,038 of its 1,238 tracks) plays on the group the cutscene built for that actor. The second game has 58 such cutscenes with cameras, the first 1 (its 1,108 others are camera-less vignettes).

Checked: the third game's Wards bar (`Drinking.InterpData_1`, 4 characters, 11 gestures, the player seated on the floor), the Cat003 intro (Cerberus and Alliance soldiers running, shooting and falling; the shuttle door opening through its pose change), the Normandy's arrival (Anderson 6 gestures, the player 7); the second game's post-credits scene with Kelly (both found through `Owner`, in their starting poses) and an N7 outro (the player's 8 gestures). The second game has no `DL_Idle` in its `GesturesConfig`, so its generic standing idle is found only where a level cooks it in. Scripts and logs are in `E:\tests\ME3_Blender_20261211_cutscene_gestures`.

Left open in this slice:

- Gestures are this reading of the data, not the game's native blending. Wander gestures carry root motion (the `Root` bone walks up to 5 m), so the character steps while the gesture plays and steps back when it fades out. The game's pawn may stay where it walked.
- Poses, the starting pose and new ones, are held at a frame; the game loops their idles.
- `ActiveCondition` isn't evaluated: the first of an actor's alternative gesture tracks plays.
- Squad mates wear their `_00` package's outfit (the mission's `_01` …, `_Explore` and `_NC` variants are not chosen). A squad mate a cutscene places in its reference frame without a Move track stands where its henchman package puts it.
- The first game's squad mates.

Lip sync (FaceFX) and voice stay out of scope.

## Open items in the finished steps

These steps are finished (see [workdone.md](workdone.md) §4), with the limits below left open.

### Runtime actors

This is the gap that shows most: the shots that depend on these actors still show empty sky.

- **Placed groups.** 286 groups drive actors that the game spawns or binds at runtime. 206 name a tag that no package of the map has: squad mates `hench_*`, which now stand in with their henchman package's pawn (slice 3), and the Normandy arrival's shuttles and husks. 80 have neither link nor tag, most of them in prefab sequences, whose variables are re-bound per prefab instance.
- **Cameras.** 57 of the 426 Move-track cameras are not placed: 12 are relative to the player, 43 to an actor that a prefab is only given at runtime, and 2 to an Anchor in another package.

### Effects and toggles

- Emitters and lens flares are empties. The particles themselves are not built.
- A character with gestures but no starting pose gestures over its reference pose between them; the game plays its idle there.
- A one-shot trigger shows for a fixed 0.5 s, whatever the effect's real length.
- An actor that is hidden in the level and shown by Kismet, not by a Visibility track, shows for the whole cutscene. The Earth trial's fighter waits in the sky for a minute before its flyby.
- Moved actors get no light environment, so they render dark away from level lights.

### Shepard's face and morph heads

- The save reader follows the community save editors' layout and was checked only on synthetic saves.
- The face masters' make-up, scars and `HED_Addn` stubble layer are not built.
- Accessory meshes and `SFXSeqAct_SetMorphHead` (faces Kismet gives to decorator crowds) are not read.

### Keyed materials and lights

- A keyed parameter changes the look only where the material graph uses it. The masters translated from the shader cache use theirs (`Flicker_Club`, `LightOpac`, `Emissive_Switch`, `Emiss_Intensity`), as do the parameters the family builders already read (tints, emissive colours, glow-shell colour and opacity). Others get a node labelled *(keyed, not wired)*: `Mechanized_MASTER_MAT`'s `Emissive_Scalar` (its default of 10 would change the static look) and the hologram `Glitch_Depth` (a texkill and vertex-colour pattern) among them.
- About 246 material tracks sit in sub-sequences (the Geth Consensus) whose variables the parent sequence passes in through `SeqVar_External`. Those bindings are not followed, so the tracks are reported as unbound.
- A material or light keyed by two cutscenes keeps the Action of the last import.
- Lights the cutscene moves (`SpotLightMovable`, `PointLightMovable`) get their brightness and colour, not their Move track. Fog, bloom (`BloomTint`) and other post-process tracks are not keyed.

### Depth of field

- The game's blur is UE3's: it grows with the distance from the focus (squared, with the usual falloff of 2), is full one in-focus radius away, and is capped on each side by the key's near and far amounts. A Blender lens has one aperture, blurs linearly near the focus and without a cap towards the camera. The f-stop meets the game's far blur one radius past the focus, but the lens may not blur more than the game's near maximum from half the focus distance (or 10 m) out to the focus. So the sharp band around the focus is narrower than the game's, and foreground nearer than that anchor is blurrier.
- How many screen pixels the kernel size (`fBlurKernelSize`, 2.9 in most keys) is was not measured: it is taken as a quarter-size buffer's pixels at 1280 wide, k / 320 of the image width.
- A key's blend (`fInterpolateSeconds`) is linear; the game's is native code.
- Cutscenes with several director groups (20 of the 237 with DOF) follow the first, as the cuts do; DOF tracks on other groups are reported and left out when the director has one.
- The game's blur and colour modulation (`cModulateBlurColor`, always grey) are not compared with in-game captures yet.

### Light rigs

- The key / fill split is rebuilt from the rig's data; the game's own split is native code.
- The ambient rest of the light environment is left out.
- The 18 camera-relative rims (`RLCT_Camera`) are placed from the key light.
- The 165 cinematic keys with no rig get only their rim light.
- Lighting changes cut from key to key, where the game blends over 0.3 s.

## Tracks not read yet

Besides the tracks named above, the parser skips:

- BioWare's `BioEvtSysTrack*` classes for subtitles and look-ats, and the `SFXInterpTrack*` classes;
- `InterpTrackEvent`;
- FaceFX and sound tracks.

No step is planned for these. Facial animation (FaceFX driving morph targets and face bones) is a separate long-term item on the roadmap (§4.2) and depends on morph-target import.
