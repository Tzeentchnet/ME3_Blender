"""Blender 5.2 StaticMesh and SkeletalMesh builders."""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

import bpy
import mathutils
import numpy as np

from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.attachments import AttachedPiece
from ..me3_io.diagnostics import note_issue
from ..me3_io.package import ExportEntry, ME3Package
from ..me3_io.level import compose_ue3_matrix
from ..me3_io.morph_face import MorphFace, ParameterOverrides, bone_offsets, parse_morph_face, skinned_offsets
from ..me3_io.skeletal_mesh import (
    SkeletalMeshData,
    parse_skeletal_mesh,
    parse_skeletal_mesh_sockets,
    split_by_dominant_bone,
)
from ..me3_io.static_mesh import StaticMeshData, parse_static_mesh

from .coords import (
    ue3_indices_to_blender,
    ue3_matrix_to_blender,
    ue3_normals_to_blender,
    ue3_positions_to_blender,
    ue3_quat_to_blender,
    ue3_vec_to_blender,
)
from .lightmap_builder import LIGHTMAP_UV_PROP
from .material_builder import MaterialBuilder
from .reuse import DatablockIndex
from .vertex_data import ensure_default_vertex_colors

# On each object of a skeletal mesh split into parts: the bone the part follows, and the mesh.
PART_BONE_PROP = "me3_part_bone"
PART_OF_PROP = "me3_part_of"
# On each armour piece placed on a bone: its name (me3_io.attachments)
PIECE_PROP = "me3_piece"


def _compute_bone_tail_and_roll(
    wmat: mathutils.Matrix,
    child_heads: List[mathutils.Vector],
) -> Tuple[mathutils.Vector, mathutils.Vector]:
    """Compute tail offset and Z-axis roll target for an EditBone."""
    head = wmat.to_translation()
    tail_dir = mathutils.Vector((0.0, 0.05, 0.0))
    if child_heads:
        avg = mathutils.Vector((0.0, 0.0, 0.0))
        for ch_head in child_heads:
            avg += ch_head - head
        if avg.length > 0.005:
            tail_dir = avg / len(child_heads)
        else:
            x_axis = (wmat.to_3x3() @ mathutils.Vector((1.0, 0.0, 0.0))).normalized()
            tail_dir = x_axis * 0.04
    else:
        x_axis = (wmat.to_3x3() @ mathutils.Vector((1.0, 0.0, 0.0))).normalized()
        tail_dir = x_axis * 0.04

    if tail_dir.length < 0.005:
        tail_dir = mathutils.Vector((0.0, 0.04, 0.0))
    z_axis = (wmat.to_3x3() @ mathutils.Vector((0.0, 0.0, 1.0))).normalized()
    return tail_dir, z_axis


def _ref_bone_world_mats(raw_bones: list) -> List[mathutils.Matrix]:
    """Armature-space rest matrices, in the game's bone frames, from `me3_ref_bones_json` entries.

    These differ from Blender's bone matrices, whose tails and rolls are chosen for display.
    """
    world: List[mathutils.Matrix] = []
    for idx, (_name, p_idx, pos, ori) in enumerate(raw_bones):
        lmat = mathutils.Matrix.Translation(ue3_vec_to_blender(tuple(pos))) @ ue3_quat_to_blender(tuple(ori)).to_matrix().to_4x4()
        if idx == 0 or p_idx < 0 or p_idx == idx or p_idx >= len(world):
            world.append(lmat)
        else:
            world.append(world[p_idx] @ lmat)
    return world


SOCKET_PROP = "me3_socket"


def _ref_bone_mats_by_name(arm_obj: bpy.types.Object) -> Dict[str, mathutils.Matrix]:
    """Lower-case bone name -> its reference-pose frame in armature space, with the game's axes (a
    Blender bone's own frame is turned to point along the limb)."""
    raw = json.loads(arm_obj["me3_ref_bones_json"])
    return {entry[0].lower(): m for entry, m in zip(raw, _ref_bone_world_mats(raw))}


