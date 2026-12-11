"""Import a conversation line: a cutscene played on a cinematic stage (me3_io.conversation).

The line is a Matinee in the level's `_LOC_` package. It is built by the cutscene builders, with
what the conversation's start action and stage add:

* the stage: its cameras (on the stage mesh's camera bones, in the reference pose, times the
  stage's placement in the level), which the line's view cuts to (StageShots); the stage is what
  `IMF_AnchorObject` Move keys sit on, standing in for the line's empty Anchor link;
* the actors: groups that find their actor as Owner or Node1 ... get the one the start action
  binds there (the player, a level actor, or a squad mate given at runtime); tagged actors are
  looked for in the level package first, then the rest of the map;
* the performers: the actors the start action puts on the stage's marks (Node1 ...) that the line
  itself doesn't move are placed on their mark, facing down its +X;
* starting poses: a gesture track's starting pose (nmStartingPoseSet / Anim, m_fStartPoseOffset
  in) holds on the actor it names, unless the actor plays AnimControl keys. The poses come from
  the BioDynamicAnimSets in the `_LOC_` package;
* keyed gestures: the track's gestures and pose changes (me3_io.gestures) play over the starting
  pose on NLA tracks, each gesture's weight as its strip's influence.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

import bpy
import mathutils

from ..me3_io.ambient import AmbientPose, _gesture_sequence, _pose_sequence, _props, race_of_mesh
from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.conversation import (
    Conversation,
    ConvNode,
    StartConversation,
    performer_for,
    node_of,
    stage_actor,
    view_cuts,
)
from ..me3_io.diagnostics import note_issue
from ..me3_io.gestures import Clip, assign_tracks, gesture_clips
from ..me3_io.level import compose_ue3_matrix, mul_ue3_row_matrices
from ..me3_io.matinee import (
    CurvePoint,
    Cutscene,
    GroupBinding,
    InterpCurve,
    InterpGroup,
    InterpTrack,
    actor_placement,
    find_tagged_actor,
    parse_cutscene,
)
from ..me3_io.package import ME3Package
from ..me3_io.skeletal_mesh import parse_skeletal_mesh
from ..me3_io.stage import StageCamera, camera_frame, mark_placement, ref_bone_frames, stage_cameras
from .ambient_builder import AmbientPoser
from .anim_builder import build_action_on_armature
from .coords import ue3_matrix_to_blender
from .cutscene_builder import (
    CAMERA_FROM_ACTOR,
    ActorFinder,
    CutsceneActorStats,
    CutsceneEffectStats,
    CutsceneImportStats,
    CutsceneKeyedStats,
    CutsceneLightStats,
    StageShots,
    build_cutscene_actors,
    build_cutscene_cameras,
    build_cutscene_effects,
    build_cutscene_keyed,
    build_cutscene_lights,
)
from .mesh_builder import MeshBuilder

Matrix = Tuple[float, ...]


# ---------------------------------------------------------------------------
# The stage
# ---------------------------------------------------------------------------


@dataclass
class StageRig:
    """A placed BioStage: where its bones are in the world, and its cameras."""

    name: str  # the stage actor's name (BioStage_2)
    pkg: ME3Package
    uid: int
    actor_matrix: Matrix  # the actor's Location and Rotation: what anchored Move keys sit on
    bones: Dict[str, Tuple[str, Matrix]]  # lower-cased bone name -> (name, UE3 world matrix)
    cameras: Dict[str, StageCamera]  # lower-cased tag -> camera
    # lower-cased tag -> the camera's world matrix with its deltas (camera_frame); else its bone's
    camera_frames: Dict[str, Matrix] = field(default_factory=dict)

    def shots(self, cuts, objects: Optional[Dict[str, bpy.types.Object]] = None) -> StageShots:
        """The stage cameras for a line's view cuts, as StageShots for build_cutscene_cameras;
        `objects` shares the cameras built between lines."""
        cams: Dict[str, Tuple[mathutils.Matrix, StageCamera]] = {}
        for key, cam in self.cameras.items():
            bone = self.bones.get(key)
            if bone is not None:
                frame = self.camera_frames.get(key, bone[1])
                cams[key] = (ue3_matrix_to_blender(frame) @ CAMERA_FROM_ACTOR, cam)
        shots = StageShots(list(cuts), cams, self.name)
        if objects is not None:
            shots.objects = objects
        return shots

    def mark(self, node: str) -> Optional[Tuple[Tuple[float, float, float], float]]:
        """(location, yaw) of the performer mark `node` (node1 ...), or None."""
        bone = self.bones.get(node.lower())
        return mark_placement(bone[1]) if bone is not None else None


def load_stage(
    level_pkg: ME3Package, start: StartConversation, resolver: AssetResolver, finder: ActorFinder
) -> Tuple[Optional[StageRig], str]:
    """The stage the start action names, or (None, why not)."""
    if not (start.stage.actors or start.stage.tags):
        return None, "the start action names no stage"
    hit = stage_actor(level_pkg, start, (resolver.get_package(n) for n in resolver.map_packages(level_pkg.name)))
    if hit is None:
        return None, f"stage {', '.join(start.stage.tags) or start.stage.actors} not found in the map"
    s_pkg, uid = hit
    exp = s_pkg.get_export(uid)
    insts = finder.skeletal(s_pkg, uid)
    if not insts:
        return None, f"{exp.object_name} has no skeletal mesh"
    inst = next((i for i in insts if i.mesh_export.object_name.upper().startswith("ST_")), insts[0])
    mesh = parse_skeletal_mesh(inst.mesh_pkg, inst.mesh_export)
    local = ref_bone_frames(mesh.bones)
    bones = {k: (n, mul_ue3_row_matrices(m, inst.local_to_world)) for k, (n, m) in local.items()}
    loc, rot, _, _ = actor_placement(s_pkg, uid)
    cams = {c.tag.lower(): c for c in stage_cameras(s_pkg, exp, resolver)}
    frames = {k: mul_ue3_row_matrices(camera_frame(local[k][1], c), inst.local_to_world) for k, c in cams.items() if k in local}
    name = f"{exp.object_name}_{exp.object_number - 1}" if exp.object_number > 0 else exp.object_name
    return StageRig(name, s_pkg, uid, compose_ue3_matrix(loc, rot), bones, cams, frames), ""


# ---------------------------------------------------------------------------
# The line's actors
# ---------------------------------------------------------------------------


def _bound_actor(
    level_pkg: ME3Package, b: GroupBinding, siblings: Sequence[ME3Package], finder: Optional[ActorFinder] = None
) -> Optional[Tuple[ME3Package, int]]:
    """The actor a start action's link binds: in the level package, by tag in the map, else (a
    squad mate) the pawn of its henchman package."""
    for uid in b.actors:
        if uid > 0 and level_pkg.get_export(uid) is not None:
            return level_pkg, uid
    for p in [level_pkg, *siblings]:
        for tag in b.tags:
            uid = find_tagged_actor(p, tag)
            if uid:
                return p, uid
    return finder.squad_member(b.tags) if finder is not None else None


def bind_performers(cs: Cutscene, start: StartConversation) -> None:
    """Groups and gesture tracks that find their actor by a name the start action binds to the
    player (Owner, Node1 ...) find it as the player."""
    for g in cs.groups:
        b = performer_for(start, g.find_actor) if g.find_actor else None
        if b is not None and b.player:
            g.find_actor = "Player"
        for t in g.tracks:
            if not (t.pose_anim or t.gesture_keys) or not t.find_actor:
                continue
            b = performer_for(start, t.find_actor)
            if b is not None and b.player:
                t.find_actor = "Player"
                t.binding = GroupBinding(player=True)


def _mark_group(uindex: int, name: str, find_actor: str, location, yaw: float) -> InterpGroup:
    """A group that stands its actor on a stage mark: one world-space Move key."""
    move = InterpTrack(uindex=0, class_name="InterpTrackMove", move_frame="IMF_World")
    move.pos_curve = InterpCurve([CurvePoint(0.0, tuple(location), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))])
    move.euler_curve = InterpCurve([CurvePoint(0.0, (0.0, 0.0, yaw), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))])
    return InterpGroup(uindex=uindex, name=name, class_name="InterpGroup", tracks=[move], find_actor=find_actor)


def performer_groups(
    cs: Cutscene, start: StartConversation, rig: StageRig, line_actors: Set[str], line_player: bool
) -> List[InterpGroup]:
    """Groups for the actors the start action puts on the stage's marks that the line doesn't
    build itself (`line_actors`: the names its groups find their actors by, lower-cased;
    `line_player`: the line builds the player). Each stands on its node's mark."""
    out: List[InterpGroup] = []
    for i, (name, b) in enumerate(sorted(start.performers.items())):
        if not name.startswith("node"):
            continue
        if b.player:
            if line_player:
                continue
            find = "Player"
        else:
            names = {name} | {t.lower() for t in b.tags}
            names |= {k for k, other in start.performers.items() if node_of(start, k) == name}
            if names & line_actors:
                continue
            find = name
        mark = rig.mark(name)
        if mark is None:
            continue
        loc, yaw = mark
        out.append(_mark_group(-(1000 + i), name.capitalize(), find, loc, yaw))
    return out


