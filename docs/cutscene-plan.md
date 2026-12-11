# Remaining Cutscene Work

This page collects what is still planned for the cutscene import (*File → Import → Mass Effect Cutscene*). It gathers the open items from the [roadmap](ROADMAP.md) (§4.1, Cinematics) into one place; [workdone.md](workdone.md) (§4) is the record of what is done. Effort uses the roadmap's scale: **S** = under a day, **M** = a few days, **L** = a week or more. Counts are for the non-LOC `BioD_*` packages unless stated.

## Where the import stands

A cutscene comes in with:

- its cameras, whether they ride a `Camera_World` boom or are keyed with their own Move track, with field-of-view and depth-of-field keys and the director's cuts as camera markers;
- the characters and skeletal props it animates, playing their sequences on NLA strips, with a stand-in for the player wearing the default Shepard's head or a save's face, and the NPCs' morph heads;
- a key, fill and rim lamp per character from the cinematic light rigs;
- the ships, props, emitters and lens flares it moves, shows or switches, with the actors attached to them;
- the material parameters and level lights it keys.

A level import gives each cinematic stage (`BioStage`) its cameras and performer marks (see *Slice 1* below), and *File → Import → Mass Effect Conversation* imports a stage conversation's lines, one or the default path back to back, with the stage's cameras, the performers on their marks and their starting poses (see *Slice 2*).

The data layouts are in [file-formats](file-formats.md) 3.7, 3.8, 3.14 and 3.15, and the builders in [importer-architecture](importer-architecture.md) 3.5, 3.8 and 3.9.

## Planned steps

Conversations are the step left. A survey of the stages and conversations of all three games (below) split it into three slices; the first two are done.

| Step | Effort | Depends on |
| --- | --- | --- |
| Conversations, slice 1: stage cameras on level import | S | Done |
| Conversations, slice 2: conversation import | M | Done |
| Conversations, slice 3: squad mates, gestures, camera adjustments | M | Slice 2 |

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
- The height, pitch and yaw adjustments are kept on the camera (`me3_height_delta`, `me3_pitch_delta`, `me3_yaw_delta`, `me3_no_height_adjust`), not applied. The third game's are all zero (4,201 cameras); the first two games' custom lists set them on 343 and 618 cameras.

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

### Slice 3: later (M)

- Squad-mate stand-ins: squad mates are given to the conversation at runtime, like `hench_*` in cutscenes today.
- Keyed gestures from the dynamic AnimSets in the `_LOC_` package. Only the starting pose is read now.
- The game's camera height adjustment and the stored height, pitch and yaw deltas, whose rules are native code and not checked.

Lip sync (FaceFX) and voice stay out of scope.

## Open items in the finished steps

These steps are finished (see [workdone.md](workdone.md) §4), with the limits below left open.

### Runtime actors

This is the gap that shows most: the shots that depend on these actors still show empty sky.

- **Placed groups.** 286 groups drive actors that the game spawns or binds at runtime. 206 name a tag that no package has (squad mates `hench_*`, the Normandy arrival's shuttles and husks). 80 have neither link nor tag, most of them in prefab sequences, whose variables are re-bound per prefab instance.
- **Cameras.** 57 of the 426 Move-track cameras are not placed: 12 are relative to the player, 43 to an actor that a prefab is only given at runtime, and 2 to an Anchor in another package.

### Effects and toggles

- Emitters and lens flares are empties. The particles themselves are not built.
- Characters that only play gestures stand in their reference pose.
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
