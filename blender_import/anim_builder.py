"""Blender 5.2 Layered Action animation builder for Mass Effect 3 AnimSequences."""

from __future__ import annotations

import bisect
import json
import math
from typing import Dict, List, Optional, Sequence, Tuple

import bpy
import mathutils

from ..me3_io.animation import AnimSequenceData
from ..me3_io.skeletal_mesh import RefBone

from .coords import ue3_quat_to_blender, ue3_vec_to_blender


# ME3 samples animations at 30 fps: SequenceLength == NumFrames / 30 for every sequence.
SOURCE_FPS = 30.0

_LINEAR = 1  # FCurve keyframe interpolation enum value for 'LINEAR'
# A curve whose values stay within this range (metres, or quaternion components) gets one key.
# Most bones don't move in most sequences: their curves were 2/3 of a crowded level's keys.
_CONSTANT_RANGE = 1e-6

ARMATURE_KEY = "me3_armature"  # on an imported Action: the armature it was imported onto


def _bracket(times: List[float], t: float) -> Tuple[int, int, float]:
    """Return (i0, i1, alpha) so the value at source frame t lerps keys i0 -> i1 by alpha."""
    last = len(times) - 1
    if last == 0 or t <= times[0]:
        return 0, 0, 0.0
    if t >= times[last]:
        return last, last, 0.0
    i = bisect.bisect_right(times, t) - 1
    t0, t1 = times[i], times[i + 1]
    return i, i + 1, ((t - t0) / (t1 - t0)) if t1 > t0 else 0.0


def _sample_positions(
    keys: List[Tuple[float, Tuple[float, float, float]]], src_frames: Sequence[float]
) -> List[Tuple[float, float, float]]:
    times = [k[0] for k in keys]
    out = []
    for t in src_frames:
        i0, i1, a = _bracket(times, t)
        v0 = keys[i0][1]
        if i0 == i1:
            out.append(v0)
            continue
        v1 = keys[i1][1]
        out.append((v0[0] + (v1[0] - v0[0]) * a, v0[1] + (v1[1] - v0[1]) * a, v0[2] + (v1[2] - v0[2]) * a))
    return out


def _sample_rotations(
    keys: List[Tuple[float, Tuple[float, float, float, float]]], src_frames: Sequence[float]
) -> List[Tuple[float, float, float, float]]:
    """Slerp UE3 (x, y, z, w) rotation keys at each source frame position."""
    times = [k[0] for k in keys]
    quats = [mathutils.Quaternion((q[3], q[0], q[1], q[2])) for _t, q in keys]
    out = []
    for t in src_frames:
        i0, i1, a = _bracket(times, t)
        if i0 == i1:
            out.append(keys[i0][1])
            continue
        q0, q1 = quats[i0], quats[i1]
        if q0.dot(q1) < 0.0:
            q1 = -q1
        mq = q0.slerp(q1, a)
        out.append((mq.x, mq.y, mq.z, mq.w))
    return out


def sequence_timing(
    seq: AnimSequenceData, scene_fps: float, apply_rate_scale: bool = True
) -> Tuple[List[float], float]:
    """Map scene frames to source frames for `seq`.

    Returns (src_frames, duration) where src_frames[k] is the source-frame position shown at
    scene frame k, and duration is the length in scene frames from the first to the last key,
    after RateScale.
    """
    last_src = max(0, seq.num_frames - 1)
    src_fps = (seq.num_frames / seq.length) if seq.length > 1e-6 and seq.num_frames > 0 else SOURCE_FPS
    rate = seq.rate_scale if apply_rate_scale and seq.rate_scale > 1e-6 else 1.0
    # source frames advanced per scene frame
    step = src_fps * rate / scene_fps
    duration = last_src / step if step > 0 else 0.0
    count = int(math.ceil(duration - 1e-4)) + 1
    return [min(k * step, float(last_src)) for k in range(count)], duration


def action_name(seq: AnimSequenceData, anim_set_name: str = "") -> str:
    sname = seq.sequence_name or seq.name
    return f"{anim_set_name}.{sname}" if anim_set_name else sname


