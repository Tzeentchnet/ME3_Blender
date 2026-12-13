"""Blender 5.2 View3D N-Panel and property group for the Mass Effect importer.

The Mass Explorer tab, top to bottom:

    Mass Effect Importer   the game folder and Scan; then a browser of what the install holds:
                           its maps (with their sub-levels and level options) or one asset
                           category (characters, weapons, vehicles, props, ...) with its options
      Animations           the animation sets made for the selected armature (an imported
                           character's are listed at once), a set's sequences, onto the armature
      Cutscenes            the picked map's packages with cutscenes, a package's cutscenes
      Conversations        the picked map's packages with conversations, a conversation's lines
      Import From Files    a level, a package's models or animations from a .pcc picked on disk
"""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from ..me3_io import asset_index as ai
from .assets import (
    LEVELS,
    asset_filter,
    asset_group_items,
    current_index,
    current_job,
    fill_asset_items,
    kind_icon,
    request_restore,
    rig_anim_picked,
    target_armature,
    shown_asset_items,
    ticked_or_active,
)
from .preview import action_shown, draw_transport, on_action_picked, on_sequence_picked, preview_action
from .operators import (
    AMBIENT_POSES_DESC,
    BAKED_LIGHTING_DESC,
    CINEMATIC_STAGES_DESC,
    CINEMATIC_STAGES_ITEMS,
    DECALS_DESC,
    FOLIAGE_DESC,
    GAME_ITEMS,
    HIDE_LIGHTS_DESC,
    HIDE_VOLUMETRICS_DESC,
    IGNORE_CHARACTERS_DESC,
    INCLUDE_HIDDEN_DESC,
    MESH_NAMES_DESC,
    PERSISTENT_KINDS,
    PUSH_TO_NLA_DESC,
    SPLIT_PARTS_DESC,
    TERRAIN_DESC,
    TERRAIN_FULL_DESC,
    TEX_SIZE_ITEMS,
    get_game,
    get_me3_root,
    get_resolver,
    list_conversations_into,
    list_cutscenes_into,
    refresh_conversation_lines,
    refresh_sublevel_list,
)


def anim_item_shown(item, text: str) -> bool:
    text = text.strip().lower()
    return not text or text in item.name.lower()


def cutscene_item_shown(item, props) -> bool:
    return anim_item_shown(item, props.cutscene_filter) and (item.cameras > 0 or not props.cutscene_cameras_only)


def level_item_shown(item, props) -> bool:
    return anim_item_shown(item, props.level_filter) and (item.kind in PERSISTENT_KINDS or not props.level_maps_only)


class ME3LevelListItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Package")
    kind: StringProperty(name="Type")


class ME3SubLevelItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Package")
    kind: StringProperty(name="Type")
    hub: StringProperty(name="Streamed By")  # the sub-level that streams it ("" for the map's own list)
    found: BoolProperty(name="In Install", default=True)
    selected: BoolProperty(name="Import", default=True)


class ME3AssetItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Asset")  # shown: the object name, with a friendlier label
    object_name: StringProperty(name="Object")
    path: StringProperty(name="Object Path")
    kind: StringProperty(name="Kind")  # asset_index.KIND_*
    group: StringProperty(name="Group")
    package: StringProperty(name="Package")
    copies: IntProperty(name="Copies")
    selected: BoolProperty(name="Import", default=False)


class ME3MapPackageItem(bpy.types.PropertyGroup):
    """A package of the picked map with cutscenes or conversations (from the asset index)."""

    name: StringProperty(name="Package")
    cutscenes: IntProperty(name="Matinee Sequences")
    directors: IntProperty(name="Cutscenes With Cameras")
    conversations: IntProperty(name="Conversations")


def _on_active_level_changed(self, context):
    refresh_sublevel_list(context)
    refresh_map_packages(context)


def _on_game_changed(self, context):
    """The scanned lists belong to one game of one folder: drop them when either changes."""
    self.level_items.clear()
    self.sublevel_items.clear()
    self.sublevel_parent = ""
    self.asset_items.clear()
    self.asset_items_category = ""
    self.map_packages.clear()
    self.map_packages_for = ""


def _on_browse_changed(self, context):
    fill_asset_items(self, current_index(context))


def _on_cutscene_pkg_picked(self, context):
    i = self.active_cutscene_pkg_index
    if 0 <= i < len(self.map_packages) and self.map_packages[i].cutscenes:
        name = self.map_packages[i].name
        if name != self.cutscene_package_name:
            try:
                list_cutscenes_into(context, name)
            except Exception as ex:  # a list callback has nowhere to report
                print(f"[ME3] cutscenes of {name}: {type(ex).__name__}: {ex}")


def _on_conversation_pkg_picked(self, context):
    i = self.active_conversation_pkg_index
    if 0 <= i < len(self.map_packages) and self.map_packages[i].conversations:
        name = self.map_packages[i].name
        if name != self.conversation_package_name:
            try:
                list_conversations_into(context, name)
            except Exception as ex:
                print(f"[ME3] conversations of {name}: {type(ex).__name__}: {ex}")


class ME3AnimSequenceItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Action")  # <AnimSet>.<Sequence>, what the list filter searches
    anim_set: StringProperty(name="AnimSet")
    anim_set_uindex: IntProperty(name="AnimSet Export")
    sequence: StringProperty(name="Sequence")
    num_frames: IntProperty(name="Frames")
    length: FloatProperty(name="Length", subtype="TIME_ABSOLUTE", unit="TIME_ABSOLUTE")
    rate_scale: FloatProperty(name="Rate Scale")
    selected: BoolProperty(name="Import", default=False)


class ME3RigAnimItem(bpy.types.PropertyGroup):
    """An animation set made for the target armature's skeleton (assets.fill_rig_animations)."""

    name: StringProperty(name="Animation Set")
    package: StringProperty(name="Package")
    group: StringProperty(name="Group")
    sequences: IntProperty(name="Sequences")
    fit: FloatProperty(name="Fit", description="The share of the set's bones the armature has")
    own: BoolProperty(name="Its Own", description="Cooked into the character's own package")


def _on_rig_anim_picked(self, context):
    try:
        rig_anim_picked(context)
    except Exception as ex:  # an update has nowhere to report
        print(f"[ME3] listing the set's sequences: {type(ex).__name__}: {ex}")


def _on_sequence_picked(self, context):
    try:
        on_sequence_picked(context)
    except Exception as ex:  # an update has nowhere to report
        print(f"[ME3] previewing the sequence: {type(ex).__name__}: {ex}")


