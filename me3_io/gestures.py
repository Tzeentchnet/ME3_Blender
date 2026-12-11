"""Keyed gestures: what a conversation line's BioEvtSysTrackGesture keys play, as timed clips.

A gesture track holds its actor in a starting pose (nmStartingPoseSet / Anim) and keys, over the
line, gestures and pose changes (matinee.GestureKey). The game plays them in native code; this
reading of them is checked against the data, not against the game:

* A gesture plays its sequence from `start_offset` seconds in to `end_offset` seconds before its
  end, at `play_rate`: (length - start_offset - end_offset) / play_rate seconds. Chained keys
  (bChainToPrevious) split one sequence into segments this way, and the time to the next key is
  that duration to within a frame (0.41 s of DL_StopTwoHand at rate 0.09 is 4.54 s).
* It blends over the pose by its weight, fading in over its start blend and out over its end
  blend. The next gesture replaces it: the two cross-fade over the new one's start blend. A key
  that plays until the next (bPlayUntilNext) repeats its segment until then.
* A pose change plays its transition sequence (with the key's offsets and rate), then holds the
  new pose until the next pose change; with bSnapToPose, or without a transition, the pose
  blends in over the transition blend time (else the start blend). Gestures keep playing over it.
* Keys that neither gesture nor change the pose are left out.

gesture_clips lays a track's keys out as Clips; blender_import.conversation_builder plays them on
NLA tracks over the starting pose. Sequence lengths come from a callback, so this module doesn't
decode animation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple

from .matinee import TIME_EPS, GestureKey

# A sequence's length in seconds (SequenceLength), or None when it isn't found.
LengthOf = Callable[[str, str], Optional[float]]


@dataclass(slots=True)
class Clip:
    """A stretch of one sequence on the line's timeline (seconds from the line's start)."""

    layer: str  # "gesture" or "pose" (pose changes and their transitions, under the gestures)
    kind: str  # "gesture", "transition" or "pose" (a pose held from its first frame)
    set_name: str
    anim: str
    start: float
    end: float
    seq_from: float = 0.0  # seconds into the sequence at `start`
    seq_to: float = 0.0  # ... at the end of one pass (a repeat starts over from seq_from)
    rate: float = 1.0
    weight: float = 1.0
    fade_in: float = 0.0
    fade_out: float = 0.0
    repeats: float = 1.0  # passes over seq_from..seq_to (play until next)

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass(slots=True)
class GestureLayout:
    clips: List[Clip] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)  # "set.anim" not found


def _segment(length: float, key: GestureKey) -> Tuple[float, float, float]:
    """(from, to, rate) of the part of a sequence of `length` seconds a key plays."""
    rate = key.play_rate if key.play_rate > 1e-6 else 1.0
    lo = min(max(key.start_offset, 0.0), length)
    hi = max(min(length - max(key.end_offset, 0.0), length), lo)
    return lo, hi, rate


def _fit_fades(c: Clip) -> Clip:
    span = max(c.duration, 0.0)
    if c.fade_in + c.fade_out > span:
        k = span / (c.fade_in + c.fade_out) if c.fade_in + c.fade_out > 0 else 0.0
        c.fade_in *= k
        c.fade_out *= k
    return c


def _gesture_layer(keys: Sequence[GestureKey], length_of: LengthOf, line_length: float, out: GestureLayout) -> None:
    played = [k for k in keys if k.gesture_anim]
    for i, k in enumerate(played):
        if k.time >= line_length - TIME_EPS:
            break
        nxt = played[i + 1] if i + 1 < len(played) else None
        next_t = min(nxt.time, line_length) if nxt is not None else line_length
        length = length_of(k.gesture_set, k.gesture_anim)
        if length is None:
            out.missing.append(f"{k.gesture_set}.{k.gesture_anim}")
            continue
        lo, hi, rate = _segment(length, k)
        one = (hi - lo) / rate
        if one <= TIME_EPS:
            continue
        clip = Clip("gesture", "gesture", k.gesture_set, k.gesture_anim, k.time, k.time + one, lo, hi, rate,
                    max(0.0, min(k.weight, 1.0)), max(k.blend_in, 0.0), max(k.blend_out, 0.0))
        natural_end = k.time + one
        if k.play_until_next and nxt is not None and natural_end < next_t - TIME_EPS:
            clip.repeats = (next_t - k.time) / one
            natural_end = next_t
            clip.fade_out = 0.0
        if nxt is not None and natural_end > next_t + TIME_EPS:
            # Replaced by the next gesture: cross-fade over its start blend (none for a chained segment)
            overlap = 0.0 if nxt.chain_to_previous else max(nxt.blend_in, 0.0)
            clip.end = min(natural_end, next_t + overlap, line_length)
            clip.fade_out = max(clip.end - next_t, 0.0)
        else:
            clip.end = min(natural_end, line_length)
            if clip.end < natural_end - TIME_EPS:
                clip.fade_out = 0.0  # the line ends first
        if k.chain_to_previous:
            clip.fade_in = 0.0
        if clip.duration > TIME_EPS:
            out.clips.append(_fit_fades(clip))


def _pose_layer(keys: Sequence[GestureKey], length_of: LengthOf, line_length: float, out: GestureLayout) -> None:
    changes = [k for k in keys if k.pose_anim]
    for i, k in enumerate(changes):
        if k.time >= line_length - TIME_EPS:
            break
        nxt = changes[i + 1] if i + 1 < len(changes) else None
        next_t = min(nxt.time, line_length) if nxt is not None else line_length
        pose_len = length_of(k.pose_set, k.pose_anim)
        if pose_len is None:
            out.missing.append(f"{k.pose_set}.{k.pose_anim}")
            continue
        t = k.time
        fade = max(k.blend_in, 0.0)
        if k.transition_anim and not k.snap_to_pose:
            t_set = k.transition_set or k.pose_set
            t_len = length_of(t_set, k.transition_anim)
            if t_len is None:
                out.missing.append(f"{t_set}.{k.transition_anim}")
            else:
                lo, hi, rate = _segment(t_len, k)
                one = (hi - lo) / rate
                if one > TIME_EPS:
                    end = min(t + one, next_t)
                    out.clips.append(_fit_fades(Clip("pose", "transition", t_set, k.transition_anim, t, end, lo, hi, rate,
                                                     1.0, fade, 0.0)))
                    t, fade = end, 0.0
        elif k.snap_to_pose or not k.transition_anim:
            fade = max(k.transition_blend, 0.0) or fade
        if t >= next_t - TIME_EPS:
            continue
        # Held until the next change has blended in over it
        hold_end = min(next_t + (max(nxt.blend_in, 0.0) if nxt is not None else 0.0), line_length)
        out.clips.append(_fit_fades(Clip("pose", "pose", k.pose_set, k.pose_anim, t, max(hold_end, t + TIME_EPS),
                                         0.0, 0.0, 1.0, 1.0, fade, 0.0)))


def gesture_clips(keys: Sequence[GestureKey], length_of: LengthOf, line_length: float) -> GestureLayout:
    """The clips a gesture track's keys play over a line of `line_length` seconds: the pose layer
    (transitions, new poses) first, then the gestures, each in time order."""
    out = GestureLayout()
    ordered = sorted(keys, key=lambda k: k.time)
    _pose_layer(ordered, length_of, line_length, out)
    _gesture_layer(ordered, length_of, line_length, out)
    return out


def assign_tracks(clips: Sequence[Clip], fps: float, frame_start: float = 0.0) -> List[int]:
    """An NLA track index for each clip, so that no two clips of a track overlap (cross-fading
    clips go on different tracks). Clips of one layer must be in time order; each layer gets its
    own tracks, the pose layer's first (under the gestures). Returns indices into one list of
    tracks, bottom first."""
    layers: List[str] = []
    for c in clips:
        if c.layer not in layers:
            layers.append(c.layer)
    layers.sort(key=lambda name: 0 if name == "pose" else 1)
    out = [0] * len(clips)
    base = 0
    for layer in layers:
        ends: List[float] = []
        for i, c in enumerate(clips):
            if c.layer != layer:
                continue
            s = frame_start + c.start * fps
            for j, e in enumerate(ends):
                if e <= s + 1e-3:
                    ends[j] = frame_start + c.end * fps
                    out[i] = base + j
                    break
            else:
                ends.append(frame_start + c.end * fps)
                out[i] = base + len(ends) - 1
        base += len(ends)
    return out