# ---------------------------------------------------------------------------
# Starting poses
# ---------------------------------------------------------------------------


def _armature_race(arm: bpy.types.Object) -> str:
    for child in arm.children:
        if child.type == "MESH":
            return race_of_mesh(child.get("me3_mesh", child.data.name if child.data else ""))
    return "HMM"


def starting_poses(
    cs: Cutscene, pkg: ME3Package, resolver: AssetResolver, armatures: Dict[str, bpy.types.Object],
    names: Dict[str, str], animated: Set[str],
) -> Tuple[int, List[str]]:
    """Hold each gesture track's starting pose on the actor it names. `armatures`: group name ->
    armature; `names`: lower-cased actor name (player, owner, node2, a tag) -> group name;
    `animated`: groups playing AnimControl keys, which are left alone. Returns (posed, poses not
    found)."""
    sets = [(pkg, e) for e in pkg.find_exports_by_class("BioDynamicAnimSet")]
    poser = AmbientPoser(resolver)
    posed: Set[str] = set()
    missing: List[str] = []
    for g in cs.groups:
        for t in g.tracks:
            if t.disabled or not t.pose_anim:
                continue
            group = names.get(t.find_actor.lower()) if t.find_actor else g.name
            arm = armatures.get(group) if group else None
            if arm is None or group in animated or group in posed:
                continue
            race = _armature_race(arm)
            found = _pose_sequence(sets, t.pose_set, t.pose_anim, race, [pkg], resolver)
            if found is None:
                ref = _gesture_sequence(pkg, t.pose_set, t.pose_anim, resolver)
                found = (t.pose_set, ref, False) if ref is not None else None
            if found is None:
                missing.append(f"{t.pose_set}.{t.pose_anim}")
                continue
            pose = AmbientPose(found[0], t.pose_anim, found[1], source="conversation starting pose",
                               race_copy=found[2], start_time=t.pose_offset, playing=False, looping=False)
            ad = arm.animation_data
            keep = (ad.action, ad.action_slot) if ad is not None and ad.action is not None else None
            if poser.apply_pose(arm, pose) is None:
                continue
            _pose_on_nla(arm, keep, f"{group}.{t.pose_anim}")
            arm["me3_starting_pose"] = f"{found[0]}.{t.pose_anim}"
            arm.pop("me3_reference_pose", None)
            posed.add(group)
    return len(posed), missing


