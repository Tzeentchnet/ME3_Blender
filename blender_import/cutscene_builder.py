"""Build a Matinee cutscene in Blender: cameras, actors and their light rigs.

Each camera the director cuts to becomes a Blender camera. Its transform is baked on every
scene frame from the boom's Camera_World sequences (the one "Root" bone is the camera's world
transform), or from the camera group's own Move track (matinee.resolve_move_camera), its lens
from the FOVAngle track, its depth of field from the director's BioEvtSysTrackDOF. The
director's cuts become timeline markers bound to those cameras, Blender's own camera switching,
so playback and renders follow the edit. Time 0 of the cutscene is `frame_start`; the scene frame rate is never changed.

Characters and skeletal props are built from their bound actors and play their keys on NLA
strips (build_cutscene_actors). Characters with a lighting track get their own key, fill and
rim lights, switched per lighting key (build_cutscene_lights).

Actors the cutscene only places are built too: skeletal ones (ships, characters that play
gestures) with the animated actors, static meshes, emitters and lens flares by
build_cutscene_effects. Move tracks become object keys, Visibility tracks stepped keys on the
objects' visibility, Toggle tracks a stepped on / off property on the emitter's empty. Actors
attached to a moved actor (its engine flames, a ship's doors) are parented to it. The level's
own copies of the actors the cutscene builds are hidden (hide_level_copies).
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

import bpy
import mathutils

from ..me3_io.animation import AnimSequenceData, parse_anim_set
from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.diagnostics import note_issue
from ..me3_io.level import (
    ActorInfo,
    LevelData,
    SkeletalMeshInstance,
    StaticMeshInstance,
    actor_index,
    attached_actors,
    compose_ue3_matrix,
    mul_ue3_row_matrices,
    parse_level,
)
from ..me3_io.appearance import appearance_instances, is_pawn_type, pawn_appearance
from ..me3_io.light_rig import KeyLights, LightRig, key_lights, parse_light_rig
from ..me3_io.matinee import (
    TIME_EPS,
    CameraRig,
    Cutscene,
    DofState,
    InterpGroup,
    actor_placement,
    anchor_matrix,
    dof_at,
    euler_to_rotator,
    find_squad_member,
    find_tagged_actor,
    group_toggle,
    group_visibility,
    light_color,
    locate_group_actor,
    map_tagged_actor,
    material_instance_of,
    resolve_move_camera,
    source_frame,
)
from ..me3_io.morph_face import (
    MorphFace,
    find_morph_face,
    morph_face_from_save,
    read_save_morph_head,
)
from ..me3_io.package import ME3Package
from ..me3_io.stage import StageCamera
from .anim_builder import _sample_positions, _sample_rotations, build_action_on_armature
from .coords import UE3_TO_BLENDER_SCALE, ue3_matrix_to_blender, ue3_quat_to_blender, ue3_vec_to_blender
from .level_builder import _apply_material_overrides, order_skeletal_instances
from .lightmap_builder import exclude_from_light
from .mesh_builder import PART_OF_PROP, EmptyMeshError, MeshBuilder
from .reuse import ME3_KEY

_CONSTANT = 0  # FCurve keyframe interpolation enum values for 'CONSTANT' and 'LINEAR'
_LINEAR = 1
SENSOR_WIDTH = 36.0  # mm; sensor fit is horizontal, like UE3's FOVAngle
CLIP_START = 0.1  # m (UE3's 10 cm near plane)
CLIP_END = 10000.0  # m: skyboxes and vistas sit kilometres out

# A UE3 camera actor looks down its +X with +Z up. After the Y-flip into Blender its local +Y
# points left, so the Blender camera (-Z forward, +Y up, +X right) sits in the actor's frame with
# columns x = -Y, y = +Z, z = -X.
CAMERA_FROM_ACTOR = mathutils.Matrix((
    (0.0, 0.0, -1.0, 0.0),
    (-1.0, 0.0, 0.0, 0.0),
    (0.0, 1.0, 0.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
))


def fov_to_lens(fov_deg: float, sensor_width: float = SENSOR_WIDTH) -> float:
    """Focal length (mm) giving horizontal field of view `fov_deg` on a `sensor_width` sensor."""
    fov = min(max(fov_deg, 1e-3), 179.0)
    return (sensor_width * 0.5) / math.tan(math.radians(fov) * 0.5)


# UE3 blurs depth of field on a quarter-size copy of the frame, so a kernel of k pixels is taken to
# span 4k full-size pixels of a 1280-pixel-wide view: full blur is k / 320 of the image width.
# An assumption, not checked against the game.
DOF_KERNEL_WIDTH = 320.0
DOF_NEAR_ANCHOR = 1000.0  # cm: see dof_fstop
FSTOP_MIN = 0.1  # Blender's soft minimum
FSTOP_MAX = 1000.0


def dof_lens_blur(state: DofState) -> float:
    """Far limit of the Blender lens blur that stands in for the game's `state`, as a fraction of
    the image width (0: no depth of field).

    The game blurs a pixel at depth d by min(saturate(|d - s| / R) ^ falloff, max near or far
    blur) x kernel, for focus s and in-focus radius R: it is capped on both sides. A lens has one
    aperture, and its blur at d is C x |d - s| / d: it tends to C far away and grows without
    limit near the camera. C is the smaller of
    * the game's far blur, met at d = s + max(R, s), so far blur stays within twice the game's;
    * the game's near maximum, met at d = min(s / 2, 10 m): from there out to the focus the lens
      is no blurrier than the game, which keeps wide shots focused far away from smearing the
      people in front.
    A side with no blur sets no limit. Close-ups lose the game's sharp band around the focus
    (the falloff), and the foreground nearer than the anchor blurs more than in the game.
    """
    k = state.kernel / DOF_KERNEL_WIDTH
    s = max(state.focus_distance, 10.0)  # cm; at least the near plane
    limits = []
    if state.far_blur > 0.0:
        r = max(state.inner_radius, s)
        limits.append(state.far_blur * k * (s + r) / r)
    if state.near_blur > 0.0:
        d = min(s * 0.5, DOF_NEAR_ANCHOR)
        limits.append(state.near_blur * k * d / (s - d))
    return max(min(limits), 0.0) if limits else 0.0


def dof_fstop(state: DofState, fov_deg: float, sensor_width: float = SENSOR_WIDTH) -> float:
    """The f-stop that gives a Blender camera with horizontal field of view `fov_deg` the lens
    blur of dof_lens_blur.

    The blur of a Blender lens, as a fraction of the image width, is
    sensor * |d - s| / (8 N d s tan^2(fov / 2)) for focus s and f-stop N (aperture radius
    lens / 2N, measured on the focus plane); its far limit C is sensor / (8 N s tan^2(fov / 2)).
    """
    c = dof_lens_blur(state)
    if c <= 0.0:
        return FSTOP_MAX
    s = max(state.focus_distance, 10.0)
    tan_h = math.tan(math.radians(min(max(fov_deg, 1e-3), 179.0)) * 0.5)
    # The sensor width goes from mm to cm, the unit of the distances
    n = (sensor_width * 0.1) / (8.0 * c * s * tan_h * tan_h)
    return min(max(n, FSTOP_MIN), FSTOP_MAX)


def cut_frame(time: float, fps: float, frame_start: int = 0) -> int:
    """First whole scene frame at or after `time` seconds (the frame the cut is live on).

    A cut within TIME_EPS after a frame lands on that frame: key times are float32."""
    return frame_start + int(math.ceil((time - TIME_EPS) * fps))


@dataclass
class CutsceneImportStats:
    cameras: int = 0
    markers: int = 0
    frames: int = 0
    move_cameras: int = 0  # of `cameras`, keyed with their own InterpTrackMove
    skipped_cameras: List[str] = field(default_factory=list)  # "<group>: why it can't be placed"
    gameplay_cuts: int = 0  # cuts back to the player's view, which end the cinematic view
    missing_sequences: List[str] = field(default_factory=list)
    collection: Optional[bpy.types.Collection] = None
    camera_objects: List[bpy.types.Object] = field(default_factory=list)
    dof_keys: int = 0  # keys of the depth-of-field track the cameras follow
    dof_tracks_left_out: int = 0  # other groups' depth-of-field tracks
    stage_cameras: int = 0  # of `cameras`, a conversation stage's (StageShots)
    missing_stage_cameras: List[str] = field(default_factory=list)  # tags the stage has no camera for


@dataclass
class StageShots:
    """A conversation line's view (see me3_io.conversation.view_cuts) and the stage cameras it
    cuts to: tag (lower-cased) -> (the camera object's Blender world matrix, the stage's camera).
    `objects` keeps the stage cameras built, by tag, so lines played back to back share them."""

    cuts: list
    cameras: Dict[str, Tuple[mathutils.Matrix, StageCamera]]
    stage_name: str = ""
    objects: Dict[str, bpy.types.Object] = field(default_factory=dict)


def stage_dof(state: Optional[DofState], cam: StageCamera) -> Optional[DofState]:
    """A conversation line's depth of field on a stage camera. Lines key the blur but mostly leave
    the focus distance at 0, which reads as the stage camera's own focus (its tDOFData; none: no
    depth of field), and an in-focus radius of 0 as the camera's."""
    if state is None or state.focus_distance > 0.0:
        return state
    if cam.focus_distance <= 0.0:
        return None
    radius = state.inner_radius if state.inner_radius > 0.0 else cam.focus_radius
    return DofState(cam.focus_distance, radius, state.near_blur, state.far_blur, state.kernel)


@dataclass
class LoadedSequence:
    seq: AnimSequenceData
    anim_set: str
    use_translation_bones: List[str]


def _load_sequences(
    pkg: ME3Package, resolver: Optional[AssetResolver], group: InterpGroup, names: Sequence[str]
) -> Dict[str, LoadedSequence]:
    """Decode the named sequences from the group's AnimSets; the first AnimSet that has a name wins."""
    want = set(names)
    out: Dict[str, LoadedSequence] = {}
    for uid in group.anim_sets:
        if not want - set(out):
            break
        res = resolver.resolve_object(pkg, uid) if resolver is not None else ((pkg, pkg.get_export(uid)) if uid > 0 else None)
        if res is None or res[1] is None:
            continue
        a_pkg, a_exp = res
        try:
            aset = parse_anim_set(a_pkg, a_exp, resolver=resolver, only=want - set(out))
        except Exception as ex:
            note_issue(resolver, "AnimSet", f"{a_pkg.name}.{a_exp.object_name}", ex)
            continue
        for seq in aset.sequences:
            out.setdefault(seq.sequence_name or seq.name, LoadedSequence(seq, aset.name, list(aset.use_translation_bones)))
    return out


def _root_track(seq: AnimSequenceData):
    for tr in seq.tracks:
        if tr.bone_name.lower() == "root":
            return tr
    return seq.tracks[0] if seq.tracks else None


def sample_camera_rig(
    rig: CameraRig,
    sequences: Dict[str, AnimSequenceData],
    times: Sequence[float],
) -> Tuple[List[mathutils.Vector], List[mathutils.Quaternion], List[float], List[str]]:
    """World location (m), rotation and FOV of `rig` at each time, in Blender space.

    The boom's bone is a Maya-style camera: it looks down its local -Z with -Y up in UE3 space.
    The Y-flip into Blender turns that into -Z forward, +Y up: a Blender camera's own frame, so
    the converted rotation needs no extra correction. Returns the names of missing sequences too.
    """
    track = rig.anim_group.anim_track if rig.anim_group is not None else None
    if track is None:
        raise ValueError(f"camera {rig.name} has no AnimControl track")

    def seq_len(name: str) -> Optional[float]:
        s = sequences.get(name)
        return float(s.length) if s is not None else None

    locs: List[mathutils.Vector] = []
    rots: List[mathutils.Quaternion] = []
    fovs: List[float] = []
    missing: List[str] = []
    prev_loc = mathutils.Vector((0.0, 0.0, 0.0))
    prev_rot = mathutils.Quaternion()
    for t in times:
        fovs.append(rig.fov_at(t))
        hit = track.anim_at(t, seq_len)
        seq = sequences.get(hit[0].seq_name) if hit else None
        root = _root_track(seq) if seq is not None else None
        if hit is None or root is None:
            if hit is not None and hit[0].seq_name not in missing:
                missing.append(hit[0].seq_name)
            locs.append(prev_loc.copy())
            rots.append(prev_rot.copy())
            continue
        key, pos = hit
        src = source_frame(pos, float(seq.length), int(seq.num_frames), key.looping)
        p = _sample_positions(root.pos_keys, [src])[0] if root.pos_keys else (0.0, 0.0, 0.0)
        q = _sample_rotations(root.rot_keys, [src])[0] if root.rot_keys else (0.0, 0.0, 0.0, 1.0)
        loc = ue3_vec_to_blender(p)
        rot = ue3_quat_to_blender(q)
        if rot.dot(prev_rot) < 0.0:
            rot = -rot
        locs.append(loc)
        rots.append(rot)
        prev_loc, prev_rot = loc, rot
    return locs, rots, fovs, missing


