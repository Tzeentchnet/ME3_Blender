"""Ambient poses: the idle a placed character or skeletal prop plays in the game.

Two sources, tried in this order:

- the third game's ambient performances, on stunt actors and pawns (below);
- the mesh's own animation node, on any skeletal mesh actor of the three games: the
  SkeletalMeshComponent's Animations is an AnimNodeSequence naming a sequence (AnimSeqName) of
  the component's AnimSets, where it starts (CurrentTime), its Rate, and whether it plays and
  loops (bPlaying, bLooping; a node that doesn't play holds the pose at CurrentTime). The Citadel's
  background crowds are SFXSkeletalMeshActors posed this way; shuttles and doors hold their
  states.

The third game animates the characters standing about its levels at run time, by Kismet, with
ambient performances. A placed SFXStuntActor (or pawn) has an SFXModule_Gestures among its
Modules. That module names the actor's performance (m_pPerfGameData, an SFXAmbPerfGameData,
mostly from BIOG_GesturesConfig) and may name a default pose (m_nmDefaultPoseAnim, found in
m_pDefaultPoseSet). A performance is a list of poses (m_aPoses), each an idle loop (nmAnimSet /
nmAnimSeq) with gestures and transitions to the other poses, a start pose (m_nStartPoseIndex;
-1 lets the game pick) and the BioDynamicAnimSets its animations come from (m_aAnimsets: an
AnimSet naming its gesture set in m_nmOrigSetName).

ambient_pose picks one looping idle per actor, from the data alone (the game's random pose and
gesture choices are left out):

1. the performance's pose whose idle is the actor's own default pose (m_nmDefaultPoseAnim set on
   the placed module, not inherited from its archetype): a console worker whose performance
   starts standing but whose default is the typing idle types;
2. else the performance's start pose, or its first pose when the game picks (-1);
3. else, with no performance, the module's default pose (its own or its archetype's).

Performances and default poses name the human male gesture sets (HMM_DL_StandingDefault) for
every body; the game plays its race's copy instead (HMF_, HSK_ for husks, KRO_, ...), cooked in
beside the original as <RACE>_<set>_<sequence>, when it has one. The race is the body mesh's
prefix (race_of_mesh). Mostly there is none (no turian or krogan copy of the standing idle exists
in the game): the body plays the human sequence its set names, by bone name, as in the game.

The generic standing idle (HMM_DL_StandingDefault DL_Idle) is cooked into few maps: the game
keeps it in GesturesConfig, which is read when a map doesn't have it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from .animation import AnimSequenceData, _decode_sequence
from .package import ExportEntry, ME3Package
from .properties import PropertyCollection, parse_export_properties

GESTURE_MODULE_CLASS = "SFXModule_Gestures"
# Actor classes ambient_pose looks at: stunt actors and pawns carry a gesture module.
_ACTOR_TOKENS = ("stunt", "pawn")
_MAX_ARCHETYPE_DEPTH = 8
# Always-loaded packages that hold gesture sequences maps import without cooking them
FALLBACK_PACKAGES = ("GesturesConfig",)

Ref = Tuple[ME3Package, ExportEntry]


@dataclass(slots=True)
class AmbientPose:
    """The idle an actor loops: an AnimSequence and where the choice came from."""

    anim_set: str  # the gesture set's name (HMM_DP_ArmsCross)
    sequence: str  # the sequence's name in it (DP_ArmsCrossedIdle)
    sequence_ref: Ref  # the AnimSequence export
    performance: str = ""  # the SFXAmbPerfGameData's name; "" for a default pose
    source: str = ""  # "own default pose", "start pose", "first pose", "default pose"
    race_copy: bool = False  # the body's race copy of an HMM set (HMF_, HSK_, KRO_, ...)
    # The mesh animation node's settings (a gesture idle loops from a phase of the importer's choice)
    start_time: Optional[float] = None  # seconds into the sequence (CurrentTime)
    playing: bool = True  # False: hold the pose at start_time
    looping: bool = True
    rate: float = 1.0


@dataclass(slots=True)
class AmbientSequence:
    """A decoded ambient idle, ready to key on an armature."""

    pose: AmbientPose
    seq: AnimSequenceData
    use_translation_bones: List[str]


def is_ambient_actor_class(actor_class: str) -> bool:
    """A class that can carry a gesture module (stunt actors, pawns)."""
    low = actor_class.lower()
    return "seq" not in low and any(t in low for t in _ACTOR_TOKENS)  # not Kismet actions (SFXSeqAct_ToggleCombatPawn)


def race_of_mesh(mesh_name: str) -> str:
    """The race code of a body mesh: its first name token (HMM_ARM_CTHb_MDL: HMM), the second for
    the Reapers' creatures (RPR_HSK_NKDa_MDL: HSK); asari use the female human skeleton (HMF)."""
    tokens = mesh_name.upper().split("_")
    code = tokens[1] if tokens[0] == "RPR" and len(tokens) > 1 else tokens[0]
    return "HMF" if code == "ASA" else code


