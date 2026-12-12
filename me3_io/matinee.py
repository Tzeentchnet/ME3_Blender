"""Matinee (InterpData) cutscenes: groups, tracks, curves, actor bindings and camera rigs.

A cutscene is a Kismet SeqAct_Interp that plays an InterpData. The InterpData holds
InterpGroups (one per actor, camera or effect) and each group holds InterpTracks. ME3's
authored cutscenes are imported from an external tool and baked to world space:

* characters play AnimSequences (InterpTrackAnimControl) whose top "God" bone carries the
  world placement, so a rig left at the origin lands in the right spot;
* each camera rides a "boom" group (Cam0Boom) whose AnimControl plays sequences of the
  one-bone Camera_World AnimSet; that bone's track is the camera's world transform. The
  camera group itself (Cam0Camera) carries the FOVAngle track;
* cutscenes made in the editor key the camera group itself with an InterpTrackMove, in world
  space, on top of the camera actor's own placement or on top of the SeqAct_Interp's Anchor
  actor (MoveCamera); a cut to the player's group hands the view back to the game;
* the director group's CutTrack says which camera group is live from when, and its
  BioEvtSysTrackDOF keys the depth of field (focus distance, in-focus radius, blur), mostly per shot;
* a character's group may carry a BioEvtSysTrackLighting: the light rig that lights it, per shot
  (light_rig.py);
* any other group moves its actor with an InterpTrackMove (ships, rockets, emitters, characters
  that play gestures), shows and hides it with an InterpTrackVisibility and switches its
  particle system with an InterpTrackToggle. The actor is bound by a Kismet variable or found by
  its Tag, often in another package of the map (effect_groups, switch_states);
* InterpTrackFloatMaterialParam / VectorMaterialParam tracks key a parameter of the
  MaterialInstanceConstant a MaterialInstanceActor holds (hologram glitches, barrier colours,
  emissive pulses), and InterpTrackFloatProp / ColorProp tracks key a light actor's Brightness
  and LightColor (light_property); Cutscene.keyed_groups lists both.

Everything here is Blender-independent; blender_import/cutscene_builder.py builds the scene.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple, Union

from .appearance import find_squad_type
from .level import actor_index, compose_ue3_matrix, mul_ue3_row_matrices
from .light_rig import LightingKey, parse_lighting_keys
from .package import ExportEntry, ME3Package
from .properties import PropertyCollection, export_properties_inherited, parse_export_properties


Value = Union[float, Tuple[float, ...]]

# UE3 FOVAngle default for a CameraActor (degrees, horizontal)
DEFAULT_FOV = 90.0

# Key times are float32 (4.9 is stored as 4.900000095): times this close count as equal, so a key
# that starts on a frame is live on that frame. cutscene_builder.cut_frame uses the same tolerance.
TIME_EPS = 1e-4


# ---------------------------------------------------------------------------
# Curves
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class CurvePoint:
    time: float
    value: Value
    arrive: Value
    leave: Value
    mode: str = "CIM_Linear"


def _lerp(a: Value, b: Value, t: float) -> Value:
    if isinstance(a, tuple):
        return tuple(x + (y - x) * t for x, y in zip(a, b))  # type: ignore[arg-type]
    return a + (b - a) * t  # type: ignore[operator]


def _hermite(p0: Value, t0: Value, p1: Value, t1: Value, a: float) -> Value:
    """UE3 CubicInterp: Hermite spline with tangents already scaled by the segment length."""
    a2 = a * a
    a3 = a2 * a
    h00 = 2 * a3 - 3 * a2 + 1
    h10 = a3 - 2 * a2 + a
    h01 = -2 * a3 + 3 * a2
    h11 = a3 - a2
    if isinstance(p0, tuple):
        return tuple(
            h00 * x0 + h10 * m0 + h01 * x1 + h11 * m1
            for x0, m0, x1, m1 in zip(p0, t0, p1, t1)  # type: ignore[arg-type]
        )
    return h00 * p0 + h10 * t0 + h01 * p1 + h11 * t1  # type: ignore[operator]


def _scale(v: Value, s: float) -> Value:
    return tuple(x * s for x in v) if isinstance(v, tuple) else v * s  # type: ignore[operator]


@dataclass(slots=True)
class InterpCurve:
    """An FInterpCurve (Float or Vector). Cooked tangents are final, so no auto-tangent pass is needed."""

    points: List[CurvePoint] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.points)

    def eval(self, t: float, default: Value = 0.0) -> Value:
        """FInterpCurve::Eval: clamp outside the keys, then constant, linear or Hermite per segment."""
        pts = self.points
        n = len(pts)
        if n == 0:
            return default
        if n == 1 or t <= pts[0].time:
            return pts[0].value
        if t >= pts[-1].time:
            return pts[-1].value
        lo, hi = 0, n - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if pts[mid].time <= t:
                lo = mid
            else:
                hi = mid
        p0, p1 = pts[lo], pts[hi]
        diff = p1.time - p0.time
        if diff <= 0.0 or p0.mode == "CIM_Constant":
            return p0.value
        a = (t - p0.time) / diff
        if p0.mode == "CIM_Linear":
            return _lerp(p0.value, p1.value, a)
        return _hermite(p0.value, _scale(p0.leave, diff), p1.value, _scale(p1.arrive, diff), a)


def _as_value(v, vector: bool) -> Value:
    if vector:
        if isinstance(v, tuple) and len(v) >= 3:
            return (float(v[0]), float(v[1]), float(v[2]))
        return (0.0, 0.0, 0.0)
    return float(v) if isinstance(v, (int, float)) else 0.0


def parse_curve(struct_val, vector: bool = False) -> InterpCurve:
    """Read an InterpCurveFloat / InterpCurveVector struct value (a PropertyCollection with Points)."""
    curve = InterpCurve()
    if not isinstance(struct_val, PropertyCollection):
        return curve
    for p in struct_val.get("Points", []) or []:
        if not isinstance(p, PropertyCollection):
            continue
        # Cooking omits fields equal to the struct default (0, CIM_Linear)
        curve.points.append(
            CurvePoint(
                time=float(p.get("InVal", 0.0)),
                value=_as_value(p.get("OutVal", 0.0), vector),
                arrive=_as_value(p.get("ArriveTangent", 0.0), vector),
                leave=_as_value(p.get("LeaveTangent", 0.0), vector),
                mode=str(p.get("InterpMode", "CIM_Linear")),
            )
        )
    curve.points.sort(key=lambda cp: cp.time)
    return curve


# ---------------------------------------------------------------------------
# Tracks and groups
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class AnimKey:
    """One InterpTrackAnimControl key (AnimControlTrackKey)."""

    start_time: float
    seq_name: str
    start_offset: float = 0.0
    end_offset: float = 0.0
    play_rate: float = 1.0
    looping: bool = False
    reverse: bool = False


@dataclass(slots=True)
class CutKey:
    """One director cut: from `time`, the view is `target_group`'s camera."""

    time: float
    target_group: str
    transition: float = 0.0


@dataclass(slots=True)
class SwitchKey:
    """One InterpTrackToggle or InterpTrackVisibility key.

    Toggle actions: "on", "off", "trigger" (a one-shot burst). Visibility actions: "show", "hide",
    "toggle"."""

    time: float
    action: str


@dataclass(slots=True)
class StageCameraKey:
    """One BioEvtSysTrackSwitchCamera key: from `time`, the conversation's stage camera is the one
    tagged `tag` (a camera of the BioStage the conversation plays on; see me3_io.stage).

    The track keeps its cameras (m_aCameras, nmStageSpecificCam) and their times (m_aTrackKeys)
    in two lists, paired by index."""

    time: float
    tag: str


@dataclass(slots=True)
class GestureKey:
    """One BioEvtSysTrackGesture key: a gesture struct of m_aGestures paired with its
    m_aTrackKeys time (the two lists are paired by index, like SwitchCamera's).

    A key plays a gesture (`gesture_set` / `gesture_anim`) from `start_offset` seconds into the
    sequence to `end_offset` seconds before its end, at `play_rate`, blended over the pose by
    `weight` (fading in over `blend_in`, out over `blend_out`). It can also change the pose the
    actor idles in (`pose_set` / `pose_anim`), through a transition sequence (`transition_set` /
    `transition_anim`) unless `snap_to_pose`. Chained keys (`chain_to_previous`) play the next
    segment of the same sequence, often at another rate."""

    time: float
    gesture_set: str = ""
    gesture_anim: str = ""
    pose_set: str = ""
    pose_anim: str = ""
    transition_set: str = ""
    transition_anim: str = ""
    play_rate: float = 1.0
    start_offset: float = 0.0
    end_offset: float = 0.0
    blend_in: float = 0.0
    blend_out: float = 0.0
    weight: float = 1.0
    transition_blend: float = 0.0
    one_shot: bool = False
    chain_to_previous: bool = False
    play_until_next: bool = False
    terminate_all: bool = False
    snap_to_pose: bool = False