def _on_action_picked(self, context):
    try:
        on_action_picked(context)
    except Exception as ex:
        print(f"[ME3] playing the action: {type(ex).__name__}: {ex}")


class ME3CutsceneItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Cutscene")  # unique in the package (matinee.list_cutscenes)
    length: FloatProperty(name="Length", subtype="TIME_ABSOLUTE", unit="TIME_ABSOLUTE")
    groups: IntProperty(name="Groups")
    cameras: IntProperty(name="Cameras")
    cuts: IntProperty(name="Cuts")


class ME3ConversationItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Conversation")  # the BioConversation's name
    start: StringProperty(name="Start Action")  # the Kismet path of the action that starts it (unique)
    stage: StringProperty(name="Stage")  # the stage's tag or actor name; "" for none
    lines: IntProperty(name="Lines")
    path_lines: IntProperty(name="Lines Played Through")


class ME3ConvLineItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Line")  # E<n> / R<n>
    speaker: StringProperty(name="Speaker")
    length: FloatProperty(name="Length", subtype="TIME_ABSOLUTE", unit="TIME_ABSOLUTE")
    on_path: BoolProperty(name="Played Through")


def conversation_item_shown(item, props) -> bool:
    return anim_item_shown(item, props.conversation_filter) and (bool(item.stage) or not props.conversation_stage_only)


def _on_conversation_picked(self, context):
    try:
        refresh_conversation_lines(context)
    except Exception as ex:  # a list callback has nowhere to report
        print(f"[ME3] conversation lines: {ex}")


_BROWSE_ITEMS = [(LEVELS, "Levels", "Maps and their sub-levels", "WORLD", 0)] + [
    (cid, label, desc, icon, i + 1) for i, (cid, label, desc, icon) in enumerate(ai.CATEGORIES)
]


