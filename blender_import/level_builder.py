"""Blender 5.2 Mass Effect 3 Level & Streaming Sub-level assembler."""

from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

import bpy

from ..me3_io.ambient import race_of_mesh
from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.diagnostics import IssueLog, note_issue
from ..me3_io.level import (
    LevelData,
    SkeletalMeshInstance,
    mul_ue3_row_matrices,
    parse_level,
    prefab_actors,
    hub_streaming_levels,
    parse_streaming_levels,
    select_streaming_levels,
    stage_component_uids,
)
from ..me3_io.morph_face import ParameterOverrides
from ..me3_io.package import ExportEntry, ME3Package

from .ambient_builder import AmbientPoser, ensure_poses
from .coords import UE3_TO_BLENDER_SCALE, ue3_matrix_to_blender
from .decal_builder import DecalBuilder
from .lightmap_builder import LightMapBuilder, exclude_from_light
from .material_builder import MaterialBuilder
from .mesh_builder import EmptyMeshError, MeshBuilder
from .foliage_builder import FoliageBuilder
from .terrain_builder import build_terrain_mesh, build_terrain_foliage
from .vertex_data import VertexDataStore, ensure_default_vertex_colors


@dataclass(slots=True)
class LevelImportOptions:
    import_streaming_levels: bool = True
    include_design_levels: bool = True
    include_hidden: bool = False
    import_static_meshes: bool = True
    import_skeletal_meshes: bool = True
    import_lights: bool = True
    # Terrain actors (the first game's uncharted worlds). Grids over about a million vertices keep
    # every second (or fourth) vertex unless terrain_full_detail.
    import_terrain: bool = True
    terrain_full_detail: bool = False
    # Foliage: the meshes terrain layers scatter (placed by the game's rules; with
    # terrain_full_detail all of them, else up to terrain.FOLIAGE_BUDGET per terrain) and the
    # instances FoliageFactory volumes store (exact). Geometry Nodes instances.
    import_foliage: bool = True
    # DecalActors: their cooked receiver pieces as meshes (needs static meshes; see decal_builder)
    import_decals: bool = True
    # Turn off the viewport eye of point and spot lights (final renders still use them).
    hide_lights: bool = False
    # Name static mesh objects after their mesh rather than their actor (kept in me3_actor).
    mesh_names: bool = True
    ignore_characters: bool = True  # leave out pawns/stunt actors and their attached parts
    # Pose each placed skeletal actor as the game does instead of leaving it in its reference
    # pose: a character's ambient idle (its ambient performance's pose or default pose), else the
    # sequence its mesh's animation node plays (see me3_io.ambient).
    ambient_poses: bool = True
    # Cinematic BioStage rigs and what is attached to them: "IMPORT", "HIDE" (into an
    # excluded <level>_Stages collection) or "SKIP" (left out).
    cinematic_stages: str = "HIDE"
    import_materials: bool = True
    import_textures: bool = True
    max_texture_size: int = 1024
    # Show the game's baked light-maps (needs materials); lights already baked into them
    # are light-linked away from light-mapped objects.
    baked_lighting: bool = False
    # Turn off the viewport eye of light shafts, glow shells and fog sheets (they still render).
    hide_volumetrics: bool = True
    max_streaming_levels: int = 0  # 0 = all
    # Lower-case names of the streaming levels to import (the sidebar checklist). None: all,
    # with BioD_* levels following include_design_levels.
    streaming_level_filter: Optional[FrozenSet[str]] = None
    # Lower-case names the checklist shows. A level it doesn't show (one a hub level streams,
    # when the checklist didn't read the hub) follows include_design_levels. None: the filter
    # decides for every level
    streaming_level_listed: Optional[FrozenSet[str]] = None


@dataclass(slots=True)
class LevelImportStats:
    sublevels_loaded: int = 0
    unique_static_meshes: int = 0
    static_instances: int = 0
    skeletal_instances: int = 0
    lights: int = 0
    terrains: int = 0
    terrains_lightmapped: int = 0  # terrains shown with their light-maps
    foliage_objects: int = 0
    foliage_instances: int = 0
    # Terrains whose scattered foliage was thinned to the budget: (name, density kept)
    foliage_thinned: List[Tuple[str, float]] = field(default_factory=list)
    lightmapped_instances: int = 0
    decals: int = 0  # DecalActors built
    decal_objects: int = 0  # their receiver pieces
    decals_lightmapped: int = 0  # pieces shown with a light-map
    volumetrics_hidden: int = 0
    lights_hidden: int = 0
    lights_linked: int = 0  # lights light-linked away from meshes they don't light in the game
    skipped_characters: int = 0
    stages_hidden: int = 0
    stages_skipped: int = 0
    stage_cameras: int = 0  # cameras built on the stages' camera bones
    stage_marks: int = 0  # performer marks (node* / pup* bones) on the stages
    ambient_posed: int = 0  # armatures looping an ambient idle
    # Armatures left in their reference pose: their pose's sequence is another rig's (AmbientPoser.misfits)
    ambient_misfits: List[str] = field(default_factory=list)
    missing_packages: List[str] = field(default_factory=list)
    issues: IssueLog = field(default_factory=IssueLog)