@dataclass(slots=True)
class DofKey:
    """One BioEvtSysTrackDOF key: a BioDOFTrackData paired with its m_aTrackKeys time.

    The game's depth of field is UE3's: a pixel at depth d is blurred by
    min(saturate(|d - focus_distance| / inner_radius) ^ falloff, near_blur or far_blur) times a
    kernel of `kernel` pixels. Distances are in UE3 units (cm). A key blends from the state it
    finds to its own over `blend` seconds (fInterpolateSeconds)."""

    time: float
    enabled: bool = False
    focus_distance: float = 0.0
    inner_radius: float = 0.0
    near_blur: float = 0.0
    far_blur: float = 0.0
    kernel: float = 0.0
    falloff: float = 2.0
    blend: float = 0.0


@dataclass(slots=True, frozen=True)
class DofState:
    """The depth of field at one moment (see DofKey). Off is no blur on either side."""

    focus_distance: float
    inner_radius: float
    near_blur: float
    far_blur: float
    kernel: float

    @property
    def on(self) -> bool:
        return self.kernel > 0.0 and max(self.near_blur, self.far_blur) > 1e-4


def _dof_target(key: DofKey, cur: DofState) -> DofState:
    """What `key` blends to: its own values, or, when it switches DOF off, the current ones without blur."""
    if not key.enabled:
        return DofState(cur.focus_distance, cur.inner_radius, 0.0, 0.0, cur.kernel)
    return DofState(key.focus_distance, key.inner_radius, key.near_blur, key.far_blur, key.kernel)


def _dof_blend(frm: DofState, to: DofState, start: float, blend: float, t: float) -> DofState:
    if blend <= 0.0 or t >= start + blend:
        return to
    a = max(t - start, 0.0) / blend
    return DofState(*(x + (y - x) * a for x, y in zip(
        (frm.focus_distance, frm.inner_radius, frm.near_blur, frm.far_blur, frm.kernel),
        (to.focus_distance, to.inner_radius, to.near_blur, to.far_blur, to.kernel),
    )))


def dof_at(keys: Sequence[DofKey], t: float) -> Optional[DofState]:
    """The depth of field at time `t` from a BioEvtSysTrackDOF's keys, or None without keys.

    Before the first key DOF is off, so a first key with a blend time fades in. Each key blends
    linearly from the state at its time (mid-blend, if the previous one hasn't finished) to its
    own; the game's blend is native code, so the linear ramp is an assumption."""
    if not keys:
        return None
    first = keys[0]
    frm = to = DofState(first.focus_distance, first.inner_radius, 0.0, 0.0, first.kernel)
    start, blend = 0.0, 0.0
    for k in keys:
        if k.time > t + TIME_EPS:
            break
        cur = _dof_blend(frm, to, start, blend, k.time)
        frm, to, start, blend = cur, _dof_target(k, cur), k.time, k.blend
    return _dof_blend(frm, to, start, blend, t)


@dataclass(slots=True)
class InterpTrack:
    uindex: int
    class_name: str
    title: str = ""
    disabled: bool = False
    # InterpTrackAnimControl
    anim_keys: List[AnimKey] = field(default_factory=list)
    # InterpTrackMove
    pos_curve: InterpCurve = field(default_factory=InterpCurve)
    euler_curve: InterpCurve = field(default_factory=InterpCurve)
    move_frame: str = "IMF_World"  # or IMF_RelativeToInitial, IMF_AnchorObject (ME3)
    rot_mode: str = "IMR_Keyframed"  # IMR_LookAtGroup: aim at look_at_group instead of EulerTrack
    look_at_group: str = ""
    # InterpTrackFloatProp / InterpTrackFade / material params
    property_name: str = ""
    float_curve: InterpCurve = field(default_factory=InterpCurve)
    # InterpTrackVectorProp
    vector_curve: InterpCurve = field(default_factory=InterpCurve)
    # InterpTrackDirector
    cuts: List[CutKey] = field(default_factory=list)
    # BioEvtSysTrackLighting
    lighting_keys: List[LightingKey] = field(default_factory=list)
    # BioEvtSysTrackDOF
    dof_keys: List[DofKey] = field(default_factory=list)
    # BioEvtSysTrackSwitchCamera: the stage camera a conversation line switches to
    stage_camera_keys: List[StageCameraKey] = field(default_factory=list)
    # InterpTrackToggle (particle systems on and off) / InterpTrackVisibility (the actor's bHidden)
    toggle_keys: List[SwitchKey] = field(default_factory=list)
    visibility_keys: List[SwitchKey] = field(default_factory=list)
    # BioEvtSysTrackGesture: the pose the actor idles in (nmStartingPoseSet / nmStartingPoseAnim,
    # m_fStartPoseOffset seconds in), and the actor it drives: m_nmFindActor names the
    # SeqAct_Interp's variable link (find_by_pin, ActorTrack_UseObjectPinForActor) or else a Tag;
    # binding is that actor (the group's when no name is given). gesture_keys: the keyed gestures
    # and pose changes (m_aGestures), by time; me3_io.gestures lays them out as clips.
    gesture_keys: List[GestureKey] = field(default_factory=list)
    # ActiveCondition (BioEvtSysTrack*): the track plays only when it holds, e.g. the player's
    # pistol (ETAC_BioSingleHandWeapon) or rifle (ETAC_BioDualHandWeapon) alternatives
    active_condition: str = ""
    pose_set: str = ""
    pose_anim: str = ""
    pose_offset: float = 0.0
    find_actor: str = ""
    find_by_pin: bool = False
    binding: Optional["GroupBinding"] = None
    # sActorTag: how the first game's gesture tracks name their actor (Owner, a squad mate's or a
    # level actor's tag; in a conversation line, empty for the player). Kept apart from
    # find_actor: only conversation lines read it (conversation_builder.bind_performers)
    actor_tag: str = ""

    @property
    def is_anim_control(self) -> bool:
        return bool(self.anim_keys) or self.class_name.endswith("AnimControl")

    @property
    def is_move(self) -> bool:
        return self.class_name.endswith("TrackMove")

    @property
    def is_material_param(self) -> bool:
        """InterpTrackFloatMaterialParam (float_curve) or InterpTrackVectorMaterialParam
        (vector_curve): keys parameter `property_name` of a MaterialInstanceActor's MatInst."""
        return self.class_name.endswith("MaterialParam") and bool(self.property_name) and bool(self.float_curve or self.vector_curve)

    @property
    def light_property(self) -> str:
        """"brightness" or "color" for a FloatProp / ColorProp track on a light component's
        Brightness or LightColor (PointLightComponent0.Brightness), else ""."""
        comp, _, prop = self.property_name.rpartition(".")
        if "lightcomponent" not in comp.lower():
            return ""
        prop = prop.lower()
        if prop == "brightness" and self.float_curve:
            return "brightness"
        if prop == "lightcolor" and self.vector_curve:
            return "color"
        return ""

    def anim_at(self, t: float, seq_length: Callable[[str], Optional[float]]) -> Optional[Tuple[AnimKey, float]]:
        """InterpTrackAnimControl::GetAnimForTime: (key, position in seconds into its sequence) at `t`.

        The last key starting at or before `t` plays; before the first key, the first key's
        start pose shows. Non-looping keys hold their last frame until the next key.
        `seq_length(name)` gives a sequence's SequenceLength, or None when it is unknown.
        """
        keys = self.anim_keys
        if not keys:
            return None
        idx = 0
        for i, k in enumerate(keys):
            if k.start_time <= t + TIME_EPS:
                idx = i
            else:
                break
        key = keys[idx]
        length = seq_length(key.seq_name)
        if length is None:
            return key, max(0.0, t - key.start_time) * key.play_rate + key.start_offset
        seq_start = key.start_offset
        seq_end = length - key.end_offset
        span = max(seq_end - seq_start, 0.01)
        if t <= key.start_time:
            pos = 0.0
        else:
            pos = (t - key.start_time) * key.play_rate
            pos = math.fmod(pos, span) if key.looping else min(pos, span)
        return key, (seq_end - pos) if key.reverse else (seq_start + pos)


def euler_to_rotator(euler_deg: Tuple[float, float, float]) -> Tuple[float, float, float]:
    """InterpTrackMove EulerTrack (degrees: X roll, Y pitch, Z yaw) -> FRotator (pitch, yaw, roll) in
    UE3 units (65536 = 360 degrees), kept fractional so smooth rotation stays smooth."""
    k = 65536.0 / 360.0
    roll, pitch, yaw = euler_deg
    return (pitch * k, yaw * k, roll * k)


def source_frame(position: float, length: float, num_frames: int, looping: bool = False) -> float:
    """Key position for `position` seconds into a sequence.

    Keys are SequenceLength / NumFrames apart (1/30 s: every sequence has SequenceLength ==
    NumFrames / 30), the add-on's animation timing. Cutscene shots agree: in the 90 cutscenes
    with camera rigs, 466 shots last exactly NumFrames / 30 and 54 last (NumFrames - 1) / 30.
    Stock UE3 instead spreads a non-looping sequence's keys over the whole length, which would
    play these 1/NumFrames slower. A non-looping sequence holds its last key; a looping one wraps.
    """
    if num_frames <= 1 or length <= 1e-6:
        return 0.0
    f = max(position, 0.0) / length * num_frames
    if looping:
        return math.fmod(f, float(num_frames))
    return min(f, float(num_frames - 1))


