# Development

## Development install

Clone the repository and link it into your extensions folder, so your edits take effect after a Blender restart:

```powershell
# Windows (run from an elevated prompt or with Developer Mode enabled)
New-Item -ItemType SymbolicLink `
  -Path "$env:APPDATA\Blender Foundation\Blender\5.2\extensions\user_default\io_scene_me3" `
  -Target "F:\path\to\ME3_Blender"
```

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

| Variable | Used by |
| --- | --- |
| `ME3_ROOT` | The 2012 game's folder, for the Mass Effect 3 parser and Blender tests |
| `LE_ROOT` | The Legendary Edition folder, for the Legendary tests |
| `ME3_TEST_OUT` | Where the Blender tests save their `.blend` files |

## Building the extension zip

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" --command extension build --source-dir . --output-dir dist
```

`blender_manifest.toml` leaves `tests/`, `docs/`, `tools/`, `dist/` and dot-files out of the package. `material_graphs/` and `asset_indexes/` are included.

## Updating the material graph archives

The bundled archives in `material_graphs/` come from [LegendaryExplorer](https://github.com/ME3Tweaks/LegendaryExplorer) (see [Materials](materials.md#authored-material-graphs)). To update them from a newer LegendaryExplorer:

1. Download `LE1MaterialGraphArchive.zip`, `LE2MaterialGraphArchive.zip` and `LE3MaterialGraphArchive.zip` from `LegendaryExplorer/LegendaryExplorerCore/Embedded/` on the Beta branch.
2. Run `pip install brotli`, then `python tools/convert_graph_archives.py <folder with the zips>`.

The script overwrites the files in `material_graphs`. LegendaryExplorer compresses its archives with Brotli, which Blender's Python can't read, so they are repacked once as LZMA.

## Updating the shipped asset indexes

`asset_indexes/LE1.assets.xz`, `LE2.assets.xz` and `LE3.assets.xz` are the Legendary Edition games' [asset indexes](../USAGE.md#the-asset-index), which a first scan uses instead of reading the install's packages. Build them again after changing `INDEX_VERSION`, the categories or groups, or anything else an index holds (the unit test `test_shipped_indexes_are_current` fails until you do):

```powershell
python tools/build_asset_indexes.py "<Mass Effect Legendary Edition folder>"
```

Use an unmodded install: the script skips a game with `DLC_MOD_*` folders, but can't see replaced packages. Each game takes 50 to 100 seconds: after the package tables it reads each animation set's bone names (`read_rigs`, a few hundred packages read whole), then the character outfits and the meshes each character template wears (`read_outfits`, the packages holding two character parts or more, about 800).

## Updating the levels' in-game names

`me3_io/level_names.json` holds the place and mission names of the Legendary Edition's maps. Every name is one of the games' own English strings (the tool's docstring says which tables they come from). To read them again:

```powershell
python tools/build_level_names.py "<Mass Effect Legendary Edition folder>"
```

The names are not part of the asset indexes, so those needn't be built again.

## Project layout

| Path | Purpose |
| --- | --- |
| `__init__.py` | Extension entry point: File → Import menu entries, registration |
| `me3_io/` | Blender-independent readers: game profiles (`game.py`), `.pcc` packages, `.sfar` DLC archives, `.tfc` texture caches, UE3 properties, meshes, textures, materials, animations, levels, light-maps, the asset index that sorts a game's models into categories (`asset_index.py`), whole characters (`characters.py`, `appearance.py`, `attachments.py`) and the levels' in-game names (`level_names.py`) |
| `blender_import/` | Scene construction: coordinate conversion, and the mesh/armature, character, material, animation, level, baked-lighting, terrain, foliage, decal, cutscene and conversation builders |
| `ui/` | Operators (`operators.py`), the Mass Explorer sidebar panels (`panels.py`), the add-on preferences (`settings.py`), the asset browser's index jobs and operators (`assets.py`, `placing.py`), and the animation preview (`preview.py`) |
| `tools/` | `convert_graph_archives.py`: repacks LegendaryExplorer's material graph archives; `build_asset_indexes.py`: builds the shipped asset indexes; `build_level_names.py`: builds the table of the levels' in-game names (not part of the extension zip) |
| `material_graphs/` | LegendaryExplorer's material graph archives, repacked (`LE<n>.graphs.xz`) |
| `asset_indexes/` | The Legendary Edition games' asset indexes (`LE<n>.assets.xz`) |
| `tests/` | `unit/`: game-free pytest suite. Parser and Blender integration scripts (need a game install) |
| `docs/` | File formats, importer architecture, materials, roadmap and work record; the renders (`images/`) and panel screenshots (`ui/`) the README and usage guide show |

For the module-by-module structure, see [Importer architecture](importer-architecture.md).