def _parent_to_bone(
    obj: bpy.types.Object, arm_obj: bpy.types.Object, bone: bpy.types.Bone, armature_space: mathutils.Matrix
) -> None:
    """Parent `obj` to a bone, at `armature_space` while the bone is in its rest pose."""
    obj.parent = arm_obj
    obj.parent_type = "BONE"
    obj.parent_bone = bone.name
    # A bone child sits at the bone's tail, so cancel the rest pose (head frame plus the tail
    # offset); the object then follows the bone's motion from its rest pose.
    obj.matrix_parent_inverse = (bone.matrix_local @ mathutils.Matrix.Translation((0.0, bone.length, 0.0))).inverted()
    obj.matrix_basis = armature_space


@contextmanager
def _armature_edit_mode(arm_obj: bpy.types.Object) -> Iterator[bpy.types.ArmatureEditBones]:
    """Edit mode for arm_obj, entered inside a private, otherwise empty scene.

    Bones can only be created in edit mode, which needs bpy.ops.object.mode_set. bpy.ops
    re-evaluates the context view layer before and after every operator, and in a large
    level that has just had objects added that means rebuilding depsgraph relations for
    the whole scene: ~0.5 s per call with 12k objects. A throwaway scene holding only
    the armature makes the same calls take about a millisecond.
    """
    scene = bpy.data.scenes.new("ME3_ArmatureEdit")
    try:
        scene.collection.objects.link(arm_obj)
        view_layer = scene.view_layers[0]
        view_layer.objects.active = arm_obj
        with bpy.context.temp_override(scene=scene, view_layer=view_layer, active_object=arm_obj, object=arm_obj):
            bpy.ops.object.mode_set(mode="EDIT")
            try:
                yield arm_obj.data.edit_bones
            finally:
                bpy.ops.object.mode_set(mode="OBJECT")
    finally:
        bpy.data.scenes.remove(scene)


class EmptyMeshError(ValueError):
    """Raised for meshes with no geometry (camera/cinematic helpers); callers skip them."""


