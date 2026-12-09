"""Blender 5.2 View3D N-Panel and property group for Mass Effect 3 Importer."""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from .operators import IGNORE_CHARACTERS_DESC, PUSH_TO_NLA_DESC, TEX_SIZE_ITEMS


def anim_item_shown(item, text: str) -> bool:
    text = text.strip().lower()
    return not text or text in item.name.lower()


class ME3LevelListItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Package")
    kind: StringProperty(name="Type")


class ME3AnimSequenceItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Action")  # <AnimSet>.<Sequence>, what the list filter searches
    anim_set: StringProperty(name="AnimSet")
    anim_set_uindex: IntProperty(name="AnimSet Export")
    sequence: StringProperty(name="Sequence")
    num_frames: IntProperty(name="Frames")
    length: FloatProperty(name="Length", subtype="TIME_ABSOLUTE", unit="TIME_ABSOLUTE")
    rate_scale: FloatProperty(name="Rate Scale")
    selected: BoolProperty(name="Import", default=False)


class ME3SceneProperties(bpy.types.PropertyGroup):
    me3_root: StringProperty(
        name="ME3 Directory",
        description="Root Mass Effect 3 installation folder containing BIOGame. Leave empty to use the add-on preference",
        subtype="DIR_PATH",
        default="",
    )
    level_items: CollectionProperty(type=ME3LevelListItem)
    active_level_index: IntProperty(name="Active Level", default=0)

    import_streaming_levels: BoolProperty(name="Streaming Sub-Levels", default=True)
    include_design_levels: BoolProperty(name="Design Levels (BioD_*)", default=True)
    import_static_meshes: BoolProperty(name="Static Meshes", default=True)
    import_skeletal_meshes: BoolProperty(name="Skeletal Meshes", default=True)
    import_lights: BoolProperty(name="Lights", default=True)
    ignore_characters: BoolProperty(name="Ignore Characters", description=IGNORE_CHARACTERS_DESC, default=True)
    import_materials: BoolProperty(name="Materials & Textures", default=True)
    max_texture_size: EnumProperty(name="Max Tex Size", items=TEX_SIZE_ITEMS, default="1024")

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


class ME3_UL_level_list(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        if self.layout_type in {"DEFAULT", "COMPACT"}:
            row = layout.row(align=True)
            row.label(text=item.name, icon="WORLD" if item.kind == "BioP" else "OUTLINER_COLLECTION")
            row.label(text=item.kind)
        elif self.layout_type == "GRID":
            layout.alignment = "CENTER"
            layout.label(text=item.name)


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


class VIEW3D_PT_me3_importer(bpy.types.Panel):
    bl_label = "Mass Effect 3 Importer"
    bl_idname = "VIEW3D_PT_me3_importer"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "ME3"

    def draw(self, context):
        layout = self.layout
        props = context.scene.me3_props

        box = layout.box()
        box.prop(props, "me3_root")
        box.operator("me3.scan_install", icon="FILE_REFRESH")

        if len(props.level_items) > 0:
            box.template_list("ME3_UL_level_list", "", props, "level_items", props, "active_level_index", rows=6)
            col = box.column(align=True)
            col.prop(props, "import_streaming_levels")
            col.prop(props, "include_design_levels")
            col.prop(props, "import_static_meshes")
            col.prop(props, "import_skeletal_meshes")
            sub = col.row()
            sub.active = props.import_skeletal_meshes or props.import_static_meshes
            sub.prop(props, "ignore_characters")
            col.prop(props, "import_lights")
            col.prop(props, "import_materials")
            col.prop(props, "max_texture_size")
            box.operator("me3.import_selected_level", icon="IMPORT")

        layout.separator()
        col2 = layout.column(align=True)
        col2.label(text="Import From .PCC File:")
        col2.operator("import_scene.me3_level", text="Import Level (.pcc)", icon="WORLD")
        col2.operator("import_scene.me3_models", text="Import Models (.pcc)", icon="MESH_DATA")
        col2.operator("import_scene.me3_animset", text="Import Animations (.pcc)", icon="ACTION")


class VIEW3D_PT_me3_animations(bpy.types.Panel):
    bl_label = "Animations"
    bl_idname = "VIEW3D_PT_me3_animations"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "ME3"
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
