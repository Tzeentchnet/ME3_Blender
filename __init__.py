"""Mass Explorer: a Blender 5.x extension that imports Mass Effect 3 and the Legendary Edition's three games."""

from __future__ import annotations

import bpy
from bpy.props import PointerProperty, StringProperty

from .ui.assets import ASSET_CLASSES, clear_index_jobs, on_file_loaded, subscribe_selection, unsubscribe_selection
from .ui.operators import (
    IMPORT_SCENE_OT_me3_animset,
    IMPORT_SCENE_OT_me3_conversation,
    IMPORT_SCENE_OT_me3_cutscene,
    IMPORT_SCENE_OT_me3_level,
    IMPORT_SCENE_OT_me3_models,
    ME3_OT_import_anim_sequences,
    ME3_OT_import_selected_level,
    ME3_OT_list_anim_sequences,
    ME3_OT_list_conversations,
    ME3_OT_list_cutscenes,
    ME3_OT_list_sublevels,
    ME3_OT_scan_install,
    ME3_OT_select_anim_sequences,
    ME3_OT_select_sublevels,
    clear_resolver_cache,
)
from .ui.panels import PANEL_CLASSES, ME3SceneProperties
from .ui.preview import PREVIEW_CLASSES


class ME3AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    me3_root: StringProperty(
        name="Game Installation Path",
        description="Mass Effect 3 folder (the one containing BIOGame), or a Mass Effect Legendary Edition folder. "
        "Used when the scene's Game Directory is empty",
        subtype="DIR_PATH",
        default="",
    )

    def draw(self, context):
        self.layout.prop(self, "me3_root")


def _menu_func_import(self, context):
    self.layout.operator(IMPORT_SCENE_OT_me3_level.bl_idname, text="Mass Effect Level (.pcc)")
    self.layout.operator(IMPORT_SCENE_OT_me3_models.bl_idname, text="Mass Effect Models (.pcc)")
    self.layout.operator(IMPORT_SCENE_OT_me3_animset.bl_idname, text="Mass Effect Animations (.pcc)")
    self.layout.operator(IMPORT_SCENE_OT_me3_cutscene.bl_idname, text="Mass Effect Cutscene (.pcc)")
    self.layout.operator(IMPORT_SCENE_OT_me3_conversation.bl_idname, text="Mass Effect Conversation (.pcc)")


_OPERATOR_CLASSES = (
    ME3_OT_scan_install,
    ME3_OT_import_selected_level,
    IMPORT_SCENE_OT_me3_level,
    IMPORT_SCENE_OT_me3_models,
    IMPORT_SCENE_OT_me3_animset,
    IMPORT_SCENE_OT_me3_cutscene,
    IMPORT_SCENE_OT_me3_conversation,
    ME3_OT_list_anim_sequences,
    ME3_OT_select_anim_sequences,
    ME3_OT_import_anim_sequences,
    ME3_OT_list_cutscenes,
    ME3_OT_list_conversations,
    ME3_OT_select_sublevels,
    ME3_OT_list_sublevels,
)

# Property groups and lists before the panels that use them (PANEL_CLASSES keeps that order)
_CLASSES = (ME3AddonPreferences,) + _OPERATOR_CLASSES + ASSET_CLASSES + PREVIEW_CLASSES + PANEL_CLASSES


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.me3_props = PointerProperty(type=ME3SceneProperties)
    bpy.types.TOPBAR_MT_file_import.append(_menu_func_import)
    bpy.app.handlers.load_post.append(on_file_loaded)
    subscribe_selection()


def unregister():
    unsubscribe_selection()
    if on_file_loaded in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_file_loaded)
    bpy.types.TOPBAR_MT_file_import.remove(_menu_func_import)
    if hasattr(bpy.types.Scene, "me3_props"):
        del bpy.types.Scene.me3_props
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    clear_index_jobs()
    clear_resolver_cache()