def _gesture_actor(t: InterpTrack, g: InterpGroup, names: Dict[str, str]) -> Optional[str]:
    return names.get(t.find_actor.lower()) if t.find_actor else g.name


def _sequence_for(pkg: ME3Package, sets, set_name: str, anim: str, race: str, resolver):
    """(set played, AnimSequence ref) of a gesture's sequence on a body of `race`: the race's copy
    or the `_LOC_` package's dynamic AnimSets, else the cooked `<set>_<anim>`."""
    found = _pose_sequence(sets, set_name, anim, race, [pkg], resolver)
    if found is not None:
        return found[0], found[1]
    ref = _gesture_sequence(pkg, set_name, anim, resolver)
    return (set_name, ref) if ref is not None else None


# A held pose is a strip over this many frames of its sequence's start, slowed down to span the hold.
HOLD_FRAMES = 0.01


@dataclass
class GestureStats:
    actors: int = 0  # armatures that play keyed gestures
    strips: int = 0
    missing: List[str] = field(default_factory=list)  # sequences not found
    alternatives: List[str] = field(default_factory=list)  # gesture tracks left out (another plays)


def play_gestures(
    cs: Cutscene, pkg: ME3Package, resolver: AssetResolver, armatures: Dict[str, bpy.types.Object],
    names: Dict[str, str], animated: Set[str], fps: float, frame_start: int,
) -> GestureStats:
    """Play each gesture track's keys (me3_io.gestures) on the armature it names, over its
    starting pose: NLA tracks *Poses* (transitions, then the new pose held) and *Gestures* (each
    gesture's segment, its weight as the strip's influence with the fades keyed on it), as many
    of each as cross-fading clips need. Groups playing AnimControl keys are left alone, as for
    starting poses."""
    out = GestureStats()
    sets = [(pkg, e) for e in pkg.find_exports_by_class("BioDynamicAnimSet")]
    poser = AmbientPoser(resolver)
    seq_cache: Dict[Tuple[str, str, str], Optional[Tuple[str, tuple, float]]] = {}
    actions: Dict[Tuple[str, str, int], bpy.types.Action] = {}
    done: Set[str] = set()
    for g in cs.groups:
        for t in g.tracks:
            if t.disabled or not (t.gesture_keys or t.pose_anim):
                continue
            group = _gesture_actor(t, g, names)
            arm = armatures.get(group) if group else None
            if arm is None or group in animated:
                continue
            if group in done:
                # Another gesture track for the same actor: the game plays the one whose condition
                # holds (the player's pistol or rifle); the first, whose starting pose is held, plays
                out.alternatives.append(f"{group} ({t.active_condition or t.title or 'gesture track'})")
                continue
            done.add(group)
            if not t.gesture_keys:
                continue
            race = _armature_race(arm)

            def found(set_name: str, anim: str):
                key = (set_name.lower(), anim.lower(), race)
                if key not in seq_cache:
                    hit = _sequence_for(pkg, sets, set_name, anim, race, resolver)
                    length = None
                    if hit is not None:
                        try:
                            length = float(_props(hit[1]).get("SequenceLength", 0.0) or 0.0) or None
                        except Exception:
                            length = None
                    seq_cache[key] = (hit[0], hit[1], length) if hit is not None and length else None
                return seq_cache[key]

            layout = gesture_clips(t.gesture_keys, lambda s, a: (found(s, a) or (None, None, None))[2], cs.length)
            for m in layout.missing:
                if m not in out.missing:
                    out.missing.append(m)
            if not layout.clips:
                continue
            made = _clips_on_nla(arm, layout.clips, found, poser, actions, fps, frame_start, f"{group}")
            if made:
                out.actors += 1
                out.strips += made
                arm["me3_gestures"] = made
    return out