def sample_move_camera(cam, times: Sequence[float]) -> Tuple[List[mathutils.Vector], List[mathutils.Quaternion], List[float]]:
    """World location (m), rotation and FOV of a matinee.MoveCamera at each time, in Blender space."""
    locs: List[mathutils.Vector] = []
    rots: List[mathutils.Quaternion] = []
    fovs: List[float] = []
    prev = mathutils.Quaternion()
    for t in times:
        loc, rot, _ = (ue3_matrix_to_blender(cam.matrix_at(t)) @ CAMERA_FROM_ACTOR).decompose()
        if rot.dot(prev) < 0.0:
            rot = -rot
        prev = rot
        locs.append(loc)
        rots.append(rot)
        fovs.append(cam.fov_at(t))
    return locs, rots, fovs


def _bake(
    id_block,
    id_type: str,
    name: str,
    frames: Sequence[float],
    channels: Dict[Tuple[str, int], Sequence[float]],
    interpolation: int = _LINEAR,
):
    """Key `channels` ((data path, index) -> value per frame) on `id_block`: in a new layered Action
    named `name`, or in the Action the block already has (its transform keys, then its visibility)."""
    anim = id_block.animation_data
    action = anim.action if anim is not None else None
    slot = anim.action_slot if action is not None else None
    if action is None or slot is None or not len(action.layers) or not len(action.layers[0].strips):
        action = bpy.data.actions.new(name=name)
        slot = action.slots.new(id_type, id_block.name)
        strip = action.layers.new("Base").strips.new(type="KEYFRAME")
    else:
        strip = action.layers[0].strips[0]
    bag = strip.channelbag(slot, ensure=True)
    n = len(frames)
    for (path, index), values in channels.items():
        fc = bag.fcurves.new(data_path=path, index=index)
        fc.keyframe_points.add(n)
        co: List[float] = []
        for f, v in zip(frames, values):
            co.append(float(f))
            co.append(float(v))
        fc.keyframe_points.foreach_set("co", co)
        fc.keyframe_points.foreach_set("interpolation", [interpolation] * n)
        fc.update()
    if id_block.animation_data is None:
        id_block.animation_data_create()
    id_block.animation_data.action = action
    id_block.animation_data.action_slot = slot
    return action


def _key_dof(cam: bpy.types.Camera, frames: Sequence[float], states: Sequence[Optional[DofState]], fovs: Sequence[float]) -> None:
    """Key the camera's depth of field on every frame: focus distance and f-stop, and use_dof
    stepped (off where the cutscene has no blur). Added to the camera's lens Action."""
    on = [st is not None and st.on for st in states]
    focus = [max(st.focus_distance, 10.0) * UE3_TO_BLENDER_SCALE if st is not None else 10.0 for st in states]
    fstop = [dof_fstop(st, f) if st is not None else FSTOP_MAX for st, f in zip(states, fovs)]
    cam.dof.use_dof = on[0]
    cam.dof.focus_distance = focus[0]
    cam.dof.aperture_fstop = fstop[0]
    _bake(cam, "CAMERA", "", frames, {("dof.focus_distance", 0): focus, ("dof.aperture_fstop", 0): fstop})
    _bake(cam, "CAMERA", "", frames, {("dof.use_dof", 0): [float(v) for v in on]}, interpolation=_CONSTANT)


def build_cutscene_cameras(
    pkg: ME3Package,
    cs: Cutscene,
    resolver: Optional[AssetResolver] = None,
    *,
    scene: Optional[bpy.types.Scene] = None,
    frame_start: int = 0,
    fit_scene_range: bool = True,
    add_markers: bool = True,
    depth_of_field: bool = True,
    stage: Optional[StageShots] = None,
) -> CutsceneImportStats:
    """Create `cs`'s cameras in a new collection named after the cutscene and bind the cuts to markers.

    With `depth_of_field`, every camera follows the cutscene's BioEvtSysTrackDOF (see dof_fstop):
    the director's keys apply to whichever camera is live.

    A conversation line passes its `stage`: the stage cameras it cuts to are built too (fixed, on
    their bones, with their field of view and near plane; stage_dof for the focus), and the
    markers follow its view cuts instead of the director's. A depth-of-field key without a focus
    distance leaves the line's own cameras unfocused."""
    scene = scene or bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    n_frames = int(math.ceil(cs.length * fps - 1e-4)) + 1
    frames = [frame_start + k for k in range(n_frames)]
    times = [k / fps for k in range(n_frames)]

    stats = CutsceneImportStats(frames=n_frames)
    dof_states: List[Optional[DofState]] = []
    if depth_of_field:
        dof_tracks = cs.dof_tracks()
        if dof_tracks:
            stats.dof_keys = len(dof_tracks[0].dof_keys)
            stats.dof_tracks_left_out = len(dof_tracks) - 1
            dof_states = [dof_at(dof_tracks[0].dof_keys, t) for t in times]
    col = bpy.data.collections.new(cs.name)
    scene.collection.children.link(col)
    col["me3_cutscene"] = cs.name
    col["me3_package"] = pkg.name
    col["me3_length"] = float(cs.length)
    col["me3_frame_start"] = int(frame_start)
    stats.collection = col

    cam_objs: Dict[str, bpy.types.Object] = {}
    for rig in cs.camera_rigs():
        if rig.kind == "player":  # the game's own camera: see Cutscene.is_gameplay_cut
            continue
        if rig.kind == "move":
            mcam, why = resolve_move_camera(pkg, cs, rig)
            if mcam is None:
                stats.skipped_cameras.append(f"{rig.name}: {why}")
                continue
            locs, rots, fovs = sample_move_camera(mcam, times)
            tags = {"me3_move_frame": mcam.track.move_frame}
            if mcam.base_name:
                tags["me3_relative_to"] = mcam.base_name
            if mcam.look_at is not None:
                tags["me3_look_at"] = mcam.track.look_at_group
            elif mcam.look_at_missing:
                note_issue(resolver, "cutscene camera", f"{cs.name}.{rig.name}",
                           KeyError(f"look-at group {mcam.look_at_missing} not placed; using the keyed rotation"))
            stats.move_cameras += 1
        else:
            track = rig.anim_group.anim_track
            names = list(dict.fromkeys(k.seq_name for k in track.anim_keys))
            seqs = {n: ls.seq for n, ls in _load_sequences(pkg, resolver, rig.anim_group, names).items()}
            locs, rots, fovs, missing = sample_camera_rig(rig, seqs, times)
            for m in missing:
                stats.missing_sequences.append(f"{rig.anim_group.name}.{m}")
                note_issue(resolver, "cutscene camera", f"{cs.name}.{rig.name}", KeyError(f"sequence {m} not found"))
            tags = {"me3_boom_group": rig.anim_group.name}

        cam = bpy.data.cameras.new(rig.name)
        cam.sensor_fit = "HORIZONTAL"
        cam.sensor_width = SENSOR_WIDTH
        cam.clip_start = CLIP_START
        cam.clip_end = CLIP_END
        cam.lens = fov_to_lens(fovs[0])
        obj = bpy.data.objects.new(rig.name, cam)
        obj.rotation_mode = "QUATERNION"
        obj.location = locs[0]
        obj.rotation_quaternion = rots[0]
        obj["me3_group"] = rig.camera_group.name
        for k, v in tags.items():
            obj[k] = v
        col.objects.link(obj)

        _bake(obj, "OBJECT", f"{cs.name}.{rig.name}", frames, {
            **{("location", i): [v[i] for v in locs] for i in range(3)},
            **{("rotation_quaternion", i): [q[i] for q in rots] for i in range(4)},
        })
        _bake(cam, "CAMERA", f"{cs.name}.{rig.name}.Lens", frames, {("lens", 0): [fov_to_lens(f) for f in fovs]})
        if dof_states:
            states = dof_states if stage is None else [st if st is None or st.focus_distance > 0.0 else None for st in dof_states]
            _key_dof(cam, frames, states, fovs)
        cam_objs[rig.camera_group.name.lower()] = obj
        stats.camera_objects.append(obj)
        stats.cameras += 1

    if stage is not None:
        _build_stage_cameras(cs, stage, col, frames, times, dof_states, resolver, stats)

    if add_markers:
        by_frame: Dict[int, Tuple[str, bpy.types.Object]] = {}
        if stage is not None:
            for vc in stage.cuts:
                obj = stage.objects.get(vc.stage_camera.lower()) if vc.stage_camera else cam_objs.get(vc.group.lower())
                if obj is not None:
                    by_frame[cut_frame(vc.time, fps, frame_start)] = (vc.stage_camera or vc.group, obj)
        for cut in (cs.cuts if stage is None else ()):
            if cs.is_gameplay_cut(cut):
                stats.gameplay_cuts += 1
            obj = cam_objs.get(cut.target_group.lower())
            if obj is not None:
                by_frame[cut_frame(cut.time, fps, frame_start)] = (cut.target_group, obj)
        for f in sorted(by_frame):
            label, obj = by_frame[f]
            m = scene.timeline_markers.new(f"{cs.name}.{label}", frame=f)
            m.camera = obj
            stats.markers += 1
        if by_frame:
            scene.camera = by_frame[min(by_frame)][1]
    elif stats.camera_objects:
        scene.camera = stats.camera_objects[0]

    if fit_scene_range:
        scene.frame_start = frame_start
        scene.frame_end = frame_start + n_frames - 1
    return stats


def _build_stage_cameras(
    cs: Cutscene,
    stage: StageShots,
    col: bpy.types.Collection,
    frames: Sequence[int],
    times: Sequence[float],
    dof_states: Sequence[Optional[DofState]],
    resolver: Optional[AssetResolver],
    stats: CutsceneImportStats,
) -> None:
    """The stage cameras `stage.cuts` shows, built once each into `stage.objects` (the first line
    that uses one keys its depth of field)."""
    for tag in dict.fromkeys(vc.stage_camera for vc in stage.cuts if vc.stage_camera):
        key = tag.lower()
        if key in stage.objects:
            continue
        hit = stage.cameras.get(key)
        if hit is None:
            stats.missing_stage_cameras.append(tag)
            note_issue(resolver, "stage camera", f"{cs.name}.{tag}", LookupError(f"stage {stage.stage_name} has no camera {tag}"))
            continue
        matrix, scam = hit
        name = f"{stage.stage_name}_{scam.tag}" if stage.stage_name else scam.tag
        cam = bpy.data.cameras.new(name)
        cam.sensor_fit = "HORIZONTAL"
        cam.sensor_width = SENSOR_WIDTH
        cam.lens = fov_to_lens(scam.fov)
        cam.clip_start = max(0.01, scam.near_plane * UE3_TO_BLENDER_SCALE)
        cam.clip_end = CLIP_END
        cam.dof.use_dof = False
        if scam.focus_distance > 0.0:
            cam.dof.focus_distance = scam.focus_distance * UE3_TO_BLENDER_SCALE
        obj = bpy.data.objects.new(name, cam)
        obj.matrix_world = matrix
        obj["me3_stage_camera"] = scam.tag
        obj["me3_fov"] = scam.fov
        obj["me3_dof_enabled"] = scam.dof_enabled
        if stage.stage_name:
            obj["me3_stage"] = stage.stage_name
        col.objects.link(obj)
        if dof_states:
            _key_dof(cam, frames, [stage_dof(st, scam) for st in dof_states], [scam.fov] * len(frames))
        stage.objects[key] = obj
        stats.camera_objects.append(obj)
        stats.cameras += 1
        stats.stage_cameras += 1


