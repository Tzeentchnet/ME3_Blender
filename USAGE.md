# Mass Explorer: Usage guide

This guide covers each import in detail. For an overview, requirements and installation, see the [README](README.md).

- [Setup](#setup)
  - [The sidebar at a glance](#the-sidebar-at-a-glance)
  - [Games](#games)
  - [Preferences](#preferences)
- [Importing levels](#importing-levels)
  - [Level options](#level-options)
  - [What a level import builds](#what-a-level-import-builds)
  - [Baked lighting](#baked-lighting)
  - [Getting the in-game look](#getting-the-in-game-look)
- [Browsing assets](#browsing-assets)
  - [Categories](#categories)
  - [Asset import options](#asset-import-options)
  - [The asset index](#the-asset-index)
- [File → Import menu](#file--import-menu)
  - [Models](#models)
  - [Animations](#animations)
  - [Cutscenes](#cutscenes)
  - [Conversations](#conversations)
- [Cutscenes, conversations and animations in the sidebar](#cutscenes-conversations-and-animations-in-the-sidebar)
- [Typical character workflow](#typical-character-workflow)
- [Conventions](#conventions)
- [Limitations](#limitations)

---

## Setup

Point the add-on at your game folder: the Mass Effect 3 folder (the one containing `BIOGame`), or the `Mass Effect Legendary Edition` folder (the one containing `Game`):

- **3D Viewport → Sidebar (N) → Mass Explorer tab → Folder** (under the game, folded away once the game is scanned), or
- **Edit → Preferences → Add-ons → Mass Explorer → Game Installation Path**

The sidebar's **Folder** belongs to the scene and takes priority over the preference. Leave it empty to use the preference. If neither is set, the add-on looks in the standard Steam, Origin and EA App install folders under `C:\Program Files` and `C:\Program Files (x86)`: first for Mass Effect 3, then for the Legendary Edition.

`…\Mass Effect 3`, `…\Mass Effect 3\BIOGame`, `…\Mass Effect Legendary Edition`, and one game's folder inside it (`…\Game\ME1`) all work as the root.

**Oodle (Legendary Edition).** Legendary Edition packages and textures are compressed with Oodle. The add-on doesn't include a decompressor. Instead it loads the `oo2core_8_win64.dll` that ships with the game, from `Game\ME1\Binaries\Win64` (or `ME2`, `ME3`) in the install, so you don't need to copy anything. To use a copy elsewhere, set the `OODLE_DLL` environment variable to its path. The 2012 Mass Effect 3 uses zlib and needs no DLL.

**DLC.** The 2012 game's DLC is read straight from each DLC's `Default.sfar` archive. Legendary Edition DLC is already unpacked in the install and is read from its folders.

### The sidebar at a glance

<table>
<tr>
<td width="420" valign="top"><img src="docs/ui/sidebar.png" width="400" alt="The Mass Explorer sidebar after a scan, with its parts numbered 1 to 10"></td>
<td valign="top">

1. **Preferences:** the gear opens the add-on's settings (see [Preferences](#preferences)).
2. **Game:** which game to list. The arrow beside it folds the folder and scan rows away.
3. **Folder:** your game folder.
4. **Scan Again:** reads *Scan Game Installation* until the game has been scanned. The row below counts the assets found; its button reads the [asset index](#the-asset-index) again.
5. **What to browse:** *Levels*, *Everything*, or one category of assets.
6. **Search:** the globe next to it is **Maps Only**.
7. **The list:** maps by their in-game names, with the developers' code dimmed.
8. **Import:** brings in what is picked in the list.
9. **Sub-Levels** and **What to Import:** options of the level import, folded.
10. **Animations**, **Cutscenes** and **Conversations** (see [their section](#cutscenes-conversations-and-animations-in-the-sidebar)).

</td>
</tr>
</table>

### Games

A Legendary Edition folder holds three games. The drop-down at the top of the sidebar picks the one it lists and imports from:

| Game | Reads |
| --- | --- |
| Auto | The game in the folder. For a Legendary Edition folder, Mass Effect 3 |
| Mass Effect 1 | Legendary Edition, `Game\ME1` |
| Mass Effect 2 | Legendary Edition, `Game\ME2` |
| Mass Effect 3 | The 2012 release, or Legendary Edition `Game\ME3` |

Changing the game lists the other one at once when it was scanned before or its [asset index](#the-asset-index) comes with the add-on. Otherwise click **Scan Game Installation**. The **File → Import** entries ignore this setting: a `.pcc` picked inside an install is read with that game's files.

The games name their levels differently, and the level list follows the game:

| | Persistent level | Art sub-levels | Design sub-levels | Not listed |
| --- | --- | --- | --- | --- |
| Mass Effect 1 | `BIOA_NOR00` (listed as *Map*) | `…_ART`, `…_LAY` | `…_DSG`, `…_DS1`, `…_DS2`, `…_PLC`, `…_CIN` | `…_SND`, `…_QAP`, `…_LOC_…` |
| Mass Effect 2 and 3 | `BioP_*` | `BioA_*` | `BioD_*` | `BioS_*`, `BioSnd_*`, `…_LOC_…` |

What to expect from each game:

- **Mass Effect 1:** most lights are in the design sub-levels, so keep **Design Levels** on to get them. Terrain imports as one mesh per `Terrain` actor, with its layers' own materials blended (see **Terrain** below).
- **Mass Effect 2:** most levels are lit by lights with baked shadows and have few light-maps, so **Light-Maps** adds little.
- **Mass Effect 3 (Legendary Edition):** imports like the 2012 release, with the remastered textures.
- The hand-built material graphs were written for Mass Effect 3's master materials. The first two games use other masters, so more of their materials fall back to the generic graph (see [Materials](docs/materials.md)).
- What the first two games still lack is listed in the [roadmap](docs/ROADMAP.md), section 3.

### Preferences

The sidebar holds what changes from one import to the next. How things are built is set once, in the add-on's preferences: click the **gear** in the panel's header, or open **Edit → Preferences → Add-ons → Mass Explorer**. They apply to every file and session.

| Section | Settings |
| --- | --- |
| Levels | Level Textures (size), Cinematic Stages, Characters Play Their Idles, Actors Hidden at Level Start, Full-Detail Terrain, Name Objects After Their Mesh, and what to hide in the viewport (volumetrics, lights). See [Level options](#level-options) |
| Characters, Weapons and Props | Texture size, where assets are placed, sockets, splitting into parts. See [Asset import options](#asset-import-options) |
| Animations | Preview on click, rate scale, frame range, NLA tracks. See [Animations](#animations) |

<p><img src="docs/ui/preferences.png" width="720" alt="The add-on's preferences: the game installation path, then the settings for levels, for characters, weapons and props, and for animations"></p>

Up to version 1.4.0 the sidebar held these, saved with each scene. Those saved values are ignored now. The **File → Import** dialogs still have options of their own.

## Importing levels

1. Open the **Mass Explorer** tab in the 3D Viewport sidebar.
2. Click **Scan Game Installation**. This finds every `.pcc` and `.tfc` in `CookedPCConsole` and in the DLC, and lists the game's levels. It also loads the [asset index](#the-asset-index), which sorts the game's models into categories (shipped with the add-on for the Legendary Edition, else read in the background the first time). The report names the game that was scanned. You scan once: new scenes and later sessions [get the scan back](#scans-carry-over) by themselves.
3. Keep **Levels** picked in the browse drop-down. The list shows the whole maps by their **in-game names**, with the developers' code dimmed behind: *Horizon: Sanctuary* is `CerMir`. The picked map's mission (*Priority: Horizon*) and package (`BioP_CerMir`) are shown under the list.
4. Type in the search field to find a map by its place, its mission or its package, in any order: `horizon`, `cermir`, `priority thessia`. The globe button next to it is **Maps Only**: turn it off to list every sub-level too, to import one on its own.
5. Select a map and click **Import \<map>**. It comes with the sub-levels ticked under **Sub-Levels**. **What to Import** says which kinds of thing to bring in. Both are folded.

For example, Firebase White, a multiplayer map of the third game, with both option panels unfolded:

<table>
<tr>
<td width="420" valign="top"><img src="docs/ui/level-options.png" width="400" alt="The sidebar with Firebase White picked and Sub-Levels and What to Import unfolded, numbered 1 to 8"></td>
<td valign="top">

1. Type part of the name to find the map.
2. Pick it. Its package is shown under the list.
3. **Import Firebase White** imports it with the options below.
4. **Sub-Levels:** the tick in the header imports the map's sub-levels with it.
5. Untick a sub-level to leave it out.
6. **What to Import:** the kinds of thing to bring in. **Characters** is off by default.
7. **Light-Maps:** off by default. Tick it for the in-game look (see [Baked lighting](#baked-lighting)).
8. The largest texture size to import for levels.

</td>
</tr>
</table>

The imported map, in Rendered shading:

<p><img src="docs/ui/level-imported.jpg" width="800" alt="Firebase White in Blender's viewport after the import, with the sidebar beside it and the level's collections in the Outliner"></p>

**In-game names.** The names come from the games' own tables: the area names of the save-game list, the galaxy map's planets, and the journal's missions. They are in English, and a sub-level has its map's name. A few maps have none, because players never see them as a place (`BioP_Global`, `BioP_Char`). They are listed by their package.

Selecting a map lists its streaming sub-levels under **Sub-Levels**, each with a tick box. Only ticked sub-levels are imported. Hubs stream some sub-levels in and out by plot state, so several sub-levels can be alternative versions of the same space: untick the ones you don't want. Type in the search field to narrow the list (for example `biod`), then use the two buttons next to it to tick or untick what is shown. Sub-levels missing from the install are greyed out.

**Hub levels.** Many maps of the second and third games stream only a few hub levels, which stream the real areas in turn. For example, `BioP_CerJcb` (the third game's Cerberus facility) streams `BioA_CerJcb` and `BioD_CerJcb`, and those two stream 61 areas between them: the landing pads, docking bays, facility and roof. A hub's levels are listed indented under it, and import with it. `BioP_Global`, which streams the squad, is not followed.

### Level options

Those marked *(preference)* are in the [preferences](#preferences). The others are in the sidebar, under **Sub-Levels** and **What to Import**. The **File → Import → Mass Effect Level** dialog has them all.

| Option | Effect |
| --- | --- |
| Sub-Levels | On by default (the tick in the **Sub-Levels** header). Also import the persistent level's streaming sub-levels (the ticked ones, when the checklist is shown) |
| Design Levels (BioD_*) | On by default. Include design/gameplay sub-levels (props, characters, set dressing): `BioD_*`, and Mass Effect 1's `_DSG`, `_PLC` and `_CIN` levels. With the checklist, this sets whether those entries start ticked |
| Static Meshes / Skeletal Meshes / Lights | On by default. Toggle each actor type |
| Name Objects After Their Mesh *(preference)* | On by default. Names static mesh objects after their mesh (`Water_RetinerWall02.003`) instead of their actor (`StaticMeshActor_SMC_1399`). Every static mesh object keeps its actor name in the `me3_actor` custom property, so you can find it in the game files |
| Terrain | On by default. Imports `Terrain` actors (Mass Effect 1's uncharted worlds, Eden Prime, Therum, Noveria's mountains, and a few maps in the other two games) as one mesh each, with a material that blends the layers by their weight maps. Each layer is translated from its authored graph; without the graph archives it shows one colour and one normal texture. With **Light-Maps** on, the terrain gets its baked light-maps too. Terrains above about a million vertices (most of Mass Effect 1's 2049 x 2049 ones) are built from every second vertex. The **Full-Detail Terrain** preference keeps them all (8 million triangles for one such terrain), and all their foliage |
| Foliage | On by default. Imports the grass, ferns and small rocks that terrain layers grow (Eden Prime, Therum, the uncharted worlds, the second game's Firewalker maps), and the plants stored in the third game's foliage volumes (London, the Normandy's crash site, Rannoch). Each foliage mesh is one object of Geometry Nodes instances. The viewport shows at most 100,000 of them (the modifier's *Viewport Display*), and renders show all. The game makes terrain foliage at run time from a seed, so the add-on draws a new pattern from the game's density, layer weights, scales and slope settings. A terrain gets at most a million instances unless **Full-Detail Terrain** is on. The third game's foliage is placed exactly |
| Decals | On by default (needs Static Meshes). Imports `DecalActor`s: signs, stickers, stains, burns, bullet holes, puddles and leaves. The game stores, for each decal, the triangles of every surface it covers. Each surface's share becomes one object in a `<level>_Decals` collection, named after its actor, a millimetre above the surface. It casts no shadow and has the decal's material (translated from its authored graph when the graph archives are installed). Triangles are cut where the game's decal shader stops drawing (outside the decal's texture square, or past its far plane). With **Light-Maps** on, a decal takes its own baked vertex light-map, or the texture light-map of the surface it lies on. A decal whose material is unlit stays unlit. Impact decals the game spawns at run time (bullet marks, blood) are not imported |
| Hide Lights in the Viewport *(preference)* | Off by default. Hides point and spot lights in the viewport: their eye is off in the Outliner, and Alt+H shows them again. Hidden lights don't light Material Preview or Rendered shading, but final renders still use them. Suns stay visible |
| Characters | Off by default. Also imports the characters placed in the level (pawns, and cinematic stunt actors with a character rig), in their cutscene positions, with their morph heads, headgear, armour and held props. Skeletal props such as doors, bed sheets and vehicles are imported either way. The file dialog has the opposite switch, **Ignore Characters** (on) |
| Characters Play Their Idles *(preference)* | On by default. Poses each placed skeletal actor as the game does instead of leaving it in its reference pose (a T-pose for characters). See [Ambient poses](#ambient-poses) |
| Actors Hidden at Level Start *(preference)* | Off by default. Also imports actors and meshes hidden when the level starts (mostly props and characters that scripted scenes show, and alternative states of a room). They go into a `<level>_Hidden` collection that is excluded from the view layer. Tick it in the Outliner to show them |
| Cinematic Stages *(preference)* | *Hide* by default. `BioStage` actors are the rigs that conversations and cutscenes play on (`BioStage_104`, mesh `ST_Cat002_shuttle_ride_mesh`). Each comes with its cameras, on the rig's camera bones with the game's field of view, near plane and focus distance, and an empty on each mark where a performer stands (`Node1`, `pup1`, …). *Hide* puts them, and anything attached to them, in a `<level>_Stages` collection excluded from the view layer (tick it in the Outliner to show them and look through the cameras). *Skip* leaves them out, and *Import* imports them with the rest of the level |
| Materials | On by default. Build node materials and pack textures. The size next to it is the **Level Textures** preference: the largest mip imported, 1024 px by default (512, 1024, 2048 or 4096) |
| Light-Maps | Off by default; needs materials. Imports the game's baked light-maps, for the in-game look without re-lighting (see [Baked lighting](#baked-lighting) and [Getting the in-game look](#getting-the-in-game-look)) |
| Hide Volumetrics in the Viewport *(preference)* | On by default. Hides light shafts, glow shells and fog sheets (objects whose materials all come from a volumetric master) in the viewport: their eye is off in the Outliner, and Alt+H shows them again. They still render |

#### Ambient poses

Mass Effect 3's background characters loop the idle of their ambient performance: arms crossed, typing at a console, scanning with an omni-tool, sitting or crouching. Where the actor's own default pose is one of the performance's poses, that one is used. Otherwise it is the performance's start pose, and a character without a performance stands in its default pose.

- Characters and props whose mesh has an animation node (the Citadel's crowds, shuttles' closed doors, parked vehicles, in all three games) play its sequence from the game's start time, looping when the game loops it.
- Mass Effect 2's lite pawns (the crowds of its bars, markets and wards) loop the idle of their mesh's anim tree.
- Some characters are put to work by a looping Matinee vignette: Mass Effect 2's crew at their stations, guards with rifles at the ready, people asleep, at desks or behind a bar, and a few in the other games. Each plays the vignette's pose, where the vignette places it.

A pose plays only on a rig that has at least half of its sequence's bones. The game's generic conversation archetypes give every stunt actor the human standing idle as its default pose, including Atlases, Reapers, shuttles and weapons. Played on those, the few bones that share a human name (an Atlas's pelvis, hips and shoulders) twisted the body. Such an actor plays its mesh's own animation node if it has one, and otherwise stands in its reference pose. The System Console lists these actors after the import.

The game's random gestures and pose changes are left out. The idle is an action with a Cycles modifier, so it loops on any frame. The armature's `me3_ambient_pose` property names it, and `me3_ambient_vignette` names the vignette's Kismet sequence. Apart from skeletal props, the option only has an effect with **Characters** on.

### What a level import builds

Each level becomes a collection, with one child collection per sub-level and a `<level>_Lights` collection.

**Lighting channels.** Lights keep the game's lighting channels. A UE3 light only lights meshes that share a channel with it, and most lights in a level are character lights (channel `CompositeDynamic` only) that never touch the walls. Each light is light-linked away from the level meshes it doesn't light in the game, through `<level>_LightLink` collections (not linked to the scene; lights with the same channels share one). A light's channels are in its `me3_lighting_channels` custom property.

Blender handles at most 64 light-linking collections in a scene, and at most 64 different combinations of them. Some of the largest levels go over, and then some lights reach meshes they shouldn't. Of three large maps checked with characters and Light-Maps on, Mass Effect 1's `BIOA_LAV00` stays under the limits, Mass Effect 3's `BioP_Kro001` goes just over (about 0.1% of the light and mesh pairs in reach are wrong), and Mass Effect 2's `BioP_OmgHub` goes far over (about 20%). Ticking fewer sub-levels lowers the count.

**Shared meshes.** Identical meshes share one mesh datablock across instances, and skeletal props share their armature too. Some instances have their own per-vertex data: painted vertex colours, and vertex light-maps. Those instances still use the shared mesh. Each import keeps the per-instance values in hidden point-only `<level>_VertexData_*` objects. An **ME3 Color**, **ME3 me3_lightmap** or **ME3 me3_lightmap_dir** Geometry Nodes modifier on the instance adds them to its mesh as a colour attribute. Applying the modifier gives the object its own mesh with the colours baked in. As in the game, painted colours whose vertex count doesn't match the mesh are ignored.

**Reuse across imports.** Later imports into the same `.blend` reuse the textures, materials and static meshes that earlier imports built, even after you save and reopen the file. So importing more sub-levels or a second character doesn't add `.001` copies. Each one carries an `me3_key` custom property that records the asset and the texture settings it was built with. Importing with a different texture size, or with materials off, builds separate copies. The key also records the version of the material graphs, so after an importer update that improves materials, a new import builds new materials and meshes instead of reusing the old ones.

**Time and memory.** A large map with characters and Light-Maps on takes about 30 to 80 seconds and 4 to 7 GB of memory. The first import after a restart also waits for the disk: from an external hard disk, `BIOA_LAV00` took 95 seconds the first time and 29 once Windows had the files cached. In a crowded level, a good part of the memory is the characters and their animation. If memory runs short, leave **Characters** off, turn **Characters Play Their Idles** off, or tick fewer sub-levels.

### Baked lighting

Most of a level's in-game lighting is baked into light-maps, and the lights themselves mostly light characters. With **Light-Maps** on:

- Each light-mapped mesh gets a variant of its material (`<material>_LM`) that adds *base colour × light-map* as emission to the material's BSDF, the way the game multiplies a light-map into the diffuse colour.
- Lights baked into those light-maps are also light-linked away from the light-mapped meshes (marked `me3_baked`). They still light characters and other unbaked objects, without lighting the level twice.
- One shared node group, **ME3 Baked Light**, holds a *Strength* value that scales every light-map in the file at once. Its emission is left out of diffuse bounces (*No Diffuse Bounce*), because the light-maps already hold the bounced light. In Cycles it would otherwise light the level a second time.

ME3 has seven light-map types. Texture light-maps are read from atlases in the shader, and each instance's place in the atlas is stored in object custom properties (`me3_lm_uv_scale`, `me3_lm_uv_bias`, `me3_lm_scale0`...). Vertex light-maps reach each instance as the `me3_lightmap` and `me3_lightmap_dir` attributes (see above), so the instances still share their mesh.

The light-maps are shaded the way the game's shaders do it, so the material's normal map shapes the baked light, and light-maps that store a light direction light only the surfaces that face it. The game also adds a specular highlight from the light-map, which the import leaves out.

### Getting the in-game look

The game lights a level almost entirely with its light-maps. Its lights mostly light characters, through lighting channels the importer keeps. To see a level the way the game shows it:

1. **Import with Light-Maps on.** In the sidebar, tick **Light-Maps** (it needs **Materials**) and import as usual. Leave **Lights** on: the few lights that light the level in the game (movable and toggleable ones) still do, and character lights stay linked away from the level.
2. **Remove the world light.** In **Properties > World > Surface**, set **Strength** to 0 (or the colour to black). Blender's default grey world adds ambient light to every surface, but in the game the light-maps already hold the sky light.
3. **Use the Standard view transform.** In **Properties > Render > Color Management**, set **View Transform** to **Standard**. AgX and Filmic compress bright values, so light-maps look flat and grey with them.
4. **Look in Rendered shading with EEVEE.** Press Z > Rendered in the viewport (**Render Engine: EEVEE**). Material Preview uses its own studio lighting, not the scene's, so it can't show the in-game look.
5. **Show the volumetrics if you want them.** With **Hide Volumetrics in the Viewport** on (the default), light shafts, glow shells and fog sheets are hidden in the viewport but still render. Select them in the Outliner and press Alt+H, or import with the option off, to see them in the viewport too.

These three maps, one from each game, were rendered with these steps. Nothing was added to light them:

| | |
| --- | --- |
| <img src="docs/images/me1-citadel.jpg" alt="The Citadel's Presidium from the first game, with its lake, bridges and curved skyline"> | *Citadel: Presidium*, Mass Effect 1 |
| <img src="docs/images/me2-illium.jpg" alt="Nos Astra on Illium from the second game, at dusk"> | *Illium: Nos Astra*, Mass Effect 2 |
| <img src="docs/images/me3-thessia.jpg" alt="The approach to the temple on Thessia from the third game"> | *Thessia: Temple Approach*, Mass Effect 3 |

Then adjust to taste:

- **Overall brightness:** the *Strength* value inside the **ME3 Baked Light** node group scales every light-map in the file at once. To reach it, open any `_LM` material and press Tab on the group.
- **Cycles** shows the same look. The light-map emission is kept out of diffuse bounces, so it doesn't light the level a second time. Keep the world at 0 there too.
- **EEVEE warnings:** levels with hundreds of shadow-casting lights print *Shadow buffer full* in the console. This only affects the shadows of characters and other objects the lights still reach, because light-mapped surfaces carry their shadows in the light-maps.
- **Characters** imported with the level (**Characters** on) are lit by the level's lights, as in the game. Characters imported on their own have no lights, so add a sun or an HDRI world.

## Browsing assets

After a scan, the browse drop-down lists the game's models by category as well as its levels. To find something by name, pick **Everything** and type: `atlas`, `garrus`, `shuttle`, `omni-tool`. It searches every category at once, whole characters first.

<table>
<tr>
<td width="400" valign="top"><img src="docs/ui/search.png" width="380" alt="The sidebar searching Everything for cerberus atlas, numbered 1 to 6"></td>
<td valign="top">

1. Pick **Everything** to search all categories.
2. Type the words to look for, in any order. The two buttons at the end tick or untick the assets shown.
3. Click a result to pick it, or tick several.
4. Where the picked asset comes from: its object path and its package.
5. **Import Atlas** imports the picked asset. With ticked assets, the button imports those.
6. **Materials**, and the largest texture size to import for assets.

</td>
</tr>
</table>

To look through a category instead, pick it, then:

1. Narrow the list with the **group** drop-down next to it (*Assault Rifles*, *Furniture*, *Cerberus* …) or the search field. The search looks for each word you type, in any order, in the name, the object path and the group: `cerberus atlas` and `atlas cerberus` find the same. When other categories or groups hold more of it, **Show N in All Assets** lists them.
2. Click an asset to see where it comes from: its object path (`BIOG_WPN_ASL_R.ASLi.WPN_ASLi_MDL`) and the package it is read from, with how many other packages carry a copy.
3. Click **Import \<asset>**, or tick several and click **Import N Ticked Assets**. The two buttons next to the search field tick or untick the assets shown. In **Everything**, ticked assets stay in the list when you search for something else, so you can collect them from several searches.

Assets go into a collection named after their category (`ME3 Weapons`, `ME3 Characters`) and sit at the 3D cursor, side by side along X when there are several. Each mesh object records where it came from in its `me3_package` and `me3_path` custom properties.

<p><img src="docs/ui/browse.png" width="720" alt="Left: the browse drop-down open, from Levels and Everything to Prefabs. Right: the Characters category narrowed to the Cerberus group"></p>

*Left: what the drop-down offers. Right: **Characters**, narrowed to the Cerberus group.*

### Categories

| Category | What it lists | Groups |
| --- | --- | --- |
| Characters | Whole characters, by name: the Atlas, a Geth Trooper, Garrus in each of his outfits, the Citadel's Harkin. Body, head, hair, helmet and armour, put together as the game does | Squad, the factions (Cerberus, Reapers, Geth, Collectors, Mercenaries …), Creatures, Mechs & Drones, then the NPCs of each place (*NPCs: Citadel*) |
| Character Parts | The single meshes characters are made of: bodies, heads, hair, headgear, armour pieces. One that only a few characters wear has their name after it: `CRB_ATA_NKDa_MDL (Atlas)` | By race: Human Male, Human Female, Asari, Turian, Krogan, Reaper Forces, Crowds …, and Armour Pieces |
| Weapons | Guns, heavy weapons, melee weapons, shields and turrets. A weapon the game names gets its name after the mesh: `WPN_ASLi_MDL (Argus)` | Assault Rifles, Pistols, SMGs, Shotguns, Sniper Rifles, Heavy Weapons, Melee, Weapon Mods (barrels, scopes, lasers) … |
| Vehicles | Ships, shuttles, fighters, trucks, cars, the Mako | Starships, Shuttles & Pods, Fighters, Ground Vehicles, Cars & Skycars, Other Vehicles |
| Props | Placeable objects | Furniture, Crates, Containers, Doors, Terminals & Screens, Industrial, Decoration, Plants & Foliage, Corpses, Cover & Barriers … (the first game: Interactive, Standard, Physics …) |
| Architecture | Level art: walls, floors, buildings, rocks, skies | The shared art packages (`BioS_Citadel_Int` as *Citadel Int*), then each map's own art (*CERJCB*) |
| Effects | Meshes of visual effects: power shells, holograms, light shafts, debris | Environment, Biotic Powers, Tech Powers, Combat, Creatures, Cinematic, Multiplayer, DLC … |
| Animations | AnimSets of characters, weapons, doors and props | Human Male, Human Female, Weapons, Doors, Props, Vehicles … |
| Other | Meshes no rule places: cinematic stages, cutscene cameras, editor helpers | Cinematic Stages, Cutscene Cameras, Editor Helpers, Other |
| Prefabs | Groups of actors saved together, which the levels place as copies: furniture and crates, terminals with their holograms, ladders, the weapon bench, the shuttle with its interior, whole level pieces (the first game's bunker exteriors) | The prefab's folder (Industrial, Furniture, Crates, Utilities, Treasure …), else its package: Effects, Props, Vehicles, a map (*TER*), a library (*ActionStations*, *ExpMov*) |

The categories come from BioWare's naming of the packages a mesh was made in: `BIOG_<race>_<part>_*` and `<RACE>_<PART>_*` meshes are characters, `BIOG_WPN_*` weapons, `BioApl_Veh_*` vehicles, `BioApl_<family>_*` props, `BioS_*` and a level's own meshes architecture, `BioVFX_*` effects. A mesh cooked into many packages is listed once, and read from the smallest package that holds it. A cutscene's own objects and AnimSets are left out: they import with their cutscene.

A **whole character** is built from the template the game spawns it from, in a collection named after it:

- In the third game, that is an actor archetype (`Char_Enemies.Archetypes.Cerberus.Atlas`), with its mesh components and its armour. The armour pieces no mesh component holds (the Atlas's canopy and plates, the Guardian's shield, the Engineer's turret pack, the Phantom's sword) are parented to their bones, so they move with the animation. What the game shows only once a character is damaged, such as the Atlas's broken canopy, is left out, and so is an Atlas's pilot, who is a character of their own (*Assault Trooper Pilot*).
- In the first two games, it is a pawn type (`BIOG_Geth_C.Geth.MIN_GethTrooper`), whose appearance names its body, head and hair.

Whole characters from the three games, standing in the games' idle animations. The Guardian's shield and the Phantom's sword came with them:

<p><img src="docs/images/me3-enemies.jpg" width="800" alt="Six third-game enemies side by side: Brute, Marauder, Geth Prime, Guardian with its shield, Centurion and Phantom"></p>

*Mass Effect 3: Brute, Marauder, Geth Prime, Guardian, Centurion, Phantom.*

<p><img src="docs/images/me1-characters.jpg" width="800" alt="Six first-game squad mates side by side: Kaidan, Ashley, Wrex, Garrus, Liara and Tali"></p>

*Mass Effect 1: Kaidan, Ashley, Wrex, Garrus, Liara, Tali.*

<p><img src="docs/images/me2-characters.jpg" width="800" alt="Seven second-game squad mates side by side: Mordin, Thane, Grunt, Legion, Garrus, Tali and Zaeed"></p>

*Mass Effect 2: Mordin, Thane, Grunt, Legion, Garrus, Tali, Zaeed.*

The names come from the templates' own, tidied: *Geth Trooper - Elite*, *Harkin*. Words after a dash say what a copy is for (*Conversation*, *Decoration*) or its rank. Copies with the same name in one group have their place or package in brackets. Shepard isn't listed among the third game's characters, because the game puts the player together from the save: the bodies and heads are under **Character Parts**. Characters drawn only with effects (the Collectors' seeker swarms) aren't listed either. A few character packages without such a template are listed whole: importing one brings in every model in its package.

A **character part** imports that one mesh, and with **Whole Outfits** (a preference, on by default) the parts the game puts together with it: a body brings its head and hair, a head or hair brings its body and the rest. The others are bound to the body's armature, so they move with it. The sidebar names them under the selected part (*Worn with ARIA_HED_MDL*). They come from the game's own actors: a head is put on a body by its component's `ParentAnimComponent`, and the set of parts most actors wear with that part is used. Names don't tell: Aria's body `ASA_ARM_ARA_MDL` wears `ARIA_HED_MDL`. A part no actor wears with others (one-piece armour, Reapers, geth, crowd meshes, most of the unused `_old` and `Review` meshes) is imported alone. A generic outfit (a civilian's clothes) brings the base head the game morphs into each NPC's face, not a particular face.

A **prefab** imports its meshes, skeletal meshes and lights as the level import builds them, in a collection of its own, all parented to one empty at the prefab's origin: the point where a level places it. Move or turn that empty to move the whole group. Actors the prefab hides (its Kismet shows them during play) go into an excluded `<prefab>_Hidden` collection. Particle effects, triggers, path nodes and other actors with nothing to see are not built, so only prefabs with a mesh or a light are listed: 94 in the Legendary Edition's Mass Effect 3, 346 in Mass Effect 2 and 125 in Mass Effect 1. In Mass Effect 1, 37 of those import nothing, because the objects in them name no mesh of their own. You don't need the Prefabs list to get the prefabs a level places, because a level import already builds them. Characters in a prefab come in as a level import builds them: the second game's lite pawns (`Skel_Asari_Drinking`) without the head the game gives them while it runs.

**Animations** can't be imported on their own, because they play on an armature. Pick an animation set and click **Show Sequences**: the **Animations** panel below lists its sequences, ready to import onto the selected armature. The sets include the third game's loose sets: most of its character animation is cooked without an AnimSet, as `<set>_<sequence>` AnimSequences sharing a `BioAnimSetData`, and each such set is listed under its own name (`RPR_BRT_CB_Brute`, `HMM_CB_PistolDraw`).

**Importing a character lists its animations.** After a character import, its armature is selected and the **Animations** panel, below the list, shows the animation sets made for its skeleton: first those cooked into the character's own package (a star marks them), with their sequences ready to tick, then every other set in the install whose bones it has, the character's own race first, then the human sets its race plays (an asari: `HMF_*`). You don't need to know which package holds them. See [Animations panel](#cutscenes-conversations-and-animations-in-the-sidebar).

### Asset import options

**Materials** and the texture size are below the Import button. The rest are in the [preferences](#preferences), under **Characters, Weapons and Props**:

| Option | Default | Effect |
| --- | --- | --- |
| Materials | On | Build node materials and pack textures. The size next to it is the largest mip imported: 512 to 4096 px, 2048 by default. Higher than the levels' default, since a single asset is usually seen up close |
| Place at the 3D Cursor | On | Place the assets at the 3D cursor, else at the world origin |
| Several Side by Side | On | Several assets: line them up along X, half a metre apart, instead of on top of each other |
| Prefabs at the Origin | Off | Prefabs: move the prefab's empty so its meshes are centred on the origin and stand on it, instead of where the prefab's saved actors put them, which can be their place in the level the prefab was made from. The 3D cursor, if on, then moves it from there |
| Sockets | On | Adds each skeletal mesh's sockets (where the game attaches weapons, props and effects) as empties on their bones |
| Split into Parts | Off | Each skeletal mesh comes in as one object per bone, so its parts can be selected on their own: see [Splitting a model into parts](#splitting-a-model-into-parts) |
| Whole Outfits | On | Character parts: also import the parts the game puts together with it (a body's head and hair, a head's body), bound to the body's armature |

### The asset index

Sorting the models means reading the name and export tables of every package, about 6,500 for the Legendary Edition's Mass Effect 3. **Scan Game Installation** starts this in the background the first time. A progress bar in the sidebar shows it, and the level list can be used meanwhile. It takes 30 to 90 seconds, depending on the game and the disk: after the tables, it reads the bone names of each animation set (a few hundred packages read whole), then the components of the packages holding two character parts or more, for the outfits (about 800 packages). The **Cutscenes** and **Conversations** panels also use the index, to know which of a map's packages hold cutscenes and start conversations; the **Animations** panel, to know which animation sets fit an armature.

**Legendary Edition: no wait.** The add-on comes with the index of each of the Legendary Edition's three games (`asset_indexes/`, about 320 KB). The first scan uses it when the install's packages are the ones it was built from: the same names and sizes, whatever the folder. That holds for an unmodded Steam or EA App install, in any language. A modded install (a `DLC_MOD_*` folder, replaced packages) doesn't match, so its index is read as above. The report says where the index came from: *shipped with the add-on*, *from the cache*, or the time the read took.

The index is then saved in the extension's user folder (`extensions/.user/user_default/io_scene_me3/asset_index`), one file per game install, and later scans load it in a fraction of a second. It is read again by itself when the install's packages change (a DLC added, a mod installed). To read it again anyway, unfold the game at the top of the sidebar and click the refresh button next to the asset count. The cross button cancels a running read.

### Scans carry over

The add-on remembers the installs you scanned (`scans.json` in the same folder). A scene without a level list gets the scan back when the sidebar is first drawn for it: a new scene, a new file, or a new Blender session. It takes the install its **Folder** and **Game** settings name. With **Game** on *Auto* it takes the folder's latest scan (so a Mass Effect 1 scan of a Legendary Edition folder stays Mass Effect 1). With no folder set in the scene or the preferences, it takes the latest scan and fills those two settings in. A saved `.blend` keeps its lists, ticks included, and gets its asset index back the same way.

Carrying a scan over only loads what is stored: the index from the cache (or the shipped one). If the install changed since, or the read never finished, the scene stays empty until you click **Scan Game Installation**. A game you never scanned in that folder isn't carried over.

## File → Import menu

You need these only for a `.pcc` outside the scanned install, such as a mod's. The sidebar imports everything else.

<p><img src="docs/ui/file-import.png" width="480" alt="Blender's File, Import menu with the five Mass Effect entries"></p>

| Menu entry | Operator | What it imports |
| --- | --- | --- |
| Mass Effect Level (.pcc) | `import_scene.me3_level` | Same as the sidebar level import, but for a `.pcc` you pick on disk |
| Mass Effect Models (.pcc) | `import_scene.me3_models` | The whole characters in the package, or every `StaticMesh` and/or `SkeletalMesh` in it, into a `<package>_Models` collection |
| Mass Effect Animations (.pcc) | `import_scene.me3_animset` | Every `AnimSequence` in the package's AnimSets, as Actions on the **active armature** |
| Mass Effect Cutscene (.pcc) | `import_scene.me3_cutscene` | A Matinee cutscene's cameras, camera cuts, characters, props, light rigs, moved actors, emitters, keyed materials and lights |
| Mass Effect Conversation (.pcc) | `import_scene.me3_conversation` | A stage conversation's lines from a level package, with the stage's cameras and the performers on their marks |

Each entry reads the picked file with the game install it lies in (base game, DLC and texture caches of that game). So a Legendary Edition Mass Effect 1 package imports correctly while the sidebar is set to another game. A `.pcc` outside any install is read with the configured game directory, if that directory holds the file's game.

**A mod's copy of a game package.** The add-on keeps opened packages in memory by file name. If you import from the game's `BioH_Liara_00.pcc` and then pick a mod's file with the same name, you can get the game's version again (and the other way round). Restart Blender between the two.

### Models

| Option | Default | Effect |
| --- | --- | --- |
| Whole Characters | On | A package with character templates (`SFXPawn_Atlas`, `BioH_Liara_00`) gives its characters, one per outfit, side by side and put together as the game does. Its other meshes go into an excluded `<package>_OtherMeshes` collection. Off, or in a package without templates, every mesh is imported as it is |
| StaticMeshes / SkeletalMeshes | On | Which mesh types to import |
| Link Character Parts to Body Armature | On | Binds head, hair and headgear to the body rig via `ParentAnimComponent` |
| Sockets | On | Adds each SkeletalMesh socket (the points the game attaches weapons, props and effects to) as an empty parented to its bone |
| Hide Effect Meshes | On | See below |
| Split into Parts | Off | Each SkeletalMesh as one object per bone: see below |
| Materials & Textures | On | Build node materials and pack textures |
| Max Texture Size | 2048 | Largest mip imported |
| Name Filter | | Case-insensitive substring |

Character packages (`BioH_*`) also hold VFX meshes for powers (shockwaves, biotic spheres and similar) that would sit at the world origin on top of the character. With **Hide Effect Meshes** on, a package's StaticMeshes go into a `<package>_EffectMeshes` collection, excluded from the view layer whenever the package also contains SkeletalMeshes. Tick the collection's checkbox in the Outliner to show them.

#### Splitting a model into parts

A skeletal mesh is one object, skinned to its armature through a vertex group per bone. With **Split into Parts** (here and in the preferences), it comes in as one object per bone instead, named `<mesh>_<bone>` (`WPN_ASLa_MDL_Butt`, `CRB_ATA_NKDa_MDL_LeftArm`) and parented to the armature. Click one in the Outliner or the viewport to select, hide, move or export that piece alone.

Each face goes to the bone whose vertex group weights its three corners most. The parts keep their skin weights, materials, UVs and normals, so they pose and animate exactly as the whole mesh did. Each part has only the vertex groups of the bones that move it. Vertices on a cut are doubled, one copy per part. A mesh on a single bone stays whole. Static meshes have no vertex groups, so they stay whole too.

How useful the parts are depends on the model:

- **Weapons, mechs, vehicles, machinery** are built from rigid pieces, each on one bone: the split gives the pieces (the Avenger's butt, handle and receiver; the Atlas's arms, legs, canopy and cannon).
- **Characters' skin** blends between bones, so a body splits along jagged lines into many small parts, one per finger, twist and face bone (a human female body: about 50).

The objects carry `me3_part_bone` (the bone) and `me3_part_of` (the mesh's name). To put a model back together, select its parts and **Join** them (Ctrl+J): the vertex groups merge by name. The doubled vertices on the cuts stay doubled.

### Animations

The sidebar's **Animations** panel uses the same options, set in the [preferences](#preferences).

| Option | Default | Effect |
| --- | --- | --- |
| Sequence Filter | | Case-insensitive substring |
| Max Sequences | 0 (all) | Limit the number imported |
| Apply Rate Scale | On | Play each sequence at its in-game speed |
| Fit Scene Frame Range | On | Set the scene range to the sequence |
| Push to NLA Tracks | Off | Each Action also goes on its own muted NLA track, so you can browse and blend a batch in the NLA editor |

Select the armature, or any mesh bound to it, before running the import. Each sequence becomes its own Action named `<AnimSet>.<Sequence>`, with its own frame range and a fake user so it is kept when you save. The last one imported is left active. Switch between them in the Action Editor.

> Mass Effect animations are sampled at 30 fps. The import resamples them to the scene's frame rate, which it never changes. Set the scene to 30 fps first if you want one key per game frame.

### Cutscenes

Pick the cutscene's `BioD_*` package, for example `BioD_ProEar_140Invasion` (the Earth trial). The System Console lists the package's cutscenes with their length, cameras and cuts, and the sidebar's **Cutscenes** panel lists them to pick from (see [Cutscenes, conversations and animations in the sidebar](#cutscenes-conversations-and-animations-in-the-sidebar)).

| Option | Default | Effect |
| --- | --- | --- |
| Cutscene | | Name or part of it. Leave it empty when the package has a single cutscene with cameras |
| Fit Scene Frame Range | On | Set the scene range to the cutscene |
| Camera Cuts as Markers | On | Director cuts as camera-bound timeline markers |
| Depth of Field | On | Key the cameras' focus and f-stop |
| Characters / Props | On | Which animated skeletal actors to import |
| Shepard | Male | *Male*, *Female* or *None*: which Shepard stand-in to add |
| Face From Save | | Under *Shepard*: a `.pcsav` save whose Shepard's face the stand-in gets |
| Moved Actors | On | Actors the cutscene moves, shows or hides without animating them |
| Starting Poses / Gestures | On | Gesture tracks' starting poses and the gestures over them |
| Emitters | On | Emitters and lens flares as switched empties |
| Hide the Level's Copies | On | Hide level objects the cutscene rebuilds |
| Light Rigs | On | Each character's cinematic key, fill and rim lights |
| Keyed Materials / Keyed Lights | On | Follow the cutscene's material parameter and light keys |
| Materials & Textures, Max Texture Size | On, 1024 | As for levels |

When a package has several cutscenes, type one of their names. If two would share a name, the name of the sequence that holds them goes in front (`Main_Sequence.Prefabs.AlliDropShip_Full_Seq.InterpData_0`). A prefab's own sequences are not listed, because the game plays the level's copy of them (`AlliDropShip_Full_Seq`, the weapon bench's `WeaponBench_Seq.InterpData_4`). The import adds a collection named after the cutscene (`ANIMCUTSCENE_proear_trial_reapers`), with one camera per camera the cutscene cuts to.

Cameras and actors are in the level's own coordinates, so they line up with the level imported from the sidebar. **Import the level first**. For the Earth trial, import `BioA_ProEar_200` and `BioA_ProEar_210` (and `BioD_ProEar_130Trial` for the room's props).

#### Cameras

- Each camera is keyed on every scene frame, and its focal length follows the cutscene's field of view (sensor fit *Horizontal*, as in the game). Some cinematics were made in an animation package (the Earth trial); they move the camera with camera sequences on a boom. Cutscenes made in the game's editor key the camera in Matinee instead. The keys can be in world space (`BioD_ProEar_440Escape`, the Normandy's arrival), relative to the camera's own starting place (`BioD_Cat002_100Intro`, the shuttle landing) or relative to an anchor point (`BioD_ProEar_210Child`). Both kinds are imported. A Matinee camera records how it is keyed in its `me3_move_frame` property and, when relative, the actor in `me3_relative_to`. A camera that aims itself at another group (Matinee's *look at*) follows that group.
- **Depth of Field:** the cutscene's depth-of-field keys (focus distance, blur, and how long each change takes to blend in) are keyed on every camera's *Depth of Field* settings: focus distance, f-stop and the on / off switch. The game's blur is not a camera lens. The f-stop is chosen to give about the game's background blur without smearing what stands nearer than the focus, so expect the in-focus band to be narrower than in the game. EEVEE and Cycles show it in camera view and renders.
- Each director cut becomes a timeline marker bound to the camera that goes live, so playback and renders switch cameras with the edit. The first camera becomes the scene camera.
- A cut back to the gameplay camera (to the player, or to the director's own group) gets no marker, so the previous camera stays live.
- Some cameras are left out: those placed relative to the player, or to an actor the cutscene is only given while the game runs (the shuttle prefab's interior camera, in a test sequence the game starts only from its debug console). The console lists them with the reason, and the import reports how many it left out.

#### Characters and props

- Each character and skeletal prop the cutscene animates goes into a `<cutscene>_Actors` child collection. It becomes an armature named after its Matinee group (`HMM_Anderson`, `Trial_Debris2`), with the body and its head, hair and headgear on it. Each animation key is an NLA strip on a track named after the cutscene, at the key's time, with its play rate, start/end trims, looping and reverse. A strip holds its last pose until the next one starts.
- The armature object is keyed with the actor's Matinee movement and scale. Cutscenes hide actors by sinking them under the floor or scaling them to nearly nothing, and bring them in the same way. For example, the stunt actors start at 0.0002 scale.
- **Starting Poses:** each character the cutscene's gesture tracks drive takes their starting pose (seated, arms crossed, holding a rifle), held on an NLA track *Starting pose*. Characters that only gesture come in for it, where the level puts them, and so does the player's stand-in, where the cutscene moves it.
- **Gestures:** the gestures and pose changes the gesture tracks key play over the starting pose, on NLA tracks *Gestures* and *Poses*. Each strip's influence is the gesture's weight, keyed with its fades, so a half-weight hand wave blends half over the pose. When the game has two gesture tracks for a character (the player with a pistol or a rifle), the first plays. A character with gestures but no starting pose gestures over its reference pose. One with neither stands in it (`me3_reference_pose`). The console lists the gesture tracks whose actor the game spawns while it runs.
- Cutscenes find many actors by tag, in any level of the map, so the import looks through the map's other `BioA_*` / `BioD_*` packages too (the Earth trial's in-game desk is in `BioA_ProEar_200`). Actors the game spawns while it runs (the husks and shuttles in the Normandy's arrival) are in no package, and the console lists them.
- Squad mates stand in with their henchman package's pawn (`BioH_Liara_00`). In the first game they use their pawn type's appearance instead (`BIOG_Asari_Hench_C`: body, head and hair, in their default outfit and without helmets).
- **Shepard** is chosen by the game at run time, so the player group gets a stand-in in the casual outfit. *Shepard* picks the male (`HMM_PC_`) or female (`HMF_PC_`) group. By default the stand-in has the default Shepard's own head (and, for the female Shepard, her red hair). To use your own Shepard, set *Face From Save* (under *Shepard*) to one of your saves (`.pcsav`). The stand-in then gets the character creator's head shaped like your Shepard, with your skin, eyes, hair and make-up colours. The save's Shepard must be the one *Shepard* picks. If not, or if the save has a default-face Shepard, the console says so and the default head stays. The save reader has only been tested on saves built for the tests, not yet on real saves.
- Most human and alien NPCs have a customised face too (a morph head, applied by the game while it runs). The import applies it to their heads, along with its hair when the level gives them none. For example, the judges and the guard in the Earth trial get their own faces instead of the base head.
- When two groups drive the same actor (plot variants such as `AndersonPt2ASH` / `AndersonPt2Kai`, which depend on who survived Virmire), the first one is imported and the console lists the other.

#### Moved actors and effects

- **Moved Actors:** actors the cutscene moves, shows or hides without animating them are imported too. Skeletal ones (the Normandy flying in over Earth) join `<cutscene>_Actors`. Static meshes (rockets, a fighter flying past, a ledge) go into a `<cutscene>_Effects` collection, named after their Matinee group and keyed with its movement. A character the cutscene moves while it only plays gestures comes in here (Anderson in the Normandy's arrival). *Characters* and *Props* still decide which skeletal actors come in.
- The cutscene's show / hide keys become keys on the object's visibility (the eye and the render toggle in the Outliner). In the Earth trial, the in-game desk disappears at 14.9 s, when the cinematic desk takes over, and a ledge appears for the last shots.
- **Emitters:** each emitter and lens flare the cutscene moves or switches becomes an empty in `<cutscene>_Effects`, named after its group, with the particle system it plays in `me3_effect` (`Explosive_Warp_Imp`, `Nor_Engines`). Particles themselves are not imported. The empty's `me3_emitter_on` property (1 or 0) steps with the cutscene's on / off keys, and the empty is hidden in the viewport while off, so scrubbing the timeline shows what fires when. A one-shot effect (an explosion) shows as on for half a second from each trigger. Hang your own particle system or mesh on the empty and drive it from that property.
- Actors attached to one the cutscene moves come along, parented to it (to its bone, when they name one). Examples are the Normandy's four engine flames and flares, and a rocket's smoke trail.
- **Hide the Level's Copies:** when a level import already made an object for an actor the cutscene builds, that object is hidden (viewport and render, tagged `me3_hidden_by_cutscene`), so the moving actor isn't doubled by the one standing in the level.

#### Lighting and materials

- **Light Rigs:** the game lights each cutscene character with its own rig, changed from shot to shot. Each lit character gets a `<name>.LightRig` empty that follows its chest, in a `<cutscene>_LightRigs` collection, with up to three sun lamps under it: `<name>.Key`, `<name>.Fill` and `<name>.Rim`. The lamps light only that character, and only that character shadows them (the key lamp alone casts a shadow), so the room's walls and ceiling don't block them. Their direction, colour and strength step at each of the cutscene's lighting keys. For the Earth trial that is 18 lamps on six characters over 47 keys: a warm key from above with a cooler fill, then an orange rim from the fires once the Reaper attacks.
- In the game, a rig replaces the level's light on its character. So level lights already in the scene stop lighting the rig-lit characters (light linking): **import the level before the cutscene**. Characters without a lighting track (the guard in the Earth trial) and props stay lit by the level.
- The split of a rig into key and fill light is rebuilt from the rig's data, not read from the game's code, and the rig's faint ambient rest is left out (see [file formats](docs/file-formats.md) 3.8). Expect the look to be close, not exact.
- **Keyed Materials:** cutscenes change material parameters while they play, such as a panel's glow when a power switch is thrown, a barrier's colour or a club's flickering lights. The material builder gives each parameter it uses a node named `ME3 Param <parameter>` (an RGB node for a colour, a Value node for a number). The import keys that node on every material in the scene built from the instance the cutscene changes, light-map variants included, in a layered Action named after the cutscene. A parameter the graph doesn't use still gets a node, labelled *(keyed, not wired)*, so its keys are there for you to wire by hand. The material gets `me3_keyed_by_cutscene`.
- **Keyed Lights:** the level's lights that the cutscene brightens, dims, recolours or switches follow its keys: *Power* from the light's brightness (as the level import converts it), *Color* from its light colour, and visibility from its on / off keys. The lights must already be in the scene, so **import the level, and the package that holds the lights, before the cutscene** (the Kro power switch's lights are in `BioD_Kro001_605FourthPaths`). Keyed lights get `me3_keyed_by_cutscene`. The console lists the lights and materials it could not find.

Time 0 of the cutscene is frame 0, and the scene frame rate is never changed. Set the scene to 30 fps for one key per game frame.

### Conversations

Pick the **level** package that starts the conversation, for example `BioA_Cat002_050Shuttle` (the shuttle in the third game) or `BioD_Nor_141aJacob` (Jacob on the second game's Normandy). The lines themselves are read from its `_LOC_INT` package. The System Console lists the level's conversations with their stage.

The options are the cutscene options above (*Starting Poses* and *Gestures* among them), plus:

| Option | Default | Effect |
| --- | --- | --- |
| Conversation | | A conversation's name (`cat002_shuttle_ride_m_dlg`) or part of it. Leave it empty when the level has a single conversation on a stage |
| Line | | A node of the tree: `E0` for entry 0, `R3` for reply 3. Leave it empty for the first line |
| Play Through | Off | Import the conversation's default path instead (each line's first choice, until the tree ends or comes back to a line), back to back on the timeline |
| Actors on Marks | On | Stand the conversation's characters on the stage's marks |

- Each line is a small cutscene and imports like one, into a collection named `<conversation>.<line>` (`cat002_shuttle_ride_m_dlg.R0`). Lines play on the conversation's stage, so **import the level first** to see the room.
- A line picks its shots in two ways. It can cut to the stage's own cameras, which become cameras named `<stage>_<camera>` (`BioStage_104_cam1_2_2`) with the stage's field of view, near plane and focus. It can also cut to cameras it keys itself, which import as a cutscene's do. The markers cut between both kinds. A camera the line names but the stage lacks is listed in the console.
- **Actors on Marks:** the characters the conversation puts on the stage's marks (`Node1`, `Node2` …), the player included, stand on their mark facing the way it does, unless the line moves them itself. Squad mates are handed to the conversation while the game runs. They come from their henchman package (`BioH_Liara_00` for Liara; in the first game, their appearance in `BIOG_Asari_Hench_C`), in its default outfit, and the console lists them. Cutscenes find their squad mates the same way.
- In the first game, lines name their characters only on their gesture tracks. The player stands on `Node1`, the owner on `Node2`, the other speakers on `Node3` and `Node4`, and up to two squad mates behind the player. The party isn't known, so these are the first two squad mates the line names.
- A line's gesture tracks play as a cutscene's do (*Starting Poses*, *Gestures*), on the characters the line moves and those on their marks.
- With *Play Through*, the lines go under one collection named after the conversation, each starting where the last one ended. Each line's cameras, actors and effects show only during its own frames, and the stage cameras are shared.

## Cutscenes, conversations and animations in the sidebar

Cutscenes and conversations play in a map: their cameras and actors are placed in its coordinates, and they key its lights and materials. So the **Cutscenes** and **Conversations** panels start from the map picked in the **Levels** list and walk through numbered steps.

**Cutscenes**

1. **Map.** The map picked in the level list. The panel says whether it is already in the scene. If not, import it first: the cutscene needs its lights and materials to look right.
2. **Package.** The map's packages that hold Matinee sequences, from the [asset index](#the-asset-index), each with how many of its sequences have cameras (the number with the camera). Packages whose sequences have no camera are dimmed. Picking one lists its cutscenes. For a package of another map, or a `.pcc` file outside the install, open **Another Package or File**, type its name or path and click the button next to it.
3. **Cutscene.** Each is listed with its length, cameras and cuts. Many packages also hold Matinee sequences without a camera (the mortar hits and action stations in `BioD_Cat002_100Intro`, Anderson's moves in `BioD_ProEar_400`). The camera button next to the search field hides them, and is on by default. Pick one and click **Import Cutscene…**.

<table>
<tr>
<td width="380" valign="top"><img src="docs/ui/cutscenes.png" width="360" alt="The Cutscenes panel with the Earth trial cutscene picked, numbered 1 to 5"></td>
<td valign="top">

1. The map picked in the level list, here *Earth: Vancouver*. It isn't in the scene yet, so the panel says to import it first.
2. Pick the package.
3. The package's cutscenes. The camera button next to the search field hides those without a camera.
4. Pick a cutscene. Its length, cameras and cuts are listed beside it.
5. **Import Cutscene…** opens the options.

</td>
</tr>
</table>

The dialog groups the [cutscene options](#cutscenes) by what they decide: **Timeline & Cameras**, **Cast** (who appears), **Shepard** (whom the game fills in), **Lighting & Materials** (what it keys in the imported level) and **Textures**.

**Conversations**

1. **Map**, as for cutscenes.
2. **Level Package.** The map's packages that start conversations, with how many each starts (`BioA_Cat002_050Shuttle`). Conversations are started by a level package, and their lines are read from its `_LOC_INT` package. **Another Level Package or File** takes any other one.
3. **Conversation.** Each is listed with its stage and its line count. Conversations without a stage (barks, ambient chatter) are greyed out and hidden by the stage button next to the search field. The picked one shows its stage, and how many lines it has and how many a play-through plays.
4. **Line, or the Whole Conversation.** Its lines are listed with their speaker and length, and a dot marks the lines **Play Through** plays (the first reply at every choice). Click **Import Line E3…** for the picked line, or **Play Through…** for the default path.

<table>
<tr>
<td width="400" valign="top"><img src="docs/ui/conversations.png" width="380" alt="The Conversations panel with the Earth trial conversation picked, numbered 1 to 6"></td>
<td valign="top">

1. The map picked in the level list.
2. Pick the level package that starts the conversation.
3. Pick the conversation. Its stage and line count are shown below.
4. Pick a line. A dot marks the lines **Play Through** plays.
5. **Import Line E0…** imports the picked line.
6. **Play Through…** imports the whole default path.

</td>
</tr>
</table>

The dialog's title names the line or the conversation, and its options are the cutscene's, with **Actors on Marks** under **Cast** (see [Conversations](#conversations)).

**Animations**

An imported Atlas playing its walk, before any animation is imported:

<p><img src="docs/ui/animations.jpg" width="800" alt="Blender with an imported Atlas walking in the viewport, its armature selected, and the Animations panel in the sidebar"></p>

<table>
<tr>
<td width="420" valign="top"><img src="docs/ui/animations-panel.png" width="400" alt="The Animations panel for the Atlas, numbered 1 to 6"></td>
<td valign="top">

1. The selected armature, and how many animation sets fit it.
2. Pick an animation set. A star marks the character's own.
3. The search field is filled with the picked set. Clear it to see the package's other sets.
4. Click a sequence to play it. Tick it to import it.
5. **Preview on Click**, and **Preview** for when it is off.
6. The preview's play/pause and frame, **Keep** to import it, and **✕** to stop it.

</td>
</tr>
</table>

1. **Character.** Select a character's armature, or a mesh bound to it: the panel follows the selection, so with several characters in the scene it always lists the selected one's. A character imported from the sidebar is selected at once. Selecting something else (a camera, a prop, nothing) keeps the last list. The first selection of a character reads its package (a fraction of a second for a level's character), and later ones are instant. The refresh button lists it again, for instance after the asset index changed. The list shows the animation sets made for its skeleton, with how many sequences each has:
   - first, those cooked into its own package (starred): the character's package, or the level it stands in;
   - then the scanned install's other sets whose bones it has (the [asset index](#the-asset-index)), with the sets of its own race code first (`HMF_*` for a human female), then the human sets its race is animated with (the third game has no asari or quarian character sets: they play the human female `HMF_*` sets; turians, salarians, drell and krogan also play the human male `HMM_*` ones), then the other human sets, then everything else that fits (creatures, crowds).

   A set fits when at least half of its tracks are the armature's bones, and it keys at least 8 of them, or half the rig. A door's single `Root` track doesn't count as a character animation. The third game's humanoids (humans, asari, turians, krogan) share one skeleton, so hundreds of sets fit them; type in the filter to narrow the list.
2. **Sequences.** Click a set: its sequences are listed from its package, filtered to that set (clear the filter to see the package's other sets). For a character's own package, the sequences of all its fitting sets are listed at once. The two buttons next to the search field tick or untick the sequences shown.

   **Click a sequence to preview it.** With **Preview on Click** on (the default), clicking a sequence's name plays it on the armature at once, looping, without importing it. The scene's frame range is fitted to it. Clicking another replaces the preview. Ticking a box does not preview. With the option off, use **Preview**. While a sequence previews, the panel shows play/pause, a jump back to the start and the current frame, and two buttons:
   - **Keep** makes the preview an imported Action, saved with the file.
   - **✕** (Stop Preview) removes it, stops playback, and gives the armature back the Action it had and the scene its frame range.

   The preview is an Action named `Preview <set>.<sequence>` with no fake user. Importing replaces it.

   **Additive sequences** (`ADD_*`, such as `ADD_DG_Light_HitReact1`) are small movements the game adds to whatever the character is doing: a flinch, a recoil. On their own they move the reference pose, so some barely show, and the base poses (`ADD_CB_BasePose`) not at all. To play one over another animation, see [Layering an additive animation](#layering-an-additive-animation).
3. Tick the sequences to keep and click **Import N Sequences**. The options are the same as in [Animations](#animations). A sequence the armature already has is not imported again. To import it with other options (another scene frame rate, or **Apply Rate Scale** changed), remove it first.
4. **Actions on *armature*.** The Actions imported (or kept) onto the armature are listed below. Click one to play it: it becomes the armature's Action, and the scene's frame range is fitted to it. The same play/pause row is under the list. The **✕** on a row removes that animation, with its NLA strips, and the bin above the list removes all of them (Ctrl+Z brings them back). Only animations the add-on imported can be removed here. One that another object also uses leaves the list but stays in the file. Actions imported before version 1.3 are listed only while they are the armature's Action.

Under **Another Package or File**, set **Package** (a package name, such as `BioH_Liara_00`, or a `.pcc` path) and click the button next to it to list every set of any package. **Show Sequences**, on a set picked in the **Animations** category, does the same for one set.

### Layering an additive animation

To play a flinch over the idle, as the game does, import both and put them on the armature's NLA tracks in this order:

1. the **additive** Action on the **lower** track, with Blending *Replace*;
2. the **other** Action on the track **above** it, with Blending *Combine*.

The order looks upside down, but Blender's *Combine* and the game multiply the rotations in opposite orders. With the additive Action on top the limbs bend the wrong way.

## Typical character workflow

For example, the Cerberus Atlas:

1. Scan the game, pick **Everything** and type `atlas`. The first hit, *Atlas* (Cerberus), is the whole mech. Click **Import Atlas**.
2. Its armature is selected, and the **Animations** panel lists the 6 sets made for it. The starred ones are its own: click `CRB_ATA_CB_Atlas` for its combat moves (walking, turning, the rocket launch, the orbital drop).
3. Click a sequence, such as `CB_WalkNorth`, to watch it play. **Keep** the ones you want, or tick several and click **Import N Sequences**. Kept and imported sequences are listed under **Actions on Atlas_Armature**, where clicking one plays it again.

A squad mate works the same way: pick **Characters**, choose the *Squad* group, and import *Liara*. The sets of her own package come first, then every other set her skeleton fits (`HMF_*` first).

For a package on disk, use **File → Import → Mass Effect Models**, then **File → Import → Mass Effect Animations** with the armature selected.

## Conventions

- **Units and axes:** UE3 is left-handed, Z-up, in centimetres. Imports are converted to Blender's right-handed, Z-up metres by mirroring Y and scaling by 0.01.
- **Normals:** custom split normals come from the game's packed tangent-space normals. Normal maps are converted from DirectX to OpenGL convention (green channel flipped). Legendary Edition normal maps stored as BC7 have their green channel flipped without decoding. In most blocks the flip is exact. In the rest it is off by up to 8/255, which doesn't show in shading.
- **Materials:** cooking strips a material's node graph. Materials are translated from the Legendary Edition's authored graphs where available, hand-built for many master materials, and otherwise rebuilt from their parameters as a generic Principled BSDF. These are approximations, not exact matches with the game. Each material records its master material in the `me3_master` custom property. See [docs/materials.md](docs/materials.md).
- **Original data:** armatures store the UE3 reference skeleton in the custom properties `me3_bone_names` and `me3_ref_bones_json`. Animation import uses these for retargeting.

## Limitations

- Only LOD0 is imported for static and skeletal meshes.
- Collision, Kismet/sequence logic, particle systems, lens flares, height fog, sky lights, Mass Effect 1's sun sprites (`BioSunActor`), BSP geometry, run-time decals (impacts) and post-process volumes are not imported. Placed decals are imported (see **Decals**), but only on the surfaces the game cooked them onto: a decal with no cooked surfaces (on terrain, BSP or a moved mesh) is left out. Terrain foliage is drawn anew, not in the game's exact pattern (see **Foliage**).
- Now and then a surface comes in plain or in the wrong colours, because the add-on can't find the material it is based on. See [when a material comes in plain or wrong](docs/materials.md#when-a-material-comes-in-plain-or-wrong).
- Ambient poses cover Mass Effect 3's characters, Mass Effect 2's lite pawns, the characters the looping Matinee vignettes of the three games put to work, and the meshes the three games pose with an animation node. Characters at action stations (most of Mass Effect 1's and Mass Effect 2's `BioPawn`s) stay in their reference pose. A vignette that walks its actor along a path loops in place where the path starts. The heads of Mass Effect 3's crowd actors (`SFXSkeletalMeshActor`) are missing, because the game picks them at run time.
- Additive animations (`ADD_*`) are added to the reference pose, not to the sequence the game plays them over: layer them yourself (see [Layering an additive animation](#layering-an-additive-animation)). Those imported with version 1.5.0 or older fold the character up: import them again, and the new ones take their place.
- Morph targets are not imported as shape keys. Morph heads (`BioMorphFace`) are applied to the head mesh itself, so a face can't be blended back to the base head.
- The original 2007 and 2010 PC releases of Mass Effect 1 and 2 are not read, only their Legendary Edition versions. The Legendary Edition needs Windows, for the game's Oodle DLL.
- Gestures, in cutscenes and conversations, follow the data's timing and weights, but the game's own blending is native code. A walking gesture steps the character away and back again, and new poses are held rather than looped. The second game's generic standing idle (`HMM_DL_StandingDefault` `DL_Idle`) is found only where a level cooks it in.
- Cutscenes don't import yet:
  - facial animation (FaceFX)
  - actors the game spawns at run time (the shuttles and husks in the Normandy's arrival), so some shots still frame empty sky
  - the particles of emitters
  - material parameters of instances the game hands the cutscene at run time (the Geth Consensus)
  - lights' moves, fog, bloom and other post-process tracks
  - sound and subtitles

  Moved actors far from any level light (the Normandy in the sky) render dark: the game lights them with a light environment that isn't rebuilt for them.
- Cutscenes were built and checked against Mass Effect 3. In the first two games they import their cameras and the actors placed in the level. But more of those games' characters are handed to the cutscene while the game runs, and those are missing.
- Conversations: lip sync, voice and subtitles are not imported. The stage cameras' stored height, pitch and yaw adjustments are applied, but the game's automatic height adjustment is not. In the first game, who stands on `Node3` and `Node4` is inferred from the speaker list, and squad mates the line doesn't name are not built. Depth of field on stage cameras looks softer than in the game (see *Depth of Field* above). In the second game the speakers are listed by number.
- Light intensities are rough conversions, so expect to re-balance lighting. Each light keeps its UE3 `me3_brightness`, `me3_radius` and `me3_falloff_exponent` as custom properties. Lights end at their UE3 radius in EEVEE (*Custom Distance*), but Cycles ignores that setting. For the in-game look, use **Light-Maps** instead of re-balancing (see [Getting the in-game look](#getting-the-in-game-look)).
- Light-maps add no specular highlight, and their overall brightness hasn't been checked against the game (see [ROADMAP.md](docs/ROADMAP.md), N7).
- **Large levels are big scenes.** A whole hub with all sub-levels (for example `BioP_Nor`: 111 sub-levels, 12k instances, ~600 materials) imports in about 8 seconds and 1.6 GB of RAM with default options. With characters it takes 15 seconds and 2.3 GB (Blender 5.2, 1024 px textures). Progress is shown in the status bar and the console. Textures are decoded only when first displayed, so the remaining cost lands when you switch to Material Preview or Rendered shading: Blender then compiles every material and uploads every texture. For big maps, inspect in Solid shading first, or import individual `BioA_*` sub-levels.
- Items that fail to import (a mesh, texture, material, actor or animation) are skipped so the rest of the import can finish. The import then shows a warning with the number of failures, and lists each one in the console (**Window → Toggle System Console**). Level imports also print one progress line per sub-level there.
