"""Blender 5.2 View3D N-Panel and property group for the Mass Effect importer."""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from .operators import (
    BAKED_LIGHTING_DESC,
    CINEMATIC_STAGES_DESC,
    CINEMATIC_STAGES_ITEMS,
    GAME_ITEMS,
    HIDE_LIGHTS_DESC,
    HIDE_VOLUMETRICS_DESC,
    DECALS_DESC,
    FOLIAGE_DESC,
    TERRAIN_DESC,
    TERRAIN_FULL_DESC,
    IGNORE_CHARACTERS_DESC,
    AMBIENT_POSES_DESC,
    INCLUDE_HIDDEN_DESC,
    MESH_NAMES_DESC,
    PERSISTENT_KINDS,
    PUSH_TO_NLA_DESC,
    TEX_SIZE_ITEMS,
    refresh_conversation_lines,
    refresh_sublevel_list,
)


def anim_item_shown(item, text: str) -> bool:
    text = text.strip().lower()
    return not text or text in item.name.lower()


def cutscene_item_shown(item, props) -> bool:
    return anim_item_shown(item, props.cutscene_filter) and (item.cameras > 0 or not props.cutscene_cameras_only)


class ME3LevelListItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Package")
    kind: StringProperty(name="Type")


class ME3SubLevelItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Package")
    kind: StringProperty(name="Type")
    found: BoolProperty(name="In Install", default=True)
    selected: BoolProperty(name="Import", default=True)


def _on_active_level_changed(self, context):
    refresh_sublevel_list(context)


def _on_game_changed(self, context):
    """The scanned level list belongs to one game of one folder: drop it when either changes."""
    self.level_items.clear()
    self.sublevel_items.clear()
    self.sublevel_parent = ""


class ME3AnimSequenceItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Action")  # <AnimSet>.<Sequence>, what the list filter searches
    anim_set: StringProperty(name="AnimSet")
    anim_set_uindex: IntProperty(name="AnimSet Export")
    sequence: StringProperty(name="Sequence")
    num_frames: IntProperty(name="Frames")
    length: FloatProperty(name="Length", subtype="TIME_ABSOLUTE", unit="TIME_ABSOLUTE")
    rate_scale: FloatProperty(name="Rate Scale")
    selected: BoolProperty(name="Import", default=False)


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
    level_items: CollectionProperty(type=ME3LevelListItem)
    active_level_index: IntProperty(name="Active Level", default=0, update=_on_active_level_changed)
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

    anim_package: StringProperty(
        name="Package",
        description="Animation package: a .pcc file, or a package name from the scanned install (e.g. BioH_Liara_00)",
        subtype="FILE_PATH",
        default="",
    )
    anim_package_loaded: StringProperty(name="Listed Package", default="")
    anim_items: CollectionProperty(type=ME3AnimSequenceItem)
    anim_filter: StringProperty(
        name="Filter",
        description="Show only sequences whose '<AnimSet>.<Sequence>' name contains this text (case ignored). "
        "All / None / Invert act on the shown sequences only",
        default="",
        options={"TEXTEDIT_UPDATE"},
    )
    active_anim_index: IntProperty(name="Active Sequence", default=0)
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

    cutscene_package: StringProperty(
        name="Package",
        description="Cutscene package: a .pcc file, or a package name from the game folder (e.g. BioD_ProEar_140Invasion)",
        subtype="FILE_PATH",
        default="",
    )
    cutscene_package_loaded: StringProperty(name="Listed Package", default="")
    cutscene_items: CollectionProperty(type=ME3CutsceneItem)
    active_cutscene_index: IntProperty(name="Active Cutscene", default=0)
    cutscene_filter: StringProperty(
        name="Filter",
        description="Show only cutscenes whose name contains this text (case ignored)",
        default="",
        options={"TEXTEDIT_UPDATE"},
    )
    conversation_package: StringProperty(
        name="Level",
        description="Level package whose conversations to list: a .pcc file, or a package name from the game folder "
        "(e.g. BioA_Cat002_050Shuttle). Its conversations are in the level's _LOC_INT package",
        subtype="FILE_PATH",
        default="",
    )
    conversation_package_loaded: StringProperty(name="Listed Level", default="")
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

    cutscene_cameras_only: BoolProperty(
        name="With Cameras Only",
        description="Show only the cutscenes that have a camera. The others move actors without one and can "
        "still be imported",
        default=True,
    )