def _get_or_create_collection(name: str, parent: bpy.types.Collection) -> bpy.types.Collection:
    col = bpy.data.collections.new(name)
    parent.children.link(col)
    return col


def _find_layer_collection(
    layer_col: bpy.types.LayerCollection, col: bpy.types.Collection
) -> Optional[bpy.types.LayerCollection]:
    if layer_col.collection == col:
        return layer_col
    for child in layer_col.children:
        found = _find_layer_collection(child, col)
        if found is not None:
            return found
    return None


def exclude_from_view_layer(col: bpy.types.Collection, context=None) -> bool:
    """Untick the collection in the active view layer (it stays in the file). True if done."""
    view_layer = getattr(context or bpy.context, "view_layer", None)
    if view_layer is None:
        return False
    lc = _find_layer_collection(view_layer.layer_collection, col)
    if lc is None:
        return False
    lc.exclude = True
    return True


def is_volumetric_object(obj: bpy.types.Object) -> bool:
    """True for a mesh object whose materials are all volumetric (tagged me3_volumetric)."""
    mats = [slot.material for slot in obj.material_slots if slot.material is not None]
    return bool(mats) and all(m.get("me3_volumetric") for m in mats)


def hide_volumetric_objects(objects, view_layer=None) -> int:
    """Hide volumetric objects in the viewport (the outliner's eye; Alt+H shows them again).

    Rendering is unchanged. Objects outside the view layer (e.g. in an excluded _Hidden
    collection) are skipped. Returns how many were hidden.
    """
    view_layer = view_layer or getattr(bpy.context, "view_layer", None)
    if view_layer is None:
        return 0
    hidden = 0
    for obj in objects:
        if obj.type != "MESH" or not is_volumetric_object(obj):
            continue
        try:
            obj.hide_set(True, view_layer=view_layer)
            hidden += 1
        except RuntimeError:  # not in this view layer
            pass
    return hidden


def hide_lights(light_objects, view_layer=None) -> int:
    """Hide point and spot lights in the viewport (the outliner's eye; Alt+H shows them again).

    Final renders still use them; Material Preview and Rendered shading don't. Suns stay
    visible. Returns how many were hidden.
    """
    view_layer = view_layer or getattr(bpy.context, "view_layer", None)
    if view_layer is None:
        return 0
    hidden = 0
    for lobj in light_objects:
        if lobj.type != "LIGHT" or lobj.data.type not in ("POINT", "SPOT"):
            continue
        try:
            lobj.hide_set(True, view_layer=view_layer)
            hidden += 1
        except RuntimeError:  # not in this view layer
            pass
    return hidden


class _HiddenCollection:
    """A level's `<level>_Hidden` or `<level>_Stages` collection, made on first use and excluded
    from the view layer."""

    def __init__(self, parent: bpy.types.Collection, name: str) -> None:
        self._parent = parent
        self._name = name
        self._col: Optional[bpy.types.Collection] = None

    def get(self) -> bpy.types.Collection:
        if self._col is None:
            self._col = _get_or_create_collection(self._name, self._parent)
            exclude_from_view_layer(self._col)
        return self._col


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
    parameters: Optional[ParameterOverrides] = None,
) -> None:
    """Put the component's material instances on the object's slots, with `parameters` (a morph
    head's) over them when given."""
    if mat_builder is None or not overrides:
        return
    for slot_idx, mat_ref in enumerate(overrides):
        if mat_ref is not None:
            try:
                while len(obj.material_slots) <= slot_idx:
                    obj.data.materials.append(None)
                mat = mat_builder.get_or_create_material(mat_ref[0], mat_ref[1], overrides=parameters)
                obj.material_slots[slot_idx].link = "OBJECT"
                obj.material_slots[slot_idx].material = mat
            except Exception as ex:
                note_issue(mat_builder.resolver, "material override", f"{obj.name} slot {slot_idx}", ex)
    if obj.type == "MESH":
        ensure_default_vertex_colors(obj.data, [s.material for s in obj.material_slots])