def _clips_on_nla(arm, clips: List[Clip], found, poser: AmbientPoser, actions, fps: float, frame_start: int, label: str) -> int:
    ad = arm.animation_data or arm.animation_data_create()
    keep = (ad.action, ad.action_slot) if ad.action is not None else None
    idx = assign_tracks(clips, fps, frame_start)
    tracks: List[bpy.types.NlaTrack] = []
    for i in range(max(idx) + 1):
        layer = next(c.layer for c, j in zip(clips, idx) if j == i)
        tr = ad.nla_tracks.new()
        tr.name = "Poses" if layer == "pose" else "Gestures"
        tracks.append(tr)
    last_end = [-1e9] * len(tracks)
    made = 0
    for c, j in zip(clips, idx):
        hit = found(c.set_name, c.anim)
        if hit is None:
            continue
        set_played, ref, _length = hit
        akey = (arm.name, ref[0].name.lower(), ref[1].uindex)
        action = actions.get(akey)
        if action is None:
            amb = poser._load(AmbientPose(set_played, c.anim, ref, source="conversation gesture"))
            if amb is None or not amb.seq.tracks:
                continue
            action = build_action_on_armature(
                amb.seq, arm, fps=fps, use_translation_bones=amb.use_translation_bones, anim_set_name=set_played,
                apply_rate_scale=False, frame_start=0,
            )
            actions[akey] = action
        # A clip that follows another on its track (a pose after its transition) starts where that
        # strip ends: an action's last key is a source frame short of SequenceLength, and strip
        # ends are float32, so the two may miss each other by up to a frame
        start = frame_start + c.start * fps
        if start - last_end[j] < 1.0:
            start = last_end[j]
        end = frame_start + c.end * fps
        made_at = int(math.floor(start))
        if made_at < last_end[j]:
            made_at = int(math.ceil(last_end[j]))
        tr = tracks[j]
        try:
            strip = tr.strips.new(f"{label}.{c.anim}", made_at, action)
        except RuntimeError:
            continue
        if len(action.slots) and strip.action_slot is None:
            strip.action_slot = action.slots[0]
        a_start, a_end = action.frame_range
        lo = min(max(a_start + c.seq_from * fps, a_start), a_end)
        if c.kind == "pose":
            hi = lo + HOLD_FRAMES
            strip.action_frame_end = hi
            strip.action_frame_start = lo
            span = max(end - start, 1e-3)
            strip.scale = min(1000.0, span / HOLD_FRAMES)
            strip.repeat = max(1.0, span / (HOLD_FRAMES * strip.scale))
        else:
            hi = max(min(a_start + c.seq_to * fps, a_end), lo + 1e-3)
            strip.action_frame_end = hi
            strip.action_frame_start = lo
            strip.scale = 1.0 / c.rate
            want = max(end - start, 1e-3)
            one = (hi - lo) * strip.scale
            if c.repeats > 1.0 + 1e-4:
                strip.repeat = max(1.0, want / one)
            elif want < one - 1e-4:
                strip.action_frame_end = lo + want / strip.scale
        if abs(strip.frame_start - start) > 1e-4:
            strip.frame_start_ui = start
        strip.extrapolation = "NOTHING"
        strip.use_sync_length = False
        _key_influence(strip, c, start, strip.frame_end, fps)
        last_end[j] = strip.frame_end
        made += 1
    ad.action = None
    if keep is not None:
        ad.action, ad.action_slot = keep
    return made


