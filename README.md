# Mass Explorer

**Mass Explorer** is a Blender 5.x extension that imports **Mass Effect Legendary Edition** (Mass Effect 1, 2 and 3) straight from an installed copy of the game. It parses the game's packages in pure Python and NumPy, so you don't need any external tools, converters or Legendary Explorer exports. It only imports: nothing is ever written back to game files.

## What it imports

| | |
| --- | --- |
| **Levels** | Whole maps, listed by their in-game names (*Omega*, *Horizon: Sanctuary*), with their streaming sub-levels (including the areas hub levels stream in turn): meshes, characters, lights (with their lighting channels), terrain, foliage, decals and cinematic stages, organised into collections. Optional baked light-maps give the in-game look without re-lighting |
| **Assets** | The game's models, found by one search or browsed by category: whole characters as the game puts them together (body, head, hair, helmet, armour), the single parts they are made of, weapons with their in-game names, vehicles, props, architecture, effects, AnimSets and prefabs (groups of actors the levels place together) |
| **Models** | Static meshes, and skeletal meshes with their armatures, weights and sockets. Heads, hair and headgear are bound to the body, armour plates, shields and the Atlas's canopy follow their bones, and characters get their customised faces (morph heads). Optionally split into one object per bone, to select a model's parts on their own |
| **Materials** | Node materials with block-compressed textures packed into the `.blend`. Hand-built graphs for many master materials, and the Legendary Edition's authored material graphs translated into Blender nodes |
| **Animations** | AnimSequences as Blender 5 layered Actions, picked one by one or imported in bulk. An imported character lists the animation sets made for its skeleton, its own package's first; click a sequence to watch it play before importing it. Placed characters can loop their in-game idle |
| **Cutscenes** | Matinee cameras with focal length, depth of field and director's cuts, plus animated characters and props, gestures, light rigs, moved actors, emitters, and keyed materials and lights |
| **Conversations** | Stage conversation lines, one at a time or played through, with the stage cameras and the characters on their marks. A cutscene's Shepard can wear the face from one of your saves |

The original 2007 and 2010 PC releases of Mass Effect 1 and 2 are not supported. Mass Effect 3 (PC, 2012) is supported. To see what isn't imported yet, read [Limitations](USAGE.md#limitations).

> Note: The add-on was once called *Mass Effect 3 Importer* and developed from there. Its extension id (`io_scene_me3`), operators (`import_scene.me3_*`), node groups (`ME3 …`) and custom properties (`me3_*`) keep those names, so existing scripts and `.blend` files keep working. It is not related to the ME3Explorer or Legendary Explorer modding tools.

## Requirements

| | |
| --- | --- |
| Blender | 5.0 or newer (developed and tested on **5.2.2 LTS**) |
| Game | Mass Effect 3 (PC, 2012), or Mass Effect Legendary Edition (PC) |
| Python packages | None: Blender's bundled Python and NumPy are enough |
| Legendary Edition | Windows only: the add-on loads the game's own Oodle DLL (`oo2core_8_win64.dll`) from the install |

DLC is read in place, from the 2012 game's `Default.sfar` archives or the Legendary Edition's DLC folders. You don't need to unpack anything first.

## Installation

