# Materials

Cooking strips a material's node graph: a cooked package keeps the material's parameters and its compiled shaders, not the graph an artist built. The importer rebuilds each material in one of three ways, in this order:

1. **An authored graph**, translated into Blender nodes, from LegendaryExplorer's recovered graph archives (see below).
2. **A hand-built graph** for a known master material. Many of these are translated from the game's compiled shaders and checked against them.
3. **A generic Principled BSDF**, guessed from the parameter and texture names.

None of these is an exact match with the game. Each material records its master material in the `me3_master` custom property.

## Authored material graphs

[LegendaryExplorer](https://github.com/ME3Tweaks/LegendaryExplorer)'s Beta branch ships the authored graphs of the Legendary Edition's materials, recovered so that they recompile to the game's own shaders. The add-on includes them in its `material_graphs` folder (`LE1.graphs.xz`, `LE2.graphs.xz`, `LE3.graphs.xz`, taken from the Beta branch on 2026-12-11; see the [license](../README.md#license)), and translates a material's real graph into Blender nodes. The 2012 game uses the third game's graphs, matched by material path.

The `ME3_GRAPH_MATERIALS` environment variable chooses which materials use a graph:

| Value | Materials translated from their graph |
| --- | --- |
| `auto` (default) | Every material with a graph, except masters whose hand-built node graph was translated from the game's shaders and checked against them |
| `all` | Every material with a graph |
| `off` | None: hand-built and generic graphs only |

To keep archives outside the add-on, set `ME3_GRAPH_ARCHIVES` to their folder. Separate several folders with `;` on Windows. Archives found there take priority over the bundled ones. To update the bundled archives, see [Development](development.md#updating-the-material-graph-archives).

## Hand-built master materials

**Mass Effect 3**

- `ME3_OPAQUE_MM`, `Placeable_MM`, the `LD_Hardsurfaces_MM` family, Thessia's `FrameWindow_Mat`
- Translucent water, and Thessia's reflective water (`Water_Cheap`, translated from the game's compiled shader, with its cube map read as an environment image)
- The smoke-plume cards (`Smoke_Card_static` / `Smoke_Card_new`, translated from the game's compiled shader)
- `MultiPlayer_MASTER_MAT`, `VertexBlend_Surface2Ice_MM`, and the snow-pile, fog-sheet and volumetric glow materials

**Mass Effect 1 and 2**

- `Opaque_MM`, which the third game's Normandy also uses

**Mass Effect 1**, translated from the Legendary Edition's compiled shaders:

- Props and consoles: `APL__MASTER__Mat` / `APL__Interactive__Mat`, crates, cargo containers, ore deposits, the world-interaction marker (`WI_Mat`), hologram cards (`Blank`), elevator consoles, containment cells
- Armour (`HMM_ARM_MASTER_MAT`), helmets (`HMM_HGR_MASTER_MAT`), breathers, clothes (`HMM_CTH_MASTER_MAT`), krogan and turian armour
- Caps and their badges (`HMN_HAT_MASTER_MAT`, `HMM_HAT_Cap_Decal_MASTER_MAT`)
- The geth, combat drones, geth drones, rachni workers and soldiers
- The VI holograms and their eyes

Where the second game compiles the same shaders, these masters cover it too: armour, breathers, caps and badges, cargo containers, the geth, geth drones and elevator consoles. The VI holograms and their eyes cover all three Legendary Edition games.

**All three games**

- The armour and clothing tint masters (`TNT_ARM_MASTER_MAT`, `TNT_MASTER_MAT`), translated from each game's compiled shaders. Their tint colours are `ME3 Param` nodes you can change to recolour an outfit.
- The krogan, turian and salarian heads and eyes, translated from each game's compiled shaders, the 2012 game's included.

**Characters**

- Hair, eyelashes, eyes and helmet visors get their own graphs.
- Morph-head faces and scalps get their own graphs too. Their grey maps take the character's skin tone, freckles and hair colour. Hair and heads are translated from the game's compiled shaders.
- Head masters get a light subsurface term from their skin transmission colour.

## Generic materials and fallbacks

- Everything else falls back to a generic diffuse / normal / specular / emissive Principled BSDF, guessed from parameter and texture names. When no texture is named as the colour, the first one that isn't a normal map or a distortion (UV-warp) texture is used.
- A texture stored in a normal-map format is always treated as a normal map, whatever its name says.
- Materials with no textures and no parameters left (screens, light panels) become dark gloss or white emission.
- Masked materials clip only when their master wires an opacity mask. Masked materials whose diffuse has no alpha (foliage, decals) cut out with the channel of their separate mask texture that the master records.
- Unlit materials show only their emission, so neither lamps nor light-maps brighten them.
- The first two games use other masters than the third, so more of their materials fall back to the generic graph.

### When a material comes in plain or wrong

A cooked material instance holds only what it changes; the rest of its textures and defaults are in its master, often in another package of the map. When the importer can't find the master, it builds the material from the instance alone: often plain white, with few or no textures, or with the wrong one as the colour. Level imports search every package of the map for it, and so do assets, prefabs, cutscenes and conversations imported on their own.

To check a material, look at its custom properties: `me3_master` names the master that was found, and `me3_graph` the authored graph, if one was used. What can still go wrong:

- **The material names no master, or the add-on can't tell which map the package belongs to.** It goes by the package's name, so for `BioD_Cit002_*`, which `BioP_CitCas` streams, it searches only the packages of the same name. Tick such a sub-level under its map in the sidebar's level list. This is rare: in a sample of 250 listed meshes per Legendary Edition game, one mesh was left without a master, an unused one in Mass Effect 2 (`HMF_ARM_TRM_MDL_old`).
- **The package is a loose file, such as a mod's, and no install of its game is set or found.** The importer then has only the files beside it to search. Set the game folder.
- **The material came with an older version of the add-on.** Import the asset or level again: materials are rebuilt when the add-on's graphs have changed since.

## Textures and parameters

- Textures are packed into the `.blend` as DDS. DXT1/3/5, BC5/3Dc and the Legendary Edition's BC7 stay block-compressed. V8U8, G8, A8R8G8B8 and FloatRGBA are decoded.
- Textures use Blender's *Channel Packed* alpha mode, because the game stores masks rather than transparency in most alpha channels. Each texture follows its wrap/clamp setting.
- The parameters a graph reads are nodes named `ME3 Param <parameter>` (RGB for colours, Value for numbers). Cutscenes key these nodes (see [Keyed Materials](../USAGE.md#lighting-and-materials)).
- Material instances that the first two games create on an actor have no name of their own. They are named after their parent material and the actor (`HMM_ARM_MEDa_MAT_1a.BioPawn_1`).
