"""Blender 5.2 Mass Effect 3 Level & Streaming Sub-level assembler."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

import bpy

from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.level import LevelData, parse_level
from ..me3_io.package import ME3Package

from .coords import UE3_TO_BLENDER_SCALE, ue3_matrix_to_blender
from .material_builder import MaterialBuilder
from .mesh_builder import MeshBuilder


@dataclass(slots=True)
class LevelImportOptions:
    import_streaming_levels: bool = True
    include_design_levels: bool = True
    include_hidden: bool = False
    import_static_meshes: bool = True
    import_skeletal_meshes: bool = True
    import_lights: bool = True
    import_materials: bool = True
    import_textures: bool = True
    max_texture_size: int = 1024
    max_streaming_levels: int = 0  # 0 = all


@dataclass(slots=True)
class LevelImportStats:
    sublevels_loaded: int = 0
    unique_static_meshes: int = 0
    static_instances: int = 0
    skeletal_instances: int = 0
    lights: int = 0
    missing_packages: List[str] = field(default_factory=list)


def _get_or_create_collection(name: str, parent: bpy.types.Collection) -> bpy.types.Collection:
    col = bpy.data.collections.new(name)
    parent.children.link(col)
    return col


def _offset_ue3_matrix(
    l2w: Tuple[float, ...],
    offset: Tuple[float, float, float],
) -> Tuple[float, ...]:
    if offset == (0.0, 0.0, 0.0):
        return l2w
    m = list(l2w)
    m[12] += offset[0]
    m[13] += offset[1]
    m[14] += offset[2]
    return tuple(m)


def _apply_material_overrides(
    obj: bpy.types.Object,
    overrides: List[Optional[Tuple[ME3Package, object]]],
    mat_builder: Optional[MaterialBuilder],
) -> None:
    if mat_builder is None or not overrides:
        return
    for slot_idx, mat_ref in enumerate(overrides):
        if mat_ref is not None:
            try:
                while len(obj.material_slots) <= slot_idx:
                    obj.data.materials.append(None)
                mat = mat_builder.get_or_create_material(mat_ref[0], mat_ref[1])
                obj.material_slots[slot_idx].link = "OBJECT"
                obj.material_slots[slot_idx].material = mat
            except Exception:
                pass


def _import_single_level_data(
    lvl: LevelData,
    target_col: bpy.types.Collection,
    mesh_builder: MeshBuilder,
    mat_builder: Optional[MaterialBuilder],
    options: LevelImportOptions,
    stats: LevelImportStats,
    seen_unique_meshes: Set[tuple],
    offset: Tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> None:
    if options.import_static_meshes:
        for inst in lvl.static_instances:
            key = (inst.mesh_pkg.name.lower(), inst.mesh_export.uindex)
            seen_unique_meshes.add(key)
            try:
                mesh_data = mesh_builder.get_or_create_static_mesh(inst.mesh_pkg, inst.mesh_export)
            except Exception:
                continue

            inst_mesh = mesh_data
            if inst.override_vertex_colors is not None and len(inst.override_vertex_colors) == len(mesh_data.vertices):
                inst_mesh = mesh_data.copy()
                mesh_builder.apply_vertex_colors(inst_mesh, inst.override_vertex_colors)

            obj = bpy.data.objects.new(name=inst.name, object_data=inst_mesh)
            obj.matrix_world = ue3_matrix_to_blender(_offset_ue3_matrix(inst.local_to_world, offset))
            target_col.objects.link(obj)
            _apply_material_overrides(obj, inst.material_overrides, mat_builder)

            stats.static_instances += 1

    if options.import_skeletal_meshes and lvl.skeletal_instances:
        comp_idx_by_uid = {s.component_uid: idx for idx, s in enumerate(lvl.skeletal_instances) if s.component_uid}
        ordered_skel = []
        visited_idx: Set[int] = set()

        def _visit_comp(idx: int) -> None:
            if idx in visited_idx:
                return
            visited_idx.add(idx)
            inst = lvl.skeletal_instances[idx]
            p_uid = inst.parent_component_uid
            p_idx = comp_idx_by_uid.get(p_uid) if p_uid else None
            if p_idx is not None and p_idx not in visited_idx:
                _visit_comp(p_idx)
            ordered_skel.append(inst)

        for idx in range(len(lvl.skeletal_instances)):
            _visit_comp(idx)

        comp_armatures: Dict[int, bpy.types.Object] = {}
        for s_inst in ordered_skel:
            try:
                target_arm = comp_armatures.get(s_inst.parent_component_uid) if s_inst.parent_component_uid else None
                arm_obj, mesh_obj, _sk = mesh_builder.build_skeletal_mesh(
                    s_inst.mesh_pkg,
                    s_inst.mesh_export,
                    collection=target_col,
                    name_override=s_inst.name,
                    target_armature=target_arm,
                )
                if target_arm is None:
                    arm_obj.matrix_world = ue3_matrix_to_blender(_offset_ue3_matrix(s_inst.local_to_world, offset))
                if s_inst.component_uid:
                    comp_armatures[s_inst.component_uid] = arm_obj
                _apply_material_overrides(mesh_obj, s_inst.material_overrides, mat_builder)
                stats.skeletal_instances += 1
            except Exception:
                pass

    if options.import_lights and lvl.lights:
        light_col = _get_or_create_collection(f"{lvl.package_name}_Lights", target_col)
        for li in lvl.lights:
            bl_type = "SUN" if li.light_type == "DIRECTIONAL" else li.light_type
            ldata = bpy.data.lights.new(name=li.name, type=bl_type)
            ldata.color = li.color
            if bl_type == "SUN":
                ldata.energy = max(0.5, li.brightness * 3.0)
            else:
                ldata.energy = max(10.0, li.brightness * 100.0)
            if bl_type == "SPOT":
                import math
                ldata.spot_size = math.radians(max(5.0, min(175.0, li.outer_cone_deg * 2.0)))
                if li.outer_cone_deg > 0:
                    ldata.spot_blend = max(0.0, min(1.0, 1.0 - (li.inner_cone_deg / li.outer_cone_deg)))
            if hasattr(ldata, "shadow_soft_size"):
                ldata.shadow_soft_size = max(0.05, li.radius * UE3_TO_BLENDER_SCALE * 0.05)

            lobj = bpy.data.objects.new(name=li.name, object_data=ldata)
            lobj.matrix_world = ue3_matrix_to_blender(_offset_ue3_matrix(li.local_to_world, offset))
            if not li.enabled:
                lobj.hide_viewport = True
                lobj.hide_render = True
            light_col.objects.link(lobj)
            stats.lights += 1


def import_level_package(
    pcc_path_or_name: str,
    resolver: AssetResolver,
    options: Optional[LevelImportOptions] = None,
    parent_collection: Optional[bpy.types.Collection] = None,
) -> LevelImportStats:
    """Import an ME3 level .pcc (and optionally all its StreamingLevels) into Blender Collections."""
    if options is None:
        options = LevelImportOptions()

    if os.path.isfile(pcc_path_or_name):
        resolver.register_extra_dir(os.path.dirname(pcc_path_or_name))

    root_pkg = resolver.get_package(pcc_path_or_name)
    if root_pkg is None:
        raise FileNotFoundError(f"Could not load ME3 package: {pcc_path_or_name}")

    scene_col = parent_collection or bpy.context.scene.collection
    root_col = _get_or_create_collection(root_pkg.name, scene_col)

    mat_builder = (
        MaterialBuilder(
            resolver=resolver,
            max_texture_size=options.max_texture_size,
            import_textures=options.import_textures,
        )
        if options.import_materials
        else None
    )
    mesh_builder = MeshBuilder(resolver=resolver, mat_builder=mat_builder)

    stats = LevelImportStats()
    seen_unique_meshes: Set[tuple] = set()

    root_lvl = parse_level(root_pkg, resolver=resolver, include_hidden=options.include_hidden)
    _import_single_level_data(root_lvl, root_col, mesh_builder, mat_builder, options, stats, seen_unique_meshes)
    stats.sublevels_loaded += 1

    if options.import_streaming_levels and root_lvl.streaming_levels:
        visited: Set[str] = {root_pkg.name.lower()}
        stream_refs = root_lvl.streaming_levels
        if options.max_streaming_levels > 0:
            stream_refs = stream_refs[: options.max_streaming_levels]

        for sref in stream_refs:
            sname = sref.package_name
            low = sname.lower()
            if low in visited or "_loc_" in low or low.startswith("bios_"):
                continue
            if not options.include_design_levels and low.startswith("biod_"):
                continue
            visited.add(low)

            sub_pkg = resolver.get_package(sname)
            if sub_pkg is None:
                stats.missing_packages.append(sname)
                continue

            sub_col = _get_or_create_collection(sub_pkg.name, root_col)
            sub_lvl = parse_level(sub_pkg, resolver=resolver, include_hidden=options.include_hidden)
            _import_single_level_data(
                sub_lvl,
                sub_col,
                mesh_builder,
                mat_builder,
                options,
                stats,
                seen_unique_meshes,
                offset=sref.offset,
            )
            stats.sublevels_loaded += 1

    stats.unique_static_meshes = len(seen_unique_meshes)
    return stats
