"""Blender 5.2 Layered Action animation builder for Mass Effect 3 AnimSequences."""

from __future__ import annotations

import json
from typing import Dict, List, Optional, Sequence, Tuple

import bpy
import mathutils

from ..me3_io.animation import AnimSequenceData
from ..me3_io.skeletal_mesh import RefBone

from .coords import ue3_quat_to_blender, ue3_vec_to_blender


def _interp_pos_at_frame(pos_keys: List[Tuple[int, Tuple[float, float, float]]], frame: int) -> Tuple[float, float, float]:
    if not pos_keys:
        return (0.0, 0.0, 0.0)
    if len(pos_keys) == 1 or frame <= pos_keys[0][0]:
        return pos_keys[0][1]
    if frame >= pos_keys[-1][0]:
        return pos_keys[-1][1]
    for i in range(len(pos_keys) - 1):
        f0, v0 = pos_keys[i]
        f1, v1 = pos_keys[i + 1]
        if f0 <= frame <= f1:
            if f1 == f0:
                return v0
            t = (frame - f0) / (f1 - f0)
            return (
                v0[0] + (v1[0] - v0[0]) * t,
                v0[1] + (v1[1] - v0[1]) * t,
                v0[2] + (v1[2] - v0[2]) * t,
            )
    return pos_keys[-1][1]


def _interp_rot_at_frame(rot_keys: List[Tuple[int, Tuple[float, float, float, float]]], frame: int) -> Tuple[float, float, float, float]:
    if not rot_keys:
        return (0.0, 0.0, 0.0, 1.0)
    if len(rot_keys) == 1 or frame <= rot_keys[0][0]:
        return rot_keys[0][1]
    if frame >= rot_keys[-1][0]:
        return rot_keys[-1][1]
    for i in range(len(rot_keys) - 1):
        f0, q0 = rot_keys[i]
        f1, q1 = rot_keys[i + 1]
        if f0 <= frame <= f1:
            if f1 == f0:
                return q0
            t = (frame - f0) / (f1 - f0)
            mq0 = mathutils.Quaternion((q0[3], q0[0], q0[1], q0[2]))
            mq1 = mathutils.Quaternion((q1[3], q1[0], q1[1], q1[2]))
            if mq0.dot(mq1) < 0.0:
                mq1 = -mq1
            mq = mq0.slerp(mq1, t)
            return (mq.x, mq.y, mq.z, mq.w)
    return rot_keys[-1][1]


