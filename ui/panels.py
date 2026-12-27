"""Blender 5.2 View3D N-Panel and property group for the Mass Effect importer.

The Mass Explorer tab, top to bottom:

    Mass Effect Importer   the game, with its folder and Scan folded away once it is scanned; then a
                           browser of what the install holds: its maps by their in-game names, one
                           asset category (characters, weapons, vehicles, props, ...), or a search
                           through all of them
      Animations           the animation sets made for the selected armature (an imported
                           character's are listed at once), a set's sequences, onto the armature
      Cutscenes            the picked map's packages with cutscenes, a package's cutscenes
      Conversations        the picked map's packages with conversations, a conversation's lines

The sidebar holds what changes from one import to the next; how things are built is in the add-on
preferences (settings.py), a click away behind the gear. A .pcc picked on disk is imported from
File > Import.
"""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from ..me3_io import asset_index as ai
from .assets import (
    EVERYTHING,
    LEVELS,
    MAX_FOUND,
    asset_group_items,
    asset_list_stale,
    current_index,
    current_job,
    fill_asset_items,
    found_elsewhere,
    kind_icon,
    request_asset_list,
    request_picked_game,
    request_restore,
    rig_anim_picked,
    shown_assets,
    target_armature,
)
from .operators import (
    GAME_ITEMS,
    PERSISTENT_KINDS,
    get_game,
    get_me3_root,
    get_resolver,
    list_conversations_into,
    list_cutscenes_into,
    refresh_conversation_lines,
    refresh_sublevel_list,
)
from .preview import (
    action_removable,
    action_shown,
    draw_transport,
    on_action_picked,
    on_sequence_picked,
    preview_action,
)
from .settings import (
    ADDON_ID,
    BAKED_LIGHTING_DESC,
    DECALS_DESC,
    FOLIAGE_DESC,
    IGNORE_CHARACTERS_DESC,
    TERRAIN_DESC,
    settings_owner,
)


def anim_item_shown(item, text: str) -> bool:
    text = text.strip().lower()
    return not text or text in item.name.lower()


def cutscene_item_shown(item, props) -> bool:
    return anim_item_shown(item, props.cutscene_filter) and (item.cameras > 0 or not props.cutscene_cameras_only)


def level_filter(props):
    """A test of whether the level list shows an item: a map (or any level, with Maps Only off) with
    each word of the text in its package, its in-game name or its mission."""
    words = ai.search_words(props.level_filter)
    maps_only = props.level_maps_only

    def shown(item) -> bool:
        if maps_only and item.kind not in PERSISTENT_KINDS:
            return False
        text = item.search or item.name.lower()  # (listed by an older version)
        return all(w in text for w in words)

    return shown


class ME3LevelListItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Package")
    kind: StringProperty(name="Type")
    title: StringProperty(name="In-Game Name")  # its map's, for a sub-level; "" when none is known
    mission: StringProperty(name="Mission")
    search: StringProperty(name="Searched Text")

    @property
    def label(self) -> str:
        return self.title or self.name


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
    category: StringProperty(name="Category")  # asset_index.CATEGORIES
    group: StringProperty(name="Group")
    package: StringProperty(name="Package")
    copies: IntProperty(name="Copies")
    search: StringProperty(name="Searched Text")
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
    self.game_title = ""
    if context is not None and context.scene is not None:
        request_picked_game(context.scene)  # a game scanned before comes back by itself


def _on_browse_changed(self, context):
    self.asset_group = "ALL"  # a group of the category left would hide everything in this one
    fill_asset_items(self, current_index(context))


def _on_asset_text_changed(self, context):
    if self.browse == EVERYTHING and asset_list_stale(self):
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