def _name(v) -> str:
    return str(getattr(v, "name", v or ""))


def _resolve(pkg: ME3Package, uid: int, resolver) -> Optional[Ref]:
    if not isinstance(uid, int) or uid == 0:
        return None
    if resolver is not None:
        res = resolver.resolve_object(pkg, uid)
    else:
        res = (pkg, pkg.get_export(uid)) if uid > 0 else None
    if res is None or res[1] is None:
        return None
    return res


def _props(ref: Ref) -> PropertyCollection:
    return parse_export_properties(ref[0], ref[1])[0]


def _archetype_chain(ref: Ref, resolver) -> List[Tuple[Ref, PropertyCollection]]:
    """`ref` and its archetypes, with their properties, nearest first."""
    out: List[Tuple[Ref, PropertyCollection]] = []
    seen = set()
    cur: Optional[Ref] = ref
    while cur is not None and len(out) < _MAX_ARCHETYPE_DEPTH:
        key = (cur[0].name.lower(), cur[1].uindex)
        if key in seen:
            break
        seen.add(key)
        try:
            out.append((cur, _props(cur)))
        except Exception:
            break
        cur = _resolve(cur[0], cur[1].archetype_index, resolver)
    return out


def _first(chain: List[Tuple[Ref, PropertyCollection]], prop: str) -> Tuple[Optional[Ref], object]:
    """The first value of `prop` along an archetype chain, with the object that sets it."""
    for ref, p in chain:
        if prop in p:
            return ref, p.get(prop)
    return None, None


def gesture_module(pkg: ME3Package, actor: ExportEntry, resolver=None) -> Optional[Ref]:
    """The actor's SFXModule_Gestures (from its Modules, or its archetype's)."""
    chain = _archetype_chain((pkg, actor), resolver)
    owner, modules = _first(chain, "Modules")
    if owner is None or not isinstance(modules, list):
        return None
    for uid in modules:
        res = _resolve(owner[0], uid, resolver)
        if res is not None and res[1].class_name == GESTURE_MODULE_CLASS:
            return res
    return None


def _fallback(pkg: ME3Package, uid: int, resolver) -> Optional[Ref]:
    """An import the map doesn't cook, from the always-loaded gesture packages."""
    if uid >= 0 or resolver is None:
        return None
    path = pkg.get_full_object_path(uid)
    for name in FALLBACK_PACKAGES:
        f_pkg = resolver.get_package(name)
        exp = f_pkg.find_export_by_path(path) if f_pkg is not None else None
        if exp is not None:
            return (f_pkg, exp)
    return None


def _sequences_of_set(set_ref: Ref, resolver) -> Iterable[Ref]:
    try:
        props = _props(set_ref)
    except Exception:
        return
    for uid in props.get("Sequences") or []:
        # The always-loaded copy first: a miss in the resolver searches every package of the map
        res = _fallback(set_ref[0], uid, resolver) or _resolve(set_ref[0], uid, resolver)
        if res is not None and res[1].class_name == "AnimSequence":
            yield res