class MeshBuilder:
    """Builds and caches Blender Mesh datablocks for StaticMeshes and SkeletalMeshes."""

    def __init__(self, resolver: Optional[AssetResolver], mat_builder: Optional[MaterialBuilder]) -> None:
        self.resolver = resolver
        self.mat_builder = mat_builder
        # Keyed by canonical object path, so a mesh cooked into many sub-levels is built once.
        self._static_cache: Dict[str, bpy.types.Mesh] = {}
        # Skeletal mesh key -> (armature data, mesh data, parsed mesh, armature object custom props)
        self._skeletal_cache: Dict[str, Tuple[bpy.types.Armature, bpy.types.Mesh, SkeletalMeshData, dict]] = {}
        self._cached_armatures: set = set()  # as_pointer() of armature data in _skeletal_cache
        self._placeholder_mats: Dict[str, bpy.types.Material] = {}
        # Datablocks from earlier imports into this file (see reuse.py).
        self._existing_meshes = DatablockIndex("meshes")
        self._existing_mats = DatablockIndex("materials")
        self._morph_faces: Dict[str, Optional[MorphFace]] = {}

    @property
    def build_tag(self) -> str:
        """Meshes carry their materials, so reuse depends on the material settings."""
        return self.mat_builder.build_tag if self.mat_builder is not None else "nomat"

    def _placeholder_material(self, name: str) -> bpy.types.Material:
        mat = self._placeholder_mats.get(name)
        if mat is None:
            reuse_key = f"placeholder|{name.lower()}"
            mat = self._existing_mats.get(reuse_key)
            if mat is None:
                mat = bpy.data.materials.new(name=name)
                self._existing_mats.add(reuse_key, mat)
            self._placeholder_mats[name] = mat
        return mat

    def _populate_mesh_geometry(
        self,
        mesh: bpy.types.Mesh,
        positions: np.ndarray,
        normals: np.ndarray,
        uvs: List[np.ndarray],
        colors: Optional[np.ndarray],
        indices: np.ndarray,
        sections: list,
        pkg: ME3Package,
        material_overrides=None,
    ) -> None:
        verts_bl = ue3_positions_to_blender(positions)
        norms_bl = ue3_normals_to_blender(normals)
        idx_bl = ue3_indices_to_blender(indices)

        num_verts = len(verts_bl)
        num_loops = len(idx_bl)
        num_polys = num_loops // 3

        mesh.vertices.add(num_verts)
        mesh.vertices.foreach_set("co", verts_bl.ravel())

        mesh.loops.add(num_loops)
        mesh.loops.foreach_set("vertex_index", idx_bl.astype(np.int32))

        mesh.polygons.add(num_polys)
        mesh.polygons.foreach_set("loop_start", np.arange(0, num_loops, 3, dtype=np.int32))
        mesh.polygons.foreach_set("loop_total", np.full(num_polys, 3, dtype=np.int32))
        # Faces are smooth by default in Blender 4.1+ (no "sharp_face" attribute).

        # Material slots & per-polygon material_index
        mat_indices = np.zeros(num_polys, dtype=np.int32)
        slot_for_sec_mat: Dict[int, int] = {}
        for sec in sections:
            m_uid = sec.material_uid
            slot_idx = sec.material_index
            while len(mesh.materials) <= slot_idx:
                mesh.materials.append(None)
            if m_uid != 0 and slot_idx not in slot_for_sec_mat:
                res = self.resolver.resolve_object(pkg, m_uid) if self.resolver else ((pkg, pkg.get_export(m_uid)) if m_uid > 0 else None)
                if res is not None and res[1] is not None and self.mat_builder is not None:
                    mat = self.mat_builder.get_or_create_material(res[0], res[1], overrides=material_overrides)
                else:
                    mat = self._placeholder_material(pkg.resolve_object_name(m_uid))
                mesh.materials[slot_idx] = mat
                slot_for_sec_mat[slot_idx] = slot_idx
            start_poly = sec.first_index // 3
            end_poly = min(num_polys, start_poly + sec.num_triangles)
            if start_poly < end_poly:
                mat_indices[start_poly:end_poly] = slot_idx

        mesh.polygons.foreach_set("material_index", mat_indices)

        # UV layers (flip V: 1.0 - v)
        for ch_idx, uv_arr in enumerate(uvs):
            uv_layer = mesh.uv_layers.new(name=f"UVMap" if ch_idx == 0 else f"UVMap_{ch_idx}")
            uv_flipped = uv_arr.copy()
            uv_flipped[:, 1] = 1.0 - uv_flipped[:, 1]
            loop_uvs = uv_flipped[idx_bl]
            uv_layer.data.foreach_set("uv", loop_uvs.ravel())

        # Vertex colors
        if colors is not None and len(colors) == num_verts:
            col_attr = mesh.color_attributes.new(name="Color", type="FLOAT_COLOR", domain="CORNER")
            loop_cols = colors[idx_bl]
            col_attr.data.foreach_set("color", loop_cols.ravel())
        else:
            ensure_default_vertex_colors(mesh)

        mesh.validate(verbose=False)
        mesh.update()

        # Custom normals: the game stores one normal per vertex, so set them per vertex
        # (about twice as fast as expanding them to every corner). validate() can drop
        # degenerate faces but never vertices.
        try:
            if len(mesh.vertices) == num_verts:
                mesh.normals_split_custom_set_from_vertices(norms_bl)
            else:
                loop_vidx = np.empty(len(mesh.loops), dtype=np.int32)
                mesh.loops.foreach_get("vertex_index", loop_vidx)
                mesh.normals_split_custom_set(norms_bl[loop_vidx])
        except Exception as ex:
            note_issue(self.resolver, "custom normals", f"{pkg.name}.{mesh.name}", ex)

    def get_or_create_static_mesh(self, pkg: ME3Package, exp: ExportEntry) -> bpy.types.Mesh:
        key = pkg.canonical_object_key(exp.uindex)
        cached = self._static_cache.get(key)
        if cached is not None:
            return cached
        reuse_key = f"{key}|{self.build_tag}"
        existing = self._existing_meshes.get(reuse_key)
        if existing is not None:
            self._static_cache[key] = existing
            return existing

        sm = parse_static_mesh(pkg, exp)
        mesh = bpy.data.meshes.new(name=sm.name)
        self._populate_mesh_geometry(
            mesh=mesh,
            positions=sm.positions,
            normals=sm.normals,
            uvs=sm.uvs,
            colors=sm.colors,
            indices=sm.indices,
            sections=sm.sections,
            pkg=pkg,
        )
        mesh[LIGHTMAP_UV_PROP] = sm.lightmap_uv_index
        self._existing_meshes.add(reuse_key, mesh)
        self._static_cache[key] = mesh
        return mesh

    def _append_missing_bones_to_armature(
        self,
        arm_obj: bpy.types.Object,
        sk: SkeletalMeshData,
        missing_indices: List[int],
    ) -> None:
        """Append bones present in `sk` but missing from `arm_obj` without modifying existing bones."""
        arm_data = arm_obj.data
        existing_raw = json.loads(arm_obj["me3_ref_bones_json"]) if "me3_ref_bones_json" in arm_obj else []
        existing_ue_world: Dict[str, mathutils.Matrix] = {}
        existing_idx_by_lower: Dict[str, int] = {}

        if existing_raw:
            for idx, ((b_name, *_), wmat) in enumerate(zip(existing_raw, _ref_bone_world_mats(existing_raw))):
                existing_ue_world[b_name.lower()] = wmat
                existing_idx_by_lower[b_name.lower()] = idx
        else:
            for b in arm_data.bones:
                existing_ue_world[b.name.lower()] = b.matrix_local.copy()

        world_mats: List[mathutils.Matrix] = []
        for i, bone in enumerate(sk.bones):
            low = bone.name.lower()
            if low in existing_ue_world:
                world_mats.append(existing_ue_world[low])
            else:
                pos = ue3_vec_to_blender(bone.position)
                quat = ue3_quat_to_blender(bone.orientation)
                local_mat = mathutils.Matrix.Translation(pos) @ quat.to_matrix().to_4x4()
                if i == 0 or bone.parent_index < 0 or bone.parent_index == i or bone.parent_index >= len(world_mats):
                    world_mats.append(local_mat)
                else:
                    world_mats.append(world_mats[bone.parent_index] @ local_mat)

        children: Dict[int, List[int]] = {}
        for i, bone in enumerate(sk.bones):
            if i > 0 and 0 <= bone.parent_index < len(sk.bones) and bone.parent_index != i:
                children.setdefault(bone.parent_index, []).append(i)

        with _armature_edit_mode(arm_obj) as ebones:
            existing_eb_ci = {eb.name.lower(): eb for eb in ebones}
            new_eb_by_idx: Dict[int, bpy.types.EditBone] = {}
            for i in missing_indices:
                bone = sk.bones[i]
                eb = ebones.new(bone.name)
                wmat = world_mats[i]
                head = wmat.to_translation()
                eb.head = head
                child_heads = [world_mats[c_idx].to_translation() for c_idx in children.get(i, ())]
                tail_dir, z_axis = _compute_bone_tail_and_roll(wmat, child_heads)
                eb.tail = head + tail_dir
                eb.align_roll(z_axis)
                new_eb_by_idx[i] = eb
                existing_eb_ci[bone.name.lower()] = eb

            for i in missing_indices:
                bone = sk.bones[i]
                if 0 <= bone.parent_index < len(sk.bones) and bone.parent_index != i:
                    parent_eb = existing_eb_ci.get(sk.bones[bone.parent_index].name.lower())
                    if parent_eb is not None:
                        new_eb_by_idx[i].parent = parent_eb

        if existing_raw:
            combined_raw = list(existing_raw)
            for i in missing_indices:
                bone = sk.bones[i]
                new_idx = len(combined_raw)
                p_idx = 0
                if 0 <= bone.parent_index < len(sk.bones) and bone.parent_index != i:
                    p_low = sk.bones[bone.parent_index].name.lower()
                    p_idx = existing_idx_by_lower.get(p_low, 0)
                combined_raw.append([bone.name, p_idx, list(bone.position), list(bone.orientation)])
                existing_idx_by_lower[bone.name.lower()] = new_idx
            arm_obj["me3_bone_names"] = [entry[0] for entry in combined_raw]
            arm_obj["me3_ref_bones_json"] = json.dumps(combined_raw)

    def morph_face(self, ref: Tuple[ME3Package, ExportEntry]) -> Optional[MorphFace]:
        """A BioMorphFace, parsed once per builder (None when it can't be read)."""
        key = ref[0].canonical_object_key(ref[1].uindex)
        if key not in self._morph_faces:
            try:
                self._morph_faces[key] = parse_morph_face(ref[0], ref[1], self.resolver)
            except Exception as ex:
                note_issue(self.resolver, "morph face", f"{ref[0].name}.{ref[1].object_name}", ex)
                self._morph_faces[key] = None
        return self._morph_faces[key]

    def morph_kwargs(self, mesh_pkg: ME3Package, mesh_exp: ExportEntry, morph_ref, own_materials: bool) -> dict:
        """build_skeletal_mesh arguments for a part of an actor with a morph head: the morph itself
        on the base head (its parameters only when the part has no material instances of its
        own), the morph's parameters on any other part (the hair the morph adds)."""
        face = self.morph_face(morph_ref) if morph_ref is not None else None
        if face is None:
            return {}
        base = face.base_head
        if base is not None and base[0].canonical_object_key(base[1].uindex) == mesh_pkg.canonical_object_key(mesh_exp.uindex):
            return {"morph": face, "morph_materials": not own_materials}
        return {"material_overrides": face.overrides} if face.overrides and not own_materials else {}

    def build_skeletal_mesh(
        self,
        pkg: ME3Package,
        exp: ExportEntry,
        collection: bpy.types.Collection,
        name_override: Optional[str] = None,
        target_armature: Optional[bpy.types.Object] = None,
        share_data: bool = False,
        morph: Optional[MorphFace] = None,
        material_overrides: Optional[ParameterOverrides] = None,
        morph_materials: bool = True,
        split_parts: bool = False,
    ) -> Tuple[bpy.types.Object, bpy.types.Object, SkeletalMeshData]:
        """Build Armature + skinned Mesh object for a USkeletalMesh export.

        With share_data, a SkeletalMesh already built by this builder (as a root, not as
        an attachment) gets new objects that share its Armature and Mesh datablocks, the
        way static mesh instances share meshes. Attaching a part to a shared armature
        later gives that armature its own copy first.

        `morph` (a head's MorphFace) replaces the vertex positions with its LOD 0, moves the face
        bones it names to its local positions (bones the target armature already has keep
        theirs) and applies its material parameters. `material_overrides` applies parameters
        alone (a morph head's hair). Either one builds the mesh on its own, never shared.
        `morph_materials=False` keeps the morph's parameters off (NPC heads whose component
        carries its own material instances, cooked from the same values).

        `split_parts` builds one object per bone instead of one for the whole mesh: the
        triangles each bone carries most (split_by_dominant_bone), named <mesh>_<bone>, all
        parented to and deformed by the armature as the whole mesh would be. A mesh on one
        bone stays whole. The first part is returned as the mesh object. Never shared.
        """
        key = pkg.canonical_object_key(exp.uindex)
        if morph is not None and material_overrides is None and morph_materials:
            material_overrides = morph.overrides
        if morph is not None or material_overrides or split_parts:
            share_data = False
        if share_data and target_armature is None:
            cached = self._skeletal_cache.get(key)
            if cached is not None:
                return self._instance_skeletal_mesh(cached, collection, name_override or cached[2].name)

        sk = parse_skeletal_mesh(pkg, exp)
        if len(sk.positions) == 0 and target_armature is None:
            raise EmptyMeshError(f"{sk.name} has no vertices")
        if morph is not None:
            verts = morph.vertices_for(len(sk.positions))
            if verts is not None:
                # The morph's positions are for the base skeleton: the face bones' moves (eyes,
                # lids, lips, ...) come on top through skinning, as in game. The mesh is bound
                # to the moved skeleton below, so the moves go into the vertices.
                moved = bone_offsets(sk.bones, morph.bone_positions)
                sk.positions = verts + skinned_offsets(sk.bone_indices, sk.bone_weights, moved)
            else:
                note_issue(
                    self.resolver, "morph face", f"{morph.source} on {sk.name}",
                    ValueError(f"{len(morph.lod_vertices[0]) if morph.lod_vertices else 0} vertices for a {len(sk.positions)}-vertex head"),
                )
            for bone in sk.bones:
                pos = morph.bone_positions.get(bone.name.lower())
                if pos is not None:
                    bone.position = pos
        base_name = name_override or sk.name

        # 1. Create or reuse Armature
        existing_ci: Optional[Dict[str, str]] = None
        if target_armature is not None:
            arm_obj = target_armature
            if arm_obj.data.users > 1 or arm_obj.data.as_pointer() in self._cached_armatures:
                arm_obj.data = arm_obj.data.copy()  # don't add bones to other instances' rig
            arm_data = arm_obj.data
            existing_ci = {b.name.lower(): b.name for b in arm_data.bones}
            missing_indices = [i for i, b in enumerate(sk.bones) if b.name.lower() not in existing_ci]
            if missing_indices:
                self._append_missing_bones_to_armature(arm_obj, sk, missing_indices)
                existing_ci = {b.name.lower(): b.name for b in arm_data.bones}
        else:
            arm_data = bpy.data.armatures.new(name=f"{base_name}_Armature")
            arm_obj = bpy.data.objects.new(name=f"{base_name}_Armature", object_data=arm_data)
            collection.objects.link(arm_obj)

            # Compute world transforms for every bone in Blender space
            world_mats: List[mathutils.Matrix] = []
            for i, bone in enumerate(sk.bones):
                pos = ue3_vec_to_blender(bone.position)
                quat = ue3_quat_to_blender(bone.orientation)
                local_mat = mathutils.Matrix.Translation(pos) @ quat.to_matrix().to_4x4()
                if i == 0 or bone.parent_index == i or bone.parent_index < 0:
                    world_mats.append(local_mat)
                else:
                    world_mats.append(world_mats[bone.parent_index] @ local_mat)

            # Build child lookup for nicer bone tail direction
            children: Dict[int, List[int]] = {}
            for i, bone in enumerate(sk.bones):
                if i > 0 and 0 <= bone.parent_index < len(sk.bones) and bone.parent_index != i:
                    children.setdefault(bone.parent_index, []).append(i)

            with _armature_edit_mode(arm_obj) as ebones:
                created_ebones: List[bpy.types.EditBone] = []
                for i, bone in enumerate(sk.bones):
                    eb = ebones.new(bone.name)
                    wmat = world_mats[i]
                    head = wmat.to_translation()
                    eb.head = head

                    child_heads = [world_mats[c_idx].to_translation() for c_idx in children.get(i, ())]
                    tail_dir, z_axis = _compute_bone_tail_and_roll(wmat, child_heads)
                    eb.tail = head + tail_dir
                    eb.align_roll(z_axis)
                    created_ebones.append(eb)

                for i, bone in enumerate(sk.bones):
                    if i > 0 and 0 <= bone.parent_index < len(created_ebones) and bone.parent_index != i:
                        created_ebones[i].parent = created_ebones[bone.parent_index]

            # Store original UE3 rest-pose local transforms on the armature for animation retargeting
            arm_obj["me3_bone_names"] = [b.name for b in sk.bones]
            arm_obj["me3_ref_bones_json"] = json.dumps(
                [(b.name, b.parent_index, list(b.position), list(b.orientation)) for b in sk.bones]
            )

        # 2. Create the mesh: whole, or one object per bone's part
        group_names = [existing_ci.get(b.name.lower(), b.name) if existing_ci else b.name for b in sk.bones]
        parts = split_by_dominant_bone(sk.indices, sk.bone_indices, sk.bone_weights, sk.sections) if split_parts else []
        if len(parts) > 1:
            part_objs = []
            for part in parts:
                bone_name = group_names[part.bone_index] if part.bone_index < len(group_names) else str(part.bone_index)
                v = part.vertices
                obj = self._skinned_object(
                    f"{base_name}_{bone_name}", arm_obj, collection, pkg, material_overrides, morph, group_names,
                    sk.positions[v], sk.normals[v], [uv[v] for uv in sk.uvs], part.indices, part.sections,
                    sk.bone_indices[v], sk.bone_weights[v], only_used_groups=True,
                )
                obj[PART_BONE_PROP] = bone_name
                obj[PART_OF_PROP] = base_name
                part_objs.append(obj)
            mesh_obj = part_objs[0]
            mesh = mesh_obj.data
        else:
            mesh_obj = self._skinned_object(
                base_name, arm_obj, collection, pkg, material_overrides, morph, group_names,
                sk.positions, sk.normals, sk.uvs, sk.indices, sk.sections, sk.bone_indices, sk.bone_weights,
            )
            mesh = mesh_obj.data

        if share_data and target_armature is None:
            props = {k: arm_obj[k] for k in ("me3_bone_names", "me3_ref_bones_json") if k in arm_obj}
            if key not in self._skeletal_cache:
                self._skeletal_cache[key] = (arm_data, mesh, sk, props)
                self._cached_armatures.add(arm_data.as_pointer())
        return arm_obj, mesh_obj, sk

    def _skinned_object(
        self,
        name: str,
        arm_obj: bpy.types.Object,
        collection: bpy.types.Collection,
        pkg: ME3Package,
        material_overrides: Optional[ParameterOverrides],
        morph: Optional[MorphFace],
        group_names: List[str],
        positions: np.ndarray,
        normals: np.ndarray,
        uvs: List[np.ndarray],
        indices: np.ndarray,
        sections: list,
        bone_indices: np.ndarray,
        bone_weights: np.ndarray,
        only_used_groups: bool = False,
    ) -> bpy.types.Object:
        """A mesh object parented to and deformed by `arm_obj`, with a vertex group per bone
        (`only_used_groups`: per bone that weights its vertices)."""
        mesh = bpy.data.meshes.new(name=name)
        self._populate_mesh_geometry(
            mesh=mesh,
            positions=positions,
            normals=normals,
            uvs=uvs,
            colors=None,
            indices=indices,
            sections=sections,
            pkg=pkg,
            material_overrides=material_overrides,
        )
        mesh_obj = bpy.data.objects.new(name=name, object_data=mesh)
        if morph is not None:
            mesh_obj["me3_morph_face"] = morph.source
        collection.objects.link(mesh_obj)
        mesh_obj.parent = arm_obj

        mod = mesh_obj.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = arm_obj

        # Vertex groups & skinning weights
        if only_used_groups:
            used = set(np.unique(bone_indices[bone_weights > 0]).tolist())
            vgroups = [mesh_obj.vertex_groups.new(name=n) if i in used else None for i, n in enumerate(group_names)]
        else:
            vgroups = [mesh_obj.vertex_groups.new(name=n) for n in group_names]
        _assign_vertex_weights(vgroups, bone_indices, bone_weights)
        return mesh_obj

    def add_sockets(
        self,
        arm_obj: bpy.types.Object,
        pkg: ME3Package,
        exp: ExportEntry,
        collection: bpy.types.Collection,
    ) -> int:
        """Add the mesh's sockets as empties parented to their bones; returns how many were added.

        A socket whose name the armature already has (a head repeats the body's sockets)
        or whose bone it lacks is skipped.
        """
        sockets = parse_skeletal_mesh_sockets(pkg, exp)
        if not sockets or "me3_ref_bones_json" not in arm_obj:
            return 0
        ue_world = _ref_bone_mats_by_name(arm_obj)
        bones = {b.name.lower(): b for b in arm_obj.data.bones}
        have = {c.get(SOCKET_PROP, "").lower() for c in arm_obj.children}
        base = arm_obj.name.removesuffix("_Armature")
        added = 0
        for sock in sockets:
            low_bone = sock.bone_name.lower()
            bone = bones.get(low_bone)
            if bone is None or low_bone not in ue_world or sock.name.lower() in have:
                continue
            rel = ue3_matrix_to_blender(compose_ue3_matrix(sock.location, sock.rotation, 1.0, sock.scale))
            empty = bpy.data.objects.new(f"{base}_{sock.name}", None)
            empty.empty_display_type = "ARROWS"
            empty.empty_display_size = 0.05
            _parent_to_bone(empty, arm_obj, bone, ue_world[low_bone] @ rel)
            empty[SOCKET_PROP] = sock.name
            empty["me3_bone"] = bone.name
            collection.objects.link(empty)
            have.add(sock.name.lower())
            added += 1
        return added

    def attach_pieces(
        self,
        arm_obj: bpy.types.Object,
        pkg: ME3Package,
        exp: ExportEntry,
        pieces: Sequence[AttachedPiece],
        collection: bpy.types.Collection,
    ) -> List[bpy.types.Object]:
        """Put an actor's armour pieces (static meshes: me3_io.attachments) on the armature of its
        body, built from mesh `exp`: each on the socket or bone it names, following that bone.
        Returns the objects made; a piece whose socket or bone the body lacks is reported."""
        if not pieces or "me3_ref_bones_json" not in arm_obj:
            return []
        sockets = {s.name.lower(): s for s in parse_skeletal_mesh_sockets(pkg, exp)}
        ue_world = _ref_bone_mats_by_name(arm_obj)
        bones = {b.name.lower(): b for b in arm_obj.data.bones}
        base = arm_obj.name.removesuffix("_Armature")
        made: List[bpy.types.Object] = []
        for piece in pieces:
            sock = sockets.get(piece.socket.lower()) if piece.socket else None
            if sock is not None:
                bone_name, local = sock.bone_name, compose_ue3_matrix(sock.location, sock.rotation, 1.0, sock.scale)
            else:
                bone_name, local = piece.bone, compose_ue3_matrix(piece.location, piece.rotation, 1.0, piece.scale)
            bone = bones.get(bone_name.lower())
            what = f"{piece.name} on {base}"
            if bone is None or bone_name.lower() not in ue_world:
                note_issue(self.resolver, "armour piece", what, LookupError(f"no socket or bone {piece.socket or piece.bone!r}"))
                continue
            try:
                mesh = self.get_or_create_static_mesh(piece.mesh_pkg, piece.mesh_export)
            except Exception as ex:
                note_issue(self.resolver, "armour piece", what, ex)
                continue
            obj = bpy.data.objects.new(f"{base}_{piece.name}", mesh)
            _parent_to_bone(obj, arm_obj, bone, ue_world[bone_name.lower()] @ ue3_matrix_to_blender(local))
            obj[PIECE_PROP] = piece.name
            obj["me3_bone"] = bone.name
            collection.objects.link(obj)
            made.append(obj)
        return made

    @staticmethod
    def _instance_skeletal_mesh(
        cached: Tuple[bpy.types.Armature, bpy.types.Mesh, SkeletalMeshData, dict],
        collection: bpy.types.Collection,
        base_name: str,
    ) -> Tuple[bpy.types.Object, bpy.types.Object, SkeletalMeshData]:
        arm_data, mesh, sk, props = cached
        arm_obj = bpy.data.objects.new(name=f"{base_name}_Armature", object_data=arm_data)
        collection.objects.link(arm_obj)
        for k, v in props.items():
            arm_obj[k] = v
        mesh_obj = bpy.data.objects.new(name=base_name, object_data=mesh)  # vertex groups live on the mesh
        collection.objects.link(mesh_obj)
        mesh_obj.parent = arm_obj
        mod = mesh_obj.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = arm_obj
        return arm_obj, mesh_obj, sk