# ---------------------------------------------------------------------------
# Actors: characters and props
# ---------------------------------------------------------------------------

# The player is filled in at runtime (SeqVar_Player). Stand-in: the casual outfit, then the
# default Shepard's own head (and hair): unique heads, not morphs. A custom Shepard (a save's
# morph head) wears the character creator's base head instead, named by PLAYER_BASE_FACES'
# m_oBaseHead, with the morph applied and the morph's hair. A mesh name may list alternatives
# (a|b), the first one the package has wins.
PLAYER_STAND_INS = {
    "HMM": (("BIOG_HMM_ARM_CTH_R", "HMM_ARM_CTHa_MDL"), ("BIOG_HMM_HED_PROMorph", "HMM_HED_PROSheppard_MDL")),
    "HMF": (
        ("BIOG_HMF_ARM_CTH_R", "HMF_ARM_CTHa_MDL"),
        # The first two games spell her head with two p's, as his is in all three
        ("BIOG_HMF_HED_PROMorph_R", "HMF_HED_PROShepard_MDL|HMF_HED_PROSheppard_MDL"),
        ("BIOG_HMF_HIR_PRO", "HMF_HIR_PROShepard_MDL"),
    ),
}
# A pawn's body component sits this far below the actor (half its collision cylinder): the
# stand-in's, which has no component of its own (UE3 row-major matrix)
PAWN_MESH_OFFSET = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, -88.0, 1.0)
PLAYER_BASE_FACES = {
    "HMM": ("BIOG_MORPH_FACE", "Player_Base_Male"),
    "HMF": ("BIOG_MORPH_FACE", "Player_Base_Female"),
}


def _is_player_group(group: InterpGroup) -> bool:
    return (group.binding.player or group.find_actor.lower() == "player") and not group.binding.actors


def _player_group_kind(group: InterpGroup) -> str:
    """"HMM" / "HMF": the Shepard a player group is for, by its link (the second game's PM / PF)
    or its name (HMM_PC_ / HMF_PC_); "" when neither says."""
    if group.binding.player_kind:
        return group.binding.player_kind
    upper = group.name.upper()
    return "HMF" if upper.startswith("HMF") else "HMM" if upper.startswith("HMM") else ""


@dataclass
class CutsceneActorStats:
    characters: List[str] = field(default_factory=list)  # group names
    props: List[str] = field(default_factory=list)
    stand_ins: List[str] = field(default_factory=list)  # player groups built from PLAYER_STAND_INS
    player_faces: Dict[str, str] = field(default_factory=dict)  # stand-in group -> its face's source
    alternates: List[str] = field(default_factory=list)  # groups whose actor another group already drives
    skipped: List[str] = field(default_factory=list)  # left out by the options
    missing: List[str] = field(default_factory=list)  # bound actor not found or not skeletal
    runtime: List[str] = field(default_factory=list)  # found by a Tag no package of the map has: spawned by the game
    squad: List[str] = field(default_factory=list)  # squad mates stood in by their henchman package's pawn
    posed: List[str] = field(default_factory=list)  # of `characters`: placed but not animated (reference pose)
    strips: int = 0
    level_copies_hidden: int = 0
    armatures: Dict[str, bpy.types.Object] = field(default_factory=dict)  # group name -> armature
    # (package, actor uindex) -> BuiltActor, for build_cutscene_effects to attach things to
    built: Dict[Tuple[str, int], "BuiltActor"] = field(default_factory=dict)


def _display_name(group: InterpGroup) -> str:
    return group.name.rstrip("_") or group.name


def _is_character_class(actor_class: str) -> bool:
    low = actor_class.lower()
    return "stunt" in low or "pawn" in low


def _snap_frame(time: float, fps: float, frame_start: int) -> float:
    """Scene frame of `time`, snapped to the whole frame when within TIME_EPS (float32 key times)."""
    f = time * fps
    r = round(f)
    return frame_start + (float(r) if abs(f - r) <= TIME_EPS * fps else f)


def _stepped(*curves) -> bool:
    """True when every curve only steps (constant segments or a single point)."""
    for c in curves:
        if c is None or len(c.points) <= 1:
            continue
        if any(p.mode != "CIM_Constant" for p in c.points[:-1]):
            return False
    return True


def _key_actor_transform(
    obj: bpy.types.Object,
    group: InterpGroup,
    base,
    component_local: Optional[Sequence[float]],
    length: float,
    fps: float,
    frame_start: int,
    action_name: str,
    anchor: Optional[Sequence[float]] = None,
) -> None:
    """Key the object with its actor's transform over the cutscene.

    UE3: component world = component local x actor, and the actor is placed by the group's
    InterpTrackMove (IMF_World: the keys are world space; IMF_RelativeToInitial: on top of
    where the actor starts; IMF_AnchorObject: on top of `anchor`, the cutscene's Anchor actor)
    and scaled by DrawScale x DrawScale3D, which DrawScale / DrawScale3D property tracks
    override. Bones move in component space on top (God carries the placement). An anchored
    track without its anchor leaves the actor where the level puts it.
    Stepped tracks get CONSTANT keys at their key times; anything smoother is baked per frame.
    """
    loc0, rot0, ds0, ds3_0 = base
    move = group.move_track
    if move is not None and move.move_frame == "IMF_AnchorObject" and anchor is None:
        move = None
    sc3 = group.vector_prop("DrawScale3D")
    sc = group.float_prop("DrawScale")
    initial = compose_ue3_matrix(loc0, rot0, 1.0, (1.0, 1.0, 1.0))

    def actor_matrix(t: float):
        ds3 = tuple(sc3.vector_curve.eval(t, ds3_0)) if sc3 is not None else ds3_0
        ds = float(sc.float_curve.eval(t, ds0)) if sc is not None else ds0
        if move is not None and (move.pos_curve or move.euler_curve):
            pos = move.pos_curve.eval(t, (0.0, 0.0, 0.0)) if move.pos_curve else (0.0, 0.0, 0.0)
            eul = move.euler_curve.eval(t, (0.0, 0.0, 0.0)) if move.euler_curve else (0.0, 0.0, 0.0)
            m = compose_ue3_matrix(tuple(pos), euler_to_rotator(tuple(eul)), ds, ds3)
            if move.move_frame == "IMF_RelativeToInitial":
                m = mul_ue3_row_matrices(m, initial)
            elif move.move_frame == "IMF_AnchorObject":
                m = mul_ue3_row_matrices(m, anchor)
        else:
            m = compose_ue3_matrix(loc0, rot0, ds, ds3)
        if component_local is not None:
            m = mul_ue3_row_matrices(component_local, m)
        return ue3_matrix_to_blender(m)

    curves = [c for c in (
        move.pos_curve if move else None, move.euler_curve if move else None,
        sc3.vector_curve if sc3 else None, sc.float_curve if sc else None,
    ) if c]
    if _stepped(*curves):
        times = sorted({0.0, *(p.time for c in curves for p in c.points if 0.0 < p.time <= length)})
        frames = [_snap_frame(t, fps, frame_start) for t in times]
        interp = _CONSTANT
    else:
        n = int(math.ceil(length * fps - 1e-4)) + 1
        times = [k / fps for k in range(n)]
        frames = [frame_start + k for k in range(n)]
        interp = _LINEAR

    locs, rots, scales = [], [], []
    prev = None
    for t in times:
        loc, rot, scale = actor_matrix(t).decompose()
        if prev is not None and rot.dot(prev) < 0.0:
            rot = -rot
        prev = rot
        locs.append(loc)
        rots.append(rot)
        scales.append(scale)
    obj.rotation_mode = "QUATERNION"
    obj.location, obj.rotation_quaternion, obj.scale = locs[0], rots[0], scales[0]
    if len(times) == 1:
        return
    _bake(obj, "OBJECT", action_name, frames, {
        **{("location", i): [v[i] for v in locs] for i in range(3)},
        **{("rotation_quaternion", i): [q[i] for q in rots] for i in range(4)},
        **{("scale", i): [v[i] for v in scales] for i in range(3)},
    }, interp)


def _play_keys_on_nla(
    arm_obj: bpy.types.Object,
    group: InterpGroup,
    sequences: Dict[str, LoadedSequence],
    track_name: str,
    fps: float,
    frame_start: int,
    action_cache: Dict[Tuple[str, str, str], bpy.types.Action],
) -> Tuple[int, List[str]]:
    """One NLA strip per AnimControl key, from its start time to the next key's.

    Strips hold their last frame until the next one (Hold Forward; the first strip also holds
    its first frame before it starts), as a non-looping Matinee key does. Play rate becomes the
    strip scale, start/end offsets the strip's action range, bLooping repeats, bReverse reverses.
    Each sequence is built once per armature, at the scene frame rate with RateScale ignored
    (Matinee sets the position itself). Returns (strips made, missing sequence names).
    """
    keys = group.anim_track.anim_keys
    missing: List[str] = []
    if arm_obj.animation_data is None:
        arm_obj.animation_data_create()
    track = arm_obj.animation_data.nla_tracks.new()
    track.name = track_name
    made = 0
    last_end = -1e9
    for i, key in enumerate(keys):
        ls = sequences.get(key.seq_name)
        if ls is None:
            if key.seq_name not in missing:
                missing.append(key.seq_name)
            continue
        start = _snap_frame(key.start_time, fps, frame_start)
        nxt = _snap_frame(keys[i + 1].start_time, fps, frame_start) if i + 1 < len(keys) else None
        if (nxt is not None and nxt <= start + 1e-3) or start < last_end - 1e-3:
            continue
        ck = (arm_obj.name, ls.anim_set, key.seq_name)
        action = action_cache.get(ck)
        if action is None:
            action = build_action_on_armature(
                ls.seq, arm_obj, use_translation_bones=ls.use_translation_bones,
                anim_set_name=ls.anim_set, apply_rate_scale=False, frame_start=0,
            )
            action_cache[ck] = action
        a_start, a_end = action.frame_range
        lo = min(max(a_start + key.start_offset * fps, a_start), a_end)
        hi = max(min(a_end - key.end_offset * fps, a_end), lo + 1e-3)
        # strips.new takes a whole frame: the one below `start` can still be inside the previous
        # strip, which ends between frames when keys are a fraction of a frame apart (the child
        # scene's door). Make it past that end, then move it back to `start` below.
        # The comparison is strict: a strip's end is float32, so the previous one may end a hair
        # past a whole frame (940.0009 at 24 fps), and strips.new refuses any overlap.
        made_at = int(math.floor(start))
        if made_at < last_end:
            made_at = int(math.ceil(last_end))
        strip = track.strips.new(f"{_display_name(group)}.{key.seq_name}", made_at, action)
        if len(action.slots) and strip.action_slot is None:
            strip.action_slot = action.slots[0]
        strip.action_frame_start, strip.action_frame_end = lo, hi
        rate = key.play_rate if key.play_rate > 1e-6 else 1.0
        strip.scale = 1.0 / rate
        strip.use_reverse = key.reverse
        if key.looping and nxt is not None:
            strip.repeat = max(1.0, (nxt - start) * rate / max(hi - lo, 1e-3))
        if abs(strip.frame_start - start) > 1e-4:
            strip.frame_start_ui = start
        if nxt is not None and strip.frame_end > nxt:
            # Cut where the next key starts (the action range shrinks, the scale stays)
            strip.action_frame_end = lo + (nxt - start) * rate / max(strip.repeat, 1.0)
        strip.extrapolation = "HOLD" if made == 0 else "HOLD_FORWARD"
        last_end = strip.frame_end
        made += 1
    arm_obj.animation_data.action = None
    return made, missing