def order_skeletal_instances(instances: Sequence[SkeletalMeshInstance]) -> List[SkeletalMeshInstance]:
    """Instances ordered so each parent component (a body) comes before the parts attached to it
    through ParentAnimComponent (head, hair, headgear), which are then built onto its armature."""
    idx_by_uid = {s.component_uid: i for i, s in enumerate(instances) if s.component_uid}
    ordered: List[SkeletalMeshInstance] = []
    visited: Set[int] = set()

    def visit(i: int) -> None:
        if i in visited:
            return
        visited.add(i)
        p_uid = instances[i].parent_component_uid
        p_idx = idx_by_uid.get(p_uid) if p_uid else None
        if p_idx is not None:
            visit(p_idx)
        ordered.append(instances[i])

    for i in range(len(instances)):
        visit(i)
    return ordered


def _add_stage_marks(
    arm_obj: bpy.types.Object,
    s_inst: SkeletalMeshInstance,
    package_name: str,
    resolver: AssetResolver,
    collection: bpy.types.Collection,
    stats: LevelImportStats,
) -> None:
    """A stage rig's cameras and performer marks (see stage_builder)."""
    from ..me3_io.stage import stage_cameras
    from .stage_builder import build_stage_marks

    what = f"{package_name}.{s_inst.name}"
    try:
        pkg = resolver.get_package(package_name)
        actor = pkg.get_export(s_inst.actor_uid) if pkg is not None else None
        if actor is None:
            return
        cams, marks, missing = build_stage_marks(arm_obj, stage_cameras(pkg, actor, resolver), collection)
    except Exception as ex:
        note_issue(resolver, "stage cameras", what, ex)
        return
    stats.stage_cameras += cams
    stats.stage_marks += marks
    for tag in missing:
        note_issue(resolver, "stage cameras", what, LookupError(f"no bone for camera {tag}"))