@dataclass(slots=True)
class GroupBinding:
    """What a group drives, from the SeqAct_Interp variable link named after it."""

    actors: List[int] = field(default_factory=list)  # export/import uindices (SeqVar_Object.ObjValue)
    tags: List[str] = field(default_factory=list)  # BioSeqVar_ObjectFindByTag tags
    player: bool = False  # SeqVar_Player
    # "HMM" / "HMF" when the variable holds the player only for that Shepard (the second game's
    # PM / PF outputs of its shared player-and-squad sequence), else ""
    player_kind: str = ""
    # Actors or tags found through what a sequence writes into the variable (any of its
    # branches: a plot's stand-in, a placeholder): a group's own m_nmSFXFindActor goes first
    from_outputs: bool = False


@dataclass(slots=True)
class InterpGroup:
    uindex: int
    name: str
    class_name: str
    tracks: List[InterpTrack] = field(default_factory=list)
    anim_sets: List[int] = field(default_factory=list)  # GroupAnimSets uindices
    find_actor: str = ""  # m_nmSFXFindActor: the actor is looked up by this tag at runtime
    binding: GroupBinding = field(default_factory=GroupBinding)

    @property
    def is_director(self) -> bool:
        return self.class_name == "InterpGroupDirector"

    def track(self, pred: Callable[[InterpTrack], bool]) -> Optional[InterpTrack]:
        return next((t for t in self.tracks if not t.disabled and pred(t)), None)

    @property
    def anim_track(self) -> Optional[InterpTrack]:
        return self.track(lambda t: t.is_anim_control and bool(t.anim_keys))

    @property
    def move_track(self) -> Optional[InterpTrack]:
        return self.track(lambda t: t.is_move)

    @property
    def lighting_track(self) -> Optional[InterpTrack]:
        """The BioEvtSysTrackLighting that lights the group's actor (see light_rig)."""
        return self.track(lambda t: bool(t.lighting_keys))

    @property
    def dof_track(self) -> Optional[InterpTrack]:
        """The group's BioEvtSysTrackDOF, when it has keys."""
        return self.track(lambda t: bool(t.dof_keys))

    @property
    def toggle_track(self) -> Optional[InterpTrack]:
        return self.track(lambda t: bool(t.toggle_keys))

    @property
    def visibility_track(self) -> Optional[InterpTrack]:
        return self.track(lambda t: bool(t.visibility_keys))

    @property
    def keyed_move_track(self) -> Optional[InterpTrack]:
        """The Move track, when it has keys (an empty one leaves the actor where it is)."""
        return self.track(lambda t: t.is_move and bool(t.pos_curve or t.euler_curve))

    @property
    def tag(self) -> str:
        """The Tag the group's actor is found by at runtime, or ""."""
        return self.find_actor or (self.binding.tags[0] if self.binding.tags else "")

    @property
    def material_param_tracks(self) -> List[InterpTrack]:
        return [t for t in self.tracks if not t.disabled and t.is_material_param]

    @property
    def light_tracks(self) -> List[InterpTrack]:
        return [t for t in self.tracks if not t.disabled and t.light_property]

    def float_prop(self, name: str) -> Optional[InterpTrack]:
        low = name.lower()
        return self.track(lambda t: t.property_name.lower() == low and bool(t.float_curve))

    def vector_prop(self, name: str) -> Optional[InterpTrack]:
        low = name.lower()
        return self.track(lambda t: t.property_name.lower() == low and bool(t.vector_curve))


@dataclass(slots=True)
class CameraRig:
    """A camera the director cuts to.

    kind "anim": the transform comes from `anim_group`'s AnimControl (a Camera_World boom).
    kind "move": the camera group's own InterpTrackMove keys the camera (resolve_move_camera).
    kind "player": a cut to the player's group, which hands the view back to the game's camera.
    """

    name: str
    camera_group: InterpGroup
    kind: str
    anim_group: Optional[InterpGroup] = None
    fov_track: Optional[InterpTrack] = None

    def fov_at(self, t: float) -> float:
        if self.fov_track is None:
            return DEFAULT_FOV
        return float(self.fov_track.float_curve.eval(t, DEFAULT_FOV))  # type: ignore[arg-type]


@dataclass(slots=True)
class Cutscene:
    name: str
    interp_uindex: int
    seq_act_uindex: int
    length: float
    groups: List[InterpGroup] = field(default_factory=list)
    looping: bool = False  # the SeqAct_Interp's bLooping: a vignette that plays over and over
    # The SeqAct_Interp's Anchor link: what IMF_AnchorObject Move tracks are keyed relative to
    anchor: GroupBinding = field(default_factory=GroupBinding)
    # Set by the caller when the anchor is known some other way: a conversation line's empty
    # Anchor link stands for the conversation's stage, in the level package (UE3 row matrix, name)
    anchor_world: Optional[Tuple[float, ...]] = None
    anchor_name: str = ""

    def group(self, name: str) -> Optional[InterpGroup]:
        low = name.lower()
        return next((g for g in self.groups if g.name.lower() == low), None)

    @property
    def director(self) -> Optional[InterpGroup]:
        return next((g for g in self.groups if g.is_director), None)

    @property
    def cuts(self) -> List[CutKey]:
        d = self.director
        if d is None:
            return []
        out: List[CutKey] = []
        for t in d.tracks:
            if not t.disabled:
                out.extend(t.cuts)
        return sorted(out, key=lambda c: c.time)

    def stage_camera_keys(self) -> List[StageCameraKey]:
        """Every BioEvtSysTrackSwitchCamera key of the line, by time (most sit on the group named
        Conversation; see conversation.view_cuts)."""
        out: List[StageCameraKey] = []
        for g in self.groups:
            for t in g.tracks:
                if not t.disabled:
                    out.extend(t.stage_camera_keys)
        return sorted(out, key=lambda k: k.time)

    def dof_tracks(self) -> List[InterpTrack]:
        """Every keyed BioEvtSysTrackDOF, the director's first. 290 of the 293 in the BioD_ packages
        sit on a director; one Kro cutscene keeps two on plain groups named DOF and DOF1."""
        d = self.director
        out = [d.dof_track] if d is not None and d.dof_track is not None else []
        out += [g.dof_track for g in self.groups if g is not d and not g.is_director and g.dof_track is not None]
        return out

    @property
    def dof_track(self) -> Optional[InterpTrack]:
        """The depth-of-field track the cameras follow: the director's (the one the cuts come from),
        else the first other group's."""
        tracks = self.dof_tracks()
        return tracks[0] if tracks else None

    def is_gameplay_cut(self, cut: CutKey) -> bool:
        """True for a cut that hands the view back to the game's own camera: to the player's group
        (found by the Player tag), or to the director's own group (DirGroup, UE3's default name,
        which cooking leaves out)."""
        g = self.group(cut.target_group)
        if g is None:
            return cut.target_group.lower() in ("dirgroup", "player")
        return g.is_director or g.binding.player or g.find_actor.lower() == "player"

    def camera_rigs(self) -> List[CameraRig]:
        """One rig per camera group the director cuts to, in order of first use."""
        rigs: List[CameraRig] = []
        seen = set()
        for cut in self.cuts:
            key = cut.target_group.lower()
            if key in seen:
                continue
            seen.add(key)
            cam = self.group(cut.target_group)
            if cam is None:
                continue
            if cam.binding.player or cam.find_actor.lower() == "player":
                rigs.append(CameraRig(cam.name, cam, "player"))
                continue
            anim_group = cam if cam.anim_track is not None else self._boom_for(cam)
            fov = cam.float_prop("FOVAngle") or (anim_group.float_prop("FOVAngle") if anim_group else None)
            if anim_group is not None:
                rigs.append(CameraRig(cam.name, cam, "anim", anim_group, fov))
            elif cam.move_track is not None:
                rigs.append(CameraRig(cam.name, cam, "move", None, fov))
        return rigs

    def actor_groups(self) -> List[InterpGroup]:
        """Groups that animate an actor (AnimControl keys and a bound actor, a Tag to find it by, or
        the player), camera booms left out. When several groups bind the same actor (plot variants
        such as AndersonPt2ASH / AndersonPt2Kai), they are all listed; the builder lets the first
        one drive it."""
        booms = {id(r.anim_group) for r in self.camera_rigs() if r.anim_group is not None}
        return [
            g for g in self.groups
            if id(g) not in booms and g.anim_track is not None and (g.binding.actors or g.binding.player or g.tag)
        ]

    def placed_groups(self) -> List[InterpGroup]:
        """Groups that place, show or switch an actor without animating it: a keyed Move track, a
        Visibility track or a Toggle track, and no AnimControl keys. Cameras, their booms, the
        director and the player are left out. Ships, rockets, emitters, and the characters that
        only play gestures."""
        rigs = self.camera_rigs()
        skip = {id(r.camera_group) for r in rigs} | {id(r.anim_group) for r in rigs if r.anim_group is not None}
        return [
            g for g in self.groups
            if id(g) not in skip and not g.is_director and g.anim_track is None
            and not g.binding.player and g.find_actor.lower() != "player"
            and (g.keyed_move_track is not None or g.visibility_track is not None or g.toggle_track is not None)
        ]

    def gesture_groups(self) -> List[InterpGroup]:
        """Groups whose own actor plays a gesture track (keyed gestures or a starting pose) that
        neither actor_groups nor placed_groups lists: characters that gesture where the level put
        them, and the player when a keyed Move track places it. A gesture track plays on the
        group's own actor when its m_nmFindActor is empty or names the group or its Tag."""
        rigs = self.camera_rigs()
        skip = {id(r.camera_group) for r in rigs} | {id(r.anim_group) for r in rigs if r.anim_group is not None}
        skip |= {id(g) for g in self.placed_groups()}
        out = []
        for g in self.groups:
            if id(g) in skip or g.is_director or g.anim_track is not None:
                continue
            player = g.binding.player or g.find_actor.lower() == "player"
            if player and g.keyed_move_track is None:
                continue  # stands wherever the player is
            own = {"", g.name.lower(), g.tag.lower()} | ({"player"} if player else set())
            if any(not t.disabled and (t.gesture_keys or t.pose_anim) and t.find_actor.lower() in own for t in g.tracks):
                out.append(g)
        return out

    def keyed_groups(self) -> List[InterpGroup]:
        """Groups that key a material parameter or a light's brightness or colour, or switch an
        actor that may be a light (a Toggle track). Cameras, booms and the director are left out."""
        rigs = self.camera_rigs()
        skip = {id(r.camera_group) for r in rigs} | {id(r.anim_group) for r in rigs if r.anim_group is not None}
        return [
            g for g in self.groups
            if id(g) not in skip and not g.is_director
            and (g.material_param_tracks or g.light_tracks or g.toggle_track is not None)
        ]

    def _boom_for(self, cam: InterpGroup) -> Optional[InterpGroup]:
        """The boom that carries camera group `cam`: Cam0Camera -> Cam0Boom (same prefix, AnimControl)."""
        low = cam.name.lower()
        prefix = low[: -len("camera")] if low.endswith("camera") else low
        if not prefix:
            return None
        found = [
            g for g in self.groups
            if g is not cam and g.anim_track is not None and g.name.lower().startswith(prefix)
        ]
        found.sort(key=lambda g: (not g.name.lower().endswith("boom"), g.name))
        return found[0] if found else None