def _face_kwargs(face: Optional[MorphFace], m_pkg: ME3Package, m_exp) -> dict:
    """build_skeletal_mesh arguments for a stand-in part: the face on its base head, its material
    parameters on its hair, nothing on the body."""
    if face is None:
        return {}
    key = m_pkg.canonical_object_key(m_exp.uindex)
    if face.base_head is not None and face.base_head[0].canonical_object_key(face.base_head[1].uindex) == key:
        return {"morph": face}
    if face.hair_mesh is not None and face.hair_mesh[0].canonical_object_key(face.hair_mesh[1].uindex) == key:
        return {"material_overrides": face.overrides} if face.overrides else {}
    return {}


def save_player_faces(path: str, resolver: AssetResolver, mesh_builder: MeshBuilder) -> Dict[str, MorphFace]:
    """The player's face from a save, keyed by head kind ("HMM" / "HMF"; for build_cutscene_actors'
    player_faces). The kind is the base face (PLAYER_BASE_FACES) whose head the save's LOD 0 fits.
    Empty, with the reason in the issue log, when the save has no morph head that fits."""
    name = os.path.basename(path)
    try:
        with open(path, "rb") as f:
            data = f.read()
        head = read_save_morph_head(data)
    except Exception as ex:
        note_issue(resolver, "save morph head", name, ex)
        return {}
    if head is None:
        note_issue(resolver, "save morph head", name, ValueError("no morph head found (a default-face Shepard has none)"))
        return {}
    bases = []
    for kind, (p_name, f_name) in PLAYER_BASE_FACES.items():
        ref = find_morph_face(resolver, p_name, f_name)
        base = mesh_builder.morph_face(ref) if ref is not None else None
        if base is not None and base.base_head is not None and base.lod_vertices:
            bases.append((kind, base.base_head, len(base.lod_vertices[0])))
        else:
            note_issue(resolver, "save morph head", f"{p_name}.{f_name}", FileNotFoundError("base face not found"))
    kind, face = morph_face_from_save(head, resolver, bases, name)
    if kind is None:
        note_issue(resolver, "save morph head", name, ValueError(f"no player head has {len(head.lod_vertices[0])} vertices"))
        return {}
    return {kind: face}


def _build_parts(
    mesh_builder: MeshBuilder,
    parts: Sequence[Tuple[ME3Package, object, object]],
    collection: bpy.types.Collection,
    name: str,
    mat_builder,
    face: Optional[MorphFace] = None,
    split_parts: bool = False,
) -> Optional[bpy.types.Object]:
    """Build (mesh package, mesh export, SkeletalMeshInstance or None) parts; the first is the body and
    the rest go onto its armature. Returns the armature.

    A part with an instance gets the instance's morph head (its actor's) and armour pieces; the
    stand-in's parts (no instance) get `face`. `split_parts`: each mesh as one object per bone."""
    arm = None
    for i, (m_pkg, m_exp, inst) in enumerate(parts):
        if i == 0:
            part_name = name
        elif inst is not None:
            part_name = f"{name}_{inst.name.rsplit('_', 1)[-1]}"  # SFXStuntActor_8622_HeadSMC -> <name>_HeadSMC
        else:
            part_name = f"{name}_{m_exp.object_name}"
        if inst is not None:
            extra = mesh_builder.morph_kwargs(m_pkg, m_exp, inst.morph_head, any(inst.material_overrides) and not inst.morph_materials)
        else:
            extra = _face_kwargs(face, m_pkg, m_exp)
        try:
            a, mesh_obj, _sk = mesh_builder.build_skeletal_mesh(
                m_pkg, m_exp, collection=collection, name_override=part_name, target_armature=arm, share_data=False,
                split_parts=split_parts, **extra,
            )
        except EmptyMeshError:
            continue
        if arm is None:
            arm = a
        if inst is not None:
            params = None
            if inst.morph_materials:
                morph = extra.get("morph")
                params = extra.get("material_overrides") or (morph.overrides if morph is not None else None)
            made = [o for o in a.children if o.get(PART_OF_PROP) == part_name] if split_parts else []
            for obj in made or [mesh_obj]:
                _apply_material_overrides(obj, inst.material_overrides, mat_builder, params)
            mesh_builder.attach_pieces(a, m_pkg, m_exp, inst.pieces, collection)
    return arm


def is_squad_package(name: str) -> bool:
    """A squad mate's package: a henchman level (BioH_Liara_00) or, in the first game, the one
    defining its pawn type (BIOG_Asari_Hench_C)."""
    low = name.lower()
    return low.startswith("bioh_") or (low.startswith("biog_") and low.endswith("_hench_c"))


@dataclass
class BuiltActor:
    """An actor the cutscene built: its root object, where the level saved it (Blender world
    matrix; what attached actors are relative to) and whether the cutscene moves it."""

    obj: bpy.types.Object
    saved: mathutils.Matrix
    moves: bool = False
    objects: List[bpy.types.Object] = field(default_factory=list)


class ActorFinder:
    """Finds the level actors a cutscene drives, and their meshes.

    A group's actor is bound in the cutscene's own package, or found by its Tag there or in
    another package of the map (`search_map`: the game looks through every loaded level).
    Levels are parsed once each, hidden actors and characters included.
    """

    def __init__(
        self,
        pkg: ME3Package,
        resolver: Optional[AssetResolver],
        search_map: bool = True,
        *,
        map_names: Optional[List[str]] = None,
        bindings: Optional[Dict[str, Tuple[ME3Package, int]]] = None,
        squad: bool = True,
    ) -> None:
        """`map_names`: the packages to look for tagged actors in, in order (default: the map of
        `pkg`). `bindings`: actors given by name (lower-cased), which a group whose Tag is that
        name drives: a conversation's Owner and Node1 ... from its start action."""
        self.pkg = pkg
        self.resolver = resolver
        self.search_map = search_map
        self.bindings = dict(bindings or {})
        self._levels: Dict[str, LevelData] = {}
        self._located: Dict[int, Optional[Tuple[ME3Package, int]]] = {}
        self._map_names: Optional[List[str]] = list(map_names) if map_names is not None else None
        self._scene_actors: Optional[Dict[str, List[bpy.types.Object]]] = None
        # Stand in squad mates (hench_*) with the pawn of their henchman package
        self.squad = squad
        self._squad: Dict[str, Optional[Tuple[ME3Package, int]]] = {}

    def map_names(self) -> List[str]:
        """The packages tagged actors are looked for in, in order ([] without map search)."""
        if not self.search_map or self.resolver is None:
            return []
        if self._map_names is None:
            self._map_names = self.resolver.map_packages(self.pkg.name)
        return self._map_names

    def find_tagged(self, tags: Sequence[str]) -> Optional[Tuple[ME3Package, int]]:
        """The first actor of the map (map_names) tagged with one of `tags`, or None. The tags of
        a package are read once per resolver (matinee.map_tagged_actor), not once per lookup."""
        names = [n for n in self.map_names() if n.lower() != self.pkg.name.lower()]
        return map_tagged_actor(self.resolver, names, tags) if names else None

    def locate(self, group: InterpGroup) -> Optional[Tuple[ME3Package, int]]:
        """(package, actor export uindex) of the group's actor, or None (the player, or an actor the
        game spawns at runtime)."""
        if group.uindex not in self._located:
            hit = self.bindings.get(group.tag.lower()) if group.tag and not group.binding.actors else None
            if hit is not None:
                self._located[group.uindex] = hit
                return hit
            try:
                hit = None
                if group.binding.from_outputs and group.find_actor and group.find_actor.lower() != "player":
                    # What a sequence writes into the variable may be another branch's (a
                    # placeholder TargetPoint, the stunt actor when the squad mate is away): the
                    # actor the group names by tag (hench_ashley) goes first
                    uid = find_tagged_actor(self.pkg, group.find_actor)
                    hit = (self.pkg, uid) if uid else (self.find_tagged([group.find_actor]) or self.squad_member([group.find_actor]))
                    if hit is not None:
                        self._located[group.uindex] = hit
                        return hit
                hit = locate_group_actor(self.pkg, group)
                tags = ([group.find_actor] if group.find_actor else []) + group.binding.tags
                if hit is None and tags and not group.binding.player and group.find_actor.lower() != "player":
                    hit = self.find_tagged(tags)
                if hit is None and not group.binding.player:
                    hit = self.squad_member([group.find_actor, *group.binding.tags])
            except Exception as ex:
                note_issue(self.resolver, "cutscene actor", f"{self.pkg.name}.{group.name}", ex)
            self._located[group.uindex] = hit
        return self._located[group.uindex]

    def squad_member(self, tags: Sequence[str]) -> Optional[Tuple[ME3Package, int]]:
        """A squad mate stand-in for the first of `tags` that names one (hench_liara): the pawn
        placed in its henchman package (find_squad_member), or None."""
        if not self.squad:
            return None
        for tag in tags:
            if tag and tag.lower() not in self._squad:
                self._squad[tag.lower()] = find_squad_member(self.resolver, tag)
            hit = self._squad.get(tag.lower()) if tag else None
            if hit is not None:
                return hit
        return None

    def locate_all(self, group: InterpGroup) -> List[Tuple[ME3Package, int]]:
        """Every actor the group drives: a group's variable link can bind several (a flicker group
        keys a light and the glow around it). Bound actors of the cutscene's package, else the
        one locate finds."""
        bound = [(self.pkg, uid) for uid in group.binding.actors if uid > 0 and self.pkg.get_export(uid) is not None]
        if len(bound) > 1:
            return bound
        hit = self.locate(group)
        return [hit] if hit is not None else []

    def level(self, a_pkg: ME3Package) -> LevelData:
        key = a_pkg.name.lower()
        if key not in self._levels:
            self._levels[key] = parse_level(a_pkg, self.resolver, include_hidden=True, ignore_characters=False)
        return self._levels[key]

    def info(self, a_pkg: ME3Package, uid: int) -> Optional[ActorInfo]:
        return actor_index(a_pkg).get(uid)

    def skeletal(self, a_pkg: ME3Package, uid: int) -> List[SkeletalMeshInstance]:
        """The actor's skeletal mesh components, the body before the parts attached to it. For the
        first game's squad mates (find_squad_member gives their pawn type, not an actor), the parts
        their appearance gives."""
        exp = a_pkg.get_export(uid) if uid > 0 else None
        if exp is not None and is_pawn_type(exp.class_name):
            app = pawn_appearance(self.resolver, a_pkg, exp)
            for name in app.missing:
                note_issue(self.resolver, "squad mate appearance", f"{app.name}: {name}", FileNotFoundError("not found"))
            return appearance_instances(app, uid, exp.object_name)
        return order_skeletal_instances([i for i in self.level(a_pkg).skeletal_instances if i.actor_uid == uid])

    def static(self, a_pkg: ME3Package, uid: int) -> List[StaticMeshInstance]:
        return [i for i in self.level(a_pkg).static_instances if i.actor_uid == uid]

    def hide_level_copies(self, scene: bpy.types.Scene, a_pkg: ME3Package, actor_names: Set[str], cutscene: str) -> int:
        """Hide the objects a level import made for these actors (LevelImport's me3_actor names): the
        cutscene builds its own, moved and animated, and the level's would stand in the way.
        Returns how many objects were hidden."""
        if self._scene_actors is None:
            self._scene_actors = {}
            for obj in scene.objects:
                actor = obj.get("me3_actor")
                if isinstance(actor, str) and "me3_group" not in obj:
                    self._scene_actors.setdefault(actor, []).append(obj)
        low = a_pkg.name.lower()
        hidden = 0
        for name in actor_names:
            for obj in self._scene_actors.get(name, ()):
                package = obj.get("me3_package")
                if isinstance(package, str):
                    if package.lower() != low:
                        continue
                # Files from before the level import recorded the package: go by the collection
                elif not any(c.name.lower().startswith(low) for c in obj.users_collection):
                    continue
                for o in (obj, *obj.children_recursive):
                    if not o.hide_render or not o.hide_viewport:
                        o.hide_viewport = o.hide_render = True
                        o["me3_hidden_by_cutscene"] = cutscene
                        hidden += 1
        return hidden