class ME3SceneProperties(bpy.types.PropertyGroup):
    me3_root: StringProperty(
        name="Game Directory",
        description="Mass Effect 3 folder (the one containing BIOGame), or a Mass Effect Legendary Edition "
        "folder. Leave empty to use the add-on preference",
        subtype="DIR_PATH",
        default="",
        update=_on_game_changed,
    )
    game: EnumProperty(
        name="Game",
        description="Which game to read from a Legendary Edition folder",
        items=GAME_ITEMS,
        default="AUTO",
        update=_on_game_changed,
    )
    browse: EnumProperty(
        name="Browse",
        description="What the scanned install lists: its levels, or one category of its assets",
        items=_BROWSE_ITEMS,
        default=LEVELS,
        update=_on_browse_changed,
    )

    # -- levels -------------------------------------------------------------------------------
    level_items: CollectionProperty(type=ME3LevelListItem)
    active_level_index: IntProperty(name="Active Level", default=0, update=_on_active_level_changed)
    level_filter: StringProperty(
        name="Filter", description="Show only levels whose name contains this text (case ignored)",
        default="", options={"TEXTEDIT_UPDATE"},
    )
    level_maps_only: BoolProperty(
        name="Maps Only",
        description="Show only whole maps (BioP_*; the first game's BIOA_<map>00), which import with their "
        "sub-levels. Off, every sub-level is listed too, to import on its own",
        default=True,
    )
    sublevel_items: CollectionProperty(type=ME3SubLevelItem)
    sublevel_parent: StringProperty(name="Listed Level", default="")  # lower-case BioP name
    active_sublevel_index: IntProperty(name="Active Sub-Level", default=0)
    sublevel_filter: StringProperty(
        name="Filter",
        description="Show only sub-levels whose name contains this text (case ignored). "
        "All / None / Invert act on the shown sub-levels only",
        default="",
        options={"TEXTEDIT_UPDATE"},
    )

    import_streaming_levels: BoolProperty(name="Streaming Sub-Levels", default=True)
    include_design_levels: BoolProperty(
        name="Design Levels (BioD_*)",
        description="Import design sub-levels (BioD_*; the first game's _DSG, _PLC and _CIN levels): props, "
        "characters and set dressing. With a persistent level selected, this sets which sub-levels start ticked",
        default=True,
    )
    import_static_meshes: BoolProperty(name="Static Meshes", default=True)
    import_skeletal_meshes: BoolProperty(name="Skeletal Meshes", default=True)
    import_lights: BoolProperty(name="Lights", default=True)
    hide_lights: BoolProperty(name="Hide Lights", description=HIDE_LIGHTS_DESC, default=False)
    import_terrain: BoolProperty(name="Terrain", description=TERRAIN_DESC, default=True)
    terrain_full_detail: BoolProperty(name="Full Detail", description=TERRAIN_FULL_DESC, default=False)
    import_foliage: BoolProperty(name="Foliage", description=FOLIAGE_DESC, default=True)
    import_decals: BoolProperty(name="Decals", description=DECALS_DESC, default=True)
    mesh_names: BoolProperty(name="Mesh Names", description=MESH_NAMES_DESC, default=True)
    ignore_characters: BoolProperty(name="Ignore Characters", description=IGNORE_CHARACTERS_DESC, default=True)
    ambient_poses: BoolProperty(name="Ambient Poses", description=AMBIENT_POSES_DESC, default=True)
    include_hidden: BoolProperty(name="Hidden Actors", description=INCLUDE_HIDDEN_DESC, default=False)
    cinematic_stages: EnumProperty(
        name="Cinematic Stages", description=CINEMATIC_STAGES_DESC, items=CINEMATIC_STAGES_ITEMS, default="HIDE"
    )
    import_materials: BoolProperty(name="Materials & Textures", default=True)
    max_texture_size: EnumProperty(name="Max Tex Size", items=TEX_SIZE_ITEMS, default="1024")
    baked_lighting: BoolProperty(name="Light-Maps", description=BAKED_LIGHTING_DESC, default=False)
    hide_volumetrics: BoolProperty(name="Hide Volumetrics", description=HIDE_VOLUMETRICS_DESC, default=True)

    # -- assets -------------------------------------------------------------------------------
    asset_items: CollectionProperty(type=ME3AssetItem)
    asset_items_category: StringProperty(name="Listed Category", default="")
    active_asset_index: IntProperty(name="Active Asset", default=0)
    asset_filter: StringProperty(
        name="Filter",
        description="Show only assets whose name, object path or group contains this text (case ignored). "
        "All / None / Invert act on the shown assets only",
        default="",
        options={"TEXTEDIT_UPDATE"},
    )
    asset_group: EnumProperty(name="Group", description="Show one group of the category", items=asset_group_items)
    asset_materials: BoolProperty(name="Materials & Textures", default=True)
    asset_max_texture_size: EnumProperty(name="Max Tex Size", items=TEX_SIZE_ITEMS, default="2048")
    asset_sockets: BoolProperty(
        name="Sockets",
        description="Add each skeletal mesh's sockets (weapon, prop and effect attachment points) as empties "
        "parented to their bones",
        default=True,
    )
    asset_split_parts: BoolProperty(name="Split into Parts", description=SPLIT_PARTS_DESC, default=False)
    asset_link_parts: BoolProperty(
        name="Bind Parts to the Body",
        description="A whole character: bind its head, hair and headgear to the body's armature, so they move "
        "with it",
        default=True,
    )
    asset_outfit: BoolProperty(
        name="With What It Is Worn With",
        description="A character part: also import the parts the game puts together with it (a body's head and "
        "hair, a head's body), bound to the body's armature. Read from the game's own actors",
        default=True,
    )
    asset_hide_effects: BoolProperty(
        name="Hide Effect Meshes",
        description="A whole character: put its static meshes (mostly its powers' effect shells, which would "
        "enclose it at the origin) in an excluded _EffectMeshes collection",
        default=True,
    )
    asset_prefab_centered: BoolProperty(
        name="Prefab at the Origin",
        description="A prefab: move its contents so their middle sits at the origin (standing on it), instead of "
        "where its saved actors put them, which is often their place in the level the prefab was made from",
        default=False,
    )
    asset_at_cursor: BoolProperty(
        name="At the 3D Cursor", description="Place imported assets at the 3D cursor, else at the origin",
        default=True,
    )
    asset_in_row: BoolProperty(
        name="Side by Side",
        description="Several assets: line them up along X, a little apart, instead of on top of each other",
        default=True,
    )

    # -- animations ---------------------------------------------------------------------------
    anim_package: StringProperty(
        name="Package",
        description="Animation package: a .pcc file, or a package name from the scanned install (e.g. BioH_Liara_00). "
        "Animations in the asset browser fill this in",
        subtype="FILE_PATH",
        default="",
    )
    anim_package_loaded: StringProperty(name="Listed Package", default="")
    anim_package_name: StringProperty(name="Listed Package Name", default="")
    anim_items: CollectionProperty(type=ME3AnimSequenceItem)
    anim_filter: StringProperty(
        name="Filter",
        description="Show only sequences whose '<AnimSet>.<Sequence>' name contains this text (case ignored). "
        "All / None / Invert act on the shown sequences only",
        default="",
        options={"TEXTEDIT_UPDATE"},
    )
    active_anim_index: IntProperty(name="Active Sequence", default=-1, update=_on_sequence_picked)
    anim_preview: BoolProperty(
        name="Preview on Click",
        description="Clicking a sequence plays it on the armature at once, without importing it (the next click "
        "replaces it). Keep or Import makes it an Action",
        default=True,
    )
    active_action_index: IntProperty(name="Active Action", default=-1, update=_on_action_picked)
    anim_apply_rate_scale: BoolProperty(
        name="Apply Rate Scale",
        description="Play each sequence at its in-game speed (RateScale). Off keeps the raw 30 fps timing",
        default=True,
    )
    anim_fit_scene_range: BoolProperty(
        name="Fit Scene Frame Range",
        description="Set the scene's frame range to the last imported Action. The scene frame rate is never changed",
        default=True,
    )
    anim_push_to_nla: BoolProperty(name="Push to NLA Tracks", description=PUSH_TO_NLA_DESC, default=False)
    rig_anim_items: CollectionProperty(type=ME3RigAnimItem)
    rig_anim_target: StringProperty(name="Listed For", default="")  # the armature the list was made for
    active_rig_anim_index: IntProperty(name="Animation Set", default=-1, update=_on_rig_anim_picked)
    rig_anim_filter: StringProperty(
        name="Filter",
        description="Show only animation sets whose name, group or package contains this text (case ignored)",
        default="",
        options={"TEXTEDIT_UPDATE"},
    )

    # -- the picked map's packages (cutscenes, conversations) ----------------------------------
    map_packages: CollectionProperty(type=ME3MapPackageItem)
    map_packages_for: StringProperty(name="Listed Map", default="")  # the map's persistent level
    active_cutscene_pkg_index: IntProperty(name="Cutscene Package", default=-1, update=_on_cutscene_pkg_picked)
    active_conversation_pkg_index: IntProperty(
        name="Conversation Package", default=-1, update=_on_conversation_pkg_picked
    )

    # -- cutscenes ----------------------------------------------------------------------------
    cutscene_package: StringProperty(
        name="Package",
        description="Another cutscene package: a .pcc file, or a package name from the game folder "
        "(e.g. BioD_ProEar_140Invasion)",
        subtype="FILE_PATH",
        default="",
    )
    cutscene_package_loaded: StringProperty(name="Listed Package", default="")
    cutscene_package_name: StringProperty(name="Listed Package Name", default="")
    cutscene_items: CollectionProperty(type=ME3CutsceneItem)
    active_cutscene_index: IntProperty(name="Active Cutscene", default=0)
    cutscene_filter: StringProperty(
        name="Filter",
        description="Show only cutscenes whose name contains this text (case ignored)",
        default="",
        options={"TEXTEDIT_UPDATE"},
    )
    cutscene_cameras_only: BoolProperty(
        name="With Cameras Only",
        description="Show only the cutscenes that have a camera. The others move actors without one and can "
        "still be imported",
        default=True,
    )

    # -- conversations ------------------------------------------------------------------------
    conversation_package: StringProperty(
        name="Level",
        description="Another level package whose conversations to list: a .pcc file, or a package name from the "
        "game folder (e.g. BioA_Cat002_050Shuttle). Its conversations are in the level's _LOC_INT package",
        subtype="FILE_PATH",
        default="",
    )
    conversation_package_loaded: StringProperty(name="Listed Level", default="")
    conversation_package_name: StringProperty(name="Listed Level Name", default="")
    conversation_items: CollectionProperty(type=ME3ConversationItem)
    active_conversation_index: IntProperty(name="Active Conversation", default=0, update=_on_conversation_picked)
    conversation_filter: StringProperty(
        name="Filter",
        description="Show only conversations whose name contains this text (case ignored)",
        default="",
        options={"TEXTEDIT_UPDATE"},
    )
    conversation_stage_only: BoolProperty(
        name="On a Stage Only",
        description="Show only the conversations that play on a stage. The others are barks and ambient lines "
        "without cameras",
        default=True,
    )
    conv_line_items: CollectionProperty(type=ME3ConvLineItem)
    active_conv_line_index: IntProperty(name="Active Line", default=0)