def _import_single_level_data(
    lvl: LevelData,
    target_col: bpy.types.Collection,
    mesh_builder: MeshBuilder,
    mat_builder: Optional[MaterialBuilder],
    options: LevelImportOptions,
    stats: LevelImportStats,
    seen_unique_meshes: Set[str],
    offset: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    lm_builder: Optional[LightMapBuilder] = None,
    links: Optional[LightLinks] = None,
    vertex_data: Optional[VertexDataStore] = None,
    poser: Optional[AmbientPoser] = None,
    decals: Optional[DecalBuilder] = None,
) -> None:
    hidden_col = _HiddenCollection(target_col, f"{lvl.package_name}_Hidden")
    stage_col = _HiddenCollection(target_col, f"{lvl.package_name}_Stages")
    proto_col = _HiddenCollection(target_col, f"{lvl.package_name}_FoliageMeshes")
    foliage = FoliageBuilder(mesh_builder, mat_builder, proto_col.get) if options.import_foliage else None

    def add_foliage(fi, name, hidden, channels) -> None:
        try:
            fobj = foliage.build(fi, name, hidden_col.get() if hidden else target_col, offset)
        except Exception as ex:
            note_issue(mesh_builder.resolver, "foliage", name, ex)
            return
        if fobj is None:
            return
        fobj["me3_package"] = lvl.package_name
        if links is not None:
            links.add_receiver(fobj, channels)
        stats.foliage_objects += 1
        stats.foliage_instances += len(fi.locations)
    if options.import_static_meshes:
        for inst in lvl.static_instances:
            seen_unique_meshes.add(inst.mesh_pkg.canonical_object_key(inst.mesh_export.uindex))
            try:
                mesh_data = mesh_builder.get_or_create_static_mesh(inst.mesh_pkg, inst.mesh_export)
            except Exception as ex:
                note_issue(mesh_builder.resolver, "static mesh", f"{inst.mesh_pkg.name}.{inst.mesh_export.object_name}", ex)
                continue

            obj = bpy.data.objects.new(name=inst.mesh_export.object_name if options.mesh_names else inst.name, object_data=mesh_data)
            # Which actor of which package: a cutscene import hides the copies of the actors it builds
            obj["me3_actor"] = inst.name
            obj["me3_package"] = lvl.package_name
            vcols = inst.override_vertex_colors
            if vertex_data is not None and vcols is not None and len(vcols) == len(mesh_data.vertices):
                vertex_data.add(obj, "Color", vcols)
            obj.matrix_world = ue3_matrix_to_blender(_offset_ue3_matrix(inst.local_to_world, offset))
            (hidden_col.get() if inst.hidden else target_col).objects.link(obj)
            if links is not None:
                links.add_receiver(obj, inst.lighting_channels)
            _apply_material_overrides(obj, inst.material_overrides, mat_builder)
            if lm_builder is not None and inst.light_map is not None:
                try:
                    if lm_builder.apply(obj, inst, vertex_data):
                        stats.lightmapped_instances += 1
                except Exception as ex:
                    note_issue(mesh_builder.resolver, "light-map", inst.name, ex)

            stats.static_instances += 1

    if decals is not None and options.import_static_meshes and lvl.decals:
        decal_col = None
        for decal in lvl.decals:
            if decal.hidden:
                dest = hidden_col.get()
            else:
                if decal_col is None:
                    decal_col = _get_or_create_collection(f"{lvl.package_name}_Decals", target_col)
                dest = decal_col
            made = decals.build(decal, dest, lvl.package_name, offset)
            stats.decals += made > 0
            stats.decal_objects += made

    if options.import_terrain:
        for t in lvl.terrains:
            try:
                built = build_terrain_mesh(t, mesh_builder.resolver, mat_builder, full_detail=options.terrain_full_detail,
                                           existing=mesh_builder._existing_meshes, light_maps=lm_builder is not None)
            except Exception as ex:
                note_issue(mesh_builder.resolver, "terrain", f"{lvl.package_name}.{t.name}", ex)
                continue
            mesh = built.mesh
            if mesh is None:
                continue
            for part in (mesh, built.no_light_map):
                if part is None:
                    continue
                obj = bpy.data.objects.new(name=part.name if part is not mesh else t.name, object_data=part)
                obj["me3_actor"] = t.name
                obj["me3_package"] = lvl.package_name
                obj.matrix_world = ue3_matrix_to_blender(_offset_ue3_matrix(t.local_to_world, offset))
                (hidden_col.get() if t.hidden else target_col).objects.link(obj)
                if links is not None:
                    links.add_receiver(obj, t.lighting_channels)
                if lm_builder is not None and part is mesh:
                    try:
                        if lm_builder.apply_terrain(obj, built.sections):
                            stats.terrains_lightmapped += 1
                    except Exception as ex:
                        note_issue(mesh_builder.resolver, "terrain light-map", t.name, ex)
            stats.terrains += 1
            if foliage is not None:
                try:
                    groups, density = build_terrain_foliage(t, mesh, mesh_builder.resolver, options.terrain_full_detail)
                except Exception as ex:
                    note_issue(mesh_builder.resolver, "terrain foliage", f"{lvl.package_name}.{t.name}", ex)
                    groups, density = [], 1.0
                if density < 1.0:
                    stats.foliage_thinned.append((t.name, density))
                for fi in groups:
                    add_foliage(fi, f"{t.name}.{fi.name}", t.hidden, t.lighting_channels)

    if foliage is not None:
        from ..me3_io.foliage import parse_foliage_component
        for fc in lvl.foliage:
            try:
                fi = parse_foliage_component(fc.pkg, fc.export, mesh_builder.resolver)
            except Exception as ex:
                note_issue(mesh_builder.resolver, "foliage", f"{lvl.package_name}.{fc.name}", ex)
                continue
            if fi is not None:
                add_foliage(fi, f"{fc.name}.{fi.name}", fc.hidden, fc.lighting_channels)

    if options.import_skeletal_meshes and lvl.skeletal_instances:
        ordered_skel = order_skeletal_instances(lvl.skeletal_instances)
        comp_armatures: Dict[int, bpy.types.Object] = {}
        stage_mode = options.cinematic_stages.upper()
        on_stage = stage_component_uids(lvl.skeletal_instances) if stage_mode in ("HIDE", "SKIP") else set()
        has_attachments = {s.parent_component_uid for s in lvl.skeletal_instances if s.parent_component_uid}
        # Body armatures of actors that may have an ambient idle, posed once their parts are on
        to_pose: List[Tuple[bpy.types.Object, SkeletalMeshInstance]] = []
        for s_inst in ordered_skel:
            staged = s_inst.component_uid in on_stage
            if staged and stage_mode == "SKIP":
                stats.stages_skipped += s_inst.stage
                continue
            if staged:
                dest_col = stage_col.get()
            else:
                dest_col = hidden_col.get() if s_inst.hidden else target_col
            try:
                target_arm = comp_armatures.get(s_inst.parent_component_uid) if s_inst.parent_component_uid else None
                arm_obj, mesh_obj, _sk = mesh_builder.build_skeletal_mesh(
                    s_inst.mesh_pkg,
                    s_inst.mesh_export,
                    collection=dest_col,
                    name_override=s_inst.name,
                    target_armature=target_arm,
                    # Identical props (doors, ...) share datablocks; rigs that get parts attached don't.
                    share_data=s_inst.component_uid not in has_attachments,
                    **mesh_builder.morph_kwargs(
                        s_inst.mesh_pkg, s_inst.mesh_export, s_inst.morph_head, any(s_inst.material_overrides)
                    ),
                )
                if target_arm is None:
                    arm_obj.matrix_world = ue3_matrix_to_blender(_offset_ue3_matrix(s_inst.local_to_world, offset))
                    arm_obj["me3_actor"] = s_inst.name
                    arm_obj["me3_package"] = lvl.package_name
                    if poser is not None and s_inst.actor_uid and not s_inst.stage:
                        to_pose.append((arm_obj, s_inst))
                if s_inst.component_uid:
                    comp_armatures[s_inst.component_uid] = arm_obj
                if s_inst.stage and target_arm is None and s_inst.actor_uid:
                    _add_stage_marks(arm_obj, s_inst, lvl.package_name, mesh_builder.resolver, dest_col, stats)
                _apply_material_overrides(mesh_obj, s_inst.material_overrides, mat_builder)
                pieces = mesh_builder.attach_pieces(arm_obj, s_inst.mesh_pkg, s_inst.mesh_export, s_inst.pieces, dest_col)
                if links is not None:
                    for obj in (mesh_obj, *pieces):
                        links.add_receiver(obj, s_inst.lighting_channels)
                stats.skeletal_instances += 1
                if staged:
                    stats.stages_hidden += s_inst.stage
            except EmptyMeshError:
                continue
            except Exception as ex:
                note_issue(mesh_builder.resolver, "skeletal mesh", f"{s_inst.mesh_pkg.name}.{s_inst.mesh_export.object_name}", ex)
        if to_pose:
            ensure_poses([a for a, _s in to_pose])
            lvl_pkg = mesh_builder.resolver.get_package(lvl.package_name)
            for arm_obj, s_inst in to_pose:
                actor = lvl_pkg.get_export(s_inst.actor_uid) if lvl_pkg is not None else None
                if actor is None:
                    continue
                pose = poser.apply(arm_obj, lvl_pkg, actor, race_of_mesh(s_inst.mesh_export.object_name))
                if pose is not None and pose.actor_matrix is not None:
                    # A vignette that moves its actor: component offset on top of the new place
                    m = pose.actor_matrix
                    if s_inst.component_local is not None:
                        m = mul_ue3_row_matrices(s_inst.component_local, m)
                    arm_obj.matrix_world = ue3_matrix_to_blender(_offset_ue3_matrix(m, offset))

    if options.import_lights and lvl.lights:
        light_col = _get_or_create_collection(f"{lvl.package_name}_Lights", target_col)
        for li in lvl.lights:
            bl_type = "SUN" if li.light_type == "DIRECTIONAL" else li.light_type
            ldata = bpy.data.lights.new(name=li.name, type=bl_type)
            ldata.color = li.color
            ldata.energy = light_energy(bl_type, li.brightness)
            if bl_type == "SPOT":
                ldata.spot_size = math.radians(max(1.0, min(180.0, li.outer_cone_deg * 2.0)))
                if li.outer_cone_deg > 0:
                    ldata.spot_blend = max(0.0, min(1.0, 1.0 - (li.inner_cone_deg / li.outer_cone_deg)))
            if bl_type != "SUN":
                radius_m = li.radius * UE3_TO_BLENDER_SCALE
                ldata.shadow_soft_size = max(0.05, radius_m * 0.05)
                # UE3 lights end at Radius; EEVEE honours this, Cycles ignores it.
                ldata.use_custom_distance = True
                ldata.cutoff_distance = max(0.01, radius_m)
            ldata["me3_brightness"] = li.brightness
            ldata["me3_radius"] = li.radius
            ldata["me3_falloff_exponent"] = li.falloff_exponent

            lobj = bpy.data.objects.new(name=li.name, object_data=ldata)
            # What a cutscene finds the light by, to key its brightness and colour
            lobj["me3_actor"] = li.name
            lobj["me3_package"] = lvl.package_name
            if links is not None:
                links.add_light(lobj, li.lightmap_guid, li.lighting_channels)
            lobj.matrix_world = ue3_matrix_to_blender(_offset_ue3_matrix(li.local_to_world, offset))
            if not li.enabled:
                lobj.hide_viewport = True
                lobj.hide_render = True
            light_col.objects.link(lobj)
            stats.lights += 1