@dataclass(slots=True)
class CutsceneInfo:
    name: str
    interp_uindex: int
    length: float
    groups: int
    cameras: int
    cuts: int


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _obj_name(exp: ExportEntry) -> str:
    return f"{exp.object_name}_{exp.object_number - 1}" if exp.object_number > 0 else exp.object_name


def _uids(v) -> List[int]:
    return [x for x in (v or []) if isinstance(x, int) and x != 0]


def _anim_keys(props: PropertyCollection) -> List[AnimKey]:
    keys: List[AnimKey] = []
    for k in props.get("AnimSeqs", []) or []:
        if not isinstance(k, PropertyCollection):
            continue
        keys.append(
            AnimKey(
                start_time=float(k.get("StartTime", 0.0)),
                seq_name=str(k.get("AnimSeqName", "None")),
                start_offset=float(k.get("AnimStartOffset", 0.0)),
                end_offset=float(k.get("AnimEndOffset", 0.0)),
                play_rate=float(k.get("AnimPlayRate", 1.0)),
                looping=bool(k.get("bLooping", False)),
                reverse=bool(k.get("bReverse", False)),
            )
        )
    keys.sort(key=lambda k: k.start_time)
    return keys


def _switch_keys(keys, action_prop: str, default: str) -> List[SwitchKey]:
    """ToggleTrack / VisibilityTrack keys. A key without an action has the enum's first value
    (ETTA_Off, EVTA_Hide); the game's packages spell every key out."""
    out: List[SwitchKey] = []
    for k in keys or []:
        if isinstance(k, PropertyCollection):
            action = str(k.get(action_prop, default)).split("_", 1)[-1].lower()
            out.append(SwitchKey(float(k.get("Time", 0.0)), action))
    out.sort(key=lambda k: k.time)
    return out


def switch_states(keys: Sequence[SwitchKey], initial: bool, pulse: float = 0.0) -> List[Tuple[float, bool]]:
    """The on / off (or shown / hidden) state over time: (time, state) at 0 and at each change.

    "on" and "show" set it, "off" and "hide" clear it, "toggle" flips it. A "trigger" fires a
    one-shot burst: the state is set for `pulse` seconds and then goes back to what it was (the
    burst's real length is the particle system's own)."""
    out: List[Tuple[float, bool]] = [(0.0, initial)]
    state = initial

    def put(t: float, value: bool) -> None:
        t = max(t, 0.0)
        while out and out[-1][0] >= t - TIME_EPS:
            out.pop()  # a later key on the same time wins; the pulse of a trigger ends at the next key
        if not out or out[-1][1] != value:
            out.append((t, value))

    for k in keys:
        if k.action in ("on", "show"):
            state = True
        elif k.action in ("off", "hide"):
            state = False
        elif k.action == "toggle":
            state = not state
        elif k.action == "trigger":
            if pulse > 0.0 and not state:
                put(k.time, True)
                out.append((max(k.time, 0.0) + pulse, False))
            continue
        else:
            continue
        put(k.time, state)
    return out


def group_visibility(group: "InterpGroup", hidden_in_level: bool = False) -> Optional[List[Tuple[float, bool]]]:
    """(time, shown) states of the group's actor from its Visibility track, or None without one.

    Kismet usually shows or hides the actor just before the cutscene, so the state before the
    first key is read off that key: an actor about to be hidden is on show, one about to be
    shown is hidden. Only a first "toggle" key falls back to the actor's own bHidden."""
    track = group.visibility_track
    if track is None:
        return None
    first = track.visibility_keys[0].action
    initial = {"hide": True, "show": False}.get(first, not hidden_in_level)
    return switch_states(track.visibility_keys, initial)


def group_toggle(group: "InterpGroup", auto_activate: bool = True, pulse: float = 0.0) -> Optional[List[Tuple[float, bool]]]:
    """(time, on) states of the group's emitter from its Toggle track, or None without one.

    It starts as the particle system's bAutoActivate says. A track of nothing but "trigger" keys
    drives a one-shot effect (a muzzle flash, an explosion), which is over long before the
    cutscene fires it again: that one starts off, and each trigger shows as a `pulse`."""
    track = group.toggle_track
    if track is None:
        return None
    one_shot = all(k.action == "trigger" for k in track.toggle_keys)
    return switch_states(track.toggle_keys, auto_activate and not one_shot, pulse)


def _stage_camera_keys(props: PropertyCollection) -> List[StageCameraKey]:
    """BioEvtSysTrackSwitchCamera keys: m_aCameras[i] from m_aTrackKeys[i].fTime, by time."""
    out: List[StageCameraKey] = []
    for cam, key in zip(props.get("m_aCameras") or [], props.get("m_aTrackKeys") or []):
        if not isinstance(cam, PropertyCollection) or not isinstance(key, PropertyCollection):
            continue
        tag = cam.get("nmStageSpecificCam")
        if tag is None or str(tag) in ("", "None"):
            continue
        out.append(StageCameraKey(float(key.get("fTime", 0.0) or 0.0), str(tag)))
    out.sort(key=lambda k: k.time)
    return out


def _gesture_keys(props: PropertyCollection) -> List[GestureKey]:
    """BioEvtSysTrackGesture keys: m_aGestures[i] from m_aTrackKeys[i].fTime, by time. Keys the
    editor marked bInvalidData are left out."""
    out: List[GestureKey] = []

    def nm(v) -> str:
        return "" if v is None or str(v) == "None" else str(v)

    def fl(g: PropertyCollection, name: str, default: float) -> float:
        v = g.get(name, default)
        return float(v) if v is not None else default

    for g, key in zip(props.get("m_aGestures") or [], props.get("m_aTrackKeys") or []):
        if not isinstance(g, PropertyCollection) or not isinstance(key, PropertyCollection) or g.get("bInvalidData"):
            continue
        out.append(GestureKey(
            time=float(key.get("fTime", 0.0) or 0.0),
            gesture_set=nm(g.get("nmGestureSet")), gesture_anim=nm(g.get("nmGestureAnim")),
            pose_set=nm(g.get("nmPoseSet")), pose_anim=nm(g.get("nmPoseAnim")),
            transition_set=nm(g.get("nmTransitionSet")), transition_anim=nm(g.get("nmTransitionAnim")),
            play_rate=fl(g, "fPlayRate", 1.0), start_offset=fl(g, "fStartOffset", 0.0), end_offset=fl(g, "fEndOffset", 0.0),
            blend_in=fl(g, "fStartBlendDuration", 0.0), blend_out=fl(g, "fEndBlendDuration", 0.0),
            weight=fl(g, "fWeight", 1.0), transition_blend=fl(g, "fTransBlendTime", 0.0),
            one_shot=bool(g.get("bOneShotAnim")), chain_to_previous=bool(g.get("bChainToPrevious")),
            play_until_next=bool(g.get("bPlayUntilNext")), terminate_all=bool(g.get("bTerminateAllGestures")),
            snap_to_pose=bool(g.get("bSnapToPose")),
        ))
    out.sort(key=lambda k: k.time)
    return out


