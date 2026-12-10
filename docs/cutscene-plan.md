# Remaining Cutscene Work

This page collects what is still planned for the cutscene import (*File → Import → Mass Effect Cutscene*). It gathers the open items from the [roadmap](ROADMAP.md) (§4.1, Cinematics) into one place; [workdone.md](workdone.md) (§4) is the record of what is done. Effort uses the roadmap's scale: **S** = under a day, **M** = a few days, **L** = a week or more. Counts are for the non-LOC `BioD_*` packages unless stated.

## Where the import stands

A cutscene comes in with:

- its cameras, whether they ride a `Camera_World` boom or are keyed with their own Move track, with field-of-view keys and the director's cuts as camera markers;
- the characters and skeletal props it animates, playing their sequences on NLA strips, with a stand-in for the player wearing the default Shepard's head or a save's face, and the NPCs' morph heads;
- a key, fill and rim lamp per character from the cinematic light rigs;
- the ships, props, emitters and lens flares it moves, shows or switches, with the actors attached to them.

The data layouts are in [file-formats](file-formats.md) 3.7 and 3.8, and the builders in [importer-architecture](importer-architecture.md) 3.8.

## Planned steps

The roadmap names the keyed materials and lights as next. It sets no order for the other three.

| Step | Effort | Depends on |
| --- | --- | --- |
| Keyed materials and lights | M | Material parameters exposed as node values; finding the level import's lights |
| Depth of field | S | Reading `BioEvtSysTrackDOF` |
| Conversations | L | `BioConversation` parsing; gesture AnimSets |
| Sidebar list | S | Nothing new |

### Keyed materials and lights (M)

Two kinds of track are not read yet.

- **Material parameters.** `InterpTrackFloatMaterialParam` (413 tracks) and `InterpTrackVectorMaterialParam` (72) key a parameter by `ParamName` on a `MaterialInstanceActor`: hologram glitches, barrier colours, emissive pulses. The material builder has to expose the parameter as a node value before a track can key it.
- **Level lights.** About 160 `InterpTrackFloatProp` / `InterpTrackColorProp` tracks key `PointLightComponent0.Brightness` and `LightColor` on level lights, and Toggle tracks switch them. The cutscene has to find the light objects the level import made.

### Depth of field (S)

`BioEvtSysTrackDOF` keys (focus distance, blur) go onto the camera's depth of field.

### Conversations (L)

Conversations live in the `_LOC_` packages and work differently from authored cutscenes:

- there is one `InterpData` per dialogue line, under `<conversation>.Node_Data_Sequence`;
- the camera is keyed relative to the conversation's `BioStage`;
- `BioEvtSysTrackGesture` names gestures (`nmGestureSet` / `nmGestureAnim`) from AnimSets that the game loads at runtime.

The step needs `BioConversation` parsing to put the lines in order, and a way to find the gesture AnimSets.

### Sidebar list (S)

Pick a cutscene from a list in the sidebar, showing its length, cameras and cuts, as the animation list does.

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

### Light rigs

- The key / fill split is rebuilt from the rig's data; the game's own split is native code.
- The ambient rest of the light environment is left out.
- The 18 camera-relative rims (`RLCT_Camera`) are placed from the key light.
- The 165 cinematic keys with no rig get only their rim light.
- Lighting changes cut from key to key, where the game blends over 0.3 s.

## Tracks not read yet

Besides the tracks named in the steps above, the parser skips:

- BioWare's `BioEvtSysTrack*` classes for subtitles and look-ats, and the `SFXInterpTrack*` classes;
- `InterpTrackEvent`;
- FaceFX and sound tracks.

No step is planned for these. Facial animation (FaceFX driving morph targets and face bones) is a separate long-term item on the roadmap (§4.2) and depends on morph-target import.