def light_energy(bl_type: str, brightness: float) -> float:
    """Blender light energy for a UE3 Brightness. A rough mapping; each light keeps its UE3 values
    as custom properties for re-balancing. Sun: UE3 shades with albedo * Brightness, Blender with
    albedo / pi * strength."""
    return brightness * math.pi if bl_type == "SUN" else brightness * 100.0


class LightLinks:
    """The lights and meshes of one level import, light-linked once it is done (see link).

    UE3 lights a mesh only if their lighting channels overlap: most lights that light
    characters (CompositeDynamic only) never touch the level's static meshes. Lights baked
    into light-maps don't light the light-mapped meshes again either.
    """

    def __init__(self) -> None:
        self.lights: List[Tuple[bpy.types.Object, Optional[bytes], FrozenSet[str]]] = []
        self.receivers: List[Tuple[bpy.types.Object, FrozenSet[str]]] = []

    def add_light(self, lobj: bpy.types.Object, guid: Optional[bytes], channels: FrozenSet[str]) -> None:
        self.lights.append((lobj, guid, channels))
        lobj["me3_lighting_channels"] = ", ".join(sorted(channels))

    def add_receiver(self, obj: bpy.types.Object, channels: FrozenSet[str]) -> None:
        self.receivers.append((obj, channels))

    def light_objects(self):
        return (lobj for lobj, _guid, _ch in self.lights)

    def link(self, name: str, lm_builder: Optional[LightMapBuilder]) -> int:
        """Exclude each light from the meshes it doesn't light in the game. Lights with the same
        channels (and baked state) share one receiver collection. Returns how many lights."""
        baked_guids = lm_builder.baked_light_guids if lm_builder is not None else set()
        lit = lm_builder.lit_objects if lm_builder is not None else []
        groups: Dict[Tuple[FrozenSet[str], bool], Optional[bpy.types.Collection]] = {}
        linked = 0
        for lobj, guid, channels in self.lights:
            baked = guid is not None and guid in baked_guids
            if baked:
                lobj["me3_baked"] = True
            key = (channels, baked)
            if key not in groups:
                excluded = [obj for obj, obj_ch in self.receivers if not (obj_ch & channels)]
                if baked:
                    seen = {obj.as_pointer() for obj in excluded}
                    excluded += [obj for obj in lit if obj.as_pointer() not in seen]
                groups[key] = self._collection(name, excluded, channels, baked) if excluded else None
            col = groups[key]
            if col is not None:
                exclude_from_light(lobj, col)
                linked += 1
        return linked

    @staticmethod
    def _collection(name: str, objects, channels: FrozenSet[str], baked: bool) -> bpy.types.Collection:
        """A collection (not linked to the scene) of the objects a light leaves out."""
        col = bpy.data.collections.new(f"{name}_LightLink")
        col["me3_light_channels"] = ", ".join(sorted(channels))
        col["me3_baked"] = baked
        for obj in objects:
            col.objects.link(obj)
        for child in col.collection_objects:
            child.light_linking.link_state = "EXCLUDE"
        return col