def _key_shown(
    objs: Sequence[bpy.types.Object],
    states: Sequence[Tuple[float, bool]],
    fps: float,
    frame_start: int,
    action_name: str,
    extra: Optional[Dict[str, Sequence[float]]] = None,
) -> None:
    """Key the objects' visibility (viewport and render) from (time, shown) states, stepped, on the
    frame each state is live on. `extra`: custom properties keyed alongside, one value per state."""
    by_frame: Dict[int, int] = {}
    for i, (t, _shown) in enumerate(states):
        by_frame[max(frame_start, cut_frame(t, fps, frame_start))] = i
    frames = sorted(by_frame)
    picks = [by_frame[f] for f in frames]
    hidden = [0.0 if states[i][1] else 1.0 for i in picks]
    for obj in objs:
        obj.hide_viewport = obj.hide_render = bool(hidden[0])
        channels: Dict[Tuple[str, int], Sequence[float]] = {("hide_viewport", 0): hidden, ("hide_render", 0): hidden}
        for prop, values in (extra or {}).items():
            obj[prop] = float(values[picks[0]])
            channels[(f'["{prop}"]', 0)] = [float(values[i]) for i in picks]
        if len(frames) > 1:
            _bake(obj, "OBJECT", action_name, frames, channels, _CONSTANT)


def build_cutscene_actors(
    pkg: ME3Package,
    cs: Cutscene,
    resolver: AssetResolver,
    mesh_builder: MeshBuilder,
    *,
    collection: bpy.types.Collection,
    scene: Optional[bpy.types.Scene] = None,
    frame_start: int = 0,
    characters: bool = True,
    props: bool = True,
    player: str = "MALE",
    placed: bool = True,
    hide_level_copies: bool = True,
    finder: Optional[ActorFinder] = None,
    player_faces: Optional[Dict[str, MorphFace]] = None,
    groups: Optional[Sequence[Tuple[InterpGroup, bool]]] = None,
    placed_by_feet: bool = False,
    gesturing: bool = False,
) -> CutsceneActorStats:
    """Build the skeletal actors `cs` drives and play their Matinee keys.

    Each group with AnimControl keys and an actor gets the actor's skeletal meshes (body first,
    head, hair and headgear on its armature) in a `<cutscene>_Actors` collection, its keys as NLA
    strips, and its Move / DrawScale3D tracks as keys on the armature object. A head whose actor
    has a morph head gets its vertices, face bones and hair. `player` ("MALE", "FEMALE" or
    "NONE") picks which player group gets a stand-in (see PLAYER_STAND_INS): the casual outfit
    with the default Shepard's head, or the face `player_faces` gives for its head kind ("HMM" /
    "HMF"; a save's, see save_player_faces) on the character creator's base head.

    With `placed`, the skeletal actors the cutscene only moves, shows or hides are built too
    (Cutscene.placed_groups): ships, and characters that play gestures the game picks at runtime,
    which stand in their reference pose. A Visibility track keys the visibility of the actor's
    objects. With `hide_level_copies`, objects a level import already made for the same actors
    are hidden. Static meshes and emitters are build_cutscene_effects' job.

    With `gesturing`, the characters whose own gesture tracks are all the cutscene gives them
    (Cutscene.gesture_groups) are built too: where the level puts them, or the player where its
    Move track does. Their gestures are gesture_builder's job; until it plays them they stand in
    their reference pose.

    `groups` ((group, animated) pairs) builds those groups instead of the cutscene's: a
    conversation's performers, the player among them, standing on the stage's marks; with
    `placed_by_feet` their Move keys place their feet (a mark), not the actor.
    """
    scene = scene or bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    stats = CutsceneActorStats()
    col = bpy.data.collections.new(f"{cs.name}_Actors")
    collection.children.link(col)
    finder = finder or ActorFinder(pkg, resolver)
    try:
        anchor = anchor_matrix(pkg, cs)[0]
    except Exception as ex:
        note_issue(resolver, "cutscene anchor", cs.name, ex)
        anchor = None

    want_player = player.upper()
    driven: Dict[Tuple[str, int], str] = {}
    action_cache: Dict[Tuple[str, str, str], bpy.types.Action] = {}
    mat_builder = mesh_builder.mat_builder
    if groups is None:
        groups = [(g, True) for g in cs.actor_groups()]
        if placed:
            groups += [(g, False) for g in cs.placed_groups()]
        if gesturing:
            groups += [(g, False) for g in cs.gesture_groups()]
    # Which Shepard each player group is for: its link says (PM / PF) or its name does (HMM_PC_ /
    # HMF_PC_). A cutscene whose player groups name one Shepard only plays them on either (the
    # variable holds the player, whoever it is), so they take the Shepard asked for.
    player_kinds = {g.uindex: _player_group_kind(g) for g, _ in groups if _is_player_group(g)}
    either = len({k for k in player_kinds.values() if k}) < 2
    for group, animated in groups:
        name = _display_name(group)
        comp_local = None
        base = ((0.0, 0.0, 0.0), (0, 0, 0), 1.0, (1.0, 1.0, 1.0))
        stand_in = False
        face: Optional[MorphFace] = None
        key: Optional[Tuple[str, int]] = None
        saved = mathutils.Matrix.Identity(4)
        level_names: Set[str] = set()
        a_pkg = pkg
        hidden_in_level = False
        if _is_player_group(group):
            kind = player_kinds.get(group.uindex, "")
            if not kind or (either and not group.binding.player_kind):
                kind = "HMF" if want_player == "FEMALE" else "HMM"
            if not characters or want_player == "NONE" or (want_player == "FEMALE") != (kind == "HMF"):
                stats.skipped.append(group.name)
                continue
            face = (player_faces or {}).get(kind)
            if face is not None and face.base_head is None:
                face = None
            parts = []
            for i, (p_name, m_name) in enumerate(PLAYER_STAND_INS[kind]):
                if i > 0 and face is not None:
                    break  # the face's base head and hair below
                p_pkg = resolver.get_package(p_name)
                meshes = {e.object_name: e for e in p_pkg.find_exports_by_class("SkeletalMesh")} if p_pkg else {}
                m_exp = next((meshes[n] for n in m_name.split("|") if n in meshes), None)
                if m_exp is None:
                    note_issue(resolver, "cutscene stand-in", f"{p_name}.{m_name}", FileNotFoundError("not found"))
                    continue
                parts.append((p_pkg, m_exp, None))
            if face is not None and parts:
                parts.append((*face.base_head, None))
                if face.hair_mesh is not None:
                    parts.append((*face.hair_mesh, None))
            if not parts:
                stats.missing.append(group.name)
                continue
            is_char = True
            stand_in = True
            if not animated and not placed_by_feet and group.keyed_move_track is not None:
                comp_local = PAWN_MESH_OFFSET  # placed by the actor, as a gesturing character above
        else:
            located = finder.locate(group)
            if located is None:
                if animated:
                    (stats.missing if group.binding.actors else stats.runtime).append(group.name)
                continue
            a_pkg, uid = located
            try:
                insts = finder.skeletal(a_pkg, uid)
            except Exception as ex:
                note_issue(resolver, "cutscene actor", f"{cs.name}.{group.name}", ex)
                insts = []
            if not insts:
                if animated:
                    stats.missing.append(group.name)
                continue  # a static mesh or an emitter: build_cutscene_effects
            key = (a_pkg.name.lower(), uid)
            if key in driven:
                stats.alternates.append(f"{group.name} (same actor as {driven[key]})")
                continue
            is_char = any(_is_character_class(i.actor_class) for i in insts)
            if (is_char and not characters) or (not is_char and not props):
                stats.skipped.append(group.name)
                continue
            driven[key] = group.name
            parts = [(i.mesh_pkg, i.mesh_export, i) for i in insts]
            # A character's body hangs half its collision cylinder (88 units) below the actor. The
            # sequences of AnimControl keys carry the actor's placement in their root and cancel
            # it, so the God bone's placement (or the Move track's) stands as it is (feet on the
            # trial-room floors to within 2 cm). A character the Move track places without
            # AnimControl keys (one that only gestures, as squad mates do in conversations) keeps
            # the offset: the track places the actor, 88 units up. Props, characters left where
            # the level puts them, and performers placed by their feet keep theirs as fits.
            moved = group.keyed_move_track is not None
            if is_char and (animated or (moved and placed_by_feet)):
                comp_local = None
            else:
                comp_local = insts[0].component_local
            saved = ue3_matrix_to_blender(insts[0].local_to_world)
            level_names = {i.name for i in insts}
            info = finder.info(a_pkg, uid)
            hidden_in_level = bool(info.hidden) if info is not None else False
            try:
                base = actor_placement(a_pkg, uid)
            except Exception as ex:
                note_issue(resolver, "cutscene actor", f"{cs.name}.{group.name}", ex)

        try:
            arm = _build_parts(mesh_builder, parts, col, name, mat_builder, face if stand_in else None)
        except Exception as ex:
            note_issue(resolver, "cutscene actor", f"{cs.name}.{group.name}", ex)
            stats.missing.append(group.name)
            continue
        if arm is None:
            stats.missing.append(group.name)
            continue
        arm["me3_group"] = group.name
        if stand_in:
            arm["me3_stand_in"] = True
            arm["me3_player_face"] = face.source if face is not None else "default"
            stats.player_faces[group.name] = face.source if face is not None else "the default Shepard's head"
        if key is not None:
            arm["me3_level_actor"] = f"{a_pkg.name}.{finder.info(a_pkg, key[1]).name}" if finder.info(a_pkg, key[1]) else a_pkg.name
            if is_squad_package(a_pkg.name):
                arm["me3_squad_member"] = a_pkg.name
                stats.squad.append(group.name)

        try:
            if animated:
                names = list(dict.fromkeys(k.seq_name for k in group.anim_track.anim_keys))
                seqs = _load_sequences(pkg, resolver, group, names)
                made, missing = _play_keys_on_nla(arm, group, seqs, cs.name, fps, frame_start, action_cache)
                stats.strips += made
                for m in missing:
                    note_issue(resolver, "cutscene animation", f"{cs.name}.{group.name}", KeyError(f"sequence {m} not found"))
            elif is_char:
                arm["me3_reference_pose"] = True
            _key_actor_transform(arm, group, base, comp_local, cs.length, fps, frame_start, f"{cs.name}.{name}.Transform", anchor)
            shown = group_visibility(group, hidden_in_level)
            if shown is not None:
                _key_shown([arm, *_mesh_children(arm)], shown, fps, frame_start, f"{cs.name}.{name}.Transform")
        except Exception as ex:
            note_issue(resolver, "cutscene animation", f"{cs.name}.{group.name}", ex)

        if key is not None:
            stats.built[key] = BuiltActor(arm, saved, animated or group.keyed_move_track is not None, [arm, *_mesh_children(arm)])
            if hide_level_copies:
                stats.level_copies_hidden += finder.hide_level_copies(scene, a_pkg, level_names, cs.name)
        stats.armatures[group.name] = arm
        (stats.stand_ins if stand_in else stats.characters if is_char else stats.props).append(group.name)
        if is_char and not animated:
            stats.posed.append(group.name)
    return stats


# ---------------------------------------------------------------------------
# Effects: static meshes, emitters and lens flares the cutscene places, shows and switches
# ---------------------------------------------------------------------------

# A Toggle track's "trigger" fires a one-shot burst whose length is the particle system's own,
# which isn't read: the empty shows as on for this long.
TRIGGER_PULSE = 0.5  # s
EMITTER_ON_PROP = "me3_emitter_on"


@dataclass
class CutsceneEffectStats:
    meshes: List[str] = field(default_factory=list)  # groups that got their actor's static meshes
    emitters: List[str] = field(default_factory=list)  # groups that got an empty for a particle system
    flares: List[str] = field(default_factory=list)  # ... for a lens flare
    attached: int = 0  # actors attached to a moved actor, built and parented to it
    toggled: int = 0  # groups whose Toggle track was keyed
    shown: int = 0  # groups whose Visibility track was keyed
    runtime: List[str] = field(default_factory=list)  # "<group> (<tag>)": no package of the map has the actor
    unbound: List[str] = field(default_factory=list)  # the cutscene is given the actor at runtime
    other: Dict[str, int] = field(default_factory=dict)  # actor class -> groups with nothing to build
    level_copies_hidden: int = 0
    collection: Optional[bpy.types.Collection] = None
    objects: Dict[str, bpy.types.Object] = field(default_factory=dict)  # group name -> its (first) object