def _key_influence(strip, c: Clip, start: float, end: float, fps: float) -> None:
    """The clip's weight as the strip's influence, fading in and out over its blends."""
    strip.use_animated_influence = True
    fc = strip.fcurves.find("influence")
    if fc is None:
        return
    pts = fc.keyframe_points
    while len(pts):
        pts.remove(pts[0], fast=True)
    w = c.weight
    keys = [(start, 0.0 if c.fade_in > 0 else w)]
    if c.fade_in > 0:
        keys.append((start + c.fade_in * fps, w))
    if c.fade_out > 0:
        keys.append((max(end - c.fade_out * fps, keys[-1][0] + 1e-3), w))
        keys.append((end, 0.0))
    else:
        keys.append((end, w))
    for f, v in keys:
        kp = pts.insert(f, v, options={"FAST"})
        kp.interpolation = "LINEAR"
    fc.update()


def _pose_on_nla(arm: bpy.types.Object, keep, name: str) -> None:
    """Move the pose AmbientPoser made the active action onto an NLA strip that holds it over the
    whole timeline, and give the armature back the action it had (its Move keys)."""
    ad = arm.animation_data
    action = ad.action
    track = ad.nla_tracks.new()
    track.name = "Starting pose"
    strip = track.strips.new(name, int(action.frame_range[0]), action)
    if len(action.slots) and strip.action_slot is None:
        strip.action_slot = action.slots[0]
    strip.extrapolation = "HOLD"
    ad.action = None
    if keep is not None:
        ad.action, ad.action_slot = keep