def _dof_keys(props: PropertyCollection) -> List[DofKey]:
    """BioEvtSysTrackDOF keys: m_aDOFData paired with m_aTrackKeys' times by index, sorted by time.
    The game's packages spell out every field; vFocusPosition is zero in all 1,419 keys, so the
    focus is always a distance."""
    datas = [d for d in (props.get("m_aDOFData", []) or []) if isinstance(d, PropertyCollection)]
    times = [k for k in (props.get("m_aTrackKeys", []) or []) if isinstance(k, PropertyCollection)]

    def f(pc: PropertyCollection, name: str, default: float = 0.0) -> float:
        v = pc.get(name, default)
        return float(v) if isinstance(v, (int, float)) else default

    out = [
        DofKey(
            time=f(tk, "fTime"),
            enabled=bool(d.get("bEnableDOF", False)),
            focus_distance=f(d, "fFocusDistance"),
            inner_radius=f(d, "fFocusInnerRadius"),
            near_blur=f(d, "fMaxNearBlurAmount"),
            far_blur=f(d, "fMaxFarBlurAmount"),
            kernel=f(d, "fBlurKernelSize"),
            falloff=f(d, "fFalloffExponent", 2.0),
            blend=f(d, "fInterpolateSeconds"),
        )
        for d, tk in zip(datas, times)
    ]
    out.sort(key=lambda k: k.time)
    return out


def parse_track(pkg: ME3Package, exp: ExportEntry) -> InterpTrack:
    props = export_properties_inherited(pkg, exp)
    tr = InterpTrack(
        uindex=exp.uindex,
        class_name=exp.class_name,
        title=str(props.get("TrackTitle", "") or ""),
        disabled=bool(props.get("bDisableTrack", False)),
    )
    if "AnimSeqs" in props:
        tr.anim_keys = _anim_keys(props)
    if "PosTrack" in props or "EulerTrack" in props:
        tr.pos_curve = parse_curve(props.get("PosTrack"), vector=True)
        tr.euler_curve = parse_curve(props.get("EulerTrack"), vector=True)
        tr.move_frame = str(props.get("MoveFrame", "IMF_World"))
        tr.rot_mode = str(props.get("RotMode", "IMR_Keyframed"))
        look = props.get("LookAtGroupName")
        tr.look_at_group = str(look) if look is not None and str(look) != "None" else ""
    if "PropertyName" in props:
        tr.property_name = str(props.get("PropertyName"))
    if "ParamName" in props and not tr.property_name:
        tr.property_name = str(props.get("ParamName"))
    if "FloatTrack" in props:
        tr.float_curve = parse_curve(props.get("FloatTrack"))
    if "VectorTrack" in props:
        tr.vector_curve = parse_curve(props.get("VectorTrack"), vector=True)
    if "m_aLightingKeys" in props:
        tr.lighting_keys = parse_lighting_keys(props)
    if "m_aDOFData" in props:
        tr.dof_keys = _dof_keys(props)
    if "m_aCameras" in props:
        tr.stage_camera_keys = _stage_camera_keys(props)
    tr.toggle_keys = _switch_keys(props.get("ToggleTrack"), "ToggleAction", "ETTA_Off")
    tr.visibility_keys = _switch_keys(props.get("VisibilityTrack"), "Action", "EVTA_Hide")
    if "nmStartingPoseAnim" in props or "m_aGestures" in props:
        name = lambda v: "" if v is None or str(v) == "None" else str(v)  # noqa: E731
        tr.pose_set = name(props.get("nmStartingPoseSet"))
        tr.pose_anim = name(props.get("nmStartingPoseAnim"))
        tr.pose_offset = float(props.get("m_fStartPoseOffset", 0.0) or 0.0)
        tr.find_actor = name(props.get("m_nmFindActor"))
        tr.find_by_pin = str(props.get("m_eFindActorMode", "")).endswith("UseObjectPinForActor")
        tr.actor_tag = name(props.get("sActorTag"))
    if "m_aGestures" in props:
        tr.gesture_keys = _gesture_keys(props)
    cond = props.get("ActiveCondition")
    if cond is not None and str(cond) not in ("None", "ETAC_Always"):
        tr.active_condition = str(cond)
    if exp.class_name == "InterpTrackFade" and not tr.property_name:
        tr.property_name = "Fade"
    for c in props.get("CutTrack", []) or []:
        if isinstance(c, PropertyCollection):
            tr.cuts.append(
                CutKey(
                    time=float(c.get("Time", 0.0)),
                    target_group=str(c.get("TargetCamGroup", "None")),
                    transition=float(c.get("TransitionTime", 0.0)),
                )
            )
    return tr


def parse_group(pkg: ME3Package, exp: ExportEntry) -> InterpGroup:
    props = export_properties_inherited(pkg, exp)
    name = props.get("GroupName")
    grp = InterpGroup(
        uindex=exp.uindex,
        name=str(name) if name is not None else ("Director" if exp.class_name == "InterpGroupDirector" else _obj_name(exp)),
        class_name=exp.class_name,
        anim_sets=_uids(props.get("GroupAnimSets")),
        find_actor=str(props.get("m_nmSFXFindActor", "") or ""),
    )
    if grp.find_actor == "None":
        grp.find_actor = ""
    for uid in _uids(props.get("InterpTracks")):
        t_exp = pkg.get_export(uid) if uid > 0 else None
        if t_exp is not None:
            grp.tracks.append(parse_track(pkg, t_exp))
    return grp


def _set_object_sources(pkg: ME3Package) -> Dict[int, List[int]]:
    """Kismet SeqAct_SetObject: Target variable uindex -> the Value variables copied into it at runtime.

    Cutscenes leave some group variables empty and fill them this way: the player
    (SeqVar_Player) for HMM_PC_ / HMF_PC_, or another variable's actor.
    """
    out: Dict[int, List[int]] = {}
    for exp in pkg.find_exports_by_class("SeqAct_SetObject"):
        try:
            props = export_properties_inherited(pkg, exp)
        except Exception:
            continue
        targets: List[int] = []
        values: List[int] = []
        for vl in props.get("VariableLinks", []) or []:
            if not isinstance(vl, PropertyCollection):
                continue
            desc = str(vl.get("LinkDesc", "") or "").lower()
            if desc == "target":
                targets.extend(_uids(vl.get("LinkedVariables")))
            elif desc == "value":
                values.extend(_uids(vl.get("LinkedVariables")))
        for t in targets:
            out.setdefault(t, []).extend(values)
    return out


# Outputs of a shared Kismet sequence that hold the player, by the label of the variable inside
# it. The second game's cutscenes take the player and the squad from one shared sequence
# (SequenceReference links PM, PF, H1M, H1F, ..., Player Pawn, First Henchman, ...): PM and PF
# copy SeqVar_Player for a male or a female Shepard (a BioSeqAct_PMCheckConditional picks which),
# Player Pawn is found in the squad's member list at runtime, and the henchmen are the runtime
# squad's (BioSeqAct_GetSquadInfo), which no data names.
PLAYER_OUTPUT_KINDS = {"pm": "HMM", "pf": "HMF", "player pawn": ""}


def _sequence_outputs(pkg: ME3Package) -> Dict[int, List[Tuple[int, str]]]:
    """Variable uindex -> the variables a Kismet sequence writes into it: [(SeqVar_External
    uindex, its lower-cased VariableLabel)].

    A sequence (or a SequenceReference playing a shared one) links an outside variable to its
    SeqVar_External through a variable link (LinkVar); when a SeqAct_SetObject inside writes that
    external, the outside variable is the sequence's output. Inputs (externals nothing inside
    writes) are left out, so a variable is never bound to what another caller passes in."""
    out = pkg.memo.get("sequence_outputs")
    if out is not None:
        return out  # type: ignore[return-value]
    out = {}
    written = {t for t in _set_object_sources(pkg)}
    externals: Dict[Tuple[int, str], ExportEntry] = {}
    for e in pkg.find_exports_by_class("SeqVar_External"):
        if e.uindex in written:
            externals[(e.outer_index, _obj_name(e).lower())] = e
    if externals:
        holders = list(pkg.find_exports_by_class("SequenceReference")) + list(pkg.find_exports_by_class("Sequence"))
        for h in holders:
            try:
                props = export_properties_inherited(pkg, h)
            except Exception:
                continue
            seq = props.get("oSequenceReference", 0) if h.class_name == "SequenceReference" else h.uindex
            if not isinstance(seq, int) or seq <= 0:
                continue
            for vl in props.get("VariableLinks", []) or []:
                if not isinstance(vl, PropertyCollection):
                    continue
                ext = externals.get((seq, str(vl.get("LinkVar", "") or "").lower()))
                if ext is None:
                    continue
                label = str(export_properties_inherited(pkg, ext).get("VariableLabel", "") or "").lower()
                for u in _uids(vl.get("LinkedVariables")):
                    out.setdefault(u, []).append((ext.uindex, label))
    pkg.memo["sequence_outputs"] = out
    return out