def _effect_kind(info: Optional[ActorInfo]) -> str:
    """"emitter", "flare" or "" for an actor that isn't an effect."""
    if info is None:
        return ""
    low = info.class_name.lower()
    if "lensflare" in low:
        return "flare"
    if "emitter" in low:
        return "emitter"
    return ""


def _new_effect_empty(info: ActorInfo, kind: str, name: str, col: bpy.types.Collection) -> bpy.types.Object:
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_type = "CIRCLE" if kind == "flare" else "SPHERE"
    obj.empty_display_size = 0.25
    obj["me3_effect"] = info.effect
    obj["me3_effect_class"] = info.class_name
    obj[EMITTER_ON_PROP] = 1.0 if info.auto_activate else 0.0
    col.objects.link(obj)
    return obj


def _new_static_objects(
    mesh_builder: MeshBuilder, statics: Sequence[StaticMeshInstance], name: str, col: bpy.types.Collection
) -> List[Tuple[bpy.types.Object, StaticMeshInstance]]:
    out = []
    for i, inst in enumerate(statics):
        mesh = mesh_builder.get_or_create_static_mesh(inst.mesh_pkg, inst.mesh_export)
        obj = bpy.data.objects.new(name if i == 0 else f"{name}.{inst.mesh_export.object_name}", mesh)
        col.objects.link(obj)
        _apply_material_overrides(obj, inst.material_overrides, mesh_builder.mat_builder)
        out.append((obj, inst))
    return out


def _attach(child: bpy.types.Object, base: bpy.types.Object, base_saved: mathutils.Matrix, bone: str = "") -> None:
    """Parent `child` to `base` (to `bone` on an armature) so it keeps the place the level saved
    relative to it: the child's own transform stays its saved world transform."""
    child.parent = base
    parent_space = base_saved
    if bone and base.type == "ARMATURE" and bone in base.data.bones:
        b = base.data.bones[bone]
        child.parent_type = "BONE"
        child.parent_bone = bone
        # A bone's children hang off its tail
        parent_space = base_saved @ b.matrix_local @ mathutils.Matrix.Translation((0.0, b.length, 0.0))
    child.matrix_parent_inverse = parent_space.inverted_safe()


def build_cutscene_effects(
    pkg: ME3Package,
    cs: Cutscene,
    resolver: Optional[AssetResolver],
    mesh_builder: MeshBuilder,
    *,
    collection: bpy.types.Collection,
    scene: Optional[bpy.types.Scene] = None,
    frame_start: int = 0,
    meshes: bool = True,
    emitters: bool = True,
    hide_level_copies: bool = True,
    finder: Optional[ActorFinder] = None,
    built: Optional[Dict[Tuple[str, int], BuiltActor]] = None,
) -> CutsceneEffectStats:
    """Build what `cs` places, shows and switches besides its skeletal actors (Cutscene.placed_groups).

    `meshes`: an actor with static mesh components (InterpActor: rockets, doors, vehicles) gets its
    meshes as objects. `emitters`: an Emitter or LensFlareSource becomes an empty named after the
    group, with the ParticleSystem / LensFlare it plays in `me3_effect`. All go into a
    `<cutscene>_Effects` collection and get:

    * the Move track (and DrawScale tracks) as object keys;
    * the Visibility track as stepped keys on the objects' viewport and render visibility;
    * for empties, the Toggle track as stepped keys on the `me3_emitter_on` property (1 on, 0
      off; a one-shot "trigger" shows as on for TRIGGER_PULSE seconds), which also drives the
      empty's own visibility.

    Then every static mesh, emitter and lens flare attached to an actor the cutscene moves or
    animates (`built`: build_cutscene_actors' result, plus the ones made here) is built and
    parented to it, on its bone if it names one: the Normandy's engine flames, a ship's doors.
    """
    scene = scene or bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    stats = CutsceneEffectStats()
    col = bpy.data.collections.new(f"{cs.name}_Effects")
    collection.children.link(col)
    stats.collection = col
    finder = finder or ActorFinder(pkg, resolver)
    built = dict(built or {})
    try:
        anchor = anchor_matrix(pkg, cs)[0]
    except Exception as ex:
        note_issue(resolver, "cutscene anchor", cs.name, ex)
        anchor = None

    def hide_copies(a_pkg: ME3Package, names: Set[str]) -> None:
        if hide_level_copies and names:
            stats.level_copies_hidden += finder.hide_level_copies(scene, a_pkg, names, cs.name)

    for group in cs.placed_groups():
        located = finder.locate(group)
        if located is None:
            (stats.runtime if group.tag else stats.unbound).append(f"{group.name} ({group.tag})" if group.tag else group.name)
            continue
        a_pkg, uid = located
        key = (a_pkg.name.lower(), uid)
        if key in built:
            continue  # a skeletal actor (build_cutscene_actors), or driven by an earlier group
        info = finder.info(a_pkg, uid)
        if info is None:
            # Not an actor of a level: a prefab's own cutscene binds the prefab's archetype actors,
            # and the game swaps in each instance's
            stats.unbound.append(group.name)
            continue
        name = _display_name(group)
        action_name = f"{cs.name}.{name}.Transform"
        try:
            if finder.skeletal(a_pkg, uid):
                continue  # left out by build_cutscene_actors' options
            statics = finder.static(a_pkg, uid)
            base = actor_placement(a_pkg, uid)
        except Exception as ex:
            note_issue(resolver, "cutscene effect", f"{cs.name}.{group.name}", ex)
            continue
        kind = _effect_kind(info)
        moves = group.keyed_move_track is not None
        objs: List[bpy.types.Object] = []
        try:
            if statics:
                if not meshes:
                    continue
                pairs = _new_static_objects(mesh_builder, statics, name, col)
                for obj, inst in pairs:
                    _key_actor_transform(obj, group, base, inst.component_local, cs.length, fps, frame_start, action_name, anchor)
                    objs.append(obj)
                saved = ue3_matrix_to_blender(statics[0].local_to_world)
                hide_copies(a_pkg, {i.name for i in statics})
                stats.meshes.append(group.name)
            elif kind:
                if not emitters:
                    continue
                obj = _new_effect_empty(info, kind, name, col)
                _key_actor_transform(obj, group, base, None, cs.length, fps, frame_start, action_name, anchor)
                objs.append(obj)
                saved = ue3_matrix_to_blender(info.matrix)
                (stats.flares if kind == "flare" else stats.emitters).append(group.name)
            else:
                stats.other[info.class_name] = stats.other.get(info.class_name, 0) + 1
                continue

            for obj in objs:
                obj["me3_group"] = group.name
                obj["me3_level_actor"] = f"{a_pkg.name}.{info.name}"
            shown = group_visibility(group, info.hidden)
            on = group_toggle(group, info.auto_activate, TRIGGER_PULSE) if kind else None
            if on is not None:
                # One list of states for both: the empty shows while its actor is shown and switched on
                times = sorted({t for t, _ in on} | {t for t, _ in (shown or [])})

                def at(states, t: float, default: bool) -> bool:
                    value = default
                    for st, sv in states:
                        if st <= t + TIME_EPS:
                            value = sv
                    return value

                on_at = [at(on, t, on[0][1]) for t in times]
                both = [(t, o and at(shown, t, True)) if shown else (t, o) for t, o in zip(times, on_at)]
                _key_shown(objs, both, fps, frame_start, action_name, {EMITTER_ON_PROP: [1.0 if o else 0.0 for o in on_at]})
                stats.toggled += 1
            elif shown is not None:
                _key_shown(objs, shown, fps, frame_start, action_name)
            elif kind and not info.auto_activate:
                for obj in objs:
                    obj.hide_viewport = True  # an emitter that nothing switches on
            if shown is not None:
                stats.shown += 1
        except Exception as ex:
            note_issue(resolver, "cutscene effect", f"{cs.name}.{group.name}", ex)
            continue
        built[key] = BuiltActor(objs[0], saved, moves, objs)
        stats.objects[group.name] = objs[0]

    # Actors attached to the ones the cutscene moves follow them
    for (pkg_key, uid), root in list(built.items()):
        if not root.moves:
            continue
        a_pkg = resolver.get_package(pkg_key) if resolver is not None else None
        a_pkg = a_pkg if a_pkg is not None else (pkg if pkg.name.lower() == pkg_key else None)
        if a_pkg is None:
            continue
        try:
            children = attached_actors(a_pkg, uid)
        except Exception as ex:
            note_issue(resolver, "cutscene attachments", f"{a_pkg.name} actor {uid}", ex)
            continue
        for child in children:
            ckey = (pkg_key, child.uindex)
            parent = built.get((pkg_key, child.base))
            if parent is None:
                continue  # its base wasn't built (a skeletal actor attached to another)
            have = built.get(ckey)
            if have is not None:
                if not have.moves and have.obj.parent is None:
                    for obj in have.objects:
                        _attach(obj, parent.obj, parent.saved, child.base_bone)
                    stats.attached += 1
                continue
            kind = _effect_kind(child)
            try:
                statics = finder.static(a_pkg, child.uindex)
                if statics and meshes:
                    objs = []
                    for obj, inst in _new_static_objects(mesh_builder, statics, child.name, col):
                        obj.matrix_world = ue3_matrix_to_blender(inst.local_to_world)
                        objs.append(obj)
                    saved = ue3_matrix_to_blender(statics[0].local_to_world)
                    hide_copies(a_pkg, {i.name for i in statics})
                elif kind and emitters and not statics:
                    obj = _new_effect_empty(child, kind, child.name, col)
                    saved = ue3_matrix_to_blender(child.matrix)
                    obj.matrix_world = saved
                    obj.hide_viewport = not child.auto_activate
                    objs = [obj]
                else:
                    continue
            except Exception as ex:
                note_issue(resolver, "cutscene attachments", f"{a_pkg.name}.{child.name}", ex)
                continue
            for obj in objs:
                obj["me3_level_actor"] = f"{a_pkg.name}.{child.name}"
                obj["me3_attached_to"] = parent.obj.name
                if child.hidden:
                    obj.hide_viewport = obj.hide_render = True  # hidden in the level: something shows it at runtime
                _attach(obj, parent.obj, parent.saved, child.base_bone)
            built[ckey] = BuiltActor(objs[0], saved, False, objs)
            stats.attached += 1
    return stats


# ---------------------------------------------------------------------------
# Light rigs
# ---------------------------------------------------------------------------

# Sun lamps light from any distance; this is only where the lamp objects sit, so the rig can be
# seen and picked next to its character.
LIGHT_DISTANCE = 1.5  # m
LIGHT_ROLES = ("Key", "Fill", "Rim")


@dataclass
class CutsceneLightStats:
    rigs: List[str] = field(default_factory=list)  # groups that got lights
    lights: int = 0
    keys: int = 0
    skipped: List[str] = field(default_factory=list)  # lighting track, but the actor wasn't built
    missing_rigs: List[str] = field(default_factory=list)  # LightRig objects that could not be read
    level_keys: int = 0  # keys that light from the level (not cinematic, or no rig): rim light only
    camera_rims: int = 0  # camera-relative rim lights, placed from the key light instead
    level_lights_excluded: int = 0
    collection: Optional[bpy.types.Collection] = None
    light_objects: List[bpy.types.Object] = field(default_factory=list)


def sun_strength(color: Sequence[float]) -> Tuple[float, Tuple[float, float, float]]:
    """(strength, colour) of a Blender sun for a UE3 light colour that carries its brightness.

    UE3 shades with albedo * colour, Blender with albedo / pi * strength, as for level lights."""
    peak = max(color[0], color[1], color[2], 0.0)
    if peak <= 1e-9:
        return 0.0, (1.0, 1.0, 1.0)
    return peak * math.pi, (max(color[0], 0.0) / peak, max(color[1], 0.0) / peak, max(color[2], 0.0) / peak)