def _sequence_name(ref: Ref) -> str:
    try:
        return _name(_props(ref).get("SequenceName", ref[1].object_name))
    except Exception:
        return ref[1].object_name


def _find_in_sets(set_refs: Iterable[Ref], set_name: str, seq_name: str, resolver) -> Optional[Ref]:
    """The AnimSequence `seq_name` of the dynamic AnimSet whose original set is `set_name`
    (any set when `set_name` is empty)."""
    want_set = set_name.lower()
    want_seq = seq_name.lower()
    for s_ref in set_refs:
        try:
            orig = _name(_props(s_ref).get("m_nmOrigSetName", "")).lower()
        except Exception:
            continue
        if want_set and orig and orig != want_set:
            continue
        for q_ref in _sequences_of_set(s_ref, resolver):
            if q_ref[1].object_name.lower() == f"{orig}_{want_seq}" or _sequence_name(q_ref).lower() == want_seq:
                return q_ref
    return None


def _race_copy(pkgs: Iterable[ME3Package], race: str, set_name: str, seq_name: str) -> Optional[Ref]:
    """The race's copy of an HMM_ gesture set's sequence, if a package has it cooked in."""
    want = f"{race}_{set_name[4:]}_{seq_name}".lower()
    for p in pkgs:
        for e in p.find_exports_by_class("AnimSequence"):
            if e.object_name.lower() == want:
                return (p, e)
    return None


def _set_refs(owner: Ref, uids, resolver) -> List[Ref]:
    out = []
    for uid in uids or []:
        res = _resolve(owner[0], uid, resolver)
        if res is not None:
            out.append(res)
    return out


def choose_pose(idles: List[str], start: int, own_default: str = "") -> Tuple[int, str]:
    """Which of a performance's poses (their idle sequences' names) to show, and why: the one whose
    idle is the actor's own default pose, else the start pose, else the first (start -1: the game
    picks)."""
    if own_default:
        for i, name in enumerate(idles):
            if name.lower() == own_default.lower():
                return i, "own default pose"
    if 0 <= start < len(idles):
        return start, "start pose"
    return 0, "first pose"


def _pose_sequence(
    sets: List[Ref], set_name: str, seq_name: str, race: str, pkgs: List[ME3Package], resolver
) -> Optional[Tuple[str, Ref, bool]]:
    """(set played, AnimSequence, race copy?) for a pose of `set_name`, on a body of `race`."""
    if set_name.upper().startswith("HMM_") and race != "HMM":
        copy = _race_copy(pkgs, race, set_name, seq_name)
        if copy is not None:
            return f"{race}_{set_name[4:]}", copy, True
    ref = _find_in_sets(sets, set_name, seq_name, resolver)
    return (set_name, ref, False) if ref is not None else None


def ambient_pose(pkg: ME3Package, actor: ExportEntry, resolver=None, race: str = "HMM") -> Optional[AmbientPose]:
    """The idle `actor`, whose body is of `race` (race_of_mesh), plays (see the module
    docstring): its ambient performance or default pose, else its mesh's animation node; None
    when it has neither."""
    race = (race or "HMM").upper()
    pose = gesture_pose(pkg, actor, resolver, race) if is_ambient_actor_class(actor.class_name) else None
    return pose if pose is not None else mesh_animation_pose(pkg, actor, resolver, race)


def _is_sequence_node(class_name: str) -> bool:
    return "animnodeseq" in class_name.lower()  # AnimNodeSequence and the games' subclasses


