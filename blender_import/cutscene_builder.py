"""Build a Matinee cutscene's cameras in Blender: animated cameras, lens keys and director cuts.

Each camera the director cuts to becomes a Blender camera. Its transform is baked on every
scene frame from the boom's Camera_World sequences (the one "Root" bone is the camera's world
transform), its lens from the FOVAngle track. The director's cuts become timeline markers
bound to those cameras, Blender's own camera switching, so playback and renders follow the
edit. Time 0 of the cutscene is `frame_start`; the scene frame rate is never changed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import bpy
import mathutils

from ..me3_io.animation import AnimSequenceData, parse_anim_set
from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.diagnostics import note_issue
from ..me3_io.level import compose_ue3_matrix, mul_ue3_row_matrices, parse_level
from ..me3_io.matinee import TIME_EPS, CameraRig, Cutscene, InterpGroup, euler_to_rotator, source_frame
from ..me3_io.package import ME3Package
from ..me3_io.properties import parse_export_properties
from .anim_builder import _sample_positions, _sample_rotations, build_action_on_armature
from .coords import ue3_matrix_to_blender, ue3_quat_to_blender, ue3_vec_to_blender
from .level_builder import _apply_material_overrides, order_skeletal_instances
from .mesh_builder import EmptyMeshError, MeshBuilder

_LINEAR = 1  # FCurve keyframe interpolation enum value for 'LINEAR'
SENSOR_WIDTH = 36.0  # mm; sensor fit is horizontal, like UE3's FOVAngle
CLIP_START = 0.1  # m (UE3's 10 cm near plane)
CLIP_END = 10000.0  # m: skyboxes and vistas sit kilometres out


def fov_to_lens(fov_deg: float, sensor_width: float = SENSOR_WIDTH) -> float:
    """Focal length (mm) giving horizontal field of view `fov_deg` on a `sensor_width` sensor."""
    fov = min(max(fov_deg, 1e-3), 179.0)
    return (sensor_width * 0.5) / math.tan(math.radians(fov) * 0.5)


def cut_frame(time: float, fps: float, frame_start: int = 0) -> int:
    """First whole scene frame at or after `time` seconds (the frame the cut is live on).

    A cut within TIME_EPS after a frame lands on that frame: key times are float32."""
    return frame_start + int(math.ceil((time - TIME_EPS) * fps))


@dataclass
class CutsceneImportStats:
    cameras: int = 0
    markers: int = 0
    frames: int = 0
    skipped_cameras: List[str] = field(default_factory=list)  # rigs of a kind not built yet
    missing_sequences: List[str] = field(default_factory=list)
    collection: Optional[bpy.types.Collection] = None
    camera_objects: List[bpy.types.Object] = field(default_factory=list)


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


def _bake(id_block, id_type: str, name: str, frames: Sequence[float], channels: Dict[Tuple[str, int], Sequence[float]]):
    """Key `channels` ((data path, index) -> value per frame) on `id_block` in a new layered Action."""
    action = bpy.data.actions.new(name=name)
    slot = action.slots.new(id_type, id_block.name)
    strip = action.layers.new("Base").strips.new(type="KEYFRAME")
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
        fc.keyframe_points.foreach_set("interpolation", [_LINEAR] * n)
        fc.update()
    if id_block.animation_data is None:
        id_block.animation_data_create()
    id_block.animation_data.action = action
    id_block.animation_data.action_slot = slot
    return action


def build_cutscene_cameras(
    pkg: ME3Package,
    cs: Cutscene,
    resolver: Optional[AssetResolver] = None,
    *,
    scene: Optional[bpy.types.Scene] = None,
    frame_start: int = 0,
    fit_scene_range: bool = True,
    add_markers: bool = True,
) -> CutsceneImportStats:
    """Create `cs`'s cameras in a new collection named after the cutscene and bind the cuts to markers."""
    scene = scene or bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    n_frames = int(math.ceil(cs.length * fps - 1e-4)) + 1
    frames = [frame_start + k for k in range(n_frames)]
    times = [k / fps for k in range(n_frames)]

    stats = CutsceneImportStats(frames=n_frames)
    col = bpy.data.collections.new(cs.name)
    scene.collection.children.link(col)
    col["me3_cutscene"] = cs.name
    col["me3_package"] = pkg.name
    col["me3_length"] = float(cs.length)
    col["me3_frame_start"] = int(frame_start)
    stats.collection = col

    cam_objs: Dict[str, bpy.types.Object] = {}
    for rig in cs.camera_rigs():
        if rig.kind != "anim":
            stats.skipped_cameras.append(rig.name)
            continue
        track = rig.anim_group.anim_track
        names = list(dict.fromkeys(k.seq_name for k in track.anim_keys))
        seqs = {n: ls.seq for n, ls in _load_sequences(pkg, resolver, rig.anim_group, names).items()}
        locs, rots, fovs, missing = sample_camera_rig(rig, seqs, times)
        for m in missing:
            stats.missing_sequences.append(f"{rig.anim_group.name}.{m}")
            note_issue(resolver, "cutscene camera", f"{cs.name}.{rig.name}", KeyError(f"sequence {m} not found"))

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
        obj["me3_boom_group"] = rig.anim_group.name
        col.objects.link(obj)

        _bake(obj, "OBJECT", f"{cs.name}.{rig.name}", frames, {
            **{("location", i): [v[i] for v in locs] for i in range(3)},
            **{("rotation_quaternion", i): [q[i] for q in rots] for i in range(4)},
        })
        _bake(cam, "CAMERA", f"{cs.name}.{rig.name}.Lens", frames, {("lens", 0): [fov_to_lens(f) for f in fovs]})
        cam_objs[rig.camera_group.name.lower()] = obj
        stats.camera_objects.append(obj)
        stats.cameras += 1

    if add_markers:
        by_frame: Dict[int, Tuple[str, bpy.types.Object]] = {}
        for cut in cs.cuts:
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


