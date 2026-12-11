"""Cameras and performer marks on a cinematic stage's armature (see me3_io.stage)."""

from __future__ import annotations

import json
from typing import List, Sequence, Tuple

import bpy

from ..me3_io.stage import StageCamera, camera_frame, is_mark_bone, ref_bone_frames
from ..me3_io.skeletal_mesh import RefBone
from .coords import UE3_TO_BLENDER_SCALE, ue3_matrix_to_blender
from .cutscene_builder import CAMERA_FROM_ACTOR, CLIP_END, SENSOR_WIDTH, fov_to_lens
from .mesh_builder import _ref_bone_world_mats

STAGE_CAMERA_PROP = "me3_stage_camera"
STAGE_MARK_PROP = "me3_stage_mark"
MARK_SIZE = 0.25  # m


def build_stage_marks(
    arm_obj: bpy.types.Object,
    cameras: Sequence[StageCamera],
    collection: bpy.types.Collection,
) -> Tuple[int, int, List[str]]:
    """Give a stage armature its cameras and performer marks, as children of the armature.

    A camera sits on the bone its tag names, in the mesh's reference pose, looking down the
    bone's +X, with the entry's field of view, near plane and focus distance; depth of field is
    left off, since the stage keeps no blur amounts (the focus is on the camera, and whether the
    game focuses the shot in `me3_dof_enabled`). The stored height, pitch and yaw deltas move and
    turn the camera (me3_io.stage.camera_frame) and are kept in custom properties; the game's own
    height adjustment is not applied. A mark is an arrows empty on each `node*` /
    `pup*` bone. Returns (cameras, marks, tags with no bone)."""
    if "me3_ref_bones_json" not in arm_obj:
        return 0, 0, [c.tag for c in cameras]
    raw = json.loads(arm_obj["me3_ref_bones_json"])
    frames = {entry[0].lower(): (entry[0], m) for entry, m in zip(raw, _ref_bone_world_mats(raw))}
    ue3_frames = None
    base = arm_obj.name.removesuffix("_Armature")
    n_cams = 0
    missing: List[str] = []
    for cam in cameras:
        hit = frames.get(cam.tag.lower())
        if hit is None:
            missing.append(cam.tag)
            continue
        name = f"{base}_{cam.tag}"
        data = bpy.data.cameras.new(name)
        data.sensor_fit = "HORIZONTAL"
        data.sensor_width = SENSOR_WIDTH
        data.lens = fov_to_lens(cam.fov)
        data.clip_start = max(0.01, cam.near_plane * UE3_TO_BLENDER_SCALE)
        data.clip_end = CLIP_END
        data.dof.use_dof = False
        if cam.focus_distance > 0.0:
            data.dof.focus_distance = cam.focus_distance * UE3_TO_BLENDER_SCALE
        obj = bpy.data.objects.new(name, data)
        obj.parent = arm_obj
        frame = hit[1]
        if cam.height_delta or cam.pitch_delta or cam.yaw_delta:
            if ue3_frames is None:
                ue3_frames = ref_bone_frames([RefBone(n, p, tuple(pos), tuple(ori)) for n, p, pos, ori in raw])
            frame = ue3_matrix_to_blender(camera_frame(ue3_frames[cam.tag.lower()][1], cam))
        obj.matrix_basis = frame @ CAMERA_FROM_ACTOR
        obj[STAGE_CAMERA_PROP] = cam.tag
        obj["me3_bone"] = hit[0]
        obj["me3_fov"] = cam.fov
        obj["me3_dof_enabled"] = cam.dof_enabled
        obj["me3_focus_radius"] = cam.focus_radius * UE3_TO_BLENDER_SCALE
        # The stored deltas, applied above (see StageCamera)
        if cam.height_delta or cam.pitch_delta or cam.yaw_delta:
            obj["me3_height_delta"] = cam.height_delta * UE3_TO_BLENDER_SCALE
            obj["me3_pitch_delta"] = cam.pitch_delta
            obj["me3_yaw_delta"] = cam.yaw_delta
        if cam.no_height_adjust:
            obj["me3_no_height_adjust"] = True
        collection.objects.link(obj)
        n_cams += 1
    n_marks = 0
    for bone_name, m in frames.values():
        if not is_mark_bone(bone_name):
            continue
        empty = bpy.data.objects.new(f"{base}_{bone_name}", None)
        empty.empty_display_type = "ARROWS"
        empty.empty_display_size = MARK_SIZE
        empty.parent = arm_obj
        empty.matrix_basis = m
        empty[STAGE_MARK_PROP] = bone_name
        collection.objects.link(empty)
        n_marks += 1
    return n_cams, n_marks, missing
