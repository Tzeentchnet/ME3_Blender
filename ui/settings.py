"""The add-on preferences: how things are imported, set once and kept for every file and session.

The sidebar keeps what changes from one import to the next (which level, which sub-levels, what of
it); these say how it is built and are read through get_settings. Up to version 1.4.0 a
scene held them itself: those values are ignored.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Optional

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty

# The add-on's module name, which its preferences are registered under
ADDON_ID = __package__.rsplit(".", 1)[0]

# ---- what the options do (the file importers' dialogs show the same) ----

BAKED_LIGHTING_DESC = (
    "Import the game's baked light-maps onto level meshes, for the in-game look without re-lighting. "
    "Lights already baked into them stop lighting light-mapped meshes (light linking). Needs materials"
)
HIDE_VOLUMETRICS_DESC = (
    "Hide light shafts, glow shells and fog sheets in the viewport (the outliner's eye; Alt+H "
    "shows them again). They still render"
)
TERRAIN_DESC = "Build Terrain actors (the first game's uncharted worlds) as meshes, their layers blended by the game's weight maps"
TERRAIN_FULL_DESC = (
    "Keep every vertex of large terrains, and all of their foliage. Off, grids over about a million "
    "vertices keep every second (or fourth) vertex: the first game's 2049 x 2049 grids become "
    "1025 x 1025, and a terrain's foliage is thinned to a million instances"
)
DECALS_DESC = (
    "Build DecalActors (signs, stains, scorch marks) from the surface pieces the game cooked for them, "
    "clipped as the game's decal shader clips them and lifted a millimetre off the surface"
)
FOLIAGE_DESC = (
    "Import foliage as Geometry Nodes instances: the meshes terrain layers scatter (grass, ferns, "
    "rocks; placed by the game's rules, as the game makes them at run time) and the instances "
    "FoliageFactory volumes store (the third game; exact). With Full Detail off, a terrain gets at "
    "most a million instances"
)
HIDE_LIGHTS_DESC = (
    "Hide point and spot lights in the viewport (the outliner's eye; Alt+H shows them again). "
    "Hidden lights don't light Material Preview or Rendered shading, but still light final renders"
)
MESH_NAMES_DESC = (
    "Name static mesh objects after their mesh (Water_RetinerWall02) instead of their actor "
    "(StaticMeshActor_SMC_1399). The actor name is kept in the me3_actor custom property"
)
INCLUDE_HIDDEN_DESC = (
    "Also import actors hidden at level start (mostly props Kismet shows during scenes). "
    "They go into an excluded <level>_Hidden collection"
)
IGNORE_CHARACTERS_DESC = (
    "Skip character actors (pawns and cinematic stunt actors with a character rig) together with "
    "their heads, hair, headgear and held props. Skeletal props such as doors are still imported"
)
AMBIENT_POSES_DESC = (
    "Loop the idle each placed character plays in the game instead of its reference pose: the pose "
    "of its ambient performance (arms crossed, typing at a console, an omni-tool scan) or its default "
    "pose in the third game, a lite pawn's anim tree idle in the second, the pose a looping Matinee "
    "vignette gives it (crew at their stations, guards at the ready) in any. The idle must be cooked "
    "into the map. Also closes shuttle doors and settles other skeletal props that have a default pose"
)
CINEMATIC_STAGES_DESC = (
    "Cinematic BioStage rigs (the armatures conversations and cutscenes play on), anything attached to "
    "them, and each stage's cameras and performer marks"
)
CINEMATIC_STAGES_ITEMS = (
    ("IMPORT", "Import", "Import BioStage rigs, their cameras and marks with the rest of the level"),
    ("HIDE", "Hide", "Put BioStage rigs, their cameras and marks in an excluded <level>_Stages collection: out "
     "of the viewport and renders until you tick it in the outliner"),
    ("SKIP", "Skip", "Leave BioStage rigs, their cameras and marks out of the import"),
)
TEX_SIZE_ITEMS = (
    ("512", "512 px (Fast)", "Cap imported textures at 512 px"),
    ("1024", "1024 px (Balanced)", "Cap imported textures at 1024 px"),
    ("2048", "2048 px (High)", "Cap imported textures at 2048 px"),
    ("4096", "4096 px (Max)", "Cap imported textures at 4096 px"),
)
SPLIT_PARTS_DESC = (
    "Split each skeletal mesh into one object per bone, from its vertex groups: each face goes to the bone "
    "that weights it most. The parts can then be selected on their own in the Outliner and the viewport, and "
    "still move with the armature. Static meshes have no vertex groups and stay whole"
)
PUSH_TO_NLA_DESC = (
    "Also put each imported Action on its own muted NLA track, so a batch can be browsed and blended "
    "in the NLA editor"
)


class ME3AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = ADDON_ID

    me3_root: StringProperty(
        name="Game Installation Path",
        description="Mass Effect 3 folder (the one containing BIOGame), or a Mass Effect Legendary Edition folder. "
        "Used when the sidebar's Folder is empty",
        subtype="DIR_PATH",
        default="",
    )

    # -- levels -------------------------------------------------------------------------------
    max_texture_size: EnumProperty(
        name="Level Textures", description="The largest texture size a level import uses", items=TEX_SIZE_ITEMS,
        default="1024",
    )
    mesh_names: BoolProperty(name="Name Objects After Their Mesh", description=MESH_NAMES_DESC, default=True)
    hide_volumetrics: BoolProperty(
        name="Hide Volumetrics in the Viewport", description=HIDE_VOLUMETRICS_DESC, default=True
    )
    hide_lights: BoolProperty(name="Hide Lights in the Viewport", description=HIDE_LIGHTS_DESC, default=False)
    terrain_full_detail: BoolProperty(name="Full-Detail Terrain", description=TERRAIN_FULL_DESC, default=False)
    ambient_poses: BoolProperty(name="Characters Play Their Idles", description=AMBIENT_POSES_DESC, default=True)
    include_hidden: BoolProperty(name="Actors Hidden at Level Start", description=INCLUDE_HIDDEN_DESC, default=False)
    cinematic_stages: EnumProperty(
        name="Cinematic Stages", description=CINEMATIC_STAGES_DESC, items=CINEMATIC_STAGES_ITEMS, default="HIDE"
    )

    # -- characters, weapons, props -------------------------------------------------------------
    asset_max_texture_size: EnumProperty(
        name="Asset Textures", description="The largest texture size an imported character, weapon or prop uses",
        items=TEX_SIZE_ITEMS, default="2048",
    )
    asset_at_cursor: BoolProperty(
        name="Place at the 3D Cursor", description="Place imported assets at the 3D cursor, else at the origin",
        default=True,
    )
    asset_in_row: BoolProperty(
        name="Several Side by Side",
        description="Several assets: line them up along X, a little apart, instead of on top of each other",
        default=True,
    )
    asset_sockets: BoolProperty(
        name="Sockets",
        description="Add each skeletal mesh's sockets (weapon, prop and effect attachment points) as empties "
        "parented to their bones",
        default=True,
    )
    asset_split_parts: BoolProperty(name="Split into Parts", description=SPLIT_PARTS_DESC, default=False)
    asset_outfit: BoolProperty(
        name="Whole Outfits",
        description="A character part: also import the parts the game puts together with it (a body's head and "
        "hair, a head's body), bound to the body's armature. Read from the game's own actors",
        default=True,
    )
    asset_prefab_centered: BoolProperty(
        name="Prefabs at the Origin",
        description="A prefab: move its contents so their middle sits at the origin (standing on it), instead of "
        "where its saved actors put them, which is often their place in the level the prefab was made from",
        default=False,
    )

    # -- animations ---------------------------------------------------------------------------
    anim_preview: BoolProperty(
        name="Preview on Click",
        description="Clicking a sequence plays it on the armature at once, without importing it (the next click "
        "replaces it). Keep or Import makes it an Action",
        default=True,
    )
    anim_apply_rate_scale: BoolProperty(
        name="In-Game Speed",
        description="Play each sequence at its in-game speed (RateScale). Off keeps the raw 30 fps timing",
        default=True,
    )
    anim_fit_scene_range: BoolProperty(
        name="Fit Scene Frame Range",
        description="Set the scene's frame range to the last imported Action. The scene frame rate is never changed",
        default=True,
    )
    anim_push_to_nla: BoolProperty(name="Push to NLA Tracks", description=PUSH_TO_NLA_DESC, default=False)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "me3_root")

        col = _section(layout, "Levels", "WORLD")
        col.prop(self, "max_texture_size")
        col.prop(self, "cinematic_stages")
        col = col.column(heading="Import")
        col.prop(self, "ambient_poses")
        col.prop(self, "include_hidden")
        col.prop(self, "terrain_full_detail")
        col.prop(self, "mesh_names")
        col = col.column(heading="Hide")
        col.prop(self, "hide_volumetrics", text="Volumetrics in the Viewport")
        col.prop(self, "hide_lights", text="Lights in the Viewport")

        col = _section(layout, "Characters, Weapons and Props", "OUTLINER_OB_ARMATURE")
        col.prop(self, "asset_max_texture_size")
        sub = col.column(heading="Place")
        sub.prop(self, "asset_at_cursor", text="At the 3D Cursor")
        sub.prop(self, "asset_in_row")
        sub.prop(self, "asset_prefab_centered")
        sub = col.column(heading="Build")
        sub.prop(self, "asset_sockets")
        sub.prop(self, "asset_split_parts")
        sub.prop(self, "asset_outfit")

        col = _section(layout, "Animations", "ACTION")
        col = col.column(heading="Sequences")
        col.prop(self, "anim_preview")
        col.prop(self, "anim_apply_rate_scale")
        col.prop(self, "anim_fit_scene_range")
        col.prop(self, "anim_push_to_nla")


def _section(layout, title: str, icon: str):
    layout.separator()
    layout.label(text=title, icon=icon)
    return layout.column()


# What get_settings returns when the add-on isn't enabled in the preferences (a script that
# registers the package itself): the defaults, which the script may set
_UNREGISTERED: Optional[SimpleNamespace] = None


def get_settings(context=None):
    """The add-on preferences, or an object with their defaults where the add-on has none."""
    global _UNREGISTERED
    ctx = context or bpy.context
    addon = ctx.preferences.addons.get(ADDON_ID)
    if addon is not None and addon.preferences is not None:
        return addon.preferences
    if _UNREGISTERED is None:
        names = ME3AddonPreferences.__annotations__
        _UNREGISTERED = SimpleNamespace(
            **{p.identifier: p.default for p in ME3AddonPreferences.bl_rna.properties if p.identifier in names}
        )
    return _UNREGISTERED


def settings_owner(context=None):
    """The preferences as something a layout can draw, or None (see get_settings)."""
    settings = get_settings(context)
    return settings if isinstance(settings, bpy.types.AddonPreferences) else None