# ---------------------------------------------------------------------------
# Actors: characters and props
# ---------------------------------------------------------------------------

# The player is filled in at runtime (SeqVar_Player). Stand-in: the casual outfit and the base
# player head (Shepard's own face is a morph, which the importer doesn't apply yet).
PLAYER_STAND_INS = {
    "HMM": (("BIOG_HMM_ARM_CTH_R", "HMM_ARM_CTHa_MDL"), ("BIOG_HMM_HED_PROMorph", "HMM_HED_PROCustom_MDL")),
    "HMF": (("BIOG_HMF_ARM_CTH_R", "HMF_ARM_CTHa_MDL"), ("BIOG_HMF_HED_PROMorph_R", "HMF_HED_PROCustom_MDL")),
}
# A human pawn's mesh sits half its collision cylinder (88 units) below the actor, as on the
# cutscene's own stunt actors.
PAWN_MESH_OFFSET = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, -88.0, 1.0)

_CONSTANT = 0  # FCurve keyframe interpolation enum value for 'CONSTANT'


@dataclass
class CutsceneActorStats:
    characters: List[str] = field(default_factory=list)  # group names
    props: List[str] = field(default_factory=list)
    stand_ins: List[str] = field(default_factory=list)  # player groups built from PLAYER_STAND_INS
    alternates: List[str] = field(default_factory=list)  # groups whose actor another group already drives
    skipped: List[str] = field(default_factory=list)  # left out by the options
    missing: List[str] = field(default_factory=list)  # bound actor not found or not skeletal
    strips: int = 0
    armatures: Dict[str, bpy.types.Object] = field(default_factory=dict)  # group name -> armature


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


def _actor_base(pkg: ME3Package, actor_uid: int):
    """(location, rotation, draw_scale, draw_scale3d) of an actor export, with UE3 defaults."""
    loc, rot, ds, ds3 = (0.0, 0.0, 0.0), (0, 0, 0), 1.0, (1.0, 1.0, 1.0)
    exp = pkg.get_export(actor_uid) if actor_uid > 0 else None
    if exp is None:
        return loc, rot, ds, ds3
    props, _ = parse_export_properties(pkg, exp)
    for it in props.items:
        low = it.name.lower()
        if low == "location" and isinstance(it.value, tuple) and len(it.value) == 3:
            loc = it.value
        elif low == "rotation" and isinstance(it.value, tuple) and len(it.value) == 3:
            rot = it.value
        elif low == "drawscale" and isinstance(it.value, (int, float)):
            ds = float(it.value)
        elif low == "drawscale3d" and isinstance(it.value, tuple) and len(it.value) == 3:
            ds3 = it.value
    return loc, rot, ds, ds3


def _key_actor_transform(
    obj: bpy.types.Object,
    group: InterpGroup,
    base,
    component_local: Optional[Sequence[float]],
    length: float,
    fps: float,
    frame_start: int,
    action_name: str,
) -> None:
    """Key the armature object with the actor's transform over the cutscene.

    UE3: component world = component local x actor, and the actor is placed by the group's
    InterpTrackMove (IMF_World: the keys are world space; IMF_RelativeToInitial: on top of
    where the actor starts) and scaled by DrawScale x DrawScale3D, which DrawScale / DrawScale3D
    property tracks override. Bones move in component space on top (God carries the placement).
    Stepped tracks get CONSTANT keys at their key times; anything smoother is baked per frame.
    """
    loc0, rot0, ds0, ds3_0 = base
    move = group.move_track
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
    action = _bake(obj, "OBJECT", action_name, frames, {
        **{("location", i): [v[i] for v in locs] for i in range(3)},
        **{("rotation_quaternion", i): [q[i] for q in rots] for i in range(4)},
        **{("scale", i): [v[i] for v in scales] for i in range(3)},
    })
    if interp != _LINEAR:
        for fc in action.layers[0].strips[0].channelbags[0].fcurves:
            fc.keyframe_points.foreach_set("interpolation", [interp] * len(fc.keyframe_points))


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
        strip = track.strips.new(f"{_display_name(group)}.{key.seq_name}", int(math.floor(start)), action)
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


