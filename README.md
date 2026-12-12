# Mass Explorer

**Mass Explorer** is a Blender 5.x extension that reads **Mass Effect 3 (PC, 2012)** and **Mass Effect Legendary Edition** (Mass Effect 1, 2 and 3) game data directly from an installed copy of the game and builds native Blender scenes from it:

- **Static meshes** with UVs, custom split normals, vertex colours and material slots
- **Skeletal meshes** (characters, creatures, weapons) with armatures and vertex weights. Head, hair and headgear parts are bound to the body armature. Characters placed in levels and cutscenes get their customised faces (morph heads), and a cutscene's Shepard can wear the face from one of your saves
- **Materials and textures**: Principled BSDF node graphs with textures packed into the `.blend` as DDS (DXT1/3/5, BC5/3Dc and the Legendary Edition's BC7 stay block-compressed; V8U8, G8, A8R8G8B8 and FloatRGBA are decoded)
- **Animations**: AnimSets/AnimSequences converted into Blender 5 layered Actions (one action per sequence), picked from a list in the sidebar or imported in bulk
- **Levels**: `BioP_*` persistent levels with their `BioA_*`/`BioD_*` streaming sub-levels, mesh instances, collection actors, skeletal actors and lights, organised into collections. Characters are left out by default. The first game names its levels differently (`BIOA_NOR00` with `_ART`, `_LAY` and `_DSG` sub-levels); see [Games](#games)
- **Cutscenes**: a Matinee cutscene's cameras (animated with their field of view and depth of field, whether they ride an imported camera boom or are keyframed in Matinee, the director's cuts as camera markers on the timeline), the characters and props it animates, playing their sequences on NLA strips, the characters' cinematic light rigs, the ships, props and emitters it moves, shows and switches, and the material parameters and level lights it keys; picked from a list in the sidebar or by name
- **Conversations**: a stage conversation's lines, one at a time or played through back to back, with the stage's cameras cut to as the line names them, the line's own cameras and actors, the player stand-in and the characters on their marks in their starting poses; picked from a list in the sidebar or by name

Everything is parsed in pure Python and NumPy. You don't need any external tools, converters or ME3Explorer/Legendary Explorer exports.

> **Scope:** This add-on reads the **original Mass Effect 3** PC release (2012) and the three games of **Mass Effect Legendary Edition** (2021). The original 2007 and 2010 PC releases of Mass Effect 1 and 2 are not supported; their packages are refused with a message that names the game. It only imports; nothing is ever written back to game files.

> **Name:** The add-on was called *Mass Effect 3 Importer* until it read all three games. Its extension id (`io_scene_me3`), operator names (`import_scene.me3_level`...), node groups (`ME3 Baked Light`) and custom properties (`me3_*`) keep their old names, so existing installs, scripts and `.blend` files keep working. It is not related to the community modding tools ME3Explorer and Legendary Explorer, and it doesn't need them.

---

## Requirements

| | |
| --- | --- |
| Blender | 5.0 or newer (developed and tested on **5.2.2 LTS**) |
| Game data | An installed Mass Effect 3 (PC, 2012) with `BIOGame/CookedPCConsole`, or an installed Mass Effect Legendary Edition (PC) |
| Python deps | None beyond Blender's bundled Python and NumPy |
| Legendary Edition only | Windows, and the game's own `oo2core_8_win64.dll` (see below) |

Mass Effect 3 (2012) DLC is read straight from each DLC's `Default.sfar` archive, so you don't need to unpack anything first. Legendary Edition DLC is already unpacked in the install and is read from its folders.

Legendary Edition packages and textures are compressed with Oodle. The add-on doesn't include a decompressor: it loads the `oo2core_8_win64.dll` that ships with the game, from `Game\ME1\Binaries\Win64` (or `ME2`, `ME3`) in the install. Nothing needs to be copied. To use a copy elsewhere, set the `OODLE_DLL` environment variable to its path. The 2012 Mass Effect 3 uses zlib and needs no DLL.

## Installation

### From a release zip

1. Get `io_scene_me3-<version>.zip` (see [Building](#building-the-extension-zip) to make one yourself).
2. In Blender: **Edit → Preferences → Get Extensions → ⌄ (top-right) → Install from Disk…** and pick the zip.
3. Enable **Mass Explorer** if it isn't enabled automatically.

### For development

Clone the repository and link it into your extensions folder so edits take effect after a Blender restart:

```powershell
# Windows (run from an elevated prompt or with Developer Mode enabled)
New-Item -ItemType SymbolicLink `
  -Path "$env:APPDATA\Blender Foundation\Blender\5.2\extensions\user_default\io_scene_me3" `
  -Target "F:\path\to\ME3_Blender"
```

## Setup

Point the add-on at your game folder: the Mass Effect 3 folder (the one containing `BIOGame`), or the `Mass Effect Legendary Edition` folder (the one containing `Game`):

- **3D Viewport → Sidebar (N) → Mass Explorer tab → Game Directory**, or
- **Edit → Preferences → Add-ons → Mass Explorer → Game Installation Path**

> The Mass Explorer tab's per-scene **Game Directory** field takes priority over the preference. Leave it empty to use the preference. If neither is set, the add-on looks in the standard Steam, Origin and EA App install folders under `C:\Program Files` and `C:\Program Files (x86)`: first for Mass Effect 3, then for the Legendary Edition.

`…\Mass Effect 3`, `…\Mass Effect 3\BIOGame`, `…\Mass Effect Legendary Edition`, and one game's folder inside it (`…\Game\ME1`) all work as the root.

### Authored material graphs

Cooking strips a material's node graph, so most materials are rebuilt from their parameters (see *Conventions*). [LegendaryExplorer](https://github.com/ME3Tweaks/LegendaryExplorer)'s Beta branch ships the authored graphs of the Legendary Edition's materials, recovered so that they recompile to the game's own shaders. The add-on includes them in its `material_graphs` folder (`LE1.graphs.xz`, `LE2.graphs.xz`, `LE3.graphs.xz`, taken from the Beta branch on 2026-12-11; see *License*), and translates a material's real graph into Blender nodes. The 2012 game uses the third game's graphs, matched by material path.

The `ME3_GRAPH_MATERIALS` environment variable chooses which materials use a graph:

- `auto` (the default): every material with a graph, except masters whose hand-built node graph was translated from the game's shaders and checked against them.
- `all`: every material with a graph.
- `off`: no graphs.

To update the graphs from a newer LegendaryExplorer:

1. Download `LE1MaterialGraphArchive.zip`, `LE2MaterialGraphArchive.zip` and `LE3MaterialGraphArchive.zip` from `LegendaryExplorer/LegendaryExplorerCore/Embedded/` on the Beta branch.
2. Run `pip install brotli`, then `python tools/convert_graph_archives.py <folder with the zips>`.

The script overwrites the files in `material_graphs`. LegendaryExplorer compresses its archives with Brotli, which Blender's Python can't read, so they are repacked once as LZMA. To keep other archives elsewhere, set `ME3_GRAPH_ARCHIVES` to their folder; separate several folders with `;` on Windows. Archives found there take priority over the bundled ones.

### Games

A Legendary Edition folder holds three games. The **Game** setting under the directory field picks the one the sidebar lists and imports from:

| Game | Reads |
| --- | --- |
| Auto | The game in the folder. For a Legendary Edition folder, Mass Effect 3 |
| Mass Effect 1 | Legendary Edition, `Game\ME1` |
| Mass Effect 2 | Legendary Edition, `Game\ME2` |
| Mass Effect 3 | The 2012 release, or Legendary Edition `Game\ME3` |

Changing the game clears the level list; click **Scan Game Installation** again. The **File → Import** entries don't need the setting: a `.pcc` picked inside an install is read with that game's files, whatever the sidebar is set to.

The games differ in how levels are named, and the level list follows the game:

| | Persistent level | Art sub-levels | Design sub-levels | Not listed |
| --- | --- | --- | --- | --- |
| Mass Effect 1 | `BIOA_NOR00` (listed as *Map*) | `…_ART`, `…_LAY` | `…_DSG`, `…_DS1`, `…_DS2`, `…_PLC`, `…_CIN` | `…_SND`, `…_QAP`, `…_LOC_…` |
| Mass Effect 2 and 3 | `BioP_*` | `BioA_*` | `BioD_*` | `BioS_*`, `BioSnd_*`, `…_LOC_…` |

What to expect per game:

- **Mass Effect 1:** most lights are in the design sub-levels, so keep **Design Levels** on to get them. Terrain imports as one mesh per `Terrain` actor (see **Terrain** below); the layers show their main texture only, without the height and noise blends of their own materials.
- **Mass Effect 2:** most levels are lit by lights with baked shadows, with few light-maps; **Light-Maps** adds little there.
- **Mass Effect 3 (Legendary Edition):** imports like the 2012 release, with the remastered textures.
- The hand-built material graphs were written for Mass Effect 3's master materials. The first two games use other masters, so more of their materials fall back to the generic diffuse / normal / specular graph. Mass Effect 1 and 2 materials without a name of their own come in as `BioMaterialInstanceConstant.NNN`.
- What the first two games still lack is listed in the [roadmap](docs/ROADMAP.md), section 3.
- Legendary Edition normal maps stored as BC7 have their green channel flipped without decoding. In most blocks the flip is exact; in the rest it is off by up to 8/255, which is not visible in shading.

## Usage

### 1. Browse and import levels (Mass Explorer sidebar tab)

1. Open the **Mass Explorer** tab in the 3D Viewport sidebar.
2. Click **Scan Game Installation**. This indexes every `.pcc` and `.tfc` in `CookedPCConsole` and in the DLC (`.sfar` archives, or the Legendary Edition's DLC folders), then lists all persistent levels (`BioP_*`; Mass Effect 1's `BIOA_<map>`) followed by their sub-levels. The report names the game that was scanned.
3. Select a level, choose options, then click **Import Selected Level**.

Selecting a persistent level lists its streaming sub-levels under the level list, each with a tick box. Only ticked sub-levels are imported. ME3 hubs stream some sub-levels in and out by plot state, so several can be alternative versions of the same space; untick the ones you don't want. Type in the filter field to narrow the list (for example `biod`), then use **All**, **None** or **Invert** on the shown entries. Sub-levels missing from the install are greyed out.

| Option | Effect |
| --- | --- |
| Streaming Sub-Levels | Also import the persistent level's streaming sub-levels (the ticked ones, when the checklist is shown) |
| Design Levels (BioD_*) | Include design/gameplay sub-levels (props, characters, set dressing): `BioD_*`, and Mass Effect 1's `_DSG`, `_PLC` and `_CIN` levels. With the checklist, this sets whether those entries start ticked |
| Static Meshes / Skeletal Meshes / Lights | Toggle each actor type |
| Mesh Names | On by default. Names static mesh objects after their mesh (`Water_RetinerWall02.003`) instead of their actor (`StaticMeshActor_SMC_1399`). Every static mesh object keeps its actor name in the `me3_actor` custom property, for finding it in the game files |
| Terrain | On by default. Imports `Terrain` actors (Mass Effect 1's uncharted worlds, Eden Prime, Therum, Noveria's mountains; a few maps in the other two games) as one mesh each, with a material that blends the layers by their weight maps. Terrains above about a million vertices (most of Mass Effect 1's 2049 x 2049 ones) are built from every second vertex; **Full Detail** keeps them all (8 million triangles for one such terrain), and all their foliage |
| Foliage | On by default. The grass, ferns and small rocks terrain layers grow (Eden Prime, Therum, the uncharted worlds, the second game's Firewalker maps), and the plants the third game's foliage volumes store (London, the Normandy's crash site, Rannoch). Each foliage mesh is one object of Geometry Nodes instances; in the viewport it shows at most 100,000 of them (the modifier's *Viewport Display*), renders show all. The game makes terrain foliage at run time from a seed, so its pattern is drawn anew, by the game's density, layer weights, scales and slope settings; a terrain gets at most a million instances unless **Full Detail** is on. The third game's are placed exactly |
| Decals | On by default (needs Static Meshes). Imports `DecalActor`s: signs, stickers, stains, burns, bullet holes, puddles and leaves. The game stores, for each decal, the triangles of every surface it covers; each surface's share becomes one object in a `<level>_Decals` collection, named after its actor, a millimetre above the surface, casting no shadow, with the decal's material (translated from its authored graph when the graph archives are installed). Triangles are cut where the game's decal shader stops drawing (outside the decal's texture square, or past its far plane). With **Light-Maps** on, a decal takes its own baked vertex light-map, or the texture light-map of the surface it lies on. A decal whose material is unlit stays unlit. Impact decals the game spawns at run time (bullet marks, blood) are not imported |
| Hide Lights | Off by default. Hides point and spot lights in the viewport: their eye is off in the Outliner, and Alt+H shows them again. Hidden lights don't light Material Preview or Rendered shading, but final renders still use them. Suns stay visible |
| Ignore Characters | On by default. Leaves out characters (pawns, and cinematic stunt actors with a character rig) along with their heads, hair, headgear and held props. Skeletal props such as doors, bed sheets and vehicles are still imported. Turn it off to get the characters placed in their cutscene positions, with their morph heads |
| Ambient Poses | On by default. Poses each placed skeletal actor as the game does instead of leaving it in its reference pose (a T-pose for characters). Mass Effect 3's background characters loop the idle of their ambient performance: arms crossed, typing at a console, an omni-tool scan, sitting, crouching. Where the actor's own default pose is one of the performance's poses, that one is used, otherwise the performance's start pose; a character without a performance stands in its default pose. Characters and props whose mesh has an animation node (the Citadel's crowds, shuttles' closed doors, parked vehicles, in all three games) play its sequence from the game's start time, looping when the game loops it; Mass Effect 2's lite pawns (the crowds of its bars, markets and wards) loop the idle of their mesh's anim tree. A character a looping Matinee vignette puts to work (Mass Effect 2's crew at their stations, guards with rifles at the ready, people asleep, at desks or behind a bar; a few in the other games) plays the vignette's pose, where the vignette places it. The game's random gestures and pose changes are left out. The idle is an action with a Cycles modifier, so it loops on any frame; the armature's `me3_ambient_pose` property names it (`me3_ambient_vignette` the vignette's Kismet sequence). Has an effect with **Ignore Characters** off, apart from skeletal props |
| Hidden Actors | Off by default. Also imports actors and meshes hidden when the level starts (mostly props and characters that scripted scenes show, and alternative states of a room). They go into a `<level>_Hidden` collection that is excluded from the view layer; tick it in the Outliner to show them |
| Cinematic Stages | Hide by default. `BioStage` actors are the rigs conversations and cutscenes play on (`BioStage_104`, mesh `ST_Cat002_shuttle_ride_mesh`). Each comes with its cameras, on the rig's camera bones with the game's field of view, near plane and focus distance, and an empty on each mark where a performer stands (`Node1`, `pup1`, …). *Hide* puts them, and anything attached to them, in a `<level>_Stages` collection excluded from the view layer (tick it in the Outliner to show them and look through the cameras). *Skip* leaves them out, and *Import* imports them with the rest of the level |
| Materials & Textures | Build node materials and pack textures |
| Light-Maps | Off by default; needs materials. Imports the game's baked light-maps, for the in-game look without re-lighting (see [Baked lighting](#baked-lighting) and [Getting the in-game look](#getting-the-in-game-look)) |
| Hide Volumetrics | On by default. Hides light shafts, glow shells and fog sheets (objects whose materials all come from a volumetric master) in the viewport: their eye is off in the Outliner, and Alt+H shows them again. They still render |
| Max Tex Size | Largest mip imported: 512, 1024, 2048 or 4096 px |

Each level becomes a collection, with one child collection per sub-level and a `<level>_Lights` collection. Lights keep the game's **lighting channels**: a UE3 light only lights meshes that share a channel with it, and most lights in a level are character lights (channel `CompositeDynamic` only) that never touch the walls. Each light is light-linked away from the level meshes it doesn't light in the game, through `<level>_LightLink` collections (not linked to the scene; lights with the same channels share one). A light's channels are in its `me3_lighting_channels` custom property. Identical meshes share one mesh datablock across instances (skeletal props share their armature too).

Some instances have their own per-vertex data: painted vertex colours, and vertex light-maps. Those instances still use the shared mesh. Each import keeps the per-instance values in hidden point-only `<level>_VertexData_*` objects, and an **ME3 Color**, **ME3 me3_lightmap** or **ME3 me3_lightmap_dir** Geometry Nodes modifier on the instance adds them to its mesh as a colour attribute. Applying the modifier gives the object its own mesh with the colours baked in. Painted colours whose vertex count doesn't match the mesh are ignored, as in the game.

Later imports into the same `.blend`, including after saving and reopening it, reuse the textures, materials and static meshes earlier imports built, so importing more sub-levels or a second character doesn't add `.001` copies. Each one carries an `me3_key` custom property that records the asset and the texture settings it was built with; importing with a different **Max Tex Size**, or with materials off, builds separate copies. The key also records the version of the material graphs, so after an importer update that improves materials, a new import builds new materials and meshes instead of reusing the old ones.

#### Baked lighting

Most of a level's in-game lighting is baked into light-maps; the lights themselves mostly light characters. With **Light-Maps** on:

- Each light-mapped mesh gets a variant of its material (`<material>_LM`) that adds *base colour × light-map* as emission to the material's BSDF, the way the game multiplies a light-map into the diffuse colour.
- Lights baked into those light-maps are also light-linked away from the light-mapped meshes (marked `me3_baked`), so they still light characters and other unbaked objects without lighting the level twice.
- One shared node group, **ME3 Baked Light**, holds a *Strength* value that scales every light-map in the file at once. Its emission is left out of diffuse bounces (*No Diffuse Bounce*), because the light-maps already hold the bounced light; in Cycles it would otherwise light the level a second time.

ME3 has seven light-map types. Texture light-maps are read from atlases in the shader; each instance's place in the atlas is stored in object custom properties (`me3_lm_uv_scale`, `me3_lm_uv_bias`, `me3_lm_scale0`...). Vertex light-maps reach each instance as the `me3_lightmap` and `me3_lightmap_dir` attributes (see above), so the instances still share their mesh.

The light-maps are shaded the way the game's shaders do it, so the material's normal map shapes the baked light, and light-maps that store a light direction light only the surfaces that face it. The game also adds a specular highlight from the light-map; the import leaves that out.

#### Getting the in-game look

The game lights a level almost entirely with its light-maps. Its lights mostly light characters, through lighting channels the importer keeps. To see a level the way the game shows it:

1. **Import with Light-Maps on.** In the sidebar, tick **Light-Maps** (it needs **Materials & Textures**) and import as usual. Leave **Lights** on: the few lights that light the level in the game (movable and toggleable ones) still do, and character lights stay linked away from the level.
2. **Remove the world light.** In **Properties > World > Surface**, set **Strength** to 0 (or the colour to black). Blender's default grey world adds ambient light to every surface; in the game the light-maps already hold the sky light.
3. **Use the Standard view transform.** In **Properties > Render > Color Management**, set **View Transform** to **Standard**. AgX and Filmic compress bright values, so light-maps look flat and grey with them.
4. **Look in Rendered shading with EEVEE.** Press Z > Rendered in the viewport (**Render Engine: EEVEE**). Material Preview uses its own studio lighting, not the scene's, so it can't show the in-game look.
5. **Show the volumetrics if you want them.** With **Hide Volumetrics** on (the default), light shafts, glow shells and fog sheets are hidden in the viewport but still render. Select them in the Outliner and press Alt+H, or import with the option off, to see them in the viewport too.

Then adjust to taste:

- **Overall brightness:** the *Strength* value inside the **ME3 Baked Light** node group (open any `_LM` material and Tab into the group) scales every light-map in the file at once.
- **Cycles** shows the same look: the light-map emission is kept out of diffuse bounces, so it doesn't light the level a second time. Keep the world at 0 there too.
- **EEVEE warnings:** levels with hundreds of shadow-casting lights print *Shadow buffer full* in the console. It only affects the shadows of characters and other objects the lights still reach; light-mapped surfaces carry their shadows in the light-maps.
- **Characters** imported into the level (Ignore Characters off) are lit by the level's lights, as in the game. Imported on their own, they have no lights: add a sun or an HDRI world.

### 2. File → Import menu

| Menu entry | Operator | What it imports |
| --- | --- | --- |
| Mass Effect Level (.pcc) | `import_scene.me3_level` | Same as the sidebar level import, but for a `.pcc` you pick on disk |
| Mass Effect Models (.pcc) | `import_scene.me3_models` | Every `StaticMesh` and/or `SkeletalMesh` in the package, into a `<package>_Models` collection |
| Mass Effect Animations (.pcc) | `import_scene.me3_animset` | Every `AnimSequence` in the package's AnimSets, as Actions on the **active armature** |
| Mass Effect Cutscene (.pcc) | `import_scene.me3_cutscene` | A Matinee cutscene's cameras, camera cuts, characters, props, light rigs, moved actors, emitters, keyed materials and lights (see below) |
| Mass Effect Conversation (.pcc) | `import_scene.me3_conversation` | A stage conversation's lines from a level package, with the stage's cameras and the performers on their marks (see below) |

Each entry reads the picked file with the game install it lies in (base game, DLC and texture caches of that game), so a Legendary Edition Mass Effect 1 package imports correctly while the sidebar is set to another game. A `.pcc` outside any install is read with the configured game directory when it holds that file's game.

**Models options:** *StaticMeshes*, *SkeletalMeshes*, *Link Character Parts to Body Armature* (binds head, hair and headgear to the body rig via `ParentAnimComponent`), *Sockets* (adds each SkeletalMesh socket, the points the game attaches weapons, props and effects to, as an empty parented to its bone; on by default), *Hide Effect Meshes*, *Materials & Textures*, *Max Texture Size*, *Name Filter* (case-insensitive substring).

> Character packages (`BioH_*`) also hold VFX meshes for powers (shockwaves, biotic spheres and similar) that would sit at the world origin on top of the character. With **Hide Effect Meshes** on (the default), a package's StaticMeshes go into a `<package>_EffectMeshes` collection that is excluded from the view layer whenever the package also contains SkeletalMeshes. Tick the collection's checkbox in the Outliner to show them.

**Animations options:** *Sequence Filter*, *Max Sequences* (0 = all), *Apply Rate Scale* (play each sequence at its in-game speed), *Fit Scene Frame Range*, *Push to NLA Tracks* (each Action also goes on its own muted NLA track, so a batch can be browsed and blended in the NLA editor). Select the armature, or any mesh bound to it, before running the import. Each sequence becomes its own Action named `<AnimSet>.<Sequence>`, with its own frame range and a fake user so it is kept when you save. The last one imported is left active. Switch between them in the Action Editor.

> ME3 animations are sampled at 30 fps. They are resampled to the scene's frame rate, which the import never changes. Set the scene to 30 fps first if you want one key per game frame.

**Cutscene options:** *Cutscene* (name or part of it; leave empty when the package has a single cutscene with cameras), *Fit Scene Frame Range*, *Camera Cuts as Markers*, *Depth of Field*, *Characters*, *Props*, *Player* (*Male*, *Female* or *None*: which Shepard stand-in to add), *Shepard's Face From Save*, *Moved Actors*, *Emitters*, *Hide the Level's Copies*, *Light Rigs*, *Keyed Materials*, *Keyed Lights*, *Materials & Textures*, *Max Texture Size*. Pick the cutscene's `BioD_*` package, for example `BioD_ProEar_140Invasion` (the Earth trial). The System Console lists the package's cutscenes with their length, cameras and cuts, and the sidebar's **Cutscenes** panel lists them to pick from (see 4 below). When a package has several, type one of those names; two that would share a name get the name of the sequence that holds them in front (`Main_Sequence.Prefabs.AlliDropShip_Full_Seq.InterpData_0`). A prefab's own sequences are not listed: the game plays the level's copy of them (`AlliDropShip_Full_Seq`, the weapon bench's `WeaponBench_Seq.InterpData_4`). The import adds a collection named after the cutscene (`ANIMCUTSCENE_proear_trial_reapers`) with one camera per camera the cutscene cuts to:

- Each camera is keyed on every scene frame and its focal length follows the cutscene's field of view (sensor fit *Horizontal*, as in the game). Cinematics made in an animation package (the Earth trial) move the camera with camera sequences on a boom; cutscenes made in the game's editor key the camera in Matinee, in world space (`BioD_ProEar_440Escape`, the Normandy's arrival), relative to the camera's own starting place (`BioD_Cat002_100Intro`, the shuttle landing) or relative to an anchor point (`BioD_ProEar_210Child`). Both kinds are imported; a Matinee camera records how it is keyed in its `me3_move_frame` property and, when relative, the actor in `me3_relative_to`. A camera that aims itself at another group (Matinee's *look at*) follows that group.
- **Depth of Field** (on by default): the cutscene's depth-of-field keys (focus distance, blur, and how long each change takes to blend in) are keyed on every camera's *Depth of Field* settings: focus distance, f-stop and the on / off switch. The game's blur is not a camera lens, so the f-stop is chosen to give about the game's background blur without smearing what stands nearer than the focus; expect the in-focus band to be narrower than in the game. EEVEE and Cycles show it in camera view and renders.
- A cut back to the gameplay camera (to the player, or to the director's own group) gets no marker, so the previous camera stays live. Cameras placed relative to the player, or to an actor the cutscene is only given while the game runs (the shuttle prefab's interior camera, in a test sequence the game starts only from its debug console), are left out; the console lists them with the reason.
- Each director cut becomes a timeline marker bound to the camera that goes live, so playback and renders switch cameras with the edit. The first camera becomes the scene camera.
- Each character and skeletal prop the cutscene animates goes into a `<cutscene>_Actors` child collection: an armature named after its Matinee group (`HMM_Anderson`, `Trial_Debris2`), with the body and its head, hair and headgear on it. Each animation key is an NLA strip on a track named after the cutscene, at the key's time, with its play rate, start/end trims, looping and reverse. A strip holds its last pose until the next one starts.
- The armature object is keyed with the actor's Matinee movement and scale. Cutscenes hide actors by sinking them under the floor or scaling them to nearly nothing, and bring them in the same way; for example, the stunt actors start at 0.0002 scale.
- **Moved Actors** (on by default): actors the cutscene moves, shows or hides without animating them are imported too. Skeletal ones (the Normandy flying in over Earth) join `<cutscene>_Actors`; static meshes (rockets, a fighter flying past, a ledge) go into a `<cutscene>_Effects` collection, named after their Matinee group and keyed with its movement. A character the cutscene moves while it only plays gestures comes in here (Anderson in the Normandy's arrival). *Characters* and *Props* still decide which skeletal actors come in.
- **Starting Poses** (on by default): each character the cutscene's gesture tracks drive takes their starting pose (seated, arms crossed, holding a rifle), held on an NLA track *Starting pose*. Characters that only gesture come in for it, where the level puts them, and the player's stand-in where the cutscene moves it.
- **Gestures** (on by default): the gestures and pose changes the gesture tracks key play over the starting pose, on NLA tracks *Gestures* and *Poses*. Each strip's influence is the gesture's weight, keyed with its fades, so a half-weight hand wave blends half over the pose. When the game has two gesture tracks for a character (the player with a pistol or a rifle), the first plays. A character with gestures but no starting pose gestures over its reference pose; one with neither stands in it (`me3_reference_pose`). The console lists the gesture tracks whose actor the game spawns while it runs.
- The cutscene's show / hide keys become keys on the object's visibility (the eye and the render toggle in the outliner): in the Earth trial the in-game desk disappears at 14.9 s, when the cinematic desk takes over, and a ledge appears for the last shots.
- **Emitters** (on by default): each emitter and lens flare the cutscene moves or switches becomes an empty in `<cutscene>_Effects`, named after its group, with the particle system it plays in `me3_effect` (`Explosive_Warp_Imp`, `Nor_Engines`). Particles themselves are not imported. The empty's `me3_emitter_on` property (1 or 0) steps with the cutscene's on / off keys, and the empty is hidden in the viewport while off, so scrubbing the timeline shows what fires when. A one-shot effect (an explosion) shows as on for half a second from each trigger. Hang your own particle system or mesh on the empty and drive it from that property.
- Actors attached to one the cutscene moves come along, parented to it (to its bone, when they name one): the Normandy's four engine flames and flares, a rocket's smoke trail.
- Cutscenes find many actors by tag, in any level of the map, so the import looks through the map's other `BioA_*` / `BioD_*` packages too (the Earth trial's in-game desk is in `BioA_ProEar_200`). Actors the game spawns while it runs (the husks and shuttles in the Normandy's arrival) are in no package; the console lists them. Squad mates stand in with their henchman package's pawn (`BioH_Liara_00`), or in the first game with their pawn type's appearance (`BIOG_Asari_Hench_C`: body, head and hair, in their default outfit and without helmets).
- **Hide the Level's Copies** (on by default): when a level import already made an object for an actor the cutscene builds, that object is hidden (viewport and render, tagged `me3_hidden_by_cutscene`), so the moving actor isn't doubled by the one standing in the level.
- **Light Rigs** (on by default): the game lights each cutscene character with its own rig, changed from shot to shot. Each lit character gets a `<name>.LightRig` empty that follows its chest, in a `<cutscene>_LightRigs` collection, with up to three sun lamps under it: `<name>.Key`, `<name>.Fill` and `<name>.Rim`. The lamps light only that character, and only the character shadows them (the key lamp alone casts a shadow), so the room's walls and ceiling don't block them. Their direction, colour and strength step at each of the cutscene's lighting keys. For the Earth trial that is 18 lamps on six characters over 47 keys: a warm key from above with a cooler fill, then an orange rim from the fires once the Reaper attacks.
- A rig replaces the level's light on its character in the game. Level lights already in the scene therefore stop lighting the rig-lit characters (light linking), so **import the level before the cutscene**. Characters without a lighting track (the guard in the Earth trial) and props stay lit by the level.
- **Keyed Materials** (on by default): cutscenes change material parameters while they play: a panel's glow when a power switch is thrown, a barrier's colour, a club's flickering lights. The material builder gives each parameter it uses a node named `ME3 Param <parameter>` (an RGB node for a colour, a Value node for a number). The import keys that node on every material in the scene built from the instance the cutscene changes, light-map variants included, in a layered Action named after the cutscene. A parameter the graph doesn't use still gets a node, labelled *(keyed, not wired)*, so its keys are there to wire by hand. The material gets `me3_keyed_by_cutscene`.
- **Keyed Lights** (on by default): the level's lights that the cutscene brightens, dims, recolours or switches follow its keys: *Power* from the light's brightness (as the level import converts it), *Color* from its light colour, and visibility from its on / off keys. The lights must already be in the scene, so **import the level, and the package that holds the lights, before the cutscene** (the Kro power switch's lights are in `BioD_Kro001_605FourthPaths`). Keyed lights get `me3_keyed_by_cutscene`. The console lists the lights and materials it could not find.
- Shepard is chosen by the game at run time, so the player group gets a stand-in in the casual outfit. *Player* picks the male (`HMM_PC_`) or female (`HMF_PC_`) group. By default the stand-in has the default Shepard's own head (and, for the female Shepard, her red hair). To use your own Shepard, set *Shepard's Face From Save* to one of your saves (`.pcsav`): the stand-in then gets the character creator's head shaped like your Shepard, with your skin, eyes, hair and make-up colours. The save's Shepard must be the one *Player* picks; if not, or if the save has a default-face Shepard, the console says so and the default head stays. The save reader has only been tested on saves built for the tests, not on real saves yet.
- Most human and alien NPCs have a customised face too (a morph head, applied by the game while it runs). The import applies it to their heads, along with its hair when the level gives them none: the judges and the guard in the Earth trial have their own faces instead of the base head.
- When two groups drive the same actor (plot variants such as `AndersonPt2ASH` / `AndersonPt2Kai`, which depend on who survived Virmire), the first one is imported and the console lists the other.
- Time 0 of the cutscene is frame 0; the scene frame rate is never changed. Set the scene to 30 fps for one key per game frame.

Cameras and actors are in the level's own coordinates, so they line up with the level imported with the sidebar: for the Earth trial, import `BioA_ProEar_200` and `BioA_ProEar_210` (and `BioD_ProEar_130Trial` for the room's props). The split of a rig into key and fill light is rebuilt from the rig's data, not read from the game's code, and the rig's faint ambient rest is left out (see [file formats](docs/file-formats.md) 3.8), so expect the look to be close, not exact. Not imported yet: facial animation (FaceFX); actors the game spawns at runtime (the shuttles and husks in the Normandy's arrival), so some shots still frame empty sky; the particles of emitters; material parameters of instances the game hands the cutscene at runtime (the Geth Consensus), and lights' moves, fog, bloom and other post-process tracks; sound and subtitles. Moved actors far from any level light (the Normandy in the sky) render dark: the game lights them with a light environment that isn't rebuilt for them. The import reports how many cameras it left out.

**Conversation options:** the cutscene options above (*Starting Poses* and *Gestures* among them), plus *Conversation*, *Line*, *Play Through* and *Performers*. Pick the **level** package that starts the conversation, for example `BioA_Cat002_050Shuttle` (the shuttle in the third game) or `BioD_Nor_141aJacob` (Jacob on the second game's Normandy); the lines themselves are read from its `_LOC_INT` package. The System Console lists the level's conversations with their stage. *Conversation* takes a conversation's name (`cat002_shuttle_ride_m_dlg`) or part of it; leave it empty when the level has a single conversation on a stage. *Line* takes a node of the tree, `E0` for entry 0 or `R3` for reply 3; leave it empty for the first line. *Play Through* imports the conversation's default path instead (each line's first choice, until the tree ends or comes back to a line), back to back on the timeline.

- Each line is a small cutscene and imports like one, into a collection named `<conversation>.<line>` (`cat002_shuttle_ride_m_dlg.R0`). Lines play on the conversation's stage, so **import the level first** to see the room.
- A line picks its shots in two ways: it cuts to the stage's own cameras, which become cameras named `<stage>_<camera>` (`BioStage_104_cam1_2_2`) with the stage's field of view, near plane and focus, or to cameras it keys itself, which import as a cutscene's do. The markers cut between both. A camera the line names but the stage lacks is listed in the console.
- **Performers** (on by default): the characters the conversation puts on the stage's marks (`Node1`, `Node2` …), the player included, stand on their mark facing the way it does, unless the line moves them itself. Squad mates are handed to the conversation while the game runs; they come from their henchman package (`BioH_Liara_00` for Liara; in the first game, their appearance in `BIOG_Asari_Hench_C`), in its default outfit, and the console lists them. Cutscenes find their squad mates the same way. In the first game, whose lines name their characters only on their gesture tracks, the player stands on `Node1`, the owner on `Node2`, the other speakers on `Node3` and `Node4`, and up to two squad mates behind the player (the party isn't known: the first two the line names).
- A line's gesture tracks play as a cutscene's do (*Starting Poses*, *Gestures*), on the characters the line moves and those on their marks.
- With *Play Through*, the lines go under one collection named after the conversation, each starting where the last one ended. Each line's cameras, actors and effects show only during its own frames; the stage cameras are shared.

### 3. Pick animations (Mass Explorer sidebar tab → Animations)

To choose individual sequences instead of importing a whole package:

1. Open the **Animations** sub-panel and set **Package** to a `.pcc` file, or type a package name from the scanned install (for example `BioH_Liara_00`, including DLC packages).
2. Click **List Sequences**. Every sequence in the package's AnimSets is listed with its frame count, in-game speed (when `RateScale` ≠ 1) and AnimSet.
3. Type in the search field to narrow the list. **All**, **None** and **Invert** act only on the sequences shown.
4. Select the target armature (or a mesh bound to it), then click **Import N Sequence(s)**. The options match the File → Import entry.

### 4. Pick a cutscene (Mass Explorer sidebar tab → Cutscenes)

1. Import the level the cutscene plays in first (see 2 above for why).
2. Open the **Cutscenes** sub-panel and set **Package** to a `.pcc` file, or type a package name from the scanned install (for example `BioD_ProEar_140Invasion` or `BioD_Cat002_100Intro`).
3. Click **List Cutscenes**. Each cutscene is listed with its length, cameras and cuts. Many packages also hold Matinee sequences without a camera (the mortar hits and action stations in `BioD_Cat002_100Intro`, Anderson's moves in `BioD_ProEar_400`); the camera button next to the search field hides them, and is on by default. Type in the search field to narrow the list.
4. Pick one and click **Import Cutscene**. A dialog shows the options of the File → Import entry; **Import** brings that cutscene in.

### 5. Pick a conversation (Mass Explorer sidebar tab → Conversations)

1. Import the level first.
2. Open the **Conversations** sub-panel, set **Package** to the level package that starts the conversations (for example `BioA_Cat002_050Shuttle`) and click **List Conversations**. Each conversation is listed with its stage and its line count; conversations without a stage (barks, ambient chatter) are greyed out and hidden by the stage button next to the search field.
3. Pick one: its lines are listed below with their speaker and length, those off the default path dimmed.
4. Click **Import Line** for the picked line, or **Play Through** for the default path. A dialog shows the options of the File → Import entry.

### Typical character workflow

1. **File → Import → Mass Effect Models**, pick e.g. `BIOGame\CookedPCConsole\BioH_Liara_00.pcc`.
2. Select the resulting `*_Armature`.
3. **File → Import → Mass Effect Animations**, pick the same `.pcc` (or any package with compatible AnimSets). Or use the sidebar's **Animations** panel to pick sequences one by one.

## Conventions

- **Units and axes:** UE3 is left-handed, Z-up, centimetres. Imports are converted to Blender's right-handed, Z-up metres by mirroring Y and scaling by 0.01.
- **Normals:** Custom split normals come from the game's packed tangent-space normals. Normal maps are converted from DirectX to OpenGL convention (green channel flipped).
- **Materials:** A few ME3 master materials have hand-built node graphs (`ME3_OPAQUE_MM`, `Placeable_MM`, the `LD_Hardsurfaces_MM` family, Thessia's `FrameWindow_Mat`, translucent water, Thessia's reflective water (`Water_Cheap`, translated from the game's compiled shader, its cube map read as an environment image), the smoke-plume cards (`Smoke_Card_static`/`Smoke_Card_new`, translated from the game's compiled shader), `MultiPlayer_MASTER_MAT`, the armour and clothing tint masters (`TNT_ARM_MASTER_MAT`, `TNT_MASTER_MAT`, translated from the game's compiled shaders in all three games; their tint colours are `ME3 Param` nodes you can change to recolour an outfit), `VertexBlend_Surface2Ice_MM`, snow-pile, fog-sheet and volumetric glow materials; for the first two games `Opaque_MM`, which the third game's Normandy shares, and the first game's prop and console masters `APL__MASTER__Mat` / `APL__Interactive__Mat`, armour (`HMM_ARM_MASTER_MAT`), helmets (`HMM_HGR_MASTER_MAT`), breathers, clothes (`HMM_CTH_MASTER_MAT`), krogan and turian armour, the geth, combat drones, geth drones, rachni workers and soldiers, caps and their badges (`HMN_HAT_MASTER_MAT`, `HMM_HAT_Cap_Decal_MASTER_MAT`, both also in the second game), crates, cargo containers (also in the second game), ore deposits, the world-interaction marker (`WI_Mat`), hologram cards (`Blank`), elevator consoles, containment cells, the VI holograms and their eyes, translated from the Legendary Edition's compiled shaders; of these, the armour, breathers, geth, geth drones and elevator consoles also in the second game, and the VI holograms and eyes in the Legendary Edition's three games, where those games compile them to the same shaders; and in all three games the krogan, turian and salarian heads and eyes, translated from each game's compiled shaders, the 2012 game's included). Character hair, eyelashes, eyes and helmet visors get their own graphs, and so do the morph-head faces and scalps, whose grey maps take the character's skin tone, freckles and hair colour (hair and heads translated from the game's compiled shaders). Head masters get a light subsurface term from their skin transmission colour. Materials with no textures and no parameters left (screens, light panels) become dark gloss or white emission. Masked materials clip only when their master wires an opacity mask. Masked materials whose diffuse has no alpha (foliage, decals) cut out with the channel of their separate mask texture that the master records. Everything else falls back to a generic diffuse/normal/specular/emissive Principled BSDF guessed from parameter and texture names; when no texture is named as the colour, the first one that isn't a normal map or a distortion (UV-warp) texture is used. A texture stored in a normal-map format is always treated as a normal map, whatever its name says. Material instances the first two games create on an actor have no name of their own; they are named after their parent material and the actor (`HMM_ARM_MEDa_MAT_1a.BioPawn_1`). Each material records its master material in the `me3_master` custom property. Cooked materials keep their parameters but not their node graphs, so these are approximations, not exact matches with the game. Textures use Blender's *Channel Packed* alpha mode, because ME3 stores masks rather than transparency in most alpha channels, and follow each texture's wrap/clamp setting. Unlit materials show only their emission, so neither lamps nor light-maps brighten them.
- **Original data:** Armatures store the UE3 reference skeleton in the custom properties `me3_bone_names` and `me3_ref_bones_json`. Animation import uses these for retargeting.

## Limitations

- Only LOD0 is imported for static and skeletal meshes.
- Collision, kismet/sequence logic, particle systems, run-time decals (impacts) and post-process volumes are not imported. Placed decals are (see **Decals**), but only on the surfaces the game cooked them onto: a decal with no cooked surfaces (on terrain, BSP or a moved mesh) is left out. Terrain is (see **Terrain**) with its foliage (see **Foliage**: terrain foliage is drawn anew, not the game's exact pattern), but its baked lighting and most of its layers' own material graphs are not.
- Ambient poses (see **Ambient Poses**) cover Mass Effect 3's characters, Mass Effect 2's lite pawns, the characters the looping Matinee vignettes of the three games put to work, and the meshes the three games pose with an animation node. Characters at action stations (most of Mass Effect 1's and Mass Effect 2's `BioPawn`s) stay in their reference pose. A vignette that walks its actor along a path loops in place where the path starts. The heads of Mass Effect 3's crowd actors (`SFXSkeletalMeshActor`) are missing: the game picks them at run time.
- Morph targets are not imported as shape keys. Morph heads (`BioMorphFace`) are applied to the head mesh itself, so a face can't be blended back to the base head.
- The original 2007 and 2010 PC releases of Mass Effect 1 and 2 are not read, only their Legendary Edition versions. Legendary Edition needs Windows, for the game's Oodle DLL.
- Gestures, in cutscenes and conversations, follow the data's timing and weights, but the game's own blending is native code: a walking gesture steps the character away and back again, and new poses are held rather than looped. The second game's generic standing idle (`HMM_DL_StandingDefault` `DL_Idle`) is found only where a level cooks it in.
- Conversations: lip sync, voice and subtitles are not imported. The stage cameras' stored height, pitch and yaw adjustments are applied; the game's automatic height adjustment is not. In the first game, who stands on `Node3` and `Node4` is inferred from the speaker list, and squad mates the line doesn't name are not built. Depth of field on stage cameras looks softer than in the game (see *Depth of Field* above). In the second game the speakers are listed by number.
- Cutscenes were built and checked against Mass Effect 3. In the first two games they import their cameras and the actors placed in the level, but more of their characters are handed to the cutscene while the game runs, and those are missing.
- Light intensities are rough conversions; expect to re-balance lighting. Each light keeps its UE3 `me3_brightness`, `me3_radius` and `me3_falloff_exponent` as custom properties. Lights end at their UE3 radius in EEVEE (*Custom Distance*). Cycles ignores that setting. For the in-game look, use **Light-Maps** instead of re-balancing (see [Getting the in-game look](#getting-the-in-game-look)).
- Light-maps add no specular highlight, and their overall brightness hasn't been checked against the game (see [ROADMAP.md](docs/ROADMAP.md), N7).
- **Large levels are big scenes.** A whole hub with all sub-levels (for example `BioP_Nor`: 111 sub-levels, 12k instances, ~600 materials) imports in about 8 seconds and 1.6 GB of RAM with default options, or 15 seconds and 2.3 GB with characters (Blender 5.2, 1024 px textures). Progress is shown in the status bar and the console. Textures are decoded only when first displayed, so switching to Material Preview or Rendered shading is where the remaining cost lands: Blender then compiles every material and uploads every texture. For big maps, inspect in Solid shading first, or import individual `BioA_*` sub-levels.
- Items that fail to import (a mesh, texture, material, actor or animation) are skipped so the rest of the import can finish. The import then shows a warning with the number of failures, and lists each one in the console (**Window → Toggle System Console**). Level imports also print one progress line per sub-level there.

## Testing

`tests/unit` needs neither Blender nor the game. It runs on every push (GitHub Actions):

```powershell
python -m pip install numpy pytest
python -m pytest tests/unit
```

The other scripts run against a real game install:

```powershell
# Parser tests (plain Python 3.11+ with NumPy, no Blender needed)
python tests\test_me3_parsers.py

# End-to-end import tests inside Blender
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" -b --factory-startup --python tests\test_blender_import.py
# Cutscene import: cameras, characters, props, light rigs and effects (BioD_ProEar_140Invasion), the sidebar's cutscene list, then Matinee-keyed cameras, moved actors, and keyed materials and lights (Kro)
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" -b --factory-startup --python tests\test_blender_cutscene.py
```

These scripts read the game location from the `ME3_ROOT` environment variable (the folder that contains `BIOGame`) and skip when it is unset. The Blender scripts save and reload a `.blend` in `ME3_TEST_OUT`, or in the system temp folder when that is unset.

```powershell
$env:ME3_ROOT = "D:\Games\Mass Effect 3"
```

Two more scripts run the same checks on each game of a Legendary Edition install, named by `LE_ROOT`:

```powershell
$env:LE_ROOT = "D:\Games\Mass Effect Legendary Edition"

# Parsers: packages, textures, meshes, materials, animations, levels and cutscenes of all three games
python tests\test_legendary_parsers.py

# In Blender: scan, level import with light-maps, BC5/BC7 textures, models, animations, a cutscene per game, stage cameras and a conversation per game
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" -b --factory-startup --python tests\test_blender_legendary.py
```

## Building the extension zip

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" --command extension build --source-dir . --output-dir dist
```

`blender_manifest.toml` excludes `tests/`, `docs/`, `tools/`, `dist/` and dot-files from the package; `material_graphs/` is included.

## Project layout

| Path | Purpose |
| --- | --- |
| `__init__.py` | Extension entry point: preferences, File → Import menu entries, registration |
| `me3_io/` | Blender-independent readers: game profiles (`game.py`), `.pcc` packages, `.sfar` DLC archives, `.tfc` texture caches, UE3 properties, meshes, textures, materials, animations, levels, light-maps |
| `blender_import/` | Scene construction: coordinate conversion, mesh/armature, material, animation, level and baked-lighting builders |
| `ui/` | Operators and the Mass Explorer sidebar panel |
| `tools/` | `convert_graph_archives.py`: repacks LegendaryExplorer's material graph archives (not part of the extension zip) |
| `material_graphs/` | LegendaryExplorer's material graph archives, repacked (`LE<n>.graphs.xz`; see *License*) |
| `tests/` | `unit/`: game-free pytest suite. Parser and Blender integration scripts (need a game install) |
| `docs/` | File-format notes and importer architecture |

More detail: [docs/README.md](docs/README.md) · [File formats](docs/file-formats.md) · [Importer architecture](docs/importer-architecture.md)

## License

GPL-3.0-or-later (see `blender_manifest.toml`).

**Material graphs.** The files in `material_graphs/` are repacked from LegendaryExplorer's material graph archives (`LegendaryExplorerCore/Embedded/LE{1,2,3}MaterialGraphArchive.zip`), by [ME3Tweaks](https://github.com/ME3Tweaks) and the [LegendaryExplorer contributors](https://github.com/ME3Tweaks/LegendaryExplorer/graphs/contributors), distributed under the GNU General Public License v3.0. The reader in `me3_io/material_graph.py` is a port of LegendaryExplorer's `MaterialGraphArchive`, `MaterialGraphColumns`, `MaterialGraphPayload` and `MaterialGraphPropertyCodec` (`LegendaryExplorerCore/Shaders/`), under the same licence. Thanks to the LegendaryExplorer team for recovering the authored graphs.

Mass Effect is a trademark of Electronic Arts Inc. This project is not affiliated with or endorsed by EA or BioWare. It contains no game assets (meshes, textures, sounds or animations); the only game-derived data is the material node graphs described above, as LegendaryExplorer publishes them. You need your own legally obtained copy of the game.
