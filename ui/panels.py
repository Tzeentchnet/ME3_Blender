"""Blender 5.2 View3D N-Panel and property group for Mass Effect 3 Importer."""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty

from .operators import IGNORE_CHARACTERS_DESC, TEX_SIZE_ITEMS


class ME3LevelListItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Package")
    kind: StringProperty(name="Type")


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


class ME3_UL_level_list(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        if self.layout_type in {"DEFAULT", "COMPACT"}:
            row = layout.row(align=True)
            row.label(text=item.name, icon="WORLD" if item.kind == "BioP" else "OUTLINER_COLLECTION")
            row.label(text=item.kind)
        elif self.layout_type == "GRID":
            layout.alignment = "CENTER"
            layout.label(text=item.name)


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