def mesh_animation_pose(pkg: ME3Package, actor: ExportEntry, resolver=None, race: str = "HMM") -> Optional[AmbientPose]:
    """The sequence the actor's SkeletalMeshComponent's AnimNodeSequence names, with its settings."""
    chain = _archetype_chain((pkg, actor), resolver)
    owner, comp_uid = _first(chain, "SkeletalMeshComponent")
    comp = _resolve(owner[0], comp_uid, resolver) if owner is not None else None
    if comp is None:
        return None
    c_chain = _archetype_chain(comp, resolver)
    n_owner, node_uid = _first(c_chain, "Animations")
    node = _resolve(n_owner[0], node_uid, resolver) if n_owner is not None else None
    if node is None or not _is_sequence_node(node[1].class_name):
        return None
    n_chain = _archetype_chain(node, resolver)
    seq_name = _name(_first(n_chain, "AnimSeqName")[1])
    if not seq_name or seq_name.lower() == "none":
        return None
    s_owner, set_uids = _first(c_chain, "AnimSets")
    sets = _set_refs(s_owner, set_uids, resolver) if s_owner is not None else []
    if not sets:
        return None
    set_name = ""
    try:
        set_name = _name(_props(sets[0]).get("m_nmOrigSetName", "")) or sets[0][1].object_name
    except Exception:
        pass
    found = None
    if set_name.upper().startswith("HMM_") and race != "HMM":
        copy = _race_copy([pkg, sets[0][0]], race, set_name, seq_name)
        if copy is not None:
            found = (f"{race}_{set_name[4:]}", copy, True)
    if found is None:
        ref = _find_in_sets(sets, "", seq_name, resolver)
        if ref is None:
            return None
        found = (set_name, ref, False)
    rate = float(_first(n_chain, "Rate")[1] or 1.0)
    return AmbientPose(
        found[0], seq_name, found[1], "", "mesh animation", found[2],
        start_time=float(_first(n_chain, "CurrentTime")[1] or 0.0),
        playing=bool(_first(n_chain, "bPlaying")[1]),
        looping=bool(_first(n_chain, "bLooping")[1]),
        rate=rate if rate > 0 else 1.0,
    )


def gesture_pose(pkg: ME3Package, actor: ExportEntry, resolver=None, race: str = "HMM") -> Optional[AmbientPose]:
    """The idle the actor's gesture module gives it (the third game; see the module docstring)."""
    module = gesture_module(pkg, actor, resolver)
    if module is None:
        return None
    race = (race or "HMM").upper()
    chain = _archetype_chain(module, resolver)
    own = chain[0][1]
    own_default = _name(own.get("m_nmDefaultPoseAnim", ""))
    pkgs = [pkg] if module[0] is pkg else [pkg, module[0]]
    ds_owner, ds_uid = _first(chain, "m_pDefaultPoseSet")
    default_sets = _set_refs(ds_owner, [ds_uid], resolver) if ds_owner is not None else []

    perf_owner, perf_uid = _first(chain, "m_pPerfGameData")
    perf = _resolve(perf_owner[0], perf_uid, resolver) if perf_owner is not None else None
    if perf is not None:
        try:
            pp = _props(perf)
        except Exception:
            pp = None
        poses = list(pp.get("m_aPoses") or []) if pp is not None else []
        if poses:
            start = int(pp.get("m_nStartPoseIndex", 0) or 0)
            idx, source = choose_pose([_name(ps.get("nmAnimSeq")) for ps in poses], start, own_default)
            pose = poses[idx]
            set_name = _name(pose.get("nmAnimSet"))
            seq_name = _name(pose.get("nmAnimSeq"))
            # The actor's own default-pose set can hold the pose too
            sets = _set_refs(perf, pp.get("m_aAnimsets"), resolver) + default_sets
            found = _pose_sequence(sets, set_name, seq_name, race, pkgs + [p for p in (perf[0],) if p not in pkgs], resolver)
            if found is not None:
                return AmbientPose(found[0], seq_name, found[1], perf[1].object_name, source, found[2])

    # No performance (or its pose isn't cooked in): the module's default pose
    default_anim = _name(_first(chain, "m_nmDefaultPoseAnim")[1])
    if not default_anim or not default_sets:
        return None
    try:
        set_name = _name(_props(default_sets[0]).get("m_nmOrigSetName", ""))
    except Exception:
        set_name = ""
    found = _pose_sequence(default_sets, set_name, default_anim, race, pkgs, resolver)
    if found is None:
        return None
    return AmbientPose(found[0], default_anim, found[1], "", "default pose", found[2])