class ME3_UL_level_list(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        if self.layout_type in {"DEFAULT", "COMPACT"}:
            row = layout.row(align=True)
            row.label(text=item.name, icon="WORLD" if item.kind in PERSISTENT_KINDS else "OUTLINER_COLLECTION")
            row.label(text=item.kind)
        elif self.layout_type == "GRID":
            layout.alignment = "CENTER"
            layout.label(text=item.name)


class ME3_UL_sublevel_list(bpy.types.UIList):
    """Streaming sub-levels of the selected persistent level, with a tick box each."""

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        flags = [self.bitflag_filter_item if anim_item_shown(it, data.sublevel_filter) else 0 for it in items]
        return flags, []

    def draw_filter(self, context, layout):
        pass  # filtering is driven by the sublevel_filter field above the list

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.active = item.found
        row.prop(item, "selected", text="")
        row.label(text=item.name)
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.label(text=item.kind if item.found else "not found", icon="NONE" if item.found else "ERROR")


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

        if len(props.level_items) > 0:
            box.template_list("ME3_UL_level_list", "", props, "level_items", props, "active_level_index", rows=6)
            col = box.column(align=True)
            col.prop(props, "import_streaming_levels")
            item = props.level_items[props.active_level_index] if 0 <= props.active_level_index < len(props.level_items) else None
            listed = item is not None and item.kind in PERSISTENT_KINDS and props.sublevel_parent == item.name.lower()
            if listed and props.import_streaming_levels:
                self._draw_sublevels(box, props)
                col = box.column(align=True)
            col.prop(props, "include_design_levels")
            col.prop(props, "import_static_meshes")
            col.prop(props, "import_skeletal_meshes")
            sub = col.row()
            sub.active = props.import_skeletal_meshes or props.import_static_meshes
            sub.prop(props, "ignore_characters")
            sub = col.row()
            sub.active = props.import_skeletal_meshes
            sub.prop(props, "ambient_poses")
            sub = col.row()
            sub.active = props.import_skeletal_meshes or props.import_static_meshes
            sub.prop(props, "include_hidden")
            sub = col.row()
            sub.active = props.import_skeletal_meshes
            sub.prop(props, "cinematic_stages")
            sub = col.row()
            sub.active = props.import_static_meshes
            sub.prop(props, "mesh_names")
            col.prop(props, "import_lights")
            sub = col.row()
            sub.active = props.import_lights
            sub.prop(props, "hide_lights")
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
            col.prop(props, "import_materials")
            sub = col.row()
            sub.active = props.import_materials
            sub.prop(props, "baked_lighting")
            sub = col.row()
            sub.active = props.import_materials
            sub.prop(props, "hide_volumetrics")
            col.prop(props, "max_texture_size")
            box.operator("me3.import_selected_level", icon="IMPORT")

        layout.separator()
        col2 = layout.column(align=True)
        col2.label(text="Import From .PCC File:")
        col2.operator("import_scene.me3_level", text="Import Level (.pcc)", icon="WORLD")
        col2.operator("import_scene.me3_models", text="Import Models (.pcc)", icon="MESH_DATA")
        col2.operator("import_scene.me3_animset", text="Import Animations (.pcc)", icon="ACTION")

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
        layout.prop(props, "anim_package")
        layout.operator("me3.list_anim_sequences", icon="FILE_REFRESH")
        if not props.anim_items:
            return
        layout.prop(props, "anim_filter", text="", icon="VIEWZOOM")
        layout.template_list("ME3_UL_anim_list", "", props, "anim_items", props, "active_anim_index", rows=8)
        row = layout.row(align=True)
        for action, text in (("ALL", "All"), ("NONE", "None"), ("INVERT", "Invert")):
            row.operator("me3.select_anim_sequences", text=text).action = action
        ticked = sum(1 for it in props.anim_items if it.selected)
        col = layout.column(align=True)
        col.prop(props, "anim_apply_rate_scale")
        col.prop(props, "anim_fit_scene_range")
        col.prop(props, "anim_push_to_nla")
        arm = context.active_object
        target = arm.find_armature() if arm is not None and arm.type == "MESH" else arm
        col = layout.column()
        if target is None or target.type != "ARMATURE":
            col.label(text="Select a target Armature", icon="ERROR")
        else:
            col.label(text=f"Target: {target.name}", icon="ARMATURE_DATA")
        sub = col.row()
        sub.enabled = ticked > 0
        sub.operator("me3.import_anim_sequences", text=f"Import {ticked} Sequence(s)", icon="IMPORT")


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
        layout.prop(props, "cutscene_package")
        layout.operator("me3.list_cutscenes", icon="FILE_REFRESH")
        items = props.cutscene_items
        if not items:
            return
        row = layout.row(align=True)
        row.prop(props, "cutscene_filter", text="", icon="VIEWZOOM")
        row.prop(props, "cutscene_cameras_only", text="", icon="CAMERA_DATA")
        layout.template_list("ME3_UL_cutscene_list", "", props, "cutscene_items", props, "active_cutscene_index", rows=6)
        i = props.active_cutscene_index
        item = items[i] if 0 <= i < len(items) and cutscene_item_shown(items[i], props) else None
        if item is None:
            layout.label(text="Pick a cutscene in the list", icon="INFO")
            return
        col = layout.column(align=True)
        col.label(text=f"{item.length:.1f} s, {item.groups} groups, {item.cameras} cameras, {item.cuts} cuts")
        col.label(text="Import the level first: the cutscene keys its lights and materials", icon="INFO")
        op = layout.operator("import_scene.me3_cutscene", text="Import Cutscene", icon="IMPORT")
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
        layout.prop(props, "conversation_package")
        layout.operator("me3.list_conversations", icon="FILE_REFRESH")
        items = props.conversation_items
        if not items:
            return
        row = layout.row(align=True)
        row.prop(props, "conversation_filter", text="", icon="VIEWZOOM")
        row.prop(props, "conversation_stage_only", text="", icon="OUTLINER_OB_ARMATURE")
        layout.template_list("ME3_UL_conversation_list", "", props, "conversation_items", props,
                             "active_conversation_index", rows=4)
        i = props.active_conversation_index
        item = items[i] if 0 <= i < len(items) and conversation_item_shown(items[i], props) else None
        if item is None:
            layout.label(text="Pick a conversation in the list", icon="INFO")
            return
        col = layout.column(align=True)
        col.label(text=f"Stage: {item.stage or 'none'}; {item.lines} lines, {item.path_lines} played through")
        if props.conv_line_items:
            layout.template_list("ME3_UL_conv_line_list", "", props, "conv_line_items", props, "active_conv_line_index", rows=5)
        j = props.active_conv_line_index
        line = props.conv_line_items[j] if 0 <= j < len(props.conv_line_items) else None
        row = layout.row(align=True)
        sub = row.row(align=True)
        sub.enabled = line is not None
        op = sub.operator("import_scene.me3_conversation", text="Import Line", icon="IMPORT")
        op.filepath = props.conversation_package_loaded
        op.conversation = item.start
        op.line = line.name if line is not None else ""
        op.play_through = False
        op.from_sidebar = True
        op = row.operator("import_scene.me3_conversation", text="Play Through", icon="PLAY")
        op.filepath = props.conversation_package_loaded
        op.conversation = item.start
        op.line = ""
        op.play_through = True
        op.from_sidebar = True
        layout.label(text="Import the level first: the lines play in it", icon="INFO")