# ---------------------------------------------------------------------------
# The picked map
# ---------------------------------------------------------------------------


def picked_map(context) -> str:
    """The map the Levels list has picked: its persistent level, as the file is spelled; '' for none."""
    props = context.scene.me3_props
    i = props.active_level_index
    if not (0 <= i < len(props.level_items)):
        return ""
    item = props.level_items[i]
    if item.kind in PERSISTENT_KINDS:
        return item.name
    root = get_me3_root(context)
    if not root:
        return ""
    return get_resolver(root, get_game(context)).persistent_parent(item.name) or item.name


def refresh_map_packages(context, force: bool = False) -> None:
    """List the picked map's packages that hold cutscenes or conversations (the asset index knows)."""
    props = context.scene.me3_props
    name = picked_map(context)
    index = current_index(context)
    key = f"{name.lower()}|{'indexed' if index is not None else ''}"
    if props.map_packages_for == key and not force:
        return
    props.map_packages.clear()
    props.active_cutscene_pkg_index = -1
    props.active_conversation_pkg_index = -1
    props.map_packages_for = key
    if not name or index is None:
        return
    resolver = get_resolver(get_me3_root(context), get_game(context))
    rows = []
    for pkg_name in [name] + resolver.map_packages(name):
        info = index.info(pkg_name)
        if info is not None and (info.cutscenes or info.conversations):
            rows.append((pkg_name, info))
    rows.sort(key=lambda r: r[0].lower())
    for pkg_name, info in rows:
        it = props.map_packages.add()
        it.name = pkg_name
        it.cutscenes = info.cutscenes
        it.directors = info.directors
        it.conversations = info.conversations


def level_in_scene(context, name: str) -> bool:
    """Whether a level import of `name` is in the scene (its root collection is)."""
    low = name.lower()
    return any(c.name.lower() == low for c in context.scene.collection.children_recursive)


# ---------------------------------------------------------------------------
# Lists
# ---------------------------------------------------------------------------


class ME3_UL_level_list(bpy.types.UIList):
    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        return [self.bitflag_filter_item if level_item_shown(it, data) else 0 for it in items], []

    def draw_filter(self, context, layout):
        pass  # filtering is driven by the fields above the list

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        if self.layout_type in {"DEFAULT", "COMPACT"}:
            row = layout.row(align=True)
            row.label(text=item.name, icon="WORLD" if item.kind in PERSISTENT_KINDS else "OUTLINER_COLLECTION")
            sub = row.row()
            sub.alignment = "RIGHT"
            sub.label(text=item.kind)
        elif self.layout_type == "GRID":
            layout.alignment = "CENTER"
            layout.label(text=item.name)


class ME3_UL_sublevel_list(bpy.types.UIList):
    """Streaming sub-levels of the selected persistent level, with a tick box each; the levels a
    hub level streams are indented below it."""

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        flags = [self.bitflag_filter_item if anim_item_shown(it, data.sublevel_filter) else 0 for it in items]
        return flags, []

    def draw_filter(self, context, layout):
        pass  # filtering is driven by the sublevel_filter field above the list

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.active = item.found
        if item.hub:
            row.separator(factor=1.5)
        row.prop(item, "selected", text="")
        row.label(text=item.name)
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.label(text=item.kind if item.found else "not found", icon="NONE" if item.found else "ERROR")


class ME3_UL_asset_list(bpy.types.UIList):
    """The browsed category's assets, filtered by group and text."""

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        shown = asset_filter(data)
        return [self.bitflag_filter_item if shown(it) else 0 for it in items], []

    def draw_filter(self, context, layout):
        pass

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.prop(item, "selected", text="")
        row.label(text=item.name, icon=kind_icon(item.kind))
        if data.asset_group == "ALL":
            sub = row.row()
            sub.alignment = "RIGHT"
            sub.enabled = False
            sub.label(text=item.group)


class ME3_UL_map_cutscene_packages(bpy.types.UIList):
    """The picked map's packages with Matinee sequences."""

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        return [self.bitflag_filter_item if it.cutscenes else 0 for it in items], []

    def draw_filter(self, context, layout):
        pass

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.active = item.directors > 0
        row.label(text=item.name, icon="FILE_MOVIE")
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.label(text=f"{item.directors} with cameras" if item.directors else f"{item.cutscenes} without cameras")


class ME3_UL_map_conversation_packages(bpy.types.UIList):
    """The picked map's packages that start conversations."""

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        return [self.bitflag_filter_item if it.conversations else 0 for it in items], []

    def draw_filter(self, context, layout):
        pass

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.name, icon="FILE_BLEND")
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.label(text=f"{item.conversations} started")


class ME3_UL_anim_list(bpy.types.UIList):
    """Sequences with a tick box each, filtered by the scene's anim_filter text."""

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        flags = [self.bitflag_filter_item if anim_item_shown(it, data.anim_filter) else 0 for it in items]
        return flags, []

    def draw_filter(self, context, layout):
        pass  # filtering is driven by the anim_filter field above the list

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.prop(item, "selected", text="")
        row.label(text=item.sequence)
        sub = row.row()
        sub.alignment = "RIGHT"
        speed = f" x{item.rate_scale:.2g}" if abs(item.rate_scale - 1.0) > 1e-3 else ""
        sub.label(text=f"{item.num_frames}f{speed}  {item.anim_set}")


class ME3_UL_action_list(bpy.types.UIList):
    """The Actions imported onto the target armature: clicking one plays it."""

    def filter_items(self, context, data, propname):
        arm_obj = target_armature(context)
        items = getattr(data, propname)
        return [self.bitflag_filter_item if action_shown(a, arm_obj) else 0 for a in items], []

    def draw_filter(self, context, layout):
        pass

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.name, icon="ACTION")
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.enabled = False
        start, end = item.frame_range
        sub.label(text=f"{int(round(end - start))}f")


def rig_anim_item_shown(item, text: str) -> bool:
    text = text.strip().lower()
    return not text or text in item.name.lower() or text in item.group.lower() or text in item.package.lower()


