"""Ambient poses on a level import's characters: each placed stunt actor or pawn loops the idle
its ambient performance (or default pose) gives it (me3_io.ambient)."""

from __future__ import annotations

import hashlib
import zlib
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import bpy
import numpy as np

from ..me3_io.ambient import (
    AmbientPose,
    AmbientSequence,
    ambient_pose,
    fits_rig,
    held_sequence,
    load_ambient_sequence,
    loop_clip,
    mesh_animation_pose,
)
from ..me3_io.diagnostics import note_issue
from ..me3_io.package import ExportEntry, ME3Package

from .anim_builder import build_action_on_armature, sequence_timing


@dataclass
class AmbientPoser:
    """Keys ambient idles on armatures, decoding each AnimSequence once per import."""

    resolver: object
    posed: int = 0
    # Actors with a gesture module whose idle isn't cooked into the map (the game loads it at run time)
    unposed: List[str] = field(default_factory=list)
    # Armatures left in their reference pose because their pose's sequence was made for another
    # rig (me3_io.ambient.fits_rig): "<object> (<set>.<sequence>)"
    misfits: List[str] = field(default_factory=list)
    _sequences: Dict[Tuple[str, int], Optional[AmbientSequence]] = field(default_factory=dict)
    # (rig, sequence, timing) -> (an action built for it, the frame its keys start at). Characters
    # with the same rig get a copy with its keys moved, instead of a rebuild.
    _actions: Dict[tuple, Tuple[bpy.types.Action, float]] = field(default_factory=dict)

    def _load(self, pose: AmbientPose) -> Optional[AmbientSequence]:
        s_pkg, s_exp = pose.sequence_ref
        key = (s_pkg.name.lower(), s_exp.uindex)
        if key not in self._sequences:
            try:
                self._sequences[key] = load_ambient_sequence(pose, self.resolver)
            except Exception as ex:
                note_issue(self.resolver, "ambient pose", f"{s_pkg.name}.{s_exp.object_name}", ex)
                self._sequences[key] = None
        return self._sequences[key]

    def apply(self, arm_obj: bpy.types.Object, pkg: ME3Package, actor: ExportEntry, race: str) -> Optional[AmbientPose]:
        """Loop the actor's ambient idle on `arm_obj` (its body armature, parts already attached;
        `race` its body's race code, me3_io.ambient.race_of_mesh).

        The action cycles forever (a Cycles modifier on every curve) from the node's CurrentTime,
        or for a gesture idle from a phase taken from the actor's name, so neighbours playing the
        same idle are not in step. A node that plays once holds its last frame; one that doesn't
        play holds its pose at CurrentTime.
        """
        try:
            pose = ambient_pose(pkg, actor, self.resolver, race)
        except Exception as ex:
            note_issue(self.resolver, "ambient pose", f"{pkg.name}.{actor.object_name}", ex)
            return None
        if pose is None:
            return None
        misfits = len(self.misfits)
        done = self.apply_pose(arm_obj, pose)
        if done is None and len(self.misfits) > misfits and pose.source not in _MESH_SOURCES:
            # The gesture module's pose is another rig's (an Atlas given the human standing idle):
            # the mesh's own animation node or tree, if it has one
            try:
                alt = mesh_animation_pose(pkg, actor, self.resolver, race)
            except Exception as ex:
                note_issue(self.resolver, "ambient pose", f"{pkg.name}.{actor.object_name}", ex)
                alt = None
            if alt is not None:
                done = self.apply_pose(arm_obj, alt)
                if done is not None:
                    del self.misfits[misfits]
        return done

    def apply_pose(self, arm_obj: bpy.types.Object, pose: AmbientPose) -> Optional[AmbientPose]:
        """Key `pose` on `arm_obj` (see apply); None when its sequence can't be decoded."""
        amb = self._load(pose)
        if amb is None or not amb.seq.tracks:
            self.unposed.append(arm_obj.name)
            return None
        if not fits_rig(amb.seq, arm_obj.data.bones.keys()):
            self.misfits.append(f"{arm_obj.name} ({pose.anim_set}.{pose.sequence})")
            return None
        scene = bpy.context.scene
        fps = scene.render.fps / scene.render.fps_base
        if not pose.playing:
            seq = held_sequence(amb.seq, pose.start_time or 0.0)
        elif pose.span is not None:  # a looping Matinee's pass over its AnimControl key
            seq = loop_clip(amb.seq, pose.start_time or 0.0, pose.span, pose.span_wraps)
        else:
            seq = amb.seq
        play_fps = fps / pose.rate  # keys at `fps` / rate: the sequence plays `rate` times as fast
        _frames, length = sequence_timing(seq, play_fps)  # RateScale applies, as in the game
        if not pose.playing or pose.span is not None:
            phase = 0.0  # a held pose; a Matinee pass starts with the level
        elif pose.start_time is not None:
            phase = pose.start_time * fps / pose.rate  # the node's CurrentTime
        else:  # a gesture idle: a phase from the name, so neighbours are not in step
            phase = float(zlib.crc32(arm_obj.name.encode("utf-8")) % max(1, int(length)))
        start = -float(round(phase))
        s_pkg, s_exp = pose.sequence_ref
        key = (s_pkg.name.lower(), s_exp.uindex, play_fps, pose.playing,
               pose.start_time if not pose.playing or pose.span is not None else None, pose.span, pose.span_wraps,
               _rig_signature(arm_obj))
        cached = self._actions.get(key)
        if cached is not None:
            action = _moved_copy(cached[0], start - cached[1])
            _assign(arm_obj, action)
        else:
            action = build_action_on_armature(
                seq, arm_obj, fps=play_fps, use_translation_bones=amb.use_translation_bones,
                anim_set_name=pose.anim_set, frame_start=start,
            )
            self._actions[key] = (action, start)
        if pose.playing and pose.looping and not action.use_cyclic:
            for fc in _fcurves(action):
                fc.modifiers.new(type="CYCLES")
            action.use_cyclic = True
        arm_obj["me3_ambient_pose"] = f"{pose.anim_set}.{pose.sequence}"
        if pose.performance:
            arm_obj["me3_ambient_performance"] = pose.performance
        if pose.vignette:
            arm_obj["me3_ambient_vignette"] = pose.vignette
        arm_obj["me3_ambient_source"] = pose.source
        self.posed += 1
        return pose


