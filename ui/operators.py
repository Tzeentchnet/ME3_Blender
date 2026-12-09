"""Blender 5.2 operators for importing Mass Effect 3 Levels, Models, and Animations."""

from __future__ import annotations

import os
from typing import Optional

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

from ..blender_import.anim_builder import build_action_on_armature
from ..blender_import.level_builder import LevelImportOptions, import_level_package
from ..blender_import.material_builder import MaterialBuilder
from ..blender_import.mesh_builder import MeshBuilder
from ..me3_io.animation import parse_anim_set
from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.skeletal_mesh import resolve_skeletal_mesh_parents


_RESOLVER_CACHE: dict[str, AssetResolver] = {}


def get_me3_root(context: Optional[bpy.types.Context] = None) -> str:
    ctx = context or bpy.context
    if ctx and hasattr(ctx, "scene") and ctx.scene and hasattr(ctx.scene, "me3_props"):
        p = ctx.scene.me3_props.me3_root
        if p:
            return p
    prefs = None
    if ctx and hasattr(ctx, "preferences"):
        addon = ctx.preferences.addons.get(__package__.rsplit(".", 1)[0])
        if addon:
            prefs = addon.preferences
    if prefs and getattr(prefs, "me3_root", ""):
        return prefs.me3_root
    return r"I:\ARCHIVEPAGE\ME3"


def get_resolver(me3_root: str) -> AssetResolver:
    norm = os.path.normpath(me3_root)
    res = _RESOLVER_CACHE.get(norm)
    if res is None:
        res = AssetResolver(norm)
        _RESOLVER_CACHE[norm] = res
    return res


TEX_SIZE_ITEMS = (
    ("512", "512 px (Fast)", "Cap decoded textures at 512 px"),
    ("1024", "1024 px (Balanced)", "Cap decoded textures at 1024 px"),
    ("2048", "2048 px (High)", "Cap decoded textures at 2048 px"),
    ("4096", "Full Resolution", "Decode highest available mip"),
)


class ME3_OT_scan_install(bpy.types.Operator):
    bl_idname = "me3.scan_install"
    bl_label = "Scan ME3 Installation"
    bl_description = "Index CookedPCConsole and DLC packages/TFCs from the ME3 directory"

    def execute(self, context):
        me3_root = get_me3_root(context)
        norm = os.path.normpath(me3_root)
        _RESOLVER_CACHE.pop(norm, None)
        res = get_resolver(norm)
        biop, subs = res.list_level_packages()

        props = context.scene.me3_props
        props.level_items.clear()
        for name in biop:
            it = props.level_items.add()
            it.name = name
            it.kind = "BioP"
        for name in subs:
            it = props.level_items.add()
            it.name = name
            it.kind = "BioA" if name.startswith("bioa_") else "BioD"
        props.active_level_index = 0
        self.report({"INFO"}, f"Indexed {len(res.pcc_index)} PCCs, {len(biop)} BioP levels, {len(subs)} sub-levels")
        return {"FINISHED"}


class ME3_OT_import_selected_level(bpy.types.Operator):
    bl_idname = "me3.import_selected_level"
    bl_label = "Import Selected Level"
    bl_description = "Import the selected BioP/BioA/BioD level and its streaming sub-levels"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.me3_props
        if not props.level_items or props.active_level_index < 0 or props.active_level_index >= len(props.level_items):
            self.report({"ERROR"}, "No level selected; click Scan ME3 Installation first.")
            return {"CANCELLED"}

        item = props.level_items[props.active_level_index]
        resolver = get_resolver(get_me3_root(context))
        opts = LevelImportOptions(
            import_streaming_levels=props.import_streaming_levels,
            include_design_levels=props.include_design_levels,
            import_static_meshes=props.import_static_meshes,
            import_skeletal_meshes=props.import_skeletal_meshes,
            import_lights=props.import_lights,
            import_materials=props.import_materials,
            import_textures=props.import_materials,
            max_texture_size=int(props.max_texture_size),
        )
        stats = import_level_package(item.name, resolver, options=opts)
        self.report(
            {"INFO"},
            f"Imported {item.name}: {stats.sublevels_loaded} levels, {stats.static_instances} static ({stats.unique_static_meshes} unique), {stats.skeletal_instances} skel, {stats.lights} lights",
        )
        return {"FINISHED"}