class ME3_UL_rig_anim_list(bpy.types.UIList):
    """The animation sets made for the target armature, filtered by the scene's rig_anim_filter."""

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        text = data.rig_anim_filter
        return [self.bitflag_filter_item if rig_anim_item_shown(it, text) else 0 for it in items], []

    def draw_filter(self, context, layout):
        pass

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.name, icon="SOLO_ON" if item.own else "ACTION")
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.enabled = False
        sub.label(text=f"{item.sequences}  {item.group}")


class ME3_UL_cutscene_list(bpy.types.UIList):
    """A package's cutscenes with their length, cameras and cuts, filtered by the scene's
    cutscene_filter text and the cameras-only switch."""

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        return [self.bitflag_filter_item if cutscene_item_shown(it, data) else 0 for it in items], []

    def draw_filter(self, context, layout):
        pass  # filtering is driven by the fields above the list

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.active = item.cameras > 0
        row.label(text=item.name, icon="SEQUENCE")
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.label(text=f"{item.length:.1f} s  {item.cameras} cam  {item.cuts} cuts")


class ME3_UL_conversation_list(bpy.types.UIList):
    """A level's conversations with the stage they play on and their lines."""

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        return [self.bitflag_filter_item if conversation_item_shown(it, data) else 0 for it in items], []

    def draw_filter(self, context, layout):
        pass

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.active = bool(item.stage)
        row.label(text=item.name, icon="OUTLINER_OB_SPEAKER")
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.label(text=f"{item.lines} lines")


class ME3_UL_conv_line_list(bpy.types.UIList):
    """The picked conversation's lines: label, speaker, length; lines off the played-through path dimmed."""

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.active = item.on_path
        row.label(text=f"{item.name}  {item.speaker}", icon="REC" if item.on_path else "DOT")
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.label(text=f"{item.length:.1f} s")


# ---------------------------------------------------------------------------
# Panels
# ---------------------------------------------------------------------------


def _hint(layout, text: str, icon: str = "INFO") -> None:
    col = layout.column(align=True)
    col.scale_y = 0.85
    first = True
    for line in text.split("\n"):
        col.label(text=line, icon=icon if first else "BLANK1")
        first = False