def light_direction_to_blender(d: Sequence[float]) -> mathutils.Vector:
    """A UE3 direction towards a light, in Blender space (Y flipped)."""
    return mathutils.Vector((d[0], -d[1], d[2])).normalized()


def lighting_key_time(key, cuts) -> float:
    """When a lighting key takes effect: its own time, or the next camera cut for bUseForNextCamera."""
    if key.use_for_next_camera:
        later = [c.time for c in cuts if c.time >= key.time - TIME_EPS]
        if later:
            return min(later)
    return key.time


def _mesh_children(obj: bpy.types.Object) -> List[bpy.types.Object]:
    out = []
    for child in obj.children_recursive:
        if child.type == "MESH":
            out.append(child)
    return out


def _load_rig(pkg: ME3Package, resolver: Optional[AssetResolver], uid: int, cache: Dict[int, Optional[LightRig]]) -> Optional[LightRig]:
    if uid == 0:
        return None
    if uid not in cache:
        rig = None
        try:
            res = resolver.resolve_object(pkg, uid) if resolver is not None else ((pkg, pkg.get_export(uid)) if uid > 0 else None)
            if res is not None and res[1] is not None and res[1].class_name == "SFXLightRig":
                rig = parse_light_rig(res[0], res[1])
        except Exception as ex:
            note_issue(resolver, "light rig", f"{pkg.name}.{pkg.resolve_object_name(uid)}", ex)
        cache[uid] = rig
    return cache[uid]


def _exclude_from_level_lights(scene: bpy.types.Scene, meshes: Sequence[bpy.types.Object], name: str, own) -> int:
    """Level lights already in the scene stop lighting `meshes`: a cinematic rig takes the place of the
    level's light on its character. Lights the level import linked get the meshes added to their
    exclusion collection; the others share a new one. Returns how many lights changed."""
    shared: Optional[bpy.types.Collection] = None
    done = set()
    changed = 0
    for lobj in scene.objects:
        if lobj.type != "LIGHT" or "me3_lighting_channels" not in lobj or lobj.as_pointer() in own:
            continue
        col = lobj.light_linking.receiver_collection
        if col is None:
            if shared is None:
                shared = bpy.data.collections.new(f"{name}_RigLit")
                shared["me3_light_rig"] = name
                done.add(shared.as_pointer())
                for m in meshes:
                    shared.objects.link(m)
                for child in shared.collection_objects:
                    child.light_linking.link_state = "EXCLUDE"
            exclude_from_light(lobj, shared)
        elif col.as_pointer() not in done:
            done.add(col.as_pointer())
            have = {o.as_pointer() for o in col.objects}
            added = {m.as_pointer() for m in meshes if m.as_pointer() not in have}
            for m in meshes:
                if m.as_pointer() in added:
                    col.objects.link(m)
            # collection_objects runs in the same order as objects and has no object pointer of its own
            for obj, child in zip(col.objects, col.collection_objects):
                if obj.as_pointer() in added:
                    child.light_linking.link_state = "EXCLUDE"
        changed += 1
    return changed


def build_cutscene_lights(
    pkg: ME3Package,
    cs: Cutscene,
    resolver: Optional[AssetResolver],
    armatures: Dict[str, bpy.types.Object],
    *,
    collection: bpy.types.Collection,
    scene: Optional[bpy.types.Scene] = None,
    frame_start: int = 0,
    exclude_level_lights: bool = True,
) -> CutsceneLightStats:
    """Build the light rigs of `cs`: a key, a fill and a rim light for each lit character.

    `armatures` maps group names to the armatures build_cutscene_actors made. Each group with a
    lighting track gets an empty that follows the character (the keys' TargetBoneName) and three
    sun lamps under it, light-linked so they light and are shadowed by that character alone, as a
    UE3 light environment is. Direction, colour and strength step at each lighting key (CONSTANT
    keys on the frame the key is live on). The lights are world space: a rig's orientation is a
    yaw about the vertical axis. Only the key light casts a shadow.

    A cinematic rig replaces the level's light on its character, so with `exclude_level_lights`
    the level lights already in the scene (the level imported first) stop lighting the characters
    whose keys all use a rig.
    """
    scene = scene or bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    stats = CutsceneLightStats()
    col = bpy.data.collections.new(f"{cs.name}_LightRigs")
    collection.children.link(col)
    stats.collection = col
    cuts = cs.cuts
    rig_cache: Dict[int, Optional[LightRig]] = {}
    rig_lit: List[bpy.types.Object] = []

    for group in cs.groups:
        track = group.lighting_track
        if track is None:
            continue
        arm = armatures.get(group.name)
        if arm is None:
            stats.skipped.append(group.name)
            continue
        name = _display_name(group)
        meshes = _mesh_children(arm)

        # One state per frame a key goes live on; before the first key the lights are off
        states: Dict[int, Optional[KeyLights]] = {}
        rig_names: List[str] = []
        all_from_rig = True
        shadows = False
        for key in track.lighting_keys:
            rig = _load_rig(pkg, resolver, key.rig, rig_cache)
            if key.rig and rig is None:
                label = pkg.resolve_object_name(key.rig)
                if label not in stats.missing_rigs:
                    stats.missing_rigs.append(label)
            if rig is None or not key.cinematic:
                stats.level_keys += 1
                all_from_rig = False
            elif rig.name not in rig_names:
                rig_names.append(rig.name)
            if key.rim_control == "RLCT_Camera":
                stats.camera_rims += 1
            shadows = shadows or key.cast_shadows
            frame = max(frame_start, cut_frame(lighting_key_time(key, cuts), fps, frame_start))
            states[frame] = key_lights(key, rig)
            stats.keys += 1
        if not states:
            continue
        if min(states) > frame_start:
            states[frame_start] = None
        frames = sorted(states)

        root = bpy.data.objects.new(f"{name}.LightRig", None)
        root.empty_display_type = "SPHERE"
        root.empty_display_size = 0.1
        root["me3_group"] = group.name
        root["me3_light_rigs"] = ", ".join(rig_names)
        col.objects.link(root)
        follow = root.constraints.new("COPY_LOCATION")
        follow.target = arm
        # Most keys name no bone (the game then centres on the actor's bounds). The actor itself
        # stays at the origin in a baked cutscene, so follow the chest
        wanted = [k.target_bone for k in track.lighting_keys] + ["Chest2", "Chest", "Pelvis", "God"]
        bone = next((b for b in wanted if b in arm.data.bones), "")
        if bone:
            follow.subtarget = bone

        lit = bpy.data.collections.new(f"{cs.name}.{name}_Lit")
        lit["me3_light_rig"] = group.name
        for m in meshes:
            lit.objects.link(m)

        for role in LIGHT_ROLES:
            energies: List[float] = []
            colors: List[Tuple[float, float, float]] = []
            dirs: List[mathutils.Vector] = []
            direction = mathutils.Vector((0.0, 0.0, 1.0))
            color = (1.0, 1.0, 1.0)
            # A light that is off keeps the aim and colour it will have when it comes on
            first = next((getattr(st, f"{role.lower()}_dir") for f in frames if (st := states[f]) is not None
                          and getattr(st, f"{role.lower()}_dir") is not None), None)
            if first is not None:
                direction = light_direction_to_blender(first)
            for f in frames:
                st = states[f]
                d = getattr(st, f"{role.lower()}_dir") if st is not None else None
                energy = 0.0
                if d is not None:
                    direction = light_direction_to_blender(d)
                    energy, color = sun_strength(getattr(st, f"{role.lower()}_color"))
                energies.append(energy)
                colors.append(color)
                dirs.append(direction)
            if not any(e > 0.0 for e in energies):
                continue
            rots = [d.to_track_quat("Z", "Y") for d in dirs]

            ldata = bpy.data.lights.new(f"{name}.{role}", "SUN")
            ldata.energy = energies[0]
            ldata.color = colors[0]
            ldata.use_shadow = role == "Key" and shadows
            ldata["me3_light"] = role.lower()
            lobj = bpy.data.objects.new(f"{name}.{role}", ldata)
            lobj.parent = root
            lobj.rotation_mode = "QUATERNION"
            lobj.location = dirs[0] * LIGHT_DISTANCE
            lobj.rotation_quaternion = rots[0]
            lobj["me3_light"] = role.lower()
            lobj["me3_group"] = group.name
            col.objects.link(lobj)
            # Light environments light one character and are never blocked by the level
            lobj.light_linking.receiver_collection = lit
            lobj.light_linking.blocker_collection = lit
            if len(frames) > 1:
                _bake(lobj, "OBJECT", f"{cs.name}.{name}.{role}", frames, {
                    **{("location", i): [d[i] * LIGHT_DISTANCE for d in dirs] for i in range(3)},
                    **{("rotation_quaternion", i): [q[i] for q in rots] for i in range(4)},
                }, _CONSTANT)
                _bake(ldata, "LIGHT", f"{cs.name}.{name}.{role}.Light", frames, {
                    ("energy", 0): energies,
                    **{("color", i): [c[i] for c in colors] for i in range(3)},
                }, _CONSTANT)
            stats.light_objects.append(lobj)
            stats.lights += 1

        stats.rigs.append(group.name)
        if all_from_rig:
            rig_lit.extend(meshes)

    if exclude_level_lights and rig_lit:
        own = {o.as_pointer() for o in stats.light_objects}
        stats.level_lights_excluded = _exclude_from_level_lights(scene, rig_lit, cs.name, own)
    if not col.objects:  # no group with a lighting track was built (a ship, a prop)
        bpy.data.collections.remove(col)
        stats.collection = None
    return stats


# ---------------------------------------------------------------------------
# Keyed materials and level lights
# ---------------------------------------------------------------------------


@dataclass
class CutsceneKeyedStats:
    params: List[str] = field(default_factory=list)  # "<group>.<parameter>" keyed on at least one material
    materials: int = 0  # Blender materials keyed (base and light-map variants)
    unwired: List[str] = field(default_factory=list)  # "<material>.<parameter>": the graph doesn't use it
    missing_materials: List[str] = field(default_factory=list)  # "<group> (<instance>)": no material of the scene uses it
    lights: List[str] = field(default_factory=list)  # groups whose level light was keyed
    light_objects: int = 0
    missing_lights: List[str] = field(default_factory=list)  # "<group> (<actor>)": the scene has no such light
    runtime: List[str] = field(default_factory=list)  # "<group> (<tag>)": no package of the map has the actor
    unbound: List[str] = field(default_factory=list)  # the cutscene is given the actor at runtime
    other: Dict[str, int] = field(default_factory=dict)  # "<actor class> <track>" -> tracks not keyed


def _curve_keys(curve, length: float, fps: float, frame_start: int, value_at) -> Tuple[List[float], List, int]:
    """(frames, values, interpolation) that reproduce an InterpCurve on the timeline.

    Stepped curves get CONSTANT keys and linear ones LINEAR keys at their own key times (both exact);
    anything smoother is sampled on every scene frame of the cutscene. `value_at(t)` gives the
    value to key at time t."""
    pts = curve.points
    if all(p.mode == "CIM_Constant" for p in pts[:-1]) or all(p.mode == "CIM_Linear" for p in pts[:-1]):
        interp = _CONSTANT if len(pts) > 1 and pts[0].mode == "CIM_Constant" else _LINEAR
        times = sorted({0.0, *(p.time for p in pts)})
        frames = [_snap_frame(t, fps, frame_start) for t in times]
    else:
        n = int(math.ceil(length * fps - 1e-4)) + 1
        times = [k / fps for k in range(n)]
        frames = [float(frame_start + k) for k in range(n)]
        interp = _LINEAR
    # Two times on one frame (a step authored as two keys): the later one wins
    by_frame: Dict[float, float] = {}
    for f, t in zip(frames, times):
        by_frame[f] = t
    frames = sorted(by_frame)
    return frames, [value_at(by_frame[f]) for f in frames], interp