def _assign_vertex_weights(vgroups: list, bone_indices: np.ndarray, bone_weights: np.ndarray) -> None:
    """Add skin weights with one VertexGroup.add() call per (bone, weight) pair.

    Weights are stored as uint8/255, so a bone has at most 255 distinct weights; grouping
    turns one Python call per vertex influence into a few hundred calls per mesh.
    """
    n_verts = len(bone_indices)
    if n_verts == 0 or not vgroups:
        return
    vids = np.repeat(np.arange(n_verts, dtype=np.int64), bone_indices.shape[1])
    bones = bone_indices.reshape(-1).astype(np.int64)
    wq = np.rint(bone_weights.reshape(-1) * 255.0).astype(np.int64)
    keep = (wq > 0) & (bones >= 0) & (bones < len(vgroups))
    vids, bones, wq = vids[keep], bones[keep], wq[keep]
    # A vertex listing the same bone twice keeps the later influence, as before.
    keys = bones * 256 + wq
    order = np.argsort(keys, kind="stable")
    keys, vids = keys[order], vids[order]
    starts = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]])
    ends = np.r_[starts[1:], len(keys)]
    for s, e in zip(starts.tolist(), ends.tolist()):
        k = int(keys[s])
        vgroups[k >> 8].add(vids[s:e].tolist(), (k & 0xFF) / 255.0, "REPLACE")