class VIEW3D_PT_me3_importer(bpy.types.Panel):
    bl_label = "Mass Effect Importer"
    bl_idname = "VIEW3D_PT_me3_importer"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Mass Explorer"

    def draw(self, context):
        layout = self.layout
        props = context.scene.me3_props

        box = layout.box()
        box.prop(props, "me3_root")
        box.prop(props, "game")
        box.operator("me3.scan_install", icon="FILE_REFRESH")
        scanned = len(props.level_items) > 0
        if not scanned or current_job(context) is None:
            request_restore(context.scene)  # a new scene, or a new session: the last scan, from the cache
        if scanned:
            self._draw_index_status(box, context)

        if not scanned:
            _hint(layout, "Scan the game installation to browse its\nmaps, characters, weapons, vehicles and props.")
        else:
            self._draw_browse(layout, context, props)
            if props.browse == LEVELS:
                self._draw_levels(layout, props)
            else:
                self._draw_assets(layout, context, props)

    # -- the game -----------------------------------------------------------------------------

    @staticmethod
    def _draw_index_status(box, context):
        job = current_job(context)
        row = box.row(align=True)
        if job is None:
            row.label(text="Assets not indexed: scan again", icon="ERROR")
        elif job.state == "building":
            frac = job.done / job.total if job.total else 0.0
            row.progress(factor=frac, type="BAR", text=f"Reading assets: {job.done:,} of {job.total:,} packages")
            row.operator("me3.cancel_asset_index", text="", icon="CANCEL")
        elif job.state == "ready":
            row.label(text=job.message, icon="CHECKMARK")
            row.operator("me3.rebuild_asset_index", text="", icon="FILE_REFRESH")
        else:
            row.label(text=job.message or "Assets not indexed", icon="ERROR")
            row.operator("me3.rebuild_asset_index", text="", icon="FILE_REFRESH")

    @staticmethod
    def _draw_browse(layout, context, props):
        index = current_index(context)
        counts = index.counts() if index is not None else {}
        layout.label(text="Browse:")
        grid = layout.grid_flow(row_major=True, columns=3, even_columns=True, even_rows=True, align=True)
        for ident, label, _desc, icon, _n in _BROWSE_ITEMS:
            if ident != LEVELS and ident not in counts:
                sub = grid.row(align=True)
                sub.enabled = False
                sub.prop_enum(props, "browse", ident, text=label, icon=icon)
                continue
            text = label if ident == LEVELS else f"{label} {counts.get(ident, 0):,}"
            grid.prop_enum(props, "browse", ident, text=text, icon=icon)

    # -- levels -------------------------------------------------------------------------------

    def _draw_levels(self, layout, props):
        box = layout.box()
        row = box.row(align=True)
        row.prop(props, "level_filter", text="", icon="VIEWZOOM")
        row.prop(props, "level_maps_only", text="", icon="WORLD")
        box.template_list("ME3_UL_level_list", "", props, "level_items", props, "active_level_index", rows=6)
        item = props.level_items[props.active_level_index] if 0 <= props.active_level_index < len(props.level_items) else None
        is_map = item is not None and item.kind in PERSISTENT_KINDS
        col = box.column(align=True)
        col.prop(props, "import_streaming_levels")
        sub = col.row()
        sub.active = props.import_streaming_levels
        sub.prop(props, "include_design_levels")
        listed = is_map and props.sublevel_parent == item.name.lower()
        if listed and props.import_streaming_levels:
            self._draw_sublevels(box, props)

        header, body = box.panel("me3_level_options", default_closed=True)
        header.label(text="Level Import Options", icon="PREFERENCES")
        if body is not None:
            self._draw_level_options(body, props)
        if item is not None:
            label = f"Import {item.name}" + (" (Whole Map)" if is_map and props.import_streaming_levels else "")
            box.operator("me3.import_selected_level", text=label, icon="IMPORT")

    @staticmethod
    def _draw_level_options(layout, props):
        col = layout.column(align=True)
        col.label(text="Geometry", icon="MESH_DATA")
        col.prop(props, "import_static_meshes")
        sub = col.row()
        sub.active = props.import_static_meshes
        sub.prop(props, "mesh_names")
        row = col.row(align=True)
        row.prop(props, "import_terrain")
        sub = row.row()
        sub.active = props.import_terrain
        sub.prop(props, "terrain_full_detail")
        row = col.row(align=True)
        row.prop(props, "import_foliage")
        sub = row.row()
        sub.active = props.import_static_meshes
        sub.prop(props, "import_decals")

        col = layout.column(align=True)
        col.label(text="Characters & Skeletal Props", icon="ARMATURE_DATA")
        col.prop(props, "import_skeletal_meshes")
        sub = col.column(align=True)
        sub.active = props.import_skeletal_meshes or props.import_static_meshes
        sub.prop(props, "ignore_characters")
        sub.prop(props, "include_hidden")
        sub = col.column(align=True)
        sub.active = props.import_skeletal_meshes
        sub.prop(props, "ambient_poses")
        sub.prop(props, "cinematic_stages")

        col = layout.column(align=True)
        col.label(text="Lights", icon="LIGHT")
        col.prop(props, "import_lights")
        sub = col.row()
        sub.active = props.import_lights
        sub.prop(props, "hide_lights")

        col = layout.column(align=True)
        col.label(text="Materials", icon="MATERIAL")
        col.prop(props, "import_materials")
        sub = col.column(align=True)
        sub.active = props.import_materials
        sub.prop(props, "baked_lighting")
        sub.prop(props, "hide_volumetrics")
        sub.prop(props, "max_texture_size")

    @staticmethod
    def _draw_sublevels(box, props):
        items = props.sublevel_items
        ticked = sum(1 for s in items if s.selected)
        header = box.row(align=True)
        header.label(text=f"Sub-Levels: {ticked} of {len(items)} ticked", icon="OUTLINER_COLLECTION")
        header.operator("me3.list_sublevels", text="", icon="FILE_REFRESH")
        if not items:
            box.label(text="This level streams no sub-levels")
            return
        box.prop(props, "sublevel_filter", text="", icon="VIEWZOOM")
        box.template_list("ME3_UL_sublevel_list", "", props, "sublevel_items", props, "active_sublevel_index", rows=6)
        row = box.row(align=True)
        for action, text in (("ALL", "All"), ("NONE", "None"), ("INVERT", "Invert")):
            row.operator("me3.select_sublevels", text=text).action = action

    # -- assets -------------------------------------------------------------------------------

    def _draw_assets(self, layout, context, props):
        box = layout.box()
        index = current_index(context)
        if index is None:
            job = current_job(context)
            _hint(box, "The asset index is still being read." if job is not None and job.state == "building"
                  else "No asset index: use the refresh button above.")
            return
        if props.asset_items_category != props.browse:
            _hint(box, "List out of date: pick the category again.", icon="ERROR")
            return
        box.prop(props, "asset_group", text="")
        box.prop(props, "asset_filter", text="", icon="VIEWZOOM")
        box.template_list("ME3_UL_asset_list", "", props, "asset_items", props, "active_asset_index", rows=8)
        shown = shown_asset_items(props)
        row = box.row(align=True)
        for action, text in (("ALL", "All"), ("NONE", "None"), ("INVERT", "Invert")):
            row.operator("me3.select_assets", text=text).action = action
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.label(text=f"{len(shown):,} shown")

        picked = ticked_or_active(props)
        active = props.asset_items[props.active_asset_index] if 0 <= props.active_asset_index < len(props.asset_items) else None
        if active is not None and asset_filter(props)(active):
            col = box.column(align=True)
            col.scale_y = 0.85
            if active.kind == ai.KIND_PACKAGE:
                col.label(text=f"Whole character: every model in {active.package}", icon="OUTLINER_OB_ARMATURE")
            elif active.kind == ai.KIND_PREFAB:
                col.label(text=active.path, icon=kind_icon(active.kind))
                copies = f", and {active.copies - 1} more" if active.copies > 1 else ""
                col.label(text=f"From {active.package}{copies}", icon="PACKAGE")
                where = "centred on the origin" if props.asset_prefab_centered else "at its origin"
                col.label(text=f"Its meshes and lights, under an empty {where}", icon="EMPTY_AXIS")
            else:
                col.label(text=active.path, icon=kind_icon(active.kind))
                copies = f", and {active.copies - 1} more" if active.copies > 1 else ""
                col.label(text=f"From {active.package}{copies}", icon="PACKAGE")
                worn = [e for e in index.outfit_for(active.path) if e.path.lower() != active.path.lower()] \
                    if active.kind == ai.KIND_SKELETAL and props.browse == "CHARACTER" else []
                if worn:
                    sub = col.column(align=True)
                    sub.active = props.asset_outfit
                    sub.label(text="Worn with: " + ", ".join(e.name for e in worn), icon="LINKED")

        if props.browse == "ANIMATION":
            _hint(box, "Animation sets play on an armature: show the\nsequences, then import them in the Animations panel.\n"
                  "An imported character lists the sets made for it there.")
            box.operator("me3.show_asset_sequences", icon="ACTION")
            return

        header, body = box.panel("me3_asset_options", default_closed=False)
        header.label(text="Import Options", icon="PREFERENCES")
        if body is not None:
            col = body.column(align=True)
            col.prop(props, "asset_materials")
            sub = col.row()
            sub.active = props.asset_materials
            sub.prop(props, "asset_max_texture_size")
            kinds = {it.kind for it in picked}
            if kinds & {ai.KIND_SKELETAL, ai.KIND_PACKAGE} or props.browse in ("CHARACTER", "WEAPON", "VEHICLE"):
                col.prop(props, "asset_sockets")
                col.prop(props, "asset_split_parts")
            if props.browse == "CHARACTER":
                sub = col.column(align=True)
                sub.active = ai.KIND_SKELETAL in kinds
                sub.prop(props, "asset_outfit")
                sub = col.column(align=True)
                sub.active = not kinds or ai.KIND_PACKAGE in kinds
                sub.prop(props, "asset_link_parts")
                sub.prop(props, "asset_hide_effects")
            if ai.KIND_PREFAB in kinds or props.browse == "PREFAB":
                col.prop(props, "asset_prefab_centered")
            col.prop(props, "asset_at_cursor")
            sub = col.row()
            sub.active = len(picked) > 1
            sub.prop(props, "asset_in_row")

        if not picked:
            box.label(text="Select an asset, or tick several", icon="INFO")
            return
        text = f"Import {picked[0].object_name}" if len(picked) == 1 else f"Import {len(picked)} Ticked Assets"
        box.operator("me3.import_assets", text=text, icon="IMPORT")