1. Get `io_scene_me3-<version>.zip`, or build one yourself (see [Development](docs/development.md#building-the-extension-zip)).
2. In Blender, go to **Edit → Preferences → Get Extensions → ⌄ → Install from Disk…** and pick the zip.
3. Enable **Mass Explorer** if Blender doesn't enable it for you.

## Quick start

1. Open **3D Viewport → Sidebar (N) → Mass Explorer** and set **Folder** to your game folder.
2. Click **Scan Game Installation**. The first scan of a game also sorts its models into categories in the background (10 to 30 seconds; at once for an unmodded Legendary Edition, whose indexes come with the add-on). New scenes and later Blender sessions get the scan back without scanning again.
3. Keep **Levels** in the drop-down: pick a map by its in-game name and click **Import**; *Sub-Levels* and *What to Import* below it are folded and can stay as they are. Or pick **Everything** and search the game's assets by name (*Atlas*, *Garrus*, *shuttle*), or browse **Characters**, **Weapons**, **Vehicles**, **Props** and the other categories.
4. An imported character is listed in the **Animations** sub-panel with the animation sets made for it: click a sequence to watch it play, and import the ones you keep. The **Cutscenes** and **Conversations** sub-panels list what plays in the picked map, step by step. **File → Import** takes any `.pcc` file.

How things are built (texture sizes, placement, viewport hiding, animation speed) is set once in **Preferences → Add-ons → Mass Explorer**; the gear in the sidebar's header opens it.

The [usage guide](USAGE.md) walks through each import in detail.

## Settings

### Game location

| Setting | Where | Notes |
| --- | --- | --- |
| Folder | Sidebar, per scene | Takes priority over the preference. Leave it empty to use the preference |
| Game Installation Path | Preferences → Add-ons → Mass Explorer | If neither path is set, the add-on searches the standard Steam, Origin and EA App folders |
| Game | Sidebar | *Auto*, *Mass Effect 1*, *2* or *3*: which game of a Legendary Edition install to list. *Auto* picks Mass Effect 3 |

The root can be the Mass Effect 3 folder, its `BIOGame` folder, the `Mass Effect Legendary Edition` folder, or one game's folder inside it (`…\Game\ME1`).

### Level import options

The options marked *(preference)* are in the add-on preferences and apply to every import; the others are in the sidebar, per scene.

| Option | Default | Effect |
| --- | --- | --- |
| Streaming Sub-Levels | On | Import the ticked streaming sub-levels |
| Design Levels | On | Include design sub-levels (`BioD_*`, and Mass Effect 1's `_DSG`/`_PLC`/`_CIN`) |
| Static / Skeletal Meshes, Lights | On | Toggle each actor type |
| Name Objects After Their Mesh *(preference)* | On | Name objects after their mesh instead of their actor |
| Terrain | On | Terrain as one mesh with blended layers |
| Full-Detail Terrain *(preference)* | Off | Keep every vertex of large terrains, which otherwise use every second one |
| Foliage | On | Terrain and foliage-volume plants as Geometry Nodes instances |
| Decals | On | Placed decals on the surfaces they cover |
| Hide Lights in the Viewport *(preference)* | Off | Hide point and spot lights in the viewport (they still render) |
| Characters | Off | Also import the placed characters and their parts |
| Characters Play Their Idles *(preference)* | On | Pose placed characters and props in their in-game idle |
| Actors Hidden at Level Start *(preference)* | Off | Also import actors hidden at level start, in an excluded collection |
| Cinematic Stages *(preference)* | Hide | *Hide*, *Skip* or *Import* conversation stages and their cameras |
| Materials | On | Build node materials and pack textures |
| Light-Maps | Off | Import the baked lighting |
| Hide Volumetrics in the Viewport *(preference)* | On | Hide light shafts, glow shells and fog sheets in the viewport (they still render) |
| Level Textures *(preference)* | 1024 | Largest mip imported: 512 to 4096 px |

For each option's full behaviour, see [USAGE.md](USAGE.md#level-options). Assets browsed by category, cutscenes, conversations, models and animations have options of their own. They are listed in [USAGE.md](USAGE.md#asset-import-options) and [USAGE.md](USAGE.md#file--import-menu).

### Environment variables

| Variable | Effect |
| --- | --- |
| `ME3_GRAPH_MATERIALS` | Which materials use the authored material graphs: `auto` (default), `all` or `off`. See [Materials](docs/materials.md#authored-material-graphs) |
| `ME3_GRAPH_ARCHIVES` | Extra folders of graph archives (separated by `;`), which take priority over the bundled ones |
| `OODLE_DLL` | Path to an `oo2core_8_win64.dll` to use instead of the game's own copy (Legendary Edition only) |

## Documentation

- [USAGE.md](USAGE.md): the full user guide, covering every option, baked lighting, the asset categories, cutscenes, conversations, conventions and limitations
- [docs/materials.md](docs/materials.md): how materials are rebuilt, the authored graphs, and the hand-built masters
- [docs/development.md](docs/development.md): development setup, tests, building and project layout
- [docs/](docs/README.md): file formats, importer architecture, roadmap and the record of finished work

## License

GPL-3.0-or-later. The full text is in [LICENSE](LICENSE).

**Material graphs.** The files in `material_graphs/` are repacked from LegendaryExplorer's material graph archives (`LegendaryExplorerCore/Embedded/LE{1,2,3}MaterialGraphArchive.zip`), by [ME3Tweaks](https://github.com/ME3Tweaks) and the [LegendaryExplorer contributors](https://github.com/ME3Tweaks/LegendaryExplorer/graphs/contributors), distributed under the GNU General Public License v3.0. The reader in `me3_io/material_graph.py` is a port of LegendaryExplorer's `MaterialGraphArchive`, `MaterialGraphColumns`, `MaterialGraphPayload` and `MaterialGraphPropertyCodec` (`LegendaryExplorerCore/Shaders/`), under the same licence. Thanks to the LegendaryExplorer team for recovering the authored graphs.

Mass Effect is a trademark of Electronic Arts Inc. This project is not affiliated with or endorsed by EA or BioWare. It contains no game assets (meshes, textures, sounds or animations). The only game-derived data is the material node graphs described above, as LegendaryExplorer publishes them. You need your own legally obtained copy of the game.