# Pose sources that are the mesh's own animation (mesh_animation_pose), not its gesture module's
_MESH_SOURCES = ("mesh animation", "anim tree")


def _rig_signature(arm_obj: bpy.types.Object) -> str:
    """What build_action_on_armature's keys depend on besides the sequence: the reference skeleton
    and every bone's rest matrix (an attached head adds its face bones)."""
    h = hashlib.blake2b(digest_size=16)
    h.update(str(arm_obj.get("me3_ref_bones_json", "")).encode("utf-8"))
    for b in arm_obj.data.bones:
        h.update(b.name.encode("utf-8"))
        h.update(np.round(np.array(b.matrix_local, dtype=np.float64), 5).tobytes())
    return h.hexdigest()


def _moved_copy(action: bpy.types.Action, delta: float) -> bpy.types.Action:
    """A copy of `action` with its keys and frame range `delta` frames later."""
    out = action.copy()
    if delta:
        for fc in _fcurves(out):
            n = len(fc.keyframe_points)
            for prop in ("co", "handle_left", "handle_right"):
                arr = np.empty(2 * n, dtype=np.float32)
                fc.keyframe_points.foreach_get(prop, arr)
                arr[0::2] += delta
                fc.keyframe_points.foreach_set(prop, arr)
            fc.update()
        out.frame_start += delta
        out.frame_end += delta
    return out


def _assign(arm_obj: bpy.types.Object, action: bpy.types.Action) -> None:
    """Put `action` on `arm_obj` as build_action_on_armature does: active action, its one slot,
    quaternion rotation on the bones it keys."""
    keyed = {fc.data_path.split('"')[1] for fc in _fcurves(action) if fc.data_path.startswith('pose.bones["')}
    for name in keyed:
        pb = arm_obj.pose.bones.get(name)
        if pb is not None:
            pb.rotation_mode = "QUATERNION"
    if arm_obj.animation_data is None:
        arm_obj.animation_data_create()
    arm_obj.animation_data.action = action
    arm_obj.animation_data.action_slot = action.slots[0]


def ensure_poses(objects: List[bpy.types.Object]) -> None:
    """Give armatures in collections excluded from the view layer (hidden actors, stages) their
    pose: Blender builds it only on evaluation, and assigning an action slot to an armature
    without one crashes Blender 5.2. They are evaluated once in a throwaway scene of their own:
    updating the user's scene evaluates the whole level imported so far (4 to 10 s per map)."""
    missing = [o for o in objects if o.type == "ARMATURE" and o.pose is None]
    if not missing:
        return
    scene = bpy.data.scenes.new("ME3_Poses")
    try:
        for o in missing:
            scene.collection.objects.link(o)
        scene.view_layers[0].update()
    finally:
        bpy.data.scenes.remove(scene)


def _fcurves(action: bpy.types.Action):
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                yield from bag.fcurves