def _named_variables(pkg: ME3Package) -> Dict[Tuple[int, str], List[int]]:
    """(sequence uindex, lower-cased VarName) -> the variables with that name directly in it: what
    a SeqVar_ScopedNamed or SeqVar_Named (FindVarName) stands for."""
    out = pkg.memo.get("named_variables")
    if out is None:
        out = {}
        for e in pkg.exports:
            if not e.class_name.startswith(("SeqVar_", "BioSeqVar_", "SFXSeqVar_")) or e.class_name in ("SeqVar_ScopedNamed", "SeqVar_Named"):
                continue
            # VarName is rare: read it only from exports that have properties to read
            try:
                name = parse_export_properties(pkg, e)[0].get("VarName")
            except Exception:
                continue
            if name is not None and str(name) not in ("", "None"):
                out.setdefault((e.outer_index, str(name).lower()), []).append(e.uindex)
        pkg.memo["named_variables"] = out
    return out  # type: ignore[return-value]


def _named_sources(pkg: ME3Package, v_exp: ExportEntry, props: PropertyCollection) -> List[int]:
    """The variables a SeqVar_ScopedNamed / SeqVar_Named names: those with its FindVarName in its
    own sequence or the nearest enclosing one that has any (a SeqVar_Named searches the whole
    level: any sequence of the package, when its own chain has none)."""
    want = str(props.get("FindVarName", "") or "").lower()
    if want in ("", "none"):
        return []
    named = _named_variables(pkg)
    seq = v_exp.outer_index
    while seq > 0:
        hit = named.get((seq, want))
        if hit:
            return [u for u in hit if u != v_exp.uindex]
        s_exp = pkg.get_export(seq)
        seq = s_exp.outer_index if s_exp is not None and s_exp.class_name.endswith("Sequence") else 0
    if v_exp.class_name == "SeqVar_Named":
        return [u for (s, n), uids in named.items() if n == want for u in uids if u != v_exp.uindex]
    return []


def _variable_binding(pkg: ME3Package, var_uids: Sequence[int], set_sources: Optional[Dict[int, List[int]]] = None) -> GroupBinding:
    b = GroupBinding()
    seen = set()
    # (variable, reached through a sequence's output): what an output's chain finds is marked
    # (GroupBinding.from_outputs)
    todo: List[Tuple[int, bool]] = [(u, False) for u in var_uids]
    kinds: Set[str] = set()

    def push(uids: Iterable[int], via: bool) -> None:
        todo.extend((u, via) for u in uids)

    while todo:
        uid, via = todo.pop(0)
        if uid in seen:
            continue
        seen.add(uid)
        v_exp = pkg.get_export(uid) if uid > 0 else None
        if v_exp is None:
            continue
        cls = v_exp.class_name
        if cls == "SeqVar_Player":
            b.player = True
            continue
        vprops = export_properties_inherited(pkg, v_exp)
        if cls == "SFXSeqVar_Hench":
            # A squad mate: the first of these in the squad (m_aRealPriorities: hench_garrus,
            # hench_kaidan, ...); empty for "whoever is in the squad's first / second slot"
            for name in vprops.get("m_aRealPriorities") or []:
                if str(name) not in ("", "None") and str(name) not in b.tags:
                    b.tags.append(str(name))
                    b.from_outputs |= via
            continue
        if cls == "SeqVar_External":
            # A sequence's input: what its holder links to the variable outside
            push(_external_sources(pkg, v_exp, vprops), via)
            continue
        if cls in ("SeqVar_ScopedNamed", "SeqVar_Named"):
            # Stands for the variable of that name (VarName) in an enclosing sequence
            push(_named_sources(pkg, v_exp, vprops), via)
            continue
        obj = vprops.get("ObjValue", 0)
        tag = vprops.get("m_sObjectTagToFind")
        if isinstance(obj, int) and obj != 0:
            if obj not in b.actors:
                b.actors.append(obj)
                b.from_outputs |= via
        elif tag is not None and str(tag) != "None":
            if str(tag).lower() == "player":
                b.player = True  # the second game finds the player by its Tag
            elif str(tag) not in b.tags:
                b.tags.append(str(tag))
                b.from_outputs |= via
        else:
            # Empty in the package: filled at runtime by a SeqAct_SetObject, or as the output of
            # a sequence that writes it (the player from the second game's shared sequence)
            if set_sources:
                push(set_sources.get(uid, ()), via)
            for ext, label in _sequence_outputs(pkg).get(uid, ()):
                if label in PLAYER_OUTPUT_KINDS:
                    b.player = True
                    kinds.add(PLAYER_OUTPUT_KINDS[label])
                elif set_sources:
                    # What the sequence writes into it, in one branch or another: a variable
                    # bound in the package (a stunt actor, a placeholder), or another runtime source
                    push(set_sources.get(ext, ()), True)
    if b.player and len(kinds) == 1:
        b.player_kind = next(iter(kinds))
    return b


def _external_sources(pkg: ME3Package, ext: ExportEntry, props: PropertyCollection) -> List[int]:
    """The variables a SeqVar_External stands for: those its sequence's holder links to it.

    A Kismet sequence takes an outside variable through a SeqVar_External; the variable link
    naming it (LinkVar: SeqVar_External_0) is on the sequence itself or, for a shared sequence
    (the second game's prefab-like vignettes), on the SequenceReference that plays it."""
    seq_uid = props.get("ParentSequence", 0) or ext.outer_index
    if not isinstance(seq_uid, int) or seq_uid <= 0:
        return []
    refs = pkg.memo.get("sequence_references")
    if refs is None:
        refs = {}
        for e in pkg.find_exports_by_class("SequenceReference"):
            try:
                target = export_properties_inherited(pkg, e).get("oSequenceReference", 0)
            except Exception:
                continue
            if isinstance(target, int) and target > 0:
                refs.setdefault(target, []).append(e.uindex)
        pkg.memo["sequence_references"] = refs
    want = _obj_name(ext).lower()
    out: List[int] = []
    for holder in [seq_uid] + list(refs.get(seq_uid, ())):
        h_exp = pkg.get_export(holder)
        if h_exp is None:
            continue
        try:
            h_props = export_properties_inherited(pkg, h_exp)
        except Exception:
            continue
        for vl in h_props.get("VariableLinks", []) or []:
            if isinstance(vl, PropertyCollection) and str(vl.get("LinkVar", "")).lower() == want:
                out.extend(_uids(vl.get("LinkedVariables")))
    return out


def _seq_act_links(pkg: ME3Package) -> Dict[int, Tuple[int, Dict[str, List[int]], bool]]:
    """InterpData uindex -> (SeqAct_Interp uindex, {lower-cased link name: variable uindices},
    the action's bLooping)."""
    out: Dict[int, Tuple[int, Dict[str, List[int]], bool]] = {}
    for exp in pkg.exports:
        if not exp.class_name.endswith("SeqAct_Interp"):
            continue
        props = export_properties_inherited(pkg, exp)
        links: Dict[str, List[int]] = {}
        data_uid = 0
        for vl in props.get("VariableLinks", []) or []:
            if not isinstance(vl, PropertyCollection):
                continue
            desc = str(vl.get("LinkDesc", "") or "")
            uids = _uids(vl.get("LinkedVariables"))
            for u in uids:
                v = pkg.get_export(u) if u > 0 else None
                if v is not None and v.class_name == "InterpData":
                    data_uid = u
            links.setdefault(desc.lower(), []).extend(uids)
        if data_uid and data_uid not in out:
            out[data_uid] = (exp.uindex, links, bool(props.get("bLooping", False)))
    return out


def _cutscene_names(pkg: ME3Package, datas: Sequence[ExportEntry]) -> Dict[int, str]:
    """Name each InterpData after its Kismet sequence (ANIMCUTSCENE_proear_trial_reapers).

    Repeats get the InterpData's own name appended (Seq_Anderson_Finds_Corpse.InterpData_3), then
    their outers' names prepended until the names differ: two prefabs can each hold a
    PrefabSequence_5.InterpData_0 (AlliDropShip_Full.PrefabSequence_5.InterpData_0). Same full
    paths are told apart by export index (#701).
    """
    paths: Dict[int, List[str]] = {}  # innermost first: InterpData, its sequence, the sequence's outers
    for d in datas:
        path, e, seen = [], d, set()
        while e is not None and e.uindex not in seen:
            seen.add(e.uindex)
            path.append(_obj_name(e))
            e = pkg.get_export(e.outer_index) if e.outer_index > 0 else None
        paths[d.uindex] = path

    def named(u: int, depth: int) -> str:
        p = paths[u]
        if depth == 0:
            return p[1] if len(p) > 1 else p[0]
        return ".".join(reversed(p[: depth + 1]))

    names = {u: named(u, 0) for u in paths}
    depth = 0
    while True:
        counts: Dict[str, int] = {}
        for n in names.values():
            counts[n] = counts.get(n, 0) + 1
        dupes = [u for u, n in names.items() if counts[n] > 1]
        if not dupes:
            return names
        depth += 1
        grown = False
        for u in dupes:
            if depth < len(paths[u]):
                names[u] = named(u, depth)
                grown = True
        if not grown:
            for u in dupes:
                names[u] = f"{names[u]}#{u}"
            return names