# ---------------------------------------------------------------------------
# The import
# ---------------------------------------------------------------------------


@dataclass
class ConversationLineOptions:
    depth_of_field: bool = True
    camera_markers: bool = True
    fit_scene_range: bool = True
    characters: bool = True
    props: bool = True
    player: str = "MALE"
    moved_actors: bool = True
    effects: bool = True
    hide_level_copies: bool = True
    light_rigs: bool = True
    keyed_materials: bool = True
    keyed_lights: bool = True
    performers: bool = True
    starting_poses: bool = True
    gestures: bool = True


@dataclass
class ConversationLineStats:
    cutscene: Optional[Cutscene] = None
    stage: str = ""
    stage_missing: str = ""  # why the stage isn't there
    cameras: Optional[CutsceneImportStats] = None
    actors: Optional[CutsceneActorStats] = None
    performers: Optional[CutsceneActorStats] = None
    effects: Optional[CutsceneEffectStats] = None
    lights: Optional[CutsceneLightStats] = None
    keyed: Optional[CutsceneKeyedStats] = None
    posed: int = 0
    poses_missing: List[str] = field(default_factory=list)
    gestures: Optional["GestureStats"] = None


def line_name(conv: Conversation, node: ConvNode) -> str:
    return f"{conv.name}.{node.label}"