class VIEW3D_PT_me3_animations(bpy.types.Panel):
    bl_label = "Animations"
    bl_idname = "VIEW3D_PT_me3_animations"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Mass Explorer"
    bl_parent_id = "VIEW3D_PT_me3_importer"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        props = context.scene.me3_props
        target = target_armature(context)
        self._draw_sets(layout, context, props, target)
        self._draw_sequences(layout, context, props, target)
        if target is not None:
            self._draw_actions(layout, context, props, target)
        header, body = layout.panel("me3_other_anim_package", default_closed=True)
        header.label(text="Another Package or File", icon="FILE_FOLDER")
        if body is not None:
            body.prop(props, "anim_package", text="")
            body.operator("me3.list_anim_sequences", icon="FILE_REFRESH")

    @staticmethod
    def _draw_sets(layout, context, props, target):
        box = layout.box()
        if target is None:
            box.label(text="1. Character", icon="ARMATURE_DATA")
            _hint(box, "Select a character's armature (or a mesh bound\nto one): its animations are listed here.\n"
                  "Importing a character selects it.")
            return
        row = box.row()
        row.label(text=f"1. {target.name}", icon="ARMATURE_DATA")
        listed = props.rig_anim_target == target.name
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.operator("me3.find_rig_animations", text="" if listed else "Find Animations", icon="VIEWZOOM")
        if not listed:
            if current_index(context) is None:
                _hint(box, "Scan the game installation to find every\nanimation set made for this skeleton.")
            return
        items = props.rig_anim_items
        if not items:
            box.label(text="No animation set fits its skeleton")
            return
        own = sum(1 for it in items if it.own)
        box.label(text=f"{len(items)} animation sets fit, {own} from its own package")
        box.prop(props, "rig_anim_filter", text="", icon="VIEWZOOM")
        box.template_list("ME3_UL_rig_anim_list", "", props, "rig_anim_items", props, "active_rig_anim_index", rows=6)

    @staticmethod
    def _draw_sequences(layout, context, props, target):
        box = layout.box()
        row = box.row()
        row.label(text="2. Sequences", icon="ACTION")
        if props.anim_package_name:
            sub = row.row()
            sub.alignment = "RIGHT"
            sub.label(text=props.anim_package_name)
        if not props.anim_items:
            box.label(text="Pick an animation set above")
            return
        box.prop(props, "anim_filter", text="", icon="VIEWZOOM")
        box.template_list("ME3_UL_anim_list", "", props, "anim_items", props, "active_anim_index", rows=8)
        row = box.row(align=True)
        for action, text in (("ALL", "All"), ("NONE", "None"), ("INVERT", "Invert")):
            row.operator("me3.select_anim_sequences", text=text).action = action
        row = box.row(align=True)
        row.prop(props, "anim_preview", icon="PLAY")
        sub = row.row(align=True)
        sub.enabled = target is not None and 0 <= props.active_anim_index < len(props.anim_items)
        sub.operator("me3.preview_anim_sequence", text="Preview", icon="HIDE_OFF")
        if target is not None and preview_action(target) is not None:
            draw_transport(box.column(), context, target)
        ticked = sum(1 for it in props.anim_items if it.selected)
        col = box.column(align=True)
        col.prop(props, "anim_apply_rate_scale")
        col.prop(props, "anim_fit_scene_range")
        col.prop(props, "anim_push_to_nla")
        col = box.column()
        if target is None:
            col.label(text="Select a target Armature", icon="ERROR")
        sub = col.row()
        sub.enabled = ticked > 0 and target is not None
        what = f" onto {target.name}" if target is not None else ""
        sub.operator("me3.import_anim_sequences", text=f"Import {ticked} Sequence(s){what}", icon="IMPORT")

    @staticmethod
    def _draw_actions(layout, context, props, target):
        box = layout.box()
        box.label(text=f"3. Actions on {target.name}", icon="ACTION")
        actions = [a for a in bpy.data.actions if action_shown(a, target)]
        if not actions:
            box.label(text="Import or Keep a sequence: it is listed here")
            return
        box.template_list("ME3_UL_action_list", "", bpy.data, "actions", props, "active_action_index", rows=4)
        if preview_action(target) is None:
            draw_transport(box.column(), context, target)


def _draw_map_step(layout, context, what: str) -> str:
    """Step 1 of the cinematic panels: the map, and whether its level is in the scene. Returns the map."""
    name = picked_map(context)
    box = layout.box()
    row = box.row()
    row.label(text="1. Map", icon="WORLD")
    if not name:
        _hint(box, f"Pick a map under Browse: Levels: its {what}\nare listed here.")
        return ""
    row.label(text=name)
    if level_in_scene(context, name):
        box.label(text=f"{name} is in the scene", icon="CHECKMARK")
    else:
        col = box.column(align=True)
        col.label(text=f"{name} isn't imported yet. The {what} play", icon="ERROR")
        col.label(text="in it and key its lights and materials.", icon="BLANK1")
        op = box.operator("me3.import_selected_level", text=f"Import {name} First", icon="IMPORT")
        op.level = name
    return name


def _no_index_text(context, what: str) -> str:
    job = current_job(context)
    if job is not None and job.state == "building":
        return f"Waiting for the asset index, which knows\nwhich packages {what}."
    return f"Scan the game installation: its asset\nindex knows which packages {what}."


def _draw_other_package(layout, props, prop: str, op_id: str, label: str):
    header, body = layout.panel(f"me3_other_{prop}", default_closed=True)
    header.label(text=label, icon="FILE_FOLDER")
    if body is not None:
        body.prop(props, prop, text="")
        body.operator(op_id, icon="FILE_REFRESH")