def build_action_on_armature(
    seq: AnimSequenceData,
    arm_obj: bpy.types.Object,
    ref_bones: Optional[List[RefBone]] = None,
    fps: int = 30,
    use_translation_bones: Optional[Sequence[str]] = None,
) -> bpy.types.Action:
    """Create a Blender 5.2 Layered Action on `arm_obj` from an ME3 AnimSequence."""
    action = bpy.data.actions.new(name=seq.sequence_name or seq.name)
    slot = action.slots.new("OBJECT", arm_obj.name)
    layer = action.layers.new("Base")
    strip = layer.strips.new(type="KEYFRAME")
    bag = strip.channelbag(slot, ensure=True)

    if ref_bones is None and "me3_ref_bones_json" in arm_obj:
        raw_bones = json.loads(arm_obj["me3_ref_bones_json"])
        ref_bones = [
            RefBone(
                name=b_name,
                parent_index=int(p_idx),
                position=(float(pos[0]), float(pos[1]), float(pos[2])),
                orientation=(float(ori[0]), float(ori[1]), float(ori[2]), float(ori[3])),
            )
            for b_name, p_idx, pos, ori in raw_bones
        ]

    # Compute UE3 rest local and world matrices in Blender space, plus EditBone conversion D
    rest_local_mats: Dict[str, mathutils.Matrix] = {}
    rest_local_inv: Dict[str, mathutils.Matrix] = {}
    ue_world_mats: Dict[str, mathutils.Matrix] = {}
    bone_index_map: Dict[str, int] = {}

    if ref_bones:
        world_list: List[mathutils.Matrix] = []
        for idx, rb in enumerate(ref_bones):
            bone_index_map[rb.name] = idx
            pos = ue3_vec_to_blender(rb.position)
            quat = ue3_quat_to_blender(rb.orientation)
            lmat = mathutils.Matrix.Translation(pos) @ quat.to_matrix().to_4x4()
            rest_local_mats[rb.name] = lmat
            rest_local_inv[rb.name] = lmat.inverted()
            if idx == 0 or rb.parent_index < 0 or rb.parent_index == idx or rb.parent_index >= len(world_list):
                wmat = lmat
            else:
                wmat = world_list[rb.parent_index] @ lmat
            world_list.append(wmat)
            ue_world_mats[rb.name] = wmat

    # Fallback local rest from Blender armature and EditBone-to-UE3 frame conversion D
    arm_local_rest: Dict[str, mathutils.Matrix] = {}
    d_mats: Dict[str, mathutils.Matrix] = {}
    d_inv_mats: Dict[str, mathutils.Matrix] = {}
    ident = mathutils.Matrix.Identity(4)
    for b in arm_obj.data.bones:
        if b.parent is not None:
            arm_local_rest[b.name] = b.parent.matrix_local.inverted() @ b.matrix_local
        else:
            arm_local_rest[b.name] = b.matrix_local.copy()
        if b.name in ue_world_mats:
            d_mat = ue_world_mats[b.name].inverted() @ b.matrix_local
            d_mats[b.name] = d_mat
            d_inv_mats[b.name] = d_mat.inverted()
        else:
            d_mats[b.name] = ident
            d_inv_mats[b.name] = ident

    use_trans_set = set(use_translation_bones) if use_translation_bones is not None else None

    num_frames = max(1, seq.num_frames)
    frames = list(range(num_frames))

    pose_bones = arm_obj.pose.bones
    for tr_idx, tr in enumerate(seq.tracks):
        pb = pose_bones.get(tr.bone_name)
        if pb is None:
            continue

        pb.rotation_mode = "QUATERNION"
        b_arm_rest = arm_local_rest[pb.name]

        # Parent-relative rest matrix from RefSkeleton (or fallback to Blender armature rest)
        ue_rest_mat = rest_local_mats.get(tr.bone_name, b_arm_rest)
        ue_rest_inv = rest_local_inv.get(tr.bone_name, b_arm_rest.inverted())
        d_mat = d_mats[pb.name]
        d_inv = d_inv_mats[pb.name]
        is_root = bone_index_map.get(tr.bone_name, tr_idx) == 0
        allow_trans = bool(tr.pos_keys) and (use_trans_set is None or is_root or tr.bone_name in use_trans_set)

        # Sample every frame and convert UE3 local bone transform into Blender PoseBone delta
        loc_samples: List[Tuple[float, float, float]] = []
        rot_samples: List[Tuple[float, float, float, float]] = []

        prev_q: Optional[mathutils.Quaternion] = None
        for f in frames:
            if allow_trans:
                p_ue = _interp_pos_at_frame(tr.pos_keys, f)
                p_bl = ue3_vec_to_blender(p_ue)
            else:
                p_bl = ue_rest_mat.to_translation()

            if tr.rot_keys:
                q_raw = _interp_rot_at_frame(tr.rot_keys, f)
                # ME3 AnimSequence stores non-root rotations conjugated relative to RefSkeleton
                if not is_root:
                    q_raw = (-q_raw[0], -q_raw[1], -q_raw[2], q_raw[3])
                q_bl = ue3_quat_to_blender(q_raw)
            else:
                q_bl = ue_rest_mat.to_quaternion()

            anim_local = mathutils.Matrix.Translation(p_bl) @ q_bl.to_matrix().to_4x4()
            pose_mat = d_inv @ ue_rest_inv @ anim_local @ d_mat
            ploc = pose_mat.to_translation()
            pq = pose_mat.to_quaternion()

            # Ensure shortest-path quaternion continuity across frames
            if prev_q is not None and pq.dot(prev_q) < 0.0:
                pq = -pq
            prev_q = pq

            loc_samples.append((ploc.x, ploc.y, ploc.z))
            rot_samples.append((pq.w, pq.x, pq.y, pq.z))

        base_path = f'pose.bones["{pb.name}"]'
        for axis in range(3):
            fc = bag.fcurves.new(data_path=f"{base_path}.location", index=axis)
            fc.keyframe_points.add(num_frames)
            co_flat: List[float] = []
            for f_i, val in enumerate(loc_samples):
                co_flat.append(float(f_i))
                co_flat.append(val[axis])
            fc.keyframe_points.foreach_set("co", co_flat)
            fc.update()

        for axis in range(4):
            fc = bag.fcurves.new(data_path=f"{base_path}.rotation_quaternion", index=axis)
            fc.keyframe_points.add(num_frames)
            co_flat = []
            for f_i, val in enumerate(rot_samples):
                co_flat.append(float(f_i))
                co_flat.append(val[axis])
            fc.keyframe_points.foreach_set("co", co_flat)
            fc.update()

    if arm_obj.animation_data is None:
        arm_obj.animation_data_create()
    arm_obj.animation_data.action = action
    arm_obj.animation_data.action_slot = slot

    if bpy.context.scene:
        bpy.context.scene.render.fps = fps
        bpy.context.scene.frame_start = 0
        bpy.context.scene.frame_end = max(0, num_frames - 1)

    return action