def build_prefab(
    pkg: ME3Package,
    prefab: ExportEntry,
    resolver: AssetResolver,
    mesh_builder: MeshBuilder,
    mat_builder: Optional[MaterialBuilder],
    parent_collection: bpy.types.Collection,
    hide_volumetrics: bool = True,
) -> Tuple[Optional[bpy.types.Object], LevelImportStats]:
    """Build a Prefab's template actors (prefab_actors) as the level import builds actors, in a
    collection of their own under `parent_collection`, parented to an empty at the prefab's origin
    (the point a level's PrefabInstance places it at). Characters are built; actors the prefab
    hides (Kismet shows them) go into an excluded <prefab>_Hidden collection. Effects, triggers,
    path nodes and other actors with nothing to see are not built. Returns (the empty, or None
    when nothing was built, and the counts)."""
    stats = LevelImportStats()
    name = pkg.resolve_object_name(prefab.uindex)
    actors = prefab_actors(pkg, prefab)
    lvl = parse_level(pkg, resolver, include_hidden=True, ignore_characters=False, actors=actors)
    col = _get_or_create_collection(name, parent_collection)
    lvl.package_name = col.name  # names its _Hidden and _Lights collections: one set per import
    options = LevelImportOptions(
        import_terrain=False, import_foliage=False, import_decals=False, ambient_poses=False,
        cinematic_stages="IMPORT", import_materials=mat_builder is not None,
    )
    before = set(bpy.data.objects)
    _import_single_level_data(lvl, col, mesh_builder, mat_builder, options, stats, set())
    new = [o for o in bpy.data.objects if o not in before]
    if not new:
        bpy.data.collections.remove(col)
        return None, stats
    root = bpy.data.objects.new(name, None)
    root.empty_display_type = "PLAIN_AXES"
    root.empty_display_size = 0.5
    root["me3_package"] = pkg.name
    root["me3_prefab"] = pkg.get_full_object_path(prefab.uindex)
    col.objects.link(root)
    for o in new:
        o["me3_package"] = pkg.name  # not the collection's name, which _import_single_level_data gave
        o["me3_prefab"] = root["me3_prefab"]
        if o.parent is None:
            o.parent = root
    if hide_volumetrics and mat_builder is not None:
        stats.volumetrics_hidden = hide_volumetric_objects(new)
    return root, stats


