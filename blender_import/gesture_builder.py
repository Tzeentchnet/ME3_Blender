"""Gesture tracks (BioEvtSysTrackGesture) on the armatures a cutscene or a conversation line built.

* starting poses: a gesture track's starting pose (nmStartingPoseSet / Anim, m_fStartPoseOffset
  in) holds on the actor it names, unless the actor plays AnimControl keys. The poses come from
  the package's BioDynamicAnimSets (a conversation's `_LOC_` package, a cutscene's level), else
  the cooked `<set>_<anim>` sequence;
* keyed gestures: the track's gestures and pose changes (me3_io.gestures) play over the starting
  pose on NLA tracks, each gesture's weight as its strip's influence.

A track names its actor by m_nmFindActor: empty for the group's own, else a name the
conversation's start action binds (Owner, Node2: conversation_builder maps them), a Tag, or the
SeqAct_Interp's variable link of that name. build_cutscene_gestures maps them for a cutscene
outside conversations (gesture_actor_names) and plays both.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

import bpy

from ..me3_io.ambient import AmbientPose, _gesture_sequence, _pose_sequence, _props, race_of_mesh
from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.diagnostics import note_issue
from ..me3_io.gestures import Clip, assign_tracks, gesture_clips
from ..me3_io.matinee import Cutscene, GroupBinding, InterpGroup, InterpTrack
from ..me3_io.package import ME3Package
from .ambient_builder import AmbientPoser
from .anim_builder import build_action_on_armature
from .cutscene_builder import ActorFinder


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
            pose = AmbientPose(found[0], t.pose_anim, found[1], source="gesture track starting pose",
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
            amb = poser._load(AmbientPose(set_played, c.anim, ref, source="gesture track"))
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
# Cutscenes outside conversations
# ---------------------------------------------------------------------------


def _gesture_tracks(cs: Cutscene):
    for g in cs.groups:
        for t in g.tracks:
            if not t.disabled and (t.gesture_keys or t.pose_anim):
                yield g, t


def gesture_actor_names(
    cs: Cutscene, armatures: Dict[str, bpy.types.Object], finder: Optional[ActorFinder] = None,
) -> Tuple[Dict[str, str], List[str]]:
    """The names a cutscene's gesture tracks find their actor by (m_nmFindActor, lower-cased) ->
    the group whose armature (`armatures`, group name -> armature) is that actor: a built group of
    that name or Tag, the player's for "player", else the group `finder` locates the same actor
    for (the track's variable link, or its Tag in the map). Returns (names, tracks whose actor the
    cutscene doesn't build, as "group (actor)")."""
    built = [g for g in cs.groups if g.name in armatures]
    names: Dict[str, str] = {}
    for g in built:
        for key in (g.name, g.find_actor, *g.binding.tags):
            if key:
                names.setdefault(key.lower(), g.name)
        if g.binding.player or g.find_actor.lower() == "player":
            names.setdefault("player", g.name)
    unbuilt: List[str] = []
    located: Optional[Dict[Tuple[str, int], str]] = None
    for g, t in _gesture_tracks(cs):
        key = t.find_actor.lower()
        if not key or key in names:
            continue
        b = t.binding or GroupBinding(tags=[t.find_actor])
        hit = names.get("player") if b.player else None
        if finder is not None and not b.player:
            if located is None:
                located = {}
                for o in built:
                    at = finder.locate(o)
                    if at is not None:
                        located.setdefault((at[0].name.lower(), at[1]), o.name)
            # A group standing for the track's actor (the finder caches it by the track's export)
            probe = InterpGroup(uindex=-t.uindex, name=t.find_actor, class_name="InterpGroup", binding=b)
            at = finder.locate(probe)
            if at is not None:
                hit = located.get((at[0].name.lower(), at[1]))
        if hit is not None:
            names[key] = hit
        else:
            unbuilt.append(f"{g.name} ({t.find_actor})")
    return names, list(dict.fromkeys(unbuilt))


@dataclass
class CutsceneGestureStats:
    posed: int = 0  # armatures holding a starting pose
    poses_missing: List[str] = field(default_factory=list)
    gestures: Optional[GestureStats] = None
    unbuilt: List[str] = field(default_factory=list)  # tracks whose actor the cutscene doesn't build


def build_cutscene_gestures(
    pkg: ME3Package, cs: Cutscene, resolver: AssetResolver, armatures: Dict[str, bpy.types.Object], *,
    finder: Optional[ActorFinder] = None, scene: Optional[bpy.types.Scene] = None, frame_start: int = 0,
    poses: bool = True, gestures: bool = True,
) -> CutsceneGestureStats:
    """Play a cutscene's gesture tracks on the armatures build_cutscene_actors made (its
    `armatures`): each track's starting pose held (`poses`), its keyed gestures and pose changes
    over it (`gestures`). Groups playing AnimControl keys are left alone."""
    scene = scene or bpy.context.scene
    out = CutsceneGestureStats()
    if not armatures or not any(True for _ in _gesture_tracks(cs)):
        return out
    names, out.unbuilt = gesture_actor_names(cs, armatures, finder)
    animated = {g.name for g in cs.actor_groups()}
    if poses:
        out.posed, out.poses_missing = starting_poses(cs, pkg, resolver, armatures, names, animated)
    if gestures:
        fps = scene.render.fps / scene.render.fps_base
        try:
            out.gestures = play_gestures(cs, pkg, resolver, armatures, names, animated, fps, frame_start)
        except Exception as ex:
            note_issue(resolver, "cutscene gestures", cs.name, ex)
    return out
