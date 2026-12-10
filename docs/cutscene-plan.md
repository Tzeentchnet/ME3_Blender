# Remaining Cutscene Work

This page collects what is still planned for the cutscene import (*File → Import → Mass Effect Cutscene*). It gathers the open items from the [roadmap](ROADMAP.md) (§4.1, Cinematics) into one place; [workdone.md](workdone.md) (§4) is the record of what is done. Effort uses the roadmap's scale: **S** = under a day, **M** = a few days, **L** = a week or more. Counts are for the non-LOC `BioD_*` packages unless stated.

## Where the import stands

A cutscene comes in with:

- its cameras, whether they ride a `Camera_World` boom or are keyed with their own Move track, with field-of-view and depth-of-field keys and the director's cuts as camera markers;
- the characters and skeletal props it animates, playing their sequences on NLA strips, with a stand-in for the player wearing the default Shepard's head or a save's face, and the NPCs' morph heads;
- a key, fill and rim lamp per character from the cinematic light rigs;
- the ships, props, emitters and lens flares it moves, shows or switches, with the actors attached to them;
- the material parameters and level lights it keys.

The data layouts are in [file-formats](file-formats.md) 3.7 and 3.8, and the builders in [importer-architecture](importer-architecture.md) 3.8.

## Planned steps

The roadmap names the sidebar list as next.

| Step | Effort | Depends on |
| --- | --- | --- |
| Conversations | L | `BioConversation` parsing; gesture AnimSets |
| Sidebar list | S | Nothing new |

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