def load_ambient_sequence(pose: AmbientPose, resolver=None) -> AmbientSequence:
    """Decode the pose's AnimSequence, with the bone names of its BioAnimSetData."""
    s_pkg, s_exp = pose.sequence_ref
    props, r = parse_export_properties(s_pkg, s_exp)
    track_bones: List[str] = []
    use_trans: List[str] = []
    data = _resolve(s_pkg, props.get("m_pBioAnimSetData", 0), resolver)
    if data is not None:
        dp = _props(data)
        track_bones = [str(n) for n in dp.get("TrackBoneNames", [])]
        use_trans = [str(n) for n in dp.get("UseTranslationBoneNames", [])]
    outer = s_pkg.get_export(s_exp.outer_index) if s_exp.outer_index > 0 else None
    if not track_bones and outer is not None and "animset" in outer.class_name.lower():
        # A sequence inside its AnimSet (the second game): the set has the bone names
        op = _props((s_pkg, outer))
        track_bones = [str(n) for n in op.get("TrackBoneNames", [])]
        use_trans = [str(n) for n in op.get("UseTranslationBoneNames", [])]
        data = _resolve(s_pkg, op.get("m_pBioAnimSetData", 0), resolver)
        if not track_bones and data is not None:
            dp = _props(data)
            track_bones = [str(n) for n in dp.get("TrackBoneNames", [])]
            use_trans = use_trans or [str(n) for n in dp.get("UseTranslationBoneNames", [])]
    if not track_bones:
        uid = props.get("m_pBioAnimSetData", 0)
        what = s_pkg.get_full_object_path(uid) if isinstance(uid, int) and uid else "no BioAnimSetData"
        raise ValueError(f"{s_exp.object_name}: no bone names ({what} not found)")
    seq = _decode_sequence(s_pkg, s_exp, props, r, track_bones)
    return AmbientSequence(pose, seq, use_trans)


def held_sequence(seq: AnimSequenceData, time: float) -> AnimSequenceData:
    """`seq` reduced to its pose at `time` seconds: one frame per track (a node that doesn't play)."""
    src_fps = seq.num_frames / seq.length if seq.length > 1e-6 and seq.num_frames > 0 else 30.0
    at = min(max(0.0, time * src_fps), max(0.0, seq.num_frames - 1.0))

    def sample(keys):
        if not keys:
            return keys
        if len(keys) == 1 or at <= keys[0][0]:
            return [(0.0, keys[0][1])]
        for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
            if t0 <= at <= t1:
                a = (at - t0) / (t1 - t0) if t1 > t0 else 0.0
                if len(v0) == 4 and sum(x * y for x, y in zip(v0, v1)) < 0:
                    v1 = tuple(-x for x in v1)
                v = tuple(x + (y - x) * a for x, y in zip(v0, v1))
                if len(v) == 4:
                    n = sum(x * x for x in v) ** 0.5 or 1.0
                    v = tuple(x / n for x in v)
                return [(0.0, v)]
        return [(0.0, keys[-1][1])]

    tracks = [type(t)(bone_name=t.bone_name, pos_keys=sample(t.pos_keys), rot_keys=sample(t.rot_keys)) for t in seq.tracks]
    return AnimSequenceData(seq.name, seq.sequence_name, 1.0 / src_fps, 1, 1.0, tracks)


def ambient_poses(pkg: ME3Package, actors: Iterable[Tuple[ExportEntry, str]], resolver=None) -> Dict[int, AmbientPose]:
    """ambient_pose for each (actor, race) pair of a package, by actor uindex."""
    out: Dict[int, AmbientPose] = {}
    for actor, race in actors:
        pose = ambient_pose(pkg, actor, resolver, race)
        if pose is not None:
            out[actor.uindex] = pose
    return out