class IMPORT_SCENE_OT_me3_level(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.me3_level"
    bl_label = "Import Mass Effect 3 Level (.pcc)"
    bl_description = "Import an ME3 level PCC (BioP_*/BioA_*/BioD_*) with streaming levels, instances, materials, and lights"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pcc"
    filter_glob: StringProperty(default="*.pcc", options={"HIDDEN"})

    import_streaming_levels: BoolProperty(name="Import Streaming Sub-Levels", default=True)
    include_design_levels: BoolProperty(name="Include Design Sub-Levels (BioD_*)", default=True)
    import_static_meshes: BoolProperty(name="Import Static Meshes", default=True)
    import_skeletal_meshes: BoolProperty(name="Import Skeletal Meshes", default=True)
    import_lights: BoolProperty(name="Import Lights", default=True)
    import_materials: BoolProperty(name="Import Materials & Textures", default=True)
    max_texture_size: EnumProperty(name="Max Texture Size", items=TEX_SIZE_ITEMS, default="1024")

    def execute(self, context):
        resolver = get_resolver(get_me3_root(context))
        opts = LevelImportOptions(
            import_streaming_levels=self.import_streaming_levels,
            include_design_levels=self.include_design_levels,
            import_static_meshes=self.import_static_meshes,
            import_skeletal_meshes=self.import_skeletal_meshes,
            import_lights=self.import_lights,
            import_materials=self.import_materials,
            import_textures=self.import_materials,
            max_texture_size=int(self.max_texture_size),
        )
        stats = import_level_package(self.filepath, resolver, options=opts)
        self.report(
            {"INFO"},
            f"Imported {os.path.basename(self.filepath)}: {stats.sublevels_loaded} levels, {stats.static_instances} static ({stats.unique_static_meshes} unique), {stats.skeletal_instances} skel, {stats.lights} lights",
        )
        return {"FINISHED"}


class IMPORT_SCENE_OT_me3_models(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.me3_models"
    bl_label = "Import Mass Effect 3 Models (.pcc)"
    bl_description = "Import all StaticMeshes and/or SkeletalMeshes from an ME3 .pcc package"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pcc"
    filter_glob: StringProperty(default="*.pcc", options={"HIDDEN"})

    import_static: BoolProperty(name="StaticMeshes", default=True)
    import_skeletal: BoolProperty(name="SkeletalMeshes", default=True)
    link_attachments: BoolProperty(
        name="Link Character Parts to Body Armature",
        description="Attach Head, Hair, and Headgear SkeletalMeshes to their parent body Armature",
        default=True,
    )
    import_materials: BoolProperty(name="Materials & Textures", default=True)
    max_texture_size: EnumProperty(name="Max Texture Size", items=TEX_SIZE_ITEMS, default="2048")
    name_filter: StringProperty(name="Name Filter", default="")

    def execute(self, context):
        resolver = get_resolver(get_me3_root(context))
        resolver.register_extra_dir(os.path.dirname(self.filepath))
        pkg = resolver.get_package(self.filepath)
        if pkg is None:
            self.report({"ERROR"}, f"Failed to open {self.filepath}")
            return {"CANCELLED"}

        col = bpy.data.collections.new(f"{pkg.name}_Models")
        context.scene.collection.children.link(col)

        mat_builder = (
            MaterialBuilder(resolver=resolver, max_texture_size=int(self.max_texture_size), import_textures=True)
            if self.import_materials
            else None
        )
        mesh_builder = MeshBuilder(resolver=resolver, mat_builder=mat_builder)
        filt = self.name_filter.strip().lower()

        sm_cnt = 0
        sk_cnt = 0
        if self.import_static:
            for exp in pkg.find_exports_by_class("StaticMesh"):
                if filt and filt not in exp.object_name.lower():
                    continue
                try:
                    m = mesh_builder.get_or_create_static_mesh(pkg, exp)
                    obj = bpy.data.objects.new(exp.object_name, m)
                    col.objects.link(obj)
                    sm_cnt += 1
                except Exception:
                    pass

        if self.import_skeletal:
            sk_exps = [
                exp
                for exp in pkg.find_exports_by_class("SkeletalMesh")
                if not filt or filt in exp.object_name.lower()
            ]
            sk_by_uid = {e.uindex: e for e in sk_exps}
            parent_map = (
                resolve_skeletal_mesh_parents(pkg, resolver=resolver)
                if self.link_attachments and len(sk_exps) > 1
                else {}
            )

            ordered_exps = []
            visited_uids = set()

            def _visit_sk(uid: int) -> None:
                if uid in visited_uids or uid not in sk_by_uid:
                    return
                visited_uids.add(uid)
                p_uid = parent_map.get(uid)
                if p_uid is not None and p_uid in sk_by_uid and p_uid not in visited_uids:
                    _visit_sk(p_uid)
                ordered_exps.append(sk_by_uid[uid])

            for exp in sk_exps:
                _visit_sk(exp.uindex)

            built_armatures: dict[int, bpy.types.Object] = {}
            for exp in ordered_exps:
                p_uid = parent_map.get(exp.uindex)
                target_arm = built_armatures.get(p_uid) if p_uid is not None else None
                try:
                    arm_obj, _mesh_obj, _sk = mesh_builder.build_skeletal_mesh(
                        pkg,
                        exp,
                        col,
                        target_armature=target_arm,
                    )
                    built_armatures[exp.uindex] = arm_obj
                    sk_cnt += 1
                except Exception:
                    pass

        self.report({"INFO"}, f"Imported {sm_cnt} StaticMeshes and {sk_cnt} SkeletalMeshes from {pkg.name}")
        return {"FINISHED"}


class IMPORT_SCENE_OT_me3_animset(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.me3_animset"
    bl_label = "Import Mass Effect 3 Animations (.pcc)"
    bl_description = "Import AnimSets/AnimSequences from an ME3 .pcc onto the active Armature"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pcc"
    filter_glob: StringProperty(default="*.pcc", options={"HIDDEN"})

    name_filter: StringProperty(name="Sequence Filter", default="")
    max_sequences: IntProperty(name="Max Sequences (0=all)", default=0, min=0)
    fps: IntProperty(name="FPS", default=30, min=1, max=120)

    def execute(self, context):
        arm_obj = context.active_object
        if arm_obj is not None and arm_obj.type == "MESH":
            arm_obj = arm_obj.find_armature()
        if arm_obj is None or arm_obj.type != "ARMATURE":
            self.report({"ERROR"}, "Select a target Armature object before importing animations.")
            return {"CANCELLED"}

        resolver = get_resolver(get_me3_root(context))
        resolver.register_extra_dir(os.path.dirname(self.filepath))
        pkg = resolver.get_package(self.filepath)
        if pkg is None:
            self.report({"ERROR"}, f"Failed to open {self.filepath}")
            return {"CANCELLED"}

        filt = self.name_filter.strip().lower()
        imported = 0
        for exp in pkg.find_exports_by_class("AnimSet"):
            try:
                aset = parse_anim_set(pkg, exp, resolver=resolver)
            except Exception:
                continue
            for seq in aset.sequences:
                sname = seq.sequence_name or seq.name
                if filt and filt not in sname.lower():
                    continue
                build_action_on_armature(
                    seq,
                    arm_obj,
                    fps=self.fps,
                    use_translation_bones=aset.use_translation_bones,
                )
                imported += 1
                if self.max_sequences > 0 and imported >= self.max_sequences:
                    break
            if self.max_sequences > 0 and imported >= self.max_sequences:
                break

        self.report({"INFO"}, f"Imported {imported} animation actions onto {arm_obj.name}")
        return {"FINISHED"}