def import_conversation_line(
    level_pkg: ME3Package,
    start: StartConversation,
    conv_pkg: ME3Package,
    conv: Conversation,
    node: ConvNode,
    resolver: AssetResolver,
    mesh_builder: Optional[MeshBuilder],
    *,
    scene: Optional[bpy.types.Scene] = None,
    frame_start: int = 0,
    options: Optional[ConversationLineOptions] = None,
    player_faces=None,
    stage_objects: Optional[Dict[str, bpy.types.Object]] = None,
) -> ConversationLineStats:
    """Build one line of `conv` (its node `node`) on its stage. `mesh_builder` None leaves the
    actors out. `stage_objects` shares stage cameras between lines (StageShots.objects)."""
    scene = scene or bpy.context.scene
    opt = options or ConversationLineOptions()
    out = ConversationLineStats()
    if not node.interp_uindex:
        raise ValueError(f"{node.label} of {conv.name} has no Matinee")
    cs = parse_cutscene(conv_pkg, node.interp_uindex)
    cs.name = line_name(conv, node)
    out.cutscene = cs
    bind_performers(cs, start)

    map_names = [level_pkg.name] + [n for n in resolver.map_packages(level_pkg.name) if n.lower() != level_pkg.name.lower()]
    finder = ActorFinder(conv_pkg, resolver, map_names=map_names)
    siblings = [p for p in (resolver.get_package(n) for n in map_names[1:]) if p is not None]
    for name in list(start.performers):
        b = start.performers[name]
        if b.player:
            continue
        hit = _bound_actor(level_pkg, b, siblings, finder)
        if hit is not None:
            finder.bindings[name] = hit

    rig, why = (None, "")
    try:
        rig, why = load_stage(level_pkg, start, resolver, finder)
    except Exception as ex:
        why = str(ex)
        note_issue(resolver, "conversation stage", cs.name, ex)
    out.stage_missing = why
    shots = None
    if rig is not None:
        out.stage = rig.name
        if not (cs.anchor.actors or cs.anchor.tags or cs.anchor.player):
            cs.anchor_world, cs.anchor_name = rig.actor_matrix, rig.name
        shots = rig.shots(view_cuts(cs), stage_objects)

    out.cameras = build_cutscene_cameras(
        conv_pkg, cs, resolver, scene=scene, frame_start=frame_start, fit_scene_range=opt.fit_scene_range,
        add_markers=opt.camera_markers, depth_of_field=opt.depth_of_field, stage=shots,
    )
    col = out.cameras.collection
    col["me3_conversation"] = conv.name
    col["me3_line"] = node.label
    if mesh_builder is None:
        return out

    want_actors = opt.characters or opt.props
    if want_actors:
        out.actors = build_cutscene_actors(
            conv_pkg, cs, resolver, mesh_builder, collection=col, scene=scene, frame_start=frame_start,
            characters=opt.characters, props=opt.props, player=opt.player, placed=opt.moved_actors,
            hide_level_copies=opt.hide_level_copies, finder=finder, player_faces=player_faces,
        )
    armatures: Dict[str, bpy.types.Object] = dict(out.actors.armatures) if out.actors is not None else {}
    names: Dict[str, str] = {}
    for g in cs.groups:
        if g.name in armatures:
            names.setdefault(g.tag.lower() if g.tag else g.name.lower(), g.name)
            if g.binding.player or g.find_actor.lower() == "player":
                names.setdefault("player", g.name)
    for key, hit in finder.bindings.items():
        for g in cs.groups:
            if g.name in armatures and finder.locate(g) == hit:
                names.setdefault(key, g.name)

    if want_actors and opt.performers and rig is not None:
        built_player = bool(out.actors and out.actors.stand_ins)
        groups = performer_groups(cs, start, rig, set(names), built_player)
        if groups:
            stage_cs = Cutscene(f"{cs.name} Stage", 0, 0, cs.length, groups=groups)
            out.performers = build_cutscene_actors(
                conv_pkg, stage_cs, resolver, mesh_builder, collection=col, scene=scene, frame_start=frame_start,
                characters=opt.characters, props=opt.props, player=opt.player, placed=True,
                hide_level_copies=opt.hide_level_copies, finder=finder, player_faces=player_faces,
                groups=[(g, False) for g in groups], placed_by_feet=True,
            )
            for g in groups:
                arm = out.performers.armatures.get(g.name)
                if arm is None:
                    continue
                arm["me3_stage_mark"] = g.name
                armatures[g.name] = arm
                key = "player" if g.find_actor == "Player" else g.find_actor.lower()
                names.setdefault(key, g.name)
                b = start.performers.get(key)
                for tag in (b.tags if b is not None else []):
                    names.setdefault(tag.lower(), g.name)
                for other in start.performers:
                    if node_of(start, other) == key:
                        names.setdefault(other, g.name)

    animated = {g.name for g in cs.actor_groups()}
    if opt.starting_poses and armatures:
        out.posed, out.poses_missing = starting_poses(cs, conv_pkg, resolver, armatures, names, animated)
    if opt.gestures and armatures:
        fps = scene.render.fps / scene.render.fps_base
        try:
            out.gestures = play_gestures(cs, conv_pkg, resolver, armatures, names, animated, fps, frame_start)
        except Exception as ex:
            note_issue(resolver, "conversation gestures", cs.name, ex)

    if opt.moved_actors or opt.effects:
        out.effects = build_cutscene_effects(
            conv_pkg, cs, resolver, mesh_builder, collection=col, scene=scene, frame_start=frame_start,
            meshes=opt.moved_actors, emitters=opt.effects, hide_level_copies=opt.hide_level_copies, finder=finder,
            built=out.actors.built if out.actors is not None else None,
        )
    if opt.light_rigs and out.actors is not None and out.actors.armatures:
        out.lights = build_cutscene_lights(conv_pkg, cs, resolver, out.actors.armatures, collection=col, scene=scene,
                                           frame_start=frame_start)
    if opt.keyed_materials or opt.keyed_lights:
        out.keyed = build_cutscene_keyed(conv_pkg, cs, resolver, scene=scene, frame_start=frame_start,
                                         materials=opt.keyed_materials, lights=opt.keyed_lights, finder=finder)
    return out


# ---------------------------------------------------------------------------
# Lines back to back
# ---------------------------------------------------------------------------