def _build_parts(
    mesh_builder: MeshBuilder,
    parts: Sequence[Tuple[ME3Package, object, object]],
    collection: bpy.types.Collection,
    name: str,
    mat_builder,
) -> Optional[bpy.types.Object]:
    """Build (mesh package, mesh export, SkeletalMeshInstance or None) parts; the first is the body and
    the rest go onto its armature. Returns the armature."""
    arm = None
    for i, (m_pkg, m_exp, inst) in enumerate(parts):
        if i == 0:
            part_name = name
        elif inst is not None:
            part_name = f"{name}_{inst.name.rsplit('_', 1)[-1]}"  # SFXStuntActor_8622_HeadSMC -> <name>_HeadSMC
        else:
            part_name = f"{name}_{m_exp.object_name}"
        try:
            a, mesh_obj, _sk = mesh_builder.build_skeletal_mesh(
                m_pkg, m_exp, collection=collection, name_override=part_name, target_armature=arm, share_data=False,
            )
        except EmptyMeshError:
            continue
        if arm is None:
            arm = a
        if inst is not None:
            _apply_material_overrides(mesh_obj, inst.material_overrides, mat_builder)
    return arm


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
) -> CutsceneActorStats:
    """Build the actors `cs` animates and play their Matinee keys.

    Each group with AnimControl keys and a bound actor gets the actor's skeletal meshes (body first,
    head, hair and headgear on its armature) in a `<cutscene>_Actors` collection, its keys as NLA
    strips, and its Move / DrawScale3D tracks as keys on the armature object. `player` ("MALE",
    "FEMALE" or "NONE") picks which player group gets a stand-in (see PLAYER_STAND_INS).
    """
    scene = scene or bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    stats = CutsceneActorStats()
    col = bpy.data.collections.new(f"{cs.name}_Actors")
    collection.children.link(col)

    lvl = parse_level(pkg, resolver, include_hidden=True, ignore_characters=False)
    by_actor: Dict[int, List] = {}
    for inst in lvl.skeletal_instances:
        if inst.actor_uid:
            by_actor.setdefault(inst.actor_uid, []).append(inst)

    want_player = player.upper()
    driven: Dict[int, str] = {}
    action_cache: Dict[Tuple[str, str, str], bpy.types.Action] = {}
    mat_builder = mesh_builder.mat_builder
    for group in cs.actor_groups():
        name = _display_name(group)
        comp_local = None
        base = ((0.0, 0.0, 0.0), (0, 0, 0), 1.0, (1.0, 1.0, 1.0))
        stand_in = False
        if group.binding.player and not group.binding.actors:
            kind = "HMF" if group.name.upper().startswith("HMF") else "HMM"
            if not characters or want_player == "NONE" or (want_player == "FEMALE") != (kind == "HMF"):
                stats.skipped.append(group.name)
                continue
            parts = []
            for p_name, m_name in PLAYER_STAND_INS[kind]:
                p_pkg = resolver.get_package(p_name)
                m_exp = next((e for e in p_pkg.find_exports_by_class("SkeletalMesh") if e.object_name == m_name), None) if p_pkg else None
                if m_exp is None:
                    note_issue(resolver, "cutscene stand-in", f"{p_name}.{m_name}", FileNotFoundError("not found"))
                    continue
                parts.append((p_pkg, m_exp, None))
            if not parts:
                stats.missing.append(group.name)
                continue
            comp_local = PAWN_MESH_OFFSET
            is_char = True
            stand_in = True
        else:
            uid = next((a for a in group.binding.actors if a in by_actor), 0)
            if not uid:
                stats.missing.append(group.name)
                continue
            if uid in driven:
                stats.alternates.append(f"{group.name} (same actor as {driven[uid]})")
                continue
            insts = order_skeletal_instances(by_actor[uid])
            is_char = any(_is_character_class(i.actor_class) for i in insts)
            if (is_char and not characters) or (not is_char and not props):
                stats.skipped.append(group.name)
                continue
            driven[uid] = group.name
            parts = [(i.mesh_pkg, i.mesh_export, i) for i in insts]
            comp_local = insts[0].component_local
            try:
                base = _actor_base(pkg, uid)
            except Exception as ex:
                note_issue(resolver, "cutscene actor", f"{cs.name}.{group.name}", ex)

        try:
            arm = _build_parts(mesh_builder, parts, col, name, mat_builder)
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

        try:
            names = list(dict.fromkeys(k.seq_name for k in group.anim_track.anim_keys))
            seqs = _load_sequences(pkg, resolver, group, names)
            made, missing = _play_keys_on_nla(arm, group, seqs, cs.name, fps, frame_start, action_cache)
            stats.strips += made
            for m in missing:
                note_issue(resolver, "cutscene animation", f"{cs.name}.{group.name}", KeyError(f"sequence {m} not found"))
            _key_actor_transform(arm, group, base, comp_local, cs.length, fps, frame_start, f"{cs.name}.{name}.Transform")
        except Exception as ex:
            note_issue(resolver, "cutscene animation", f"{cs.name}.{group.name}", ex)

        stats.armatures[group.name] = arm
        (stats.stand_ins if stand_in else stats.characters if is_char else stats.props).append(group.name)
    return stats