def _browse_items():
    """Levels, the search through everything, then the categories. Each category keeps its number
    (a saved scene holds it) wherever it is listed: Character Parts go below the characters."""
    items = [(cid, label, desc, icon, i + 1) for i, (cid, label, desc, icon) in enumerate(ai.CATEGORIES)]
    parts = next(it for it in items if it[0] == "PART")
    items.remove(parts)
    items.insert(1, parts)
    return [
        (LEVELS, "Levels", "Maps by their in-game names, and their sub-levels", "WORLD", 0),
        (EVERYTHING, "Everything", "Search all of the game's assets by name", "VIEWZOOM", 99),
        *items,
    ]


class ME3SceneProperties(bpy.types.PropertyGroup):
    me3_root: StringProperty(
        name="Game Folder",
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
    game_title: StringProperty(name="Scanned Game", default="")
    show_game: BoolProperty(name="Game Folder", description="Show the game's folder, Scan and the asset index", default=True)
    browse: EnumProperty(
        name="Browse",
        description="What to list: the levels, one category of the game's assets, or what a search finds in all of them",
        items=_browse_items(),
        default=LEVELS,
        update=_on_browse_changed,
    )

    # -- levels -------------------------------------------------------------------------------
    level_items: CollectionProperty(type=ME3LevelListItem)
    active_level_index: IntProperty(name="Active Level", default=0, update=_on_active_level_changed)
    level_filter: StringProperty(
        name="Search",
        description="Show only levels with these words in their in-game name, mission or package (case ignored)",
        default="", options={"TEXTEDIT_UPDATE"},
    )
    level_maps_only: BoolProperty(
        name="Maps Only",
        description="List only whole maps (BioP_*; the first game's BIOA_<map>00), which import with their "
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
    import_terrain: BoolProperty(name="Terrain", description=TERRAIN_DESC, default=True)
    import_foliage: BoolProperty(name="Foliage", description=FOLIAGE_DESC, default=True)
    import_decals: BoolProperty(name="Decals", description=DECALS_DESC, default=True)
    ignore_characters: BoolProperty(name="Ignore Characters", description=IGNORE_CHARACTERS_DESC, default=True)
    import_materials: BoolProperty(name="Materials & Textures", default=True)
    baked_lighting: BoolProperty(name="Light-Maps", description=BAKED_LIGHTING_DESC, default=False)

    # -- assets -------------------------------------------------------------------------------
    asset_items: CollectionProperty(type=ME3AssetItem)
    asset_items_category: StringProperty(name="Listed Category", default="")
    active_asset_index: IntProperty(name="Active Asset", default=0)
    asset_filter: StringProperty(
        name="Search",
        description="Show only assets with these words in their name, object path or group, in any order "
        "(case ignored). Ticking all or none acts on the shown assets only",
        default="",
        options={"TEXTEDIT_UPDATE"},
        update=_on_asset_text_changed,
    )
    asset_group: EnumProperty(name="Group", description="Show one group of the category", items=asset_group_items)
    asset_materials: BoolProperty(name="Materials & Textures", default=True)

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
    active_action_index: IntProperty(name="Active Action", default=-1, update=_on_action_picked)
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


def map_title(context, name: str) -> str:
    """A listed map's in-game name, or its package's."""
    low = name.lower()
    return next((it.label for it in context.scene.me3_props.level_items if it.name.lower() == low), name)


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
    """The levels by their in-game names, the map's code (its package without BioP_) dimmed behind."""

    def filter_items(self, context, data, propname):
        shown = level_filter(data)
        return [self.bitflag_filter_item if shown(it) else 0 for it in getattr(data, propname)], []

    def draw_filter(self, context, layout):
        pass  # filtering is driven by the fields above the list

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        is_map = item.kind in PERSISTENT_KINDS
        if is_map:
            split = layout.split(factor=0.74, align=True)
            split.label(text=item.label, icon="WORLD")
            _dimmed(split, item.name.split("_", 1)[-1] if item.title else "")
        else:  # a map's sub-levels share its name: theirs is the package
            split = layout.split(factor=0.66, align=True)
            split.label(text=item.name, icon="OUTLINER_COLLECTION")
            _dimmed(split, item.title)


def _dimmed(layout, text: str, icon: str = "NONE") -> None:
    """Secondary text at the right of a row. A long name beside it is cut first: `split` the row to
    keep the name's share."""
    row = layout.row()
    row.alignment = "RIGHT"
    row.enabled = False
    row.label(text=text, icon=icon)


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
        bit = self.bitflag_filter_item
        return [bit if shown else 0 for shown in shown_assets(data)], []

    def draw_filter(self, context, layout):
        pass

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.prop(item, "selected", text="")
        if data.asset_group == "ALL":
            row = row.split(factor=0.7, align=True)
        row.label(text=item.name, icon=kind_icon(item.kind))
        if data.asset_group == "ALL":
            _dimmed(row, item.group)


class ME3_UL_map_cutscene_packages(bpy.types.UIList):
    """The picked map's packages with Matinee sequences, and how many of them are cutscenes with
    cameras (a camera beside the number); those without any are dimmed."""

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        return [self.bitflag_filter_item if it.cutscenes else 0 for it in items], []

    def draw_filter(self, context, layout):
        pass

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        split = layout.split(factor=0.8, align=True)
        split.active = item.directors > 0
        split.label(text=item.name, icon="FILE_MOVIE")
        _dimmed(split, str(item.directors or item.cutscenes), "CAMERA_DATA" if item.directors else "NONE")


class ME3_UL_map_conversation_packages(bpy.types.UIList):
    """The picked map's packages that start conversations, and how many."""

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        return [self.bitflag_filter_item if it.conversations else 0 for it in items], []

    def draw_filter(self, context, layout):
        pass

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        split = layout.split(factor=0.84, align=True)
        split.label(text=item.name, icon="PACKAGE")
        _dimmed(split, str(item.conversations))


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
        speed = f" x{item.rate_scale:.2g}" if abs(item.rate_scale - 1.0) > 1e-3 else ""
        frames = f"{item.num_frames}f{speed}"
        if data.anim_filter == item.anim_set + ".":  # one set is picked: its name is in the search field
            split = row.split(factor=0.74, align=True)
            split.label(text=item.sequence)
            _dimmed(split, frames)
        else:
            split = row.split(factor=0.5, align=True)
            split.label(text=item.sequence)
            _dimmed(split, f"{frames}  {item.anim_set}")


class ME3_UL_action_list(bpy.types.UIList):
    """The Actions imported onto the target armature: clicking one plays it, its X removes it."""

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
        arm_obj = target_armature(context)
        if arm_obj is not None and action_removable(item, arm_obj):
            row.operator("me3.remove_action", text="", icon="X", emboss=False).action = item.name
        else:
            row.label(text="", icon="BLANK1")


def rig_anim_item_shown(item, text: str) -> bool:
    text = text.strip().lower()
    return not text or text in item.name.lower() or text in item.group.lower() or text in item.package.lower()


class ME3_UL_rig_anim_list(bpy.types.UIList):
    """The animation sets made for the target armature (a star: from its own package) and how many
    sequences each has, filtered by the scene's rig_anim_filter."""

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        text = data.rig_anim_filter
        return [self.bitflag_filter_item if rig_anim_item_shown(it, text) else 0 for it in items], []

    def draw_filter(self, context, layout):
        pass

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        split = layout.split(factor=0.84, align=True)
        split.label(text=item.name, icon="SOLO_ON" if item.own else "ACTION")
        _dimmed(split, str(item.sequences))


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


def _draw_tick_buttons(row, operator: str) -> None:
    """Tick or untick everything a list shows, at the end of its search field."""
    row.operator(operator, text="", icon="CHECKBOX_HLT").action = "ALL"
    row.operator(operator, text="", icon="CHECKBOX_DEHLT").action = "NONE"


def _import_button(layout, operator: str, text: str):
    row = layout.row()
    row.scale_y = 1.4
    return row.operator(operator, text=text, icon="IMPORT")


class VIEW3D_PT_me3_importer(bpy.types.Panel):
    bl_label = "Mass Effect Importer"
    bl_idname = "VIEW3D_PT_me3_importer"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Mass Explorer"

    def draw_header_preset(self, context):
        self.layout.operator("preferences.addon_show", text="", icon="PREFERENCES", emboss=False).module = ADDON_ID

    def draw(self, context):
        layout = self.layout
        props = context.scene.me3_props
        scanned = len(props.level_items) > 0
        if not scanned or current_job(context) is None:
            request_restore(context.scene)  # a new scene, or a new session: the last scan, from the cache
        self._draw_game(layout, context, props, scanned)
        if not scanned:
            return
        self._draw_browse(layout, context, props)
        if props.browse == LEVELS:
            self._draw_levels(layout, context, props)
        else:
            self._draw_assets(layout, context, props)

    # -- the game -----------------------------------------------------------------------------

    @staticmethod
    def _draw_game(layout, context, props, scanned: bool):
        header, body = layout.panel_prop(props, "show_game")
        header.prop(props, "game", text="")
        if body is not None:
            body.prop(props, "me3_root", text="Folder")
            row = body.row(align=True)
            row.scale_y = 1.0 if scanned else 1.4
            row.operator("me3.scan_install", text="Scan Again" if scanned else "Scan Game Installation", icon="FILE_REFRESH")
        job = current_job(context)
        if not scanned:
            _hint(layout, "Scan the game installation to browse its\nmaps, characters, weapons, vehicles and props.")
            if body is None:
                layout.operator("me3.scan_install", icon="FILE_REFRESH")
        elif job is not None and job.state == "building":
            row = layout.row(align=True)
            frac = job.done / job.total if job.total else 0.0
            row.progress(factor=frac, type="BAR", text=f"Reading assets: {job.done:,} of {job.total:,} packages")
            row.operator("me3.cancel_asset_index", text="", icon="CANCEL")
        elif job is None or job.state != "ready":
            row = layout.row(align=True)
            row.label(text=(job.message if job is not None else "") or "Assets not indexed", icon="ERROR")
            row.operator("me3.rebuild_asset_index", text="", icon="FILE_REFRESH")
        elif body is not None:
            row = body.row(align=True)
            row.label(text=job.message, icon="CHECKMARK")
            row.operator("me3.rebuild_asset_index", text="", icon="FILE_REFRESH")

    @staticmethod
    def _draw_browse(layout, context, props):
        """What to list, and the one search field for it."""
        row = layout.row(align=True)
        row.prop(props, "browse", text="")
        if props.browse not in (LEVELS, EVERYTHING) and current_index(context) is not None:
            row.prop(props, "asset_group", text="")
        row = layout.row(align=True)
        if props.browse == LEVELS:
            row.prop(props, "level_filter", text="", icon="VIEWZOOM", placeholder="Place, mission or package")
            row.prop(props, "level_maps_only", text="", icon="WORLD")
        else:
            row.prop(props, "asset_filter", text="", icon="VIEWZOOM", placeholder="Search")
            _draw_tick_buttons(row, "me3.select_assets")

    @staticmethod
    def _draw_elsewhere(layout, context, props, text: str, shown: int):
        """What the search finds outside the list, a click away."""
        n = found_elsewhere(props, current_index(context), text, shown)
        if n:
            more = "More " if shown else ""
            layout.operator(
                "me3.search_everything", text=f"Show {n:,} {more}in All Assets", icon="VIEWZOOM",
            ).text = text

    # -- levels -------------------------------------------------------------------------------

    def _draw_levels(self, layout, context, props):
        layout.template_list("ME3_UL_level_list", "", props, "level_items", props, "active_level_index", rows=8)
        shown = level_filter(props)
        if props.level_filter:
            hits = sum(1 for it in props.level_items if shown(it))
            if not hits and props.level_maps_only:
                words = ai.search_words(props.level_filter)
                subs = sum(1 for it in props.level_items if all(w in it.search for w in words))
                if subs:
                    layout.prop(props, "level_maps_only", text=f"Show {subs} matching sub-levels", toggle=True,
                                invert_checkbox=True, icon="OUTLINER_COLLECTION")
            if not hits:
                self._draw_elsewhere(layout, context, props, props.level_filter, 0)
        i = props.active_level_index
        item = props.level_items[i] if 0 <= i < len(props.level_items) else None
        if item is None or not shown(item):
            layout.label(text="Pick a level in the list", icon="INFO")
            return
        is_map = item.kind in PERSISTENT_KINDS
        col = layout.column(align=True)
        col.scale_y = 0.85
        if item.mission:
            col.label(text=item.mission, icon="BOOKMARKS")
        if is_map and item.title:
            col.label(text=item.name, icon="PACKAGE")
        name = item.label if is_map else item.name
        _import_button(layout, "me3.import_selected_level", f"Import {name}")

        if is_map:
            self._draw_sublevels(layout, props, item)
        header, body = layout.panel("me3_level_options", default_closed=True)
        header.label(text="What to Import")
        if body is not None:
            self._draw_level_options(body, context, props)

    @staticmethod
    def _draw_level_options(layout, context, props):
        settings = settings_owner(context)
        grid = layout.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
        grid.prop(props, "import_static_meshes")
        grid.prop(props, "import_skeletal_meshes")
        sub = grid.row()
        sub.active = props.import_skeletal_meshes or props.import_static_meshes
        sub.prop(props, "ignore_characters", text="Characters", invert_checkbox=True)
        grid.prop(props, "import_lights")
        grid.prop(props, "import_terrain")
        grid.prop(props, "import_foliage")
        sub = grid.row()
        sub.active = props.import_static_meshes
        sub.prop(props, "import_decals")
        sub = grid.row()
        sub.active = props.import_materials
        sub.prop(props, "baked_lighting")
        _draw_materials(layout, props, "import_materials", settings, "max_texture_size")

    @staticmethod
    def _draw_sublevels(layout, props, item):
        """The map's sub-levels, folded: ticked in the header, picked one by one inside."""
        items = props.sublevel_items if props.sublevel_parent == item.name.lower() else ()
        header, body = layout.panel("me3_sublevels", default_closed=True)
        header.prop(props, "import_streaming_levels", text="")
        ticked = sum(1 for s in items if s.selected)
        header.label(text=f"Sub-Levels: {ticked} of {len(items)}" if items else "Sub-Levels")
        if body is None:
            return
        body.active = props.import_streaming_levels
        body.prop(props, "include_design_levels")
        if not items:
            body.label(text="This level streams no sub-levels")
            return
        row = body.row(align=True)
        row.prop(props, "sublevel_filter", text="", icon="VIEWZOOM", placeholder="Search")
        _draw_tick_buttons(row, "me3.select_sublevels")
        row.operator("me3.list_sublevels", text="", icon="FILE_REFRESH")
        body.template_list("ME3_UL_sublevel_list", "", props, "sublevel_items", props, "active_sublevel_index", rows=6)

    # -- assets -------------------------------------------------------------------------------

    def _draw_assets(self, layout, context, props):
        index = current_index(context)
        if index is None:
            job = current_job(context)
            if job is not None and job.state == "building":
                _hint(layout, "The asset index is still being read.")
            return
        everything = props.browse == EVERYTHING
        if asset_list_stale(props):
            request_asset_list(context.scene)  # (another text, or a list an older version made)
        layout.template_list("ME3_UL_asset_list", "", props, "asset_items", props, "active_asset_index", rows=9)
        items = props.asset_items
        shown = shown_assets(props)
        n_shown = sum(shown)
        ticks = [False] * len(items)
        items.foreach_get("selected", ticks)
        ticked = [items[k] for k, tick in enumerate(ticks) if tick and shown[k]]
        if everything:
            total = len(index.search(props.asset_filter))
            if not ai.search_words(props.asset_filter):
                _hint(layout, "Type a name: Atlas, Garrus, shuttle, omni-tool")
            elif not total:
                layout.label(text="Nothing by that name", icon="INFO")
            elif total > MAX_FOUND:
                layout.label(text=f"The first {MAX_FOUND} of {total:,}: add a word to narrow it", icon="INFO")
        else:
            self._draw_elsewhere(layout, context, props, props.asset_filter, n_shown)

        i = props.active_asset_index
        active = items[i] if 0 <= i < len(items) and shown[i] else None
        picked = ticked or ([active] if active is not None else [])
        if active is not None:
            self._draw_asset_info(layout, index, active)
        if not picked:
            if n_shown:
                layout.label(text="Pick an asset, or tick several", icon="INFO")
            return
        if any(it.kind == ai.KIND_ANIMSET for it in picked):
            _hint(layout, "Animation sets play on an armature: list the\nsequences, then use the Animations panel.")
            layout.operator("me3.show_asset_sequences", icon="ACTION")
            return
        name = picked[0].name if picked[0].kind == ai.KIND_PAWN else picked[0].object_name
        _import_button(
            layout, "me3.import_assets", f"Import {name}" if len(picked) == 1 else f"Import {len(picked)} Ticked Assets",
        )
        _draw_materials(layout, props, "asset_materials", settings_owner(context), "asset_max_texture_size")

    @staticmethod
    def _draw_asset_info(layout, index, active):
        """What the picked asset is and where it comes from."""
        col = layout.column(align=True)
        col.scale_y = 0.85
        copies = f" and {active.copies - 1} more" if active.copies > 1 else ""
        if active.kind == ai.KIND_PACKAGE:
            col.label(text=f"Every model in {active.package}", icon="PACKAGE")
            return
        col.label(text=active.path, icon=kind_icon(active.kind))
        col.label(text=f"In {active.package}{copies}", icon="PACKAGE")
        if active.kind == ai.KIND_SKELETAL and active.category == "PART":
            worn = [e for e in index.outfit_for(active.path) if e.path.lower() != active.path.lower()]
            if worn:
                col.label(text="Worn with " + ", ".join(e.name for e in worn), icon="LINKED")


def _draw_materials(layout, props, toggle: str, settings, size: str) -> None:
    """Materials on or off, and the texture size (a preference) beside it."""
    row = layout.row(align=True)
    row.prop(props, toggle, text="Materials")
    if settings is not None:
        sub = row.row(align=True)
        sub.active = getattr(props, toggle)
        sub.prop(settings, size, text="")


class VIEW3D_PT_me3_animations(bpy.types.Panel):
    bl_label = "Animations"
    bl_idname = "VIEW3D_PT_me3_animations"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Mass Explorer"
    bl_parent_id = "VIEW3D_PT_me3_importer"  # open: importing a character fills it

    def draw(self, context):
        layout = self.layout
        props = context.scene.me3_props
        target = target_armature(context)
        self._draw_sets(layout, context, props, target)
        self._draw_sequences(layout, context, props, target)
        if target is not None:
            self._draw_actions(layout, context, props, target)
        _draw_other_package(layout, props, "anim_package", "me3.list_anim_sequences", "Another Package or File")

    @staticmethod
    def _draw_sets(layout, context, props, target):
        if target is None:
            _hint(layout, "Import a character, or select one's\narmature, to list its animations.")
            return
        listed = props.rig_anim_target == target.name
        items = props.rig_anim_items if listed else ()
        row = layout.row(align=True)
        row.label(text=f"{target.name}: {len(items)} sets" if items else target.name, icon="ARMATURE_DATA")
        row.operator("me3.find_rig_animations", text="" if listed else "Find Animations", icon="FILE_REFRESH" if listed else "VIEWZOOM")
        if not listed:
            if current_index(context) is None:
                _hint(layout, "Scan the game installation to find every\nanimation set made for this skeleton.")
            return
        if not items:
            layout.label(text="No animation set fits its skeleton", icon="INFO")
            return
        layout.prop(props, "rig_anim_filter", text="", icon="VIEWZOOM", placeholder="Search animation sets")
        layout.template_list("ME3_UL_rig_anim_list", "", props, "rig_anim_items", props, "active_rig_anim_index", rows=5)

    @staticmethod
    def _draw_sequences(layout, context, props, target):
        if not props.anim_items:
            if target is not None and props.rig_anim_items:
                layout.label(text="Pick an animation set above", icon="INFO")
            return
        row = layout.row(align=True)
        row.label(text="Sequences", icon="ACTION")
        _dimmed(row, props.anim_package_name)
        row = layout.row(align=True)
        row.prop(props, "anim_filter", text="", icon="VIEWZOOM", placeholder="Search sequences")
        _draw_tick_buttons(row, "me3.select_anim_sequences")
        layout.template_list("ME3_UL_anim_list", "", props, "anim_items", props, "active_anim_index", rows=7)
        settings = settings_owner(context)
        row = layout.row(align=True)
        if settings is not None:
            row.prop(settings, "anim_preview")
        sub = row.row(align=True)
        sub.enabled = target is not None and 0 <= props.active_anim_index < len(props.anim_items)
        sub.operator("me3.preview_anim_sequence", text="Preview", icon="HIDE_OFF")
        if target is not None and preview_action(target) is not None:
            draw_transport(layout.column(), context, target)
        ticked = sum(1 for it in props.anim_items if it.selected)
        if target is None:
            layout.label(text="Select the armature to animate", icon="ERROR")
        elif ticked:
            what = "Sequence" if ticked == 1 else "Sequences"
            _import_button(layout, "me3.import_anim_sequences", f"Import {ticked} {what}")
        else:
            layout.label(text="Tick the sequences to import as Actions", icon="INFO")

    @staticmethod
    def _draw_actions(layout, context, props, target):
        if not any(action_shown(a, target) for a in bpy.data.actions):
            return
        row = layout.row(align=True)
        row.label(text=f"Actions on {target.name}", icon="ACTION")
        if any(action_removable(a, target) for a in bpy.data.actions):
            row.operator("me3.remove_all_actions", text="", icon="TRASH")
        layout.template_list("ME3_UL_action_list", "", bpy.data, "actions", props, "active_action_index", rows=4)
        if preview_action(target) is None:
            draw_transport(layout.column(), context, target)


def _draw_map_step(layout, context, what: str) -> str:
    """Step 1 of the cinematic panels: the map, and whether its level is in the scene. Returns the map."""
    name = picked_map(context)
    box = layout.box()
    if not name:
        _hint(box, f"Pick a map under Browse: Levels: its {what}\nare listed here.", icon="WORLD")
        return ""
    title = map_title(context, name)
    row = box.row(align=True)
    row.label(text=f"1. {title}", icon="WORLD")
    if level_in_scene(context, name):
        row.label(text="", icon="CHECKMARK")
    else:
        _hint(box, "Import the level first: it has the\nlights and materials they change.")
        if context.scene.me3_props.browse != LEVELS:  # else its Import button is just above
            box.operator("me3.import_selected_level", text=f"Import {title}", icon="IMPORT").level = name
    return name


def _no_index_text(context, what: str) -> str:
    job = current_job(context)
    if job is not None and job.state == "building":
        return f"Waiting for the asset index, which knows\nwhich packages {what}."
    return f"Scan the game installation: its asset\nindex knows which packages {what}."


def _draw_other_package(layout, props, prop: str, op_id: str, label: str):
    header, body = layout.panel(f"me3_other_{prop}", default_closed=True)
    header.label(text=label)
    if body is not None:
        row = body.row(align=True)
        row.prop(props, prop, text="")
        row.operator(op_id, text="", icon="FILE_REFRESH")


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
            box.label(text=f"{map_title(context, name)} has no cutscenes")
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
            box.label(text=f"{map_title(context, name)} has no conversations")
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
)