def _object_fcurve(obj: bpy.types.Object, path: str):
    """The F-curve keying `path` on the object's action (layered), made if missing."""
    ad = obj.animation_data or obj.animation_data_create()
    action = ad.action
    if action is None:
        action = bpy.data.actions.new(f"{obj.name}.Shown")
        action.slots.new("OBJECT", obj.name)
        action.layers.new("Base").strips.new(type="KEYFRAME")
        ad.action = action
    if ad.action_slot is None:
        ad.action_slot = action.slots[0] if len(action.slots) else action.slots.new("OBJECT", obj.name)
    if not len(action.layers):
        action.layers.new("Base").strips.new(type="KEYFRAME")
    elif not len(action.layers[0].strips):
        action.layers[0].strips.new(type="KEYFRAME")
    bag = action.layers[0].strips[0].channelbag(ad.action_slot, ensure=True)
    return bag.fcurves.find(path, index=0) or bag.fcurves.new(path, index=0)


def key_line_span(objects, first: int, last: int) -> None:
    """Show `objects` only from frame `first` to `last`: their visibility keys (the line's own
    Visibility tracks) stay as they are in between, and they are hidden before and after."""
    for obj in objects:
        for path in ("hide_viewport", "hide_render"):
            fc = _object_fcurve(obj, path)
            pts = fc.keyframe_points
            if not len(pts) or pts[0].co.x > first:
                pts.insert(first, float(getattr(obj, path)) if not len(pts) else fc.evaluate(first), options={"FAST"})
            pts.insert(first - 1, 1.0, options={"FAST"})
            pts.insert(last + 1, 1.0, options={"FAST"})
            for kp in pts:
                kp.interpolation = "CONSTANT"
            fc.update()


@dataclass
class ConversationPathStats:
    lines: List[ConversationLineStats] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)  # nodes without a Matinee
    collection: Optional[bpy.types.Collection] = None
    frames: int = 0


def import_conversation_path(
    level_pkg: ME3Package,
    start: StartConversation,
    conv_pkg: ME3Package,
    conv: Conversation,
    nodes: Sequence[ConvNode],
    resolver: AssetResolver,
    mesh_builder: Optional[MeshBuilder],
    *,
    scene: Optional[bpy.types.Scene] = None,
    frame_start: int = 0,
    options: Optional[ConversationLineOptions] = None,
    player_faces=None,
) -> ConversationPathStats:
    """Build `nodes`' lines back to back from `frame_start`, each line's objects shown only while
    it plays, its stage cameras shared, under one collection named after the conversation. Nodes
    without a Matinee (most replies on the wheel) take no time."""
    scene = scene or bpy.context.scene
    opt = options or ConversationLineOptions()
    fit = opt.fit_scene_range
    line_opt = ConversationLineOptions(**{**opt.__dict__, "fit_scene_range": False})
    fps = scene.render.fps / scene.render.fps_base
    out = ConversationPathStats()
    parent = bpy.data.collections.new(conv.name)
    scene.collection.children.link(parent)
    parent["me3_conversation"] = conv.name
    parent["me3_package"] = conv_pkg.name
    out.collection = parent
    shared: Dict[str, bpy.types.Object] = {}
    frame = frame_start
    for node in nodes:
        if not node.interp_uindex:
            out.skipped.append(node.label)
            continue
        st = import_conversation_line(
            level_pkg, start, conv_pkg, conv, node, resolver, mesh_builder, scene=scene, frame_start=frame,
            options=line_opt, player_faces=player_faces, stage_objects=shared,
        )
        out.lines.append(st)
        col = st.cameras.collection
        scene.collection.children.unlink(col)
        parent.children.link(col)
        n = max(1, int(math.ceil(st.cutscene.length * fps - 1e-4)))
        stage_cams = set(shared.values())
        key_line_span([o for o in col.all_objects if o not in stage_cams], frame, frame + n - 1)
        frame += n
    out.frames = frame - frame_start
    if fit and out.frames:
        scene.frame_start = frame_start
        scene.frame_end = frame - 1
    return out