def _key_channels(
    id_block,
    id_type: str,
    action_name: str,
    channels: Sequence[Tuple[str, int, Sequence[float], Sequence[float], int]],
) -> None:
    """Key (data path, index, frames, values, interpolation) channels on `id_block` in a new layered
    Action of its own. A block keyed by an earlier import of a cutscene gets the new Action instead."""
    action = bpy.data.actions.new(name=action_name)
    slot = action.slots.new(id_type, id_block.name)
    bag = action.layers.new("Base").strips.new(type="KEYFRAME").channelbag(slot, ensure=True)
    for path, index, frames, values, interp in channels:
        fc = bag.fcurves.new(data_path=path, index=index)
        fc.keyframe_points.add(len(frames))
        fc.keyframe_points.foreach_set("co", [c for f, v in zip(frames, values) for c in (float(f), float(v))])
        fc.keyframe_points.foreach_set("interpolation", [interp] * len(frames))
        fc.update()
    if id_block.animation_data is None:
        id_block.animation_data_create()
    id_block.animation_data.action = action
    id_block.animation_data.action_slot = slot


def _materials_by_key() -> Dict[str, List[bpy.types.Material]]:
    """Canonical object key (ME3Package.canonical_object_key) -> the materials built from it: the
    instance itself, its morph-head copies and its light-map variants (their me3_key starts with it)."""
    out: Dict[str, List[bpy.types.Material]] = {}
    for mat in bpy.data.materials:
        key = mat.get(ME3_KEY) if mat.library is None else None
        if isinstance(key, str) and key.count("|") >= 2:
            out.setdefault("|".join(key.split("|", 2)[:2]), []).append(mat)
    return out


def _level_lights(scene: bpy.types.Scene) -> Dict[Tuple[str, str], List[bpy.types.Object]]:
    """(package, actor name) -> the scene's light objects a level import made for that actor.
    Files from before lights were tagged go by object name and the `<package>_Lights` collection."""
    out: Dict[Tuple[str, str], List[bpy.types.Object]] = {}
    for obj in scene.objects:
        if obj.type != "LIGHT" or "me3_group" in obj:
            continue
        actor, package = obj.get("me3_actor"), obj.get("me3_package")
        if isinstance(actor, str) and isinstance(package, str):
            out.setdefault((package.lower(), actor), []).append(obj)
            continue
        base = obj.name.rsplit(".", 1)[0] if obj.name[-4:-3] == "." and obj.name[-3:].isdigit() else obj.name
        for col in obj.users_collection:
            if col.name.endswith("_Lights"):
                out.setdefault((col.name[: -len("_Lights")].lower(), base), []).append(obj)
    return out


def _light_actor(info: Optional[ActorInfo]) -> bool:
    return info is not None and "light" in info.class_name.lower() and "lensflare" not in info.class_name.lower()


def build_cutscene_keyed(
    pkg: ME3Package,
    cs: Cutscene,
    resolver: Optional[AssetResolver],
    *,
    scene: Optional[bpy.types.Scene] = None,
    frame_start: int = 0,
    materials: bool = True,
    lights: bool = True,
    finder: Optional[ActorFinder] = None,
) -> CutsceneKeyedStats:
    """Key the material parameters and level lights the cutscene changes (Cutscene.keyed_groups).

    Material parameters: a group bound to a MaterialInstanceActor keys parameters of its MatInst
    (InterpTrackFloatMaterialParam / VectorMaterialParam). Every material in the file built from
    that instance (by a level import, or a cutscene's own actors) gets the keys on its
    `ME3 Param <name>` node (material_builder.PARAM_NODE_PREFIX), which feeds the graph; light-map
    variants too. When the graph doesn't use the parameter, an unconnected node holds the keys
    (`unwired`), for wiring by hand. In the game the instance is shared, so every mesh that uses
    it changes: the same holds here.

    Lights: Brightness and LightColor property tracks, and Toggle tracks, of a light actor key the
    light object the level import made for it (light energy as the level import converts it,
    colour, and its visibility while switched off). Import the level first; lights and materials
    not in the scene are listed in `missing_lights` / `missing_materials`.

    A group can drive several actors (a flicker group keys a light and the glow around it): each
    track goes to the actors it applies to.
    """
    scene = scene or bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    stats = CutsceneKeyedStats()
    finder = finder or ActorFinder(pkg, resolver)
    keyer = _CutsceneKeyer(cs, resolver, scene, fps, frame_start, stats)

    for group in cs.keyed_groups():
        mat_tracks = group.material_param_tracks if materials else []
        light_tracks = group.light_tracks if lights else []
        toggle = group.toggle_track if lights else None
        if not mat_tracks and not light_tracks and toggle is None:
            continue
        actors = finder.locate_all(group)
        if not actors:
            if mat_tracks or light_tracks:
                (stats.runtime if group.tag else stats.unbound).append(
                    f"{group.name} ({group.tag})" if group.tag else group.name)
            continue
        mat_done = light_done = False
        for a_pkg, uid in actors:
            a_exp = a_pkg.get_export(uid) if uid > 0 else None
            if a_exp is None:
                continue
            try:
                if mat_tracks and a_exp.class_name == "MaterialInstanceActor":
                    mat_done |= keyer.material(group, a_pkg, uid, a_exp, mat_tracks)
                elif (light_tracks or toggle is not None) and _light_actor(finder.info(a_pkg, uid)):
                    light_done |= keyer.light(group, a_pkg, a_exp, light_tracks, toggle)
            except Exception as ex:
                note_issue(resolver, "cutscene keys", f"{cs.name}.{group.name}", ex)
        # Tracks no bound actor took: material parameters on a light (which do nothing in the
        # game either), light tracks on an actor that isn't a light, an instance not found
        first = actors[0][0].get_export(actors[0][1]) if actors[0][1] > 0 else None
        cls = first.class_name if first is not None else "imported actor"
        for done, tracks, what in ((mat_done, mat_tracks, "material"), (light_done, light_tracks, "light")):
            if tracks and not done:
                k = f"{what} tracks on {cls}"
                stats.other[k] = stats.other.get(k, 0) + len(tracks)

    keyer.finish()
    return stats


class _CutsceneKeyer:
    """build_cutscene_keyed's state: the file's materials and lights, indexed once, and the
    material channels gathered per node tree (several groups can key one material)."""

    def __init__(self, cs: Cutscene, resolver, scene, fps: float, frame_start: int, stats: CutsceneKeyedStats) -> None:
        self.cs = cs
        self.resolver = resolver
        self.scene = scene
        self.fps = fps
        self.frame_start = frame_start
        self.stats = stats
        self._mats: Optional[Dict[str, List[bpy.types.Material]]] = None
        self._lights: Optional[Dict[Tuple[str, str], List[bpy.types.Object]]] = None
        self._mat_channels: Dict[int, Tuple[bpy.types.Material, List]] = {}

    def _keys(self, curve, value_at):
        return _curve_keys(curve, self.cs.length, self.fps, self.frame_start, value_at)

    def material(self, group: InterpGroup, a_pkg: ME3Package, uid: int, a_exp, tracks) -> bool:
        """Key `tracks` on the materials built from the MaterialInstanceActor's MatInst. Returns
        whether the instance was found (False: the tracks count as not keyed)."""
        from .material_builder import _param_rgb, _param_value, find_param_node

        stats = self.stats
        mi_uid = material_instance_of(a_pkg, uid)
        if not mi_uid:
            return False
        if self.resolver is not None:
            res = self.resolver.resolve_object(a_pkg, mi_uid)
        else:
            res = (a_pkg, a_pkg.get_export(mi_uid)) if mi_uid > 0 else None
        if res is None or res[1] is None:
            return False
        m_pkg, m_exp = res
        if self._mats is None:
            self._mats = _materials_by_key()
        # Materials nothing uses (a base whose meshes all took its light-map variant) are left
        # out: Blender doesn't evaluate them, and saving drops them
        targets = [m for m in self._mats.get(m_pkg.canonical_object_key(m_exp.uindex), []) if m.users > 0]
        if not targets:
            stats.missing_materials.append(f"{group.name} ({m_exp.object_name})")
            return True
        for t in tracks:
            vector = bool(t.vector_curve)
            curve = t.vector_curve if vector else t.float_curve
            if vector:
                frames, values, interp = self._keys(curve, lambda tm, c=curve: tuple(float(x) for x in c.eval(tm, (0.0, 0.0, 0.0))[:3]))
            else:
                frames, values, interp = self._keys(curve, lambda tm, c=curve: float(c.eval(tm, 0.0)))
            for mat in targets:
                nt = mat.node_tree
                if nt is None:
                    continue
                node = find_param_node(nt, t.property_name)
                if node is None or node.outputs[0].type != ("RGBA" if vector else "VALUE"):
                    # Not in the graph: an unconnected node keeps the keys, for wiring by hand
                    x = int(min((n.location.x for n in nt.nodes), default=0.0)) - 300
                    y = -200 * sum(1 for n in nt.nodes if n.name.startswith("ME3 Param ") and not n.outputs[0].is_linked)
                    if vector:
                        node = _param_rgb(nt.nodes, nt.links, t.property_name, values[0], (x, y)).node
                    else:
                        node = _param_value(nt.nodes, t.property_name, values[0], (x, y)).node
                    node.label = f"{t.property_name} (keyed, not wired)"
                    stats.unwired.append(f"{mat.name}.{t.property_name}")
                path = f'nodes["{node.name}"].outputs[0].default_value'
                channels = self._mat_channels.setdefault(nt.as_pointer(), (mat, []))[1]
                if vector:
                    node.outputs[0].default_value = (*values[0], 1.0)
                    channels.extend((path, i, frames, [v[i] for v in values], interp) for i in range(3))
                else:
                    node.outputs[0].default_value = values[0]
                    channels.append((path, 0, frames, values, interp))
            if f"{group.name}.{t.property_name}" not in stats.params:
                stats.params.append(f"{group.name}.{t.property_name}")
        return True

    def light(self, group: InterpGroup, a_pkg: ME3Package, a_exp, tracks, toggle) -> bool:
        """Key `tracks` and `toggle` on the level's light objects for this actor. Returns True once
        the actor is handled (found or listed as missing)."""
        from .level_builder import light_energy

        stats = self.stats
        if self._lights is None:
            self._lights = _level_lights(self.scene)
        objs = self._lights.get((a_pkg.name.lower(), f"{a_exp.object_name}_{a_exp.uindex}"), [])
        if not objs:
            stats.missing_lights.append(f"{group.name} ({a_pkg.name}.{a_exp.object_name}_{a_exp.uindex})")
            return True
        for lobj in objs:
            ldata = lobj.data
            channels = []
            for t in tracks:
                if t.light_property == "brightness":
                    frames, values, interp = self._keys(
                        t.float_curve, lambda tm, c=t.float_curve, ty=ldata.type: light_energy(ty, max(0.0, float(c.eval(tm, 0.0)))))
                    ldata.energy = values[0]
                    channels.append(("energy", 0, frames, values, interp))
                else:
                    frames, values, interp = self._keys(t.vector_curve, lambda tm, c=t.vector_curve: light_color(c.eval(tm, (1.0, 1.0, 1.0))))
                    ldata.color = values[0]
                    channels.extend(("color", i, frames, [v[i] for v in values], interp) for i in range(3))
            if channels:
                _key_channels(ldata, "LIGHT", f"{self.cs.name}.{lobj.name}.Light", channels)
            if toggle is not None:
                on = group_toggle(group, not (lobj.hide_render and lobj.hide_viewport))
                if on is not None:
                    _key_shown([lobj], on, self.fps, self.frame_start, f"{self.cs.name}.{lobj.name}")
            lobj["me3_keyed_by_cutscene"] = self.cs.name
            stats.light_objects += 1
        if group.name not in stats.lights:
            stats.lights.append(group.name)
        return True

    def finish(self) -> None:
        for mat, channels in self._mat_channels.values():
            try:
                _key_channels(mat.node_tree, "NODETREE", f"{self.cs.name}.{mat.name}", channels)
                mat["me3_keyed_by_cutscene"] = self.cs.name
                self.stats.materials += 1
            except Exception as ex:
                note_issue(self.resolver, "cutscene material keys", f"{self.cs.name}.{mat.name}", ex)