def build_action_on_armature(
    seq: AnimSequenceData,
    arm_obj: bpy.types.Object,
    ref_bones: Optional[List[RefBone]] = None,
    fps: Optional[float] = None,
    use_translation_bones: Optional[Sequence[str]] = None,
    anim_set_name: str = "",
    apply_rate_scale: bool = True,
    frame_start: float = 0.0,
    set_scene_range: bool = False,
) -> bpy.types.Action:
    """Create a Blender 5.2 Layered Action on `arm_obj` from an ME3 AnimSequence.

    Keys are placed on whole scene frames starting at `frame_start`, resampled from the
    30 fps source at `fps` (default: the scene frame rate) and sped up by the sequence's
    RateScale unless `apply_rate_scale` is off. The Action gets a fake user so it survives
    saving after another Action is assigned, and its own frame range. With `set_scene_range`
    the scene's frame range is set to the Action's; the scene frame rate is never changed.
    A curve that never changes has a single key: read the length off the Action's frame range,
    not off a curve.

    An additive sequence (seq.additive, marked me3_additive on the Action) is added to the
    reference pose. Being an offset x pose, not the pose x offset of an NLA strip set to Combine,
    it layers exactly when it is the one below: its strip, then the other sequence's over it, set
    to Combine.
    """
    scene = bpy.context.scene
    if fps is None:
        fps = (scene.render.fps / scene.render.fps_base) if scene else SOURCE_FPS
    src_frames, duration = sequence_timing(seq, float(fps), apply_rate_scale)
    num_keys = len(src_frames)

    action = bpy.data.actions.new(name=action_name(seq, anim_set_name))
    action.use_fake_user = True
    action.use_frame_range = True
    action.frame_start = frame_start
    action.frame_end = frame_start + max(1.0, duration)
    action["me3_anim_set"] = anim_set_name
    action["me3_sequence"] = seq.sequence_name or seq.name
    action["me3_rate_scale"] = float(seq.rate_scale)
    action["me3_sequence_length"] = float(seq.length)
    if seq.additive:
        action["me3_additive"] = True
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

    key_frames = [frame_start + k for k in range(num_keys)]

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

        # Sample at each scene frame and convert UE3 local bone transform into a PoseBone delta
        pos_samples = _sample_positions(tr.pos_keys, src_frames) if allow_trans else None
        rot_samples_ue = _sample_rotations(tr.rot_keys, src_frames) if tr.rot_keys else None
        rest_p = ue_rest_mat.to_translation()
        rest_q = ue_rest_mat.to_quaternion()

        loc_samples: List[Tuple[float, float, float]] = []
        rot_samples: List[Tuple[float, float, float, float]] = []
        prev_q: Optional[mathutils.Quaternion] = None
        for k in range(num_keys):
            p_bl = ue3_vec_to_blender(pos_samples[k]) if pos_samples is not None else rest_p
            if seq.additive and pos_samples is not None:
                p_bl = rest_p + p_bl
            if rot_samples_ue is not None:
                q_raw = rot_samples_ue[k]
                # ME3 AnimSequence stores non-root rotations conjugated relative to RefSkeleton
                if not is_root:
                    q_raw = (-q_raw[0], -q_raw[1], -q_raw[2], q_raw[3])
                q_bl = ue3_quat_to_blender(q_raw)
                if seq.additive:
                    q_bl = q_bl @ rest_q
            else:
                q_bl = rest_q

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
        for prop, samples, width in (("location", loc_samples, 3), ("rotation_quaternion", rot_samples, 4)):
            for axis in range(width):
                fc = bag.fcurves.new(data_path=f"{base_path}.{prop}", index=axis)
                vals = [s[axis] for s in samples]
                if max(vals) - min(vals) < _CONSTANT_RANGE:
                    vals = vals[:1]
                co_flat = [0.0] * (2 * len(vals))
                co_flat[0::2] = key_frames[:len(vals)]
                co_flat[1::2] = vals
                fc.keyframe_points.add(len(vals))
                fc.keyframe_points.foreach_set("co", co_flat)
                fc.keyframe_points.foreach_set("interpolation", [_LINEAR] * len(vals))
                fc.update()

    if arm_obj.animation_data is None:
        arm_obj.animation_data_create()
    arm_obj.animation_data.action = action
    arm_obj.animation_data.action_slot = slot

    if set_scene_range and scene:
        scene.frame_start = int(action.frame_start)
        scene.frame_end = int(math.ceil(action.frame_end))

    return action


def assign_action(arm_obj: bpy.types.Object, action: Optional[bpy.types.Action]) -> None:
    """Make `action` the armature's Action, with its slot."""
    if arm_obj.animation_data is None:
        arm_obj.animation_data_create()
    ad = arm_obj.animation_data
    ad.action = action
    if action is not None and ad.action_slot is None and len(action.slots):
        ad.action_slot = action.slots[0]


def imported_action(
    arm_obj: bpy.types.Object, anim_set_name: str, sequence_name: str, length: float
) -> Optional[bpy.types.Action]:
    """The Action a sequence is already imported onto the armature as, or None. The length tells
    apart sequences of one name in different packages' sets of one name."""
    for a in bpy.data.actions:
        if (
            a.get(ARMATURE_KEY) == arm_obj.name
            and a.get("me3_sequence") == sequence_name
            and a.get("me3_anim_set") == anim_set_name
            and abs(a.get("me3_sequence_length", 0.0) - length) < 1e-4
        ):
            return a
    return None


def is_additive(action: bpy.types.Action) -> bool:
    return bool(action.get("me3_additive", False))


def replace_action(old: bpy.types.Action, new: bpy.types.Action) -> None:
    """Put `new` wherever `old` is used, under its name, and remove `old`."""
    name = old.name
    old.user_remap(new)
    bpy.data.actions.remove(old)
    new.name = name


def on_nla(arm_obj: bpy.types.Object, action: bpy.types.Action) -> bool:
    ad = arm_obj.animation_data
    return ad is not None and any(s.action == action for t in ad.nla_tracks for s in t.strips)


def push_action_to_nla(arm_obj: bpy.types.Object, action: bpy.types.Action, mute: bool = True) -> bpy.types.NlaStrip:
    """Put `action` on its own NLA track of `arm_obj` (muted by default) so a batch can be browsed and blended."""
    if arm_obj.animation_data is None:
        arm_obj.animation_data_create()
    track = arm_obj.animation_data.nla_tracks.new()
    track.name = action.name
    strip = track.strips.new(action.name, int(action.frame_start), action)
    if len(action.slots) and strip.action_slot is None:
        strip.action_slot = action.slots[0]
    track.mute = mute
    return strip