def parse_cutscene(pkg: ME3Package, interp_data: Union[int, ExportEntry], _links=None, _names=None) -> Cutscene:
    exp = interp_data if isinstance(interp_data, ExportEntry) else pkg.get_export(interp_data)
    if exp is None or exp.class_name != "InterpData":
        raise ValueError(f"{interp_data} is not an InterpData export of {pkg.name}")
    props = export_properties_inherited(pkg, exp)
    links = _links if _links is not None else _seq_act_links(pkg)
    names = _names if _names is not None else _cutscene_names(pkg, cutscene_datas(pkg))
    seq_act, var_links, looping = links.get(exp.uindex, (0, {}, False))
    set_sources = _set_object_sources(pkg) if var_links else {}
    cs = Cutscene(
        name=names.get(exp.uindex, _obj_name(exp)),
        interp_uindex=exp.uindex,
        seq_act_uindex=seq_act,
        length=float(props.get("InterpLength", 0.0) or 0.0),
        looping=looping,
    )
    for uid in _uids(props.get("InterpGroups")):
        g_exp = pkg.get_export(uid) if uid > 0 else None
        if g_exp is None:
            continue
        grp = parse_group(pkg, g_exp)
        if grp.name.lower() in var_links:
            grp.binding = _variable_binding(pkg, var_links[grp.name.lower()], set_sources)
        for tr in grp.tracks:
            if not (tr.pose_anim or tr.gesture_keys):
                continue
            if tr.find_by_pin and tr.find_actor:
                tr.binding = _variable_binding(pkg, var_links.get(tr.find_actor.lower(), []), set_sources)
            elif tr.find_actor:
                tr.binding = GroupBinding(player=tr.find_actor.lower() == "player",
                                          tags=[] if tr.find_actor.lower() == "player" else [tr.find_actor])
            else:
                tr.binding = grp.binding
        cs.groups.append(grp)
    if "anchor" in var_links and cs.group("anchor") is None:
        cs.anchor = _variable_binding(pkg, var_links["anchor"], set_sources)
    return cs


# ---------------------------------------------------------------------------
# Actors and Move-track cameras
# ---------------------------------------------------------------------------

UE3_DEG = 65536.0 / 360.0  # FRotator units per degree

Placement = Tuple[Tuple[float, float, float], Tuple[float, float, float], float, Tuple[float, float, float]]


def actor_placement(pkg: ME3Package, actor_uid: int) -> Placement:
    """(Location, Rotation, DrawScale, DrawScale3D) of an actor export, with UE3's defaults."""
    info = actor_index(pkg).get(actor_uid)
    if info is not None:
        return info.location, info.rotation, info.draw_scale, info.draw_scale3d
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


def material_instance_of(pkg: ME3Package, actor_uid: int) -> int:
    """The MatInst (export or import uindex) of a MaterialInstanceActor, or 0."""
    exp = pkg.get_export(actor_uid) if actor_uid > 0 else None
    if exp is None or exp.class_name != "MaterialInstanceActor":
        return 0
    props, _ = parse_export_properties(pkg, exp)
    mi = props.get("MatInst", 0)
    return mi if isinstance(mi, int) else 0


def light_color(value: Sequence[float]) -> Tuple[float, float, float]:
    """A ColorProp key on LightColor as the linear colour the light ends up with.

    UE3 turns the key (a linear colour) into the FColor property with a 1/2.2 power, and the light
    reads the FColor back with a 2.2 power (level._srgb_byte_to_linear): the key itself, clamped to
    0..1, give or take the byte rounding."""
    return tuple(max(0.0, min(1.0, float(c))) for c in value[:3])  # type: ignore[return-value]


def find_tagged_actor(pkg: ME3Package, tag: str) -> int:
    """The first actor in one of the package's levels whose Tag is `tag` (case-insensitive), or 0.

    Groups that name their actor in m_nmSFXFindActor (or a BioSeqVar_ObjectFindByTag) are bound
    this way at runtime; the actor is often in another package of the map (locate_group_actor)."""
    want = tag.strip().lower()
    if not want:
        return 0
    return actor_tags(pkg).get(want, 0)


def actor_tags(pkg: ME3Package) -> Dict[str, int]:
    """Lower-cased Tag -> the first actor of the package's levels with it."""
    tags = pkg.memo.get("actor_tags")
    if tags is None:
        tags = {}
        for info in actor_index(pkg).values():
            if info.tag:
                tags.setdefault(info.tag.lower(), info.uindex)
        pkg.memo["actor_tags"] = tags
    return tags  # type: ignore[return-value]


def map_tagged_actor(resolver, names: Iterable[str], tags: Sequence[str]) -> Optional[Tuple[ME3Package, int]]:
    """(package, uindex) of the first actor tagged with one of `tags` in the packages `names`
    (in order; a map's levels, see AssetResolver.map_packages), or None.

    Each package's tags are kept by the resolver (AssetResolver.derived), so a lookup loads a
    package only the first time it is asked, and then only the one it finds the actor in. A
    conversation looked up its stage and performers across the whole map for every line, and
    with the map past the import's cache budget (the Normandy's 106 packages) it read all of
    them from disk again each time."""
    want = [t.strip().lower() for t in tags if t and t.strip()]
    if not want:
        return None
    index = resolver.derived.setdefault("actor_tags", {})
    for name in names:
        key = name.lower()
        known = index.get(key)
        if known is None:
            pkg = resolver.get_package(name)
            known = index[key] = dict(actor_tags(pkg)) if pkg is not None else {}
        for t in want:
            uid = known.get(t)  # type: ignore[union-attr]
            if uid:
                pkg = resolver.get_package(name)
                if pkg is not None:
                    return pkg, uid
    return None


# Squad mates are given to a level at runtime: each is placed, alone, in its own henchman package
# (BioH_<Name>_00, a small level the game streams in), as the pawn whose tag the cutscenes and
# conversations find it by (hench_liara -> BioH_Liara_00; the second game's pawns carry the tag,
# the third game's don't).
SQUAD_TAG_PREFIX = "hench_"


def squad_package_names(tag: str) -> List[str]:
    """The henchman packages a squad mate's tag (hench_<name>) may be placed in, first choice
    first; [] for any other tag."""
    t = tag.strip()
    if not t.lower().startswith(SQUAD_TAG_PREFIX) or len(t) <= len(SQUAD_TAG_PREFIX):
        return []
    name = t[len(SQUAD_TAG_PREFIX):]
    return [f"BioH_{name}_00", f"BioH_{name}"]


def _is_pawn_class(class_name: str) -> bool:
    low = class_name.lower()
    return low.startswith(("sfxpawn_", "biopawn")) and "behavior" not in low


def find_squad_member(resolver, tag: str) -> Optional[Tuple[ME3Package, int]]:
    """(henchman package, export uindex) of the squad mate `tag` names (hench_liara): the actor
    with that tag in its henchman package, else the package's one placed pawn. The first game
    has no henchman packages: there it is the squad mate's pawn type (hench_asari in
    BIOG_Asari_Hench_C), whose appearance gives its meshes (appearance.py). None when the tag
    isn't a squad mate's or the game has no such package."""
    if resolver is None:
        return None
    if getattr(getattr(resolver, "game", None), "number", 0) == 1:
        hit = find_squad_type(resolver, tag)
        return (hit[0], hit[1].uindex) if hit is not None else None
    for name in squad_package_names(tag):
        try:
            pkg = resolver.get_package(name)
        except Exception:
            pkg = None
        if pkg is None:
            continue
        uid = find_tagged_actor(pkg, tag)
        if uid:
            return pkg, uid
        pawns = [i.uindex for i in actor_index(pkg).values() if _is_pawn_class(i.class_name)]
        if pawns:
            return pkg, pawns[0]
    return None


def group_actor(pkg: ME3Package, group: InterpGroup) -> int:
    """Export uindex of the actor `group` drives, found in `pkg`, or 0."""
    for uid in group.binding.actors:
        if uid > 0:
            return uid
    for tag in ([group.find_actor] if group.find_actor else []) + group.binding.tags:
        uid = find_tagged_actor(pkg, tag)
        if uid:
            return uid
    return 0


def locate_group_actor(
    pkg: ME3Package, group: InterpGroup, siblings: Iterable[ME3Package] = ()
) -> Optional[Tuple[ME3Package, int]]:
    """(package, export uindex) of the actor `group` drives: bound or tagged in `pkg`, else tagged
    in one of `siblings`, the other packages of the map (a lazy iterable: it is only walked when
    the actor isn't in `pkg`). None for the player and for actors the game spawns at runtime."""
    uid = group_actor(pkg, group)
    if uid:
        return pkg, uid
    tags = ([group.find_actor] if group.find_actor else []) + group.binding.tags
    if not tags or group.binding.player or group.find_actor.lower() == "player":
        return None
    for other in siblings:
        if other is pkg:
            continue
        for tag in tags:
            uid = find_tagged_actor(other, tag)
            if uid:
                return other, uid
    return None


def _actor_fov(pkg: ME3Package, actor_uid: int) -> Optional[float]:
    exp = pkg.get_export(actor_uid) if actor_uid > 0 else None
    if exp is None:
        return None
    props, _ = parse_export_properties(pkg, exp)
    v = props.get("FOVAngle")
    # Some camera actors store 0 (their cutscene's FOVAngle track sets the real value)
    return float(v) if isinstance(v, (int, float)) and v > 0.0 else None