class VIEW3D_PT_me3_cutscenes(bpy.types.Panel):
    bl_label = "Cutscenes"
    bl_idname = "VIEW3D_PT_me3_cutscenes"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Mass Explorer"
    bl_parent_id = "VIEW3D_PT_me3_importer"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        props = context.scene.me3_props
        name = _draw_map_step(layout, context, "cutscenes")

        box = layout.box()
        box.label(text="2. Package", icon="PACKAGE")
        n_pkgs = sum(1 for p in props.map_packages if p.cutscenes)
        if name and current_index(context) is None:
            _hint(box, _no_index_text(context, "hold cutscenes"))
        elif name and n_pkgs == 0:
            box.label(text=f"No package of {name} holds a cutscene")
        elif name:
            box.template_list(
                "ME3_UL_map_cutscene_packages", "", props, "map_packages", props, "active_cutscene_pkg_index", rows=4,
            )
        _draw_other_package(box, props, "cutscene_package", "me3.list_cutscenes", "Another Package or File")

        items = props.cutscene_items
        box = layout.box()
        row = box.row()
        row.label(text="3. Cutscene", icon="SEQUENCE")
        if props.cutscene_package_name:
            sub = row.row()
            sub.alignment = "RIGHT"
            sub.label(text=props.cutscene_package_name)
        if not items:
            box.label(text="Pick a package above")
            return
        row = box.row(align=True)
        row.prop(props, "cutscene_filter", text="", icon="VIEWZOOM")
        row.prop(props, "cutscene_cameras_only", text="", icon="CAMERA_DATA")
        box.template_list("ME3_UL_cutscene_list", "", props, "cutscene_items", props, "active_cutscene_index", rows=5)
        i = props.active_cutscene_index
        item = items[i] if 0 <= i < len(items) and cutscene_item_shown(items[i], props) else None
        if item is None:
            box.label(text="Pick a cutscene in the list", icon="INFO")
            return
        box.label(text=f"{item.length:.1f} s, {item.groups} groups, {item.cameras} cameras, {item.cuts} cuts")
        op = box.operator("import_scene.me3_cutscene", text="Import Cutscene...", icon="IMPORT")
        op.filepath = props.cutscene_package_loaded
        op.cutscene = item.name
        op.from_sidebar = True


class VIEW3D_PT_me3_conversations(bpy.types.Panel):
    bl_label = "Conversations"
    bl_idname = "VIEW3D_PT_me3_conversations"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Mass Explorer"
    bl_parent_id = "VIEW3D_PT_me3_importer"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        props = context.scene.me3_props
        name = _draw_map_step(layout, context, "conversations")

        box = layout.box()
        box.label(text="2. Level Package", icon="PACKAGE")
        n_pkgs = sum(1 for p in props.map_packages if p.conversations)
        if name and current_index(context) is None:
            _hint(box, _no_index_text(context, "start conversations"))
        elif name and n_pkgs == 0:
            box.label(text=f"No package of {name} starts a conversation")
        elif name:
            box.template_list(
                "ME3_UL_map_conversation_packages", "", props, "map_packages", props,
                "active_conversation_pkg_index", rows=4,
            )
        _draw_other_package(box, props, "conversation_package", "me3.list_conversations", "Another Level Package or File")

        items = props.conversation_items
        box = layout.box()
        row = box.row()
        row.label(text="3. Conversation", icon="OUTLINER_OB_SPEAKER")
        if props.conversation_package_name:
            sub = row.row()
            sub.alignment = "RIGHT"
            sub.label(text=props.conversation_package_name)
        if not items:
            box.label(text="Pick a level package above")
            return
        row = box.row(align=True)
        row.prop(props, "conversation_filter", text="", icon="VIEWZOOM")
        row.prop(props, "conversation_stage_only", text="", icon="OUTLINER_OB_ARMATURE")
        box.template_list("ME3_UL_conversation_list", "", props, "conversation_items", props,
                          "active_conversation_index", rows=4)
        i = props.active_conversation_index
        item = items[i] if 0 <= i < len(items) and conversation_item_shown(items[i], props) else None
        if item is None:
            box.label(text="Pick a conversation in the list", icon="INFO")
            return
        box.label(text=f"Stage: {item.stage or 'none'}; {item.lines} lines, {item.path_lines} played through")

        box = layout.box()
        box.label(text="4. Line, or the Whole Conversation", icon="REC")
        if props.conv_line_items:
            box.template_list("ME3_UL_conv_line_list", "", props, "conv_line_items", props, "active_conv_line_index", rows=5)
            _hint(box, "Dots mark the lines Play Through plays\n(the first reply at every choice).", icon="REC")
        j = props.active_conv_line_index
        line = props.conv_line_items[j] if 0 <= j < len(props.conv_line_items) else None
        row = box.row(align=True)
        sub = row.row(align=True)
        sub.enabled = line is not None
        op = sub.operator("import_scene.me3_conversation", text=f"Import Line {line.name if line else ''}...", icon="IMPORT")
        op.filepath = props.conversation_package_loaded
        op.conversation = item.start
        op.title_name = item.name
        op.line = line.name if line is not None else ""
        op.play_through = False
        op.from_sidebar = True
        op = row.operator("import_scene.me3_conversation", text="Play Through...", icon="PLAY")
        op.filepath = props.conversation_package_loaded
        op.conversation = item.start
        op.title_name = item.name
        op.line = ""
        op.play_through = True
        op.from_sidebar = True


class VIEW3D_PT_me3_files(bpy.types.Panel):
    """Imports of a .pcc picked on disk (a mod's, or one outside the scanned install); last, as
    the browser above covers the install's."""

    bl_label = "Import From Files"
    bl_idname = "VIEW3D_PT_me3_files"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Mass Explorer"
    bl_parent_id = "VIEW3D_PT_me3_importer"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        col = self.layout.column(align=True)
        col.operator("import_scene.me3_level", text="Level (.pcc)", icon="WORLD")
        col.operator("import_scene.me3_models", text="All Models in a Package (.pcc)", icon="MESH_DATA")
        col.operator("import_scene.me3_animset", text="Animations onto an Armature (.pcc)", icon="ACTION")


PANEL_CLASSES = (
    ME3LevelListItem,
    ME3SubLevelItem,
    ME3AssetItem,
    ME3MapPackageItem,
    ME3AnimSequenceItem,
    ME3RigAnimItem,
    ME3CutsceneItem,
    ME3ConversationItem,
    ME3ConvLineItem,
    ME3SceneProperties,
    ME3_UL_level_list,
    ME3_UL_sublevel_list,
    ME3_UL_asset_list,
    ME3_UL_map_cutscene_packages,
    ME3_UL_map_conversation_packages,
    ME3_UL_anim_list,
    ME3_UL_rig_anim_list,
    ME3_UL_action_list,
    ME3_UL_cutscene_list,
    ME3_UL_conversation_list,
    ME3_UL_conv_line_list,
    VIEW3D_PT_me3_importer,
    VIEW3D_PT_me3_animations,
    VIEW3D_PT_me3_cutscenes,
    VIEW3D_PT_me3_conversations,
    VIEW3D_PT_me3_files,
)