def level_hint_packages(root_pkg: ME3Package, resolver: AssetResolver, streaming_names: List[str]) -> List[str]:
    """Packages to search for a level's "virtual" imports (BioT_*/BioG_* objects).

    ME3 cooks those objects as exports into the persistent BioP_* package and its
    sub-levels. For a BioP_* import that is the package and its streaming levels; for a
    single BioA_*/BioD_* sub-level it is its BioP_* parent (by name) and the parent's
    streaming levels.
    """
    hints: List[str] = []
    game = resolver.game
    if game.is_persistent_level(root_pkg.name):
        hints.append(root_pkg.name)
    else:
        parent_name = resolver.persistent_parent(root_pkg.name)
        parent = resolver.get_package(parent_name) if parent_name else None
        if parent is not None:
            hints.append(parent.name)
            try:
                hints.extend(s.package_name for s in parse_streaming_levels(parent))
            except Exception as ex:  # hints are best effort
                print(f"[ME3] Could not read streaming levels of {parent.name}: {ex}")
    hints.extend(streaming_names)
    seen = set()
    out = []
    for h in hints:
        hl = h.lower()
        if hl in seen or game.is_skipped_level(hl):
            continue
        seen.add(hl)
        out.append(h)
    return out


def map_hint_packages(pkg: ME3Package, resolver: AssetResolver) -> List[str]:
    """Packages to search for "virtual" imports (see level_hint_packages) when something of `pkg`
    is imported on its own: a mesh, a prefab, a package's models, a cutscene or a conversation line.

    They are what a level import of `pkg` searches, then the rest of its map, since a level import
    also adds what the map's hub levels stream as it reads them. Empty for a package of no map
    (BioH_Tali_00). Use with AssetResolver.hint_scope(..., tables_only=True): only the package
    that holds an object is opened.
    """
    streamed: List[str] = []
    if resolver.game.is_persistent_level(pkg.name):
        try:
            streamed = [s.package_name for s in parse_streaming_levels(pkg)]
        except Exception as ex:  # hints are best effort
            print(f"[ME3] Could not read streaming levels of {pkg.name}: {ex}")
    return level_hint_packages(pkg, resolver, streamed + resolver.map_packages(pkg.name))


def _import_one_level(
    lvl: LevelData,
    col: bpy.types.Collection,
    mesh_builder: MeshBuilder,
    mat_builder: Optional[MaterialBuilder],
    options: LevelImportOptions,
    stats: LevelImportStats,
    seen_unique_meshes: Set[str],
    idx: int,
    total: int,
    offset: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    lm_builder: Optional[LightMapBuilder] = None,
    links: Optional[LightLinks] = None,
    vertex_data: Optional[VertexDataStore] = None,
    poser: Optional[AmbientPoser] = None,
    decals: Optional[DecalBuilder] = None,
) -> None:
    t0 = time.perf_counter()
    before = stats.static_instances
    _import_single_level_data(
        lvl, col, mesh_builder, mat_builder, options, stats, seen_unique_meshes, offset=offset,
        lm_builder=lm_builder, links=links, vertex_data=vertex_data, poser=poser, decals=decals,
    )
    stats.sublevels_loaded += 1
    print(
        f"[ME3] ({idx}/{total}) {lvl.package_name}: {stats.static_instances - before} static instances, "
        f"{time.perf_counter() - t0:.1f}s"
    )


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
    lm_builder = LightMapBuilder(resolver, mat_builder) if options.baked_lighting and mat_builder is not None else None

    stats = LevelImportStats()

    hints = level_hint_packages(root_pkg, resolver, [s.package_name for s in parse_streaming_levels(root_pkg)])
    t0 = time.perf_counter()
    with resolver.collect_issues() as issues, resolver.hint_scope(hints), resolver.large_cache():
        links = LightLinks()
        vertex_data = VertexDataStore(f"{root_pkg.name}_VertexData")
        _import_level_tree(
            root_pkg, root_col, resolver, options, stats, mesh_builder, mat_builder, lm_builder, links, vertex_data
        )
        vertex_data.finish()
        stats.lights_linked = links.link(root_pkg.name, lm_builder)
        if options.hide_volumetrics and mat_builder is not None:
            stats.volumetrics_hidden = hide_volumetric_objects(root_col.all_objects)
        if options.hide_lights:
            stats.lights_hidden = hide_lights(links.light_objects())
    stats.issues = issues
    print(
        f"[ME3] Imported {root_pkg.name}: {stats.sublevels_loaded} level(s), {stats.static_instances} static "
        f"({stats.unique_static_meshes} unique, {stats.lightmapped_instances} light-mapped), "
        f"{stats.skeletal_instances} skeletal, {stats.decals} decals ({stats.decal_objects} pieces, {stats.decals_lightmapped} light-mapped), {stats.terrains} terrain(s) ({stats.terrains_lightmapped} light-mapped), {stats.foliage_instances} foliage instances in {stats.foliage_objects} object(s), {stats.lights} lights ({stats.lights_hidden} hidden, {stats.lights_linked} light-linked), "
        f"{stats.volumetrics_hidden} volumetric hidden, "
        f"{stats.stages_hidden} stages hidden, {stats.stages_skipped} stages skipped ({stats.stage_cameras} stage cameras, {stats.stage_marks} marks), {stats.ambient_posed} ambient poses, "
        f"{stats.skipped_characters} characters skipped in {time.perf_counter() - t0:.1f}s"
    )
    if stats.ambient_misfits:
        shown = ", ".join(stats.ambient_misfits[:8]) + (", ..." if len(stats.ambient_misfits) > 8 else "")
        print(f"[ME3]   {len(stats.ambient_misfits)} actor(s) left in their reference pose (their default pose is another rig's): {shown}")
    for tname, kept in stats.foliage_thinned:
        print(f"[ME3]   {tname}: foliage thinned to {kept:.0%} of the game's density (Full Detail keeps all)")
    if stats.missing_packages:
        print(f"[ME3]   Missing streaming packages: {', '.join(stats.missing_packages)}")
    issues.print_report(f"{root_pkg.name} import")
    return stats