def look_at_rotator(eye: Sequence[float], target: Sequence[float]) -> Tuple[float, float, float]:
    """FVector::Rotation of target - eye: the (pitch, yaw, 0) rotator, in UE3 units, that looks at it."""
    dx, dy, dz = (target[0] - eye[0]), (target[1] - eye[1]), (target[2] - eye[2])
    yaw = math.degrees(math.atan2(dy, dx))
    pitch = math.degrees(math.atan2(dz, math.hypot(dx, dy)))
    return (pitch * UE3_DEG, yaw * UE3_DEG, 0.0)


def _move_matrix(track: InterpTrack, t: float, base: Optional[Tuple[float, ...]]) -> Tuple[float, ...]:
    """The actor's UE3 matrix at `t` from its Move track: the key's location and rotation, on top of
    `base` (the initial placement or the anchor) unless the track is in world space."""
    pos = track.pos_curve.eval(t, (0.0, 0.0, 0.0)) if track.pos_curve else (0.0, 0.0, 0.0)
    eul = track.euler_curve.eval(t, (0.0, 0.0, 0.0)) if track.euler_curve else (0.0, 0.0, 0.0)
    m = compose_ue3_matrix(tuple(pos), euler_to_rotator(tuple(eul)))
    return mul_ue3_row_matrices(m, base) if base is not None else m


def anchor_matrix(pkg: ME3Package, cs: Cutscene) -> Tuple[Optional[Tuple[float, ...]], str, str]:
    """The SeqAct_Interp's Anchor actor, which IMF_AnchorObject Move tracks are keyed on top of:
    (its UE3 matrix or None, its name, why it is unknown or "")."""
    if cs.anchor_world is not None:
        return cs.anchor_world, cs.anchor_name, ""
    a = cs.anchor
    if a.player:
        return None, "", "keyed relative to the player"
    uid = next((u for u in a.actors if u > 0), 0)
    if not uid:
        for tag in a.tags:
            uid = find_tagged_actor(pkg, tag)
            if uid:
                break
    if not uid:
        return None, "", "keyed relative to an Anchor actor not in this package"
    loc, rot, _, _ = actor_placement(pkg, uid)
    return compose_ue3_matrix(loc, rot), _obj_name(pkg.get_export(uid)), ""


def _move_base(pkg: ME3Package, cs: Cutscene, group: InterpGroup, track: InterpTrack) -> Tuple[Optional[Tuple[float, ...]], str, str]:
    """What `track`'s keys sit on: (UE3 matrix or None for world space, its actor's name, why it is
    unknown or "")."""
    if track.move_frame == "IMF_RelativeToInitial":
        uid = group_actor(pkg, group)
        if not uid:
            tag = group.tag
            return None, "", (f"keyed relative to actor '{tag}', not in this package" if tag
                              else "keyed relative to an actor the cutscene is given at runtime")
        loc, rot, _, _ = actor_placement(pkg, uid)
        return compose_ue3_matrix(loc, rot), _obj_name(pkg.get_export(uid)), ""
    if track.move_frame == "IMF_AnchorObject":
        return anchor_matrix(pkg, cs)
    return None, "", ""


def group_location_fn(pkg: ME3Package, cs: Cutscene, group: InterpGroup) -> Optional[Callable[[float], Tuple[float, float, float]]]:
    """t -> UE3 world location of `group`'s actor (its Move track, else where the actor stands), or None."""
    track = group.move_track
    if track is not None and (track.pos_curve or track.euler_curve):
        base, _, why = _move_base(pkg, cs, group, track)
        if why:
            return None

        def located(t: float) -> Tuple[float, float, float]:
            m = _move_matrix(track, t, base)
            return (m[12], m[13], m[14])
        return located
    uid = group_actor(pkg, group)
    if not uid:
        return None
    loc = tuple(actor_placement(pkg, uid)[0])
    return lambda t: loc  # type: ignore[return-value]


@dataclass(slots=True)
class MoveCamera:
    """A camera keyed with its own InterpTrackMove, ready to evaluate.

    The keys are the camera actor's location and rotation: in world space (IMF_World), on top of
    the actor's own placement (IMF_RelativeToInitial) or on top of the SeqAct_Interp's Anchor actor
    (IMF_AnchorObject). A UE3 camera looks down its +X with +Z up. With IMR_LookAtGroup the camera
    aims at another group's actor instead of following its EulerTrack.
    """

    rig: CameraRig
    track: InterpTrack
    base: Optional[Tuple[float, ...]] = None  # UE3 matrix the keys sit on; None: world space
    base_name: str = ""  # the actor the keys sit on
    default_fov: float = DEFAULT_FOV  # the camera actor's FOVAngle, used without an FOVAngle track
    look_at: Optional[Callable[[float], Tuple[float, float, float]]] = None
    look_at_missing: str = ""  # an IMR_LookAtGroup target that couldn't be placed (EulerTrack used)

    def fov_at(self, t: float) -> float:
        if self.rig.fov_track is None:
            return self.default_fov
        return float(self.rig.fov_track.float_curve.eval(t, self.default_fov))  # type: ignore[arg-type]

    def matrix_at(self, t: float) -> Tuple[float, ...]:
        """The camera actor's UE3 world matrix (row-major, no scale) at `t`."""
        m = _move_matrix(self.track, t, self.base)
        if self.look_at is not None:
            eye = (m[12], m[13], m[14])
            m = compose_ue3_matrix(eye, look_at_rotator(eye, self.look_at(t)))
        return m


def resolve_move_camera(pkg: ME3Package, cs: Cutscene, rig: CameraRig) -> Tuple[Optional[MoveCamera], str]:
    """(MoveCamera, "") for a "move" rig, or (None, why it can't be placed)."""
    group = rig.camera_group
    track = group.move_track
    if rig.kind != "move" or track is None:
        return None, "not a Move-track camera"
    base, base_name, why = _move_base(pkg, cs, group, track)
    if why:
        return None, why
    cam = MoveCamera(rig, track, base, base_name)
    uid = group_actor(pkg, group)
    fov = _actor_fov(pkg, uid) if uid else None
    if fov is not None:
        cam.default_fov = fov
    if track.rot_mode == "IMR_LookAtGroup" and track.look_at_group:
        target = cs.group(track.look_at_group)
        fn = group_location_fn(pkg, cs, target) if target is not None and target is not group else None
        if fn is None:
            cam.look_at_missing = track.look_at_group
        cam.look_at = fn
    return cam, ""


def in_prefab(pkg: ME3Package, exp: ExportEntry) -> bool:
    """True for an export inside a Prefab: a prefab's own Kismet sequence, or one of the earlier
    versions of it that the package keeps as its archetypes. The game never plays these: a level
    plays the copy its PrefabInstance made (Main_Sequence.Prefabs.<prefab>_Seq), bound to the
    level's actors, while the prefab's own binds the prefab's archetype actors."""
    seen = set()
    e: Optional[ExportEntry] = exp
    while e is not None and e.uindex not in seen:
        seen.add(e.uindex)
        if e.class_name == "Prefab":
            return True
        e = pkg.get_export(e.outer_index) if e.outer_index > 0 else None
    return False


def cutscene_datas(pkg: ME3Package) -> List[ExportEntry]:
    """The package's InterpData that a level can play: all but those of prefab templates (in_prefab).
    BioD_Cat002_100Intro holds 19 versions of two shuttle prefabs' sequences and plays one copy."""
    memo = pkg.memo.get("cutscene_datas")
    if memo is None:
        memo = [d for d in pkg.find_exports_by_class("InterpData") if not in_prefab(pkg, d)]
        pkg.memo["cutscene_datas"] = memo
    return list(memo)


def parse_cutscenes(pkg: ME3Package) -> List[Cutscene]:
    datas = cutscene_datas(pkg)
    links = _seq_act_links(pkg)
    names = _cutscene_names(pkg, datas)
    return [parse_cutscene(pkg, d, links, names) for d in datas]


def list_cutscenes(pkg: ME3Package) -> List[CutsceneInfo]:
    """Every InterpData in the package with its length and how many cameras and cuts it has."""
    out = []
    for cs in parse_cutscenes(pkg):
        out.append(
            CutsceneInfo(
                name=cs.name,
                interp_uindex=cs.interp_uindex,
                length=cs.length,
                groups=len(cs.groups),
                cameras=sum(1 for r in cs.camera_rigs() if r.kind != "player"),
                cuts=len(cs.cuts),
            )
        )
    return out


def find_cutscene(infos: Sequence[CutsceneInfo], query: str) -> Tuple[Optional[CutsceneInfo], List[CutsceneInfo]]:
    """Pick a cutscene by name: an exact (case-insensitive) match wins, else a unique substring match.

    An empty query picks the only cutscene with a camera rig. Returns (match or None, candidates).
    """
    q = query.strip().lower()
    if not q:
        cands = [i for i in infos if i.cameras > 0]
    else:
        exact = [i for i in infos if i.name.lower() == q]
        if exact:
            return exact[0], exact
        cands = [i for i in infos if q in i.name.lower()]
    return (cands[0] if len(cands) == 1 else None), cands