def _import_level_tree(
    root_pkg: ME3Package,
    root_col: bpy.types.Collection,
    resolver: AssetResolver,
    options: LevelImportOptions,
    stats: LevelImportStats,
    mesh_builder: MeshBuilder,
    mat_builder: Optional[MaterialBuilder],
    lm_builder: Optional[LightMapBuilder] = None,
    links: Optional[LightLinks] = None,
    vertex_data: Optional[VertexDataStore] = None,
) -> None:
    seen_unique_meshes: Set[str] = set()
    poser = AmbientPoser(resolver) if options.ambient_poses and options.import_skeletal_meshes else None
    decals = (
        DecalBuilder(mat_builder, lm_builder, vertex_data, links.add_receiver if links is not None else None)
        if options.import_decals and options.import_static_meshes
        else None
    )
    character_cache: Dict[str, bool] = {}

    def _parse(pkg: ME3Package) -> LevelData:
        lvl = parse_level(
            pkg,
            resolver=resolver,
            include_hidden=options.include_hidden,
            ignore_characters=options.ignore_characters,
            character_cache=character_cache,
        )
        stats.skipped_characters += lvl.skipped_characters
        return lvl

    root_lvl = _parse(root_pkg)

    # The root's own sub-levels; a hub among them (a sub-level that streams levels itself, as
    # BioA_CerJcb streams the facility's areas) adds its levels after it as it is read
    todo: list = []
    seen_levels: Set[str] = set()

    def _select(refs, name: str) -> list:
        return select_streaming_levels(
            refs,
            name,
            include_design_levels=options.include_design_levels,
            only=options.streaming_level_filter,
            max_levels=options.max_streaming_levels if name == root_pkg.name else 0,
            game=resolver.game,
            listed=options.streaming_level_listed,
            visited=seen_levels,
        )

    if options.import_streaming_levels and root_lvl.streaming_levels:
        todo = _select(root_lvl.streaming_levels, root_pkg.name)

    wm = getattr(bpy.context, "window_manager", None)
    if wm is not None:
        wm.progress_begin(0, 1 + len(todo))
    try:
        _import_one_level(
            root_lvl, root_col, mesh_builder, mat_builder, options, stats, seen_unique_meshes, 1, 1 + len(todo),
            lm_builder=lm_builder, links=links, vertex_data=vertex_data, poser=poser, decals=decals,
        )

        i = 0
        while i < len(todo):
            sref = todo[i]
            idx, total = i + 2, 1 + len(todo)
            i += 1
            if wm is not None:
                wm.progress_update(idx - 1)
            sub_pkg = resolver.get_package(sref.package_name)
            if sub_pkg is None:
                stats.missing_packages.append(sref.package_name)
                print(f"[ME3] ({idx}/{total}) {sref.package_name}: package not found, skipped")
                continue
            sub_col = _get_or_create_collection(sub_pkg.name, root_col)
            sub_lvl = _parse(sub_pkg)
            if options.max_streaming_levels <= 0 and sub_lvl.streaming_levels:
                nested = _select(hub_streaming_levels(sref, sub_lvl.streaming_levels, resolver.game), sub_pkg.name)
                if nested:
                    todo[i:i] = nested
                    resolver.extend_hints(r.package_name for r in nested)
                    total = 1 + len(todo)
                    print(f"[ME3] {sub_pkg.name} streams {len(nested)} more level(s)")
            _import_one_level(
                sub_lvl, sub_col, mesh_builder, mat_builder, options, stats, seen_unique_meshes, idx, total,
                offset=sref.offset, lm_builder=lm_builder, links=links, vertex_data=vertex_data, poser=poser,
                decals=decals,
            )
    finally:
        if wm is not None:
            wm.progress_end()

    stats.unique_static_meshes = len(seen_unique_meshes)
    if decals is not None:
        stats.decals_lightmapped = decals.lightmapped
    if poser is not None:
        stats.ambient_posed = poser.posed
        stats.ambient_misfits = list(poser.misfits)
