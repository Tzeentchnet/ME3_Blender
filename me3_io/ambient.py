"""Ambient poses: the idle a placed character or skeletal prop plays in the game.

Two sources, tried in this order:

- the third game's ambient performances, on stunt actors and pawns (below);
- the mesh's own animation node, on any skeletal mesh actor of the three games: the
  SkeletalMeshComponent's Animations is an AnimNodeSequence naming a sequence (AnimSeqName) of
  the component's AnimSets, where it starts (CurrentTime), its Rate, and whether it plays and
  loops (bPlaying, bLooping; a node that doesn't play holds the pose at CurrentTime). The Citadel's
  background crowds are SFXSkeletalMeshActors posed this way; shuttles and doors hold their
  states. A component without a node of its own plays its AnimTreeTemplate's idle
  (tree_idle_node): the second game's lite pawns (SFXSkeletalMeshActorMAT), the crowds of its
  bars, markets and wards.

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

import math
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from .animation import AnimSequenceData, _decode_sequence
from .package import ExportEntry, ME3Package
from .properties import PropertyCollection, parse_export_properties

GESTURE_MODULE_CLASS = "SFXModule_Gestures"
# Actor classes ambient_pose looks at: stunt actors and pawns carry a gesture module.
_ACTOR_TOKENS = ("stunt", "pawn")
_MAX_ARCHETYPE_DEPTH = 8
_MAX_TREE_DEPTH = 24
# A looping Matinee shorter than this (in sequence seconds; 0.07 s to 0.09 s in the game) only sets
# a pose: it is held, not looped over its two or three frames
MIN_LOOP_SPAN = 0.25
# Always-loaded packages that hold gesture sequences maps import without cooking them
FALLBACK_PACKAGES = ("GesturesConfig",)
# A pose plays on a rig only when at least this share of its sequence's tracks name the rig's
# bones. The generic conversation archetypes give every stunt actor the human standing idle
# (HMM_DL_StandingDefault DL_Idle, 110 tracks) as its default pose, the Atlases, Reapers, gunships,
# shuttles and weapons placed as stunt actors included: there the few bones sharing a human name
# (Pelvis, the hips and shoulders: 9 of the Atlas's 50) took human rotations and twisted the body.
# Over the third game's levels those fit 0 to 0.41 of the idle's tracks; humanoids fit 0.59 (geth,
# no face bones) to 1.0; the HoverCam's own two-track idle fits 0.5.
RIG_FIT_MIN = 0.5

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
    vignette: str = ""  # the looping Matinee (its Kismet sequence's name) that plays it
    # An AnimControl vignette: the seconds of the sequence each pass of the Matinee plays (its
    # InterpLength times the key's rate), from start_time; looping the key itself wraps within
    # them (span_wraps), else the last frame holds until the Matinee starts again (loop_clip)
    span: Optional[float] = None
    span_wraps: bool = False
    # Where the vignette puts the actor: its group's Move track at time 0, as the actor's UE3
    # row matrix (Location, Rotation, DrawScale); None leaves the actor where the level places it
    actor_matrix: Optional[Tuple[float, ...]] = None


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
    docstring): the looping Matinee vignette that drives it, else its ambient performance or
    default pose, else its mesh's animation node or tree; None when it has none of them."""
    race = (race or "HMM").upper()
    pose = vignette_pose(pkg, actor, resolver, race)
    if pose is None and is_ambient_actor_class(actor.class_name):
        pose = gesture_pose(pkg, actor, resolver, race)
    return pose if pose is not None else mesh_animation_pose(pkg, actor, resolver, race)


# ---------------------------------------------------------------------------
# Looping Matinee vignettes (the second game)
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _Vignette:
    """What a looping SeqAct_Interp plays on one actor."""

    cutscene: str
    kind: str  # "gesture" (a BioEvtSysTrackGesture's starting pose) or "anim control" (its first key)
    set_name: str  # the gesture set (HMM_WI_Asleep); "" for an AnimControl key
    sequence: str
    start: float  # seconds into the sequence
    rate: float = 1.0
    sets: Tuple[Ref, ...] = ()  # the AnimSets to look the sequence up in (AnimControl: GroupAnimSets)
    period: float = 0.0  # the Matinee's InterpLength
    key_looping: bool = False
    actor_matrix: Optional[Tuple[float, ...]] = None  # AmbientPose.actor_matrix


def _vignette_actor(pkg: ME3Package, binding) -> int:
    """The placed actor (an export of `pkg`) a group or track binding names, or 0."""
    from .matinee import find_tagged_actor

    if binding is None or binding.player:
        return 0
    for uid in binding.actors:
        if uid > 0:
            return uid
    for tag in binding.tags:
        uid = find_tagged_actor(pkg, tag)
        if uid:
            return uid
    return 0


def _vignette_placement(pkg: ME3Package, grp, uid: int) -> Optional[Tuple[float, ...]]:
    """The actor matrix `grp`'s keyed Move track gives actor `uid` when the Matinee starts: world
    keys (IMF_World), or keys on top of where the actor stands (IMF_RelativeToInitial). The track
    moves the group's own actor only; an anchored track (IMF_AnchorObject) is left out."""
    from .level import compose_ue3_matrix, mul_ue3_row_matrices
    from .matinee import actor_placement, euler_to_rotator

    mt = grp.keyed_move_track
    if mt is None or mt.move_frame not in ("IMF_World", "IMF_RelativeToInitial") or _vignette_actor(pkg, grp.binding) != uid:
        return None
    loc0, rot0, ds, ds3 = actor_placement(pkg, uid)
    pos = mt.pos_curve.eval(0.0, (0.0, 0.0, 0.0)) if mt.pos_curve else (0.0, 0.0, 0.0)
    eul = mt.euler_curve.eval(0.0, (0.0, 0.0, 0.0)) if mt.euler_curve else (0.0, 0.0, 0.0)
    m = compose_ue3_matrix(tuple(pos), euler_to_rotator(tuple(eul)), ds, ds3)
    if mt.move_frame == "IMF_RelativeToInitial":
        m = mul_ue3_row_matrices(m, compose_ue3_matrix(loc0, rot0, 1.0, (1.0, 1.0, 1.0)))
    return m


def vignettes(pkg: ME3Package, resolver=None) -> Dict[int, _Vignette]:
    """Actor uindex -> the looping vignette that drives it, for the package's looping
    SeqAct_Interps (memoized on the package).

    The second game's background characters are put to work by looping Matinee: a
    BioEvtSysTrackGesture names the pose the actor idles in (asleep, typing, rifle at the ready,
    sitting on a knee) for the actor its m_nmFindActor names, often through a shared sequence's
    SeqVar_External; an InterpTrackAnimControl plays sequences on a skeletal mesh actor (a
    gunship hovering, a mech's patrol). A gesture track wins over AnimControl keys on the same
    actor, and the first vignette over later ones (plot variants of the same scene)."""
    memo = pkg.memo.get("vignettes")
    if memo is not None:
        return memo
    from .matinee import cutscene_datas, parse_cutscene, _cutscene_names, _seq_act_links

    out: Dict[int, _Vignette] = {}
    links = _seq_act_links(pkg)
    datas = cutscene_datas(pkg)
    playable = {d.uindex for d in datas}  # not a prefab's template: its copy in the level plays
    looping = [d for d, (_sa, _l, loop) in links.items() if loop and d in playable]
    names = _cutscene_names(pkg, datas) if looping else {}
    for d in looping:
        try:
            cs = parse_cutscene(pkg, d, links, names)
        except Exception:
            continue
        for grp in cs.groups:
            for tr in grp.tracks:
                if tr.disabled or not tr.pose_anim:
                    continue
                uid = _vignette_actor(pkg, tr.binding)
                if uid and (uid not in out or out[uid].kind != "gesture"):
                    out[uid] = _Vignette(cs.name, "gesture", tr.pose_set, tr.pose_anim, tr.pose_offset,
                                         actor_matrix=_vignette_placement(pkg, grp, uid))
            at = grp.anim_track
            if at is None:
                continue
            uid = _vignette_actor(pkg, grp.binding)
            if not uid or uid in out:
                continue
            key = at.anim_keys[0]
            sets = tuple(r for r in (_resolve(pkg, u, resolver) for u in grp.anim_sets) if r is not None)
            out[uid] = _Vignette(cs.name, "anim control", "", key.seq_name, key.start_offset,
                                 key.play_rate if key.play_rate > 0 else 1.0, sets, cs.length, key.looping,
                                 _vignette_placement(pkg, grp, uid))
    pkg.memo["vignettes"] = out
    return out


def _gesture_sequence(pkg: ME3Package, set_name: str, seq_name: str, resolver) -> Optional[Ref]:
    """The cooked AnimSequence <set>_<sequence> (HMM_WI_Asleep_WI_AsleepIdle): in the package,
    else where the package's import of it leads (the map's persistent level cooks the sequences
    its design levels share), else in the always-loaded gesture packages."""
    want = f"{set_name}_{seq_name}".lower()
    for e in pkg.find_exports_by_class("AnimSequence"):
        if e.object_name.lower() == want:
            return (pkg, e)
    if resolver is not None:
        for imp in pkg.imports:
            if imp.object_name.lower() == want and imp.class_name == "AnimSequence":
                res = resolver.resolve_object(pkg, imp.uindex)
                if res is not None and res[1] is not None:
                    return res
        for name in FALLBACK_PACKAGES:
            f_pkg = resolver.get_package(name)
            if f_pkg is None:
                continue
            for e in f_pkg.find_exports_by_class("AnimSequence"):
                if e.object_name.lower() == want:
                    return (f_pkg, e)
    return None


def vignette_pose(pkg: ME3Package, actor: ExportEntry, resolver=None, race: str = "HMM") -> Optional[AmbientPose]:
    """The pose the looping Matinee vignette driving `actor` loops (vignettes), or None."""
    vig = vignettes(pkg, resolver).get(actor.uindex)
    if vig is None:
        return None
    race = (race or "HMM").upper()
    if vig.kind == "gesture":
        found = None
        if vig.set_name.upper().startswith("HMM_") and race != "HMM":
            copy = _race_copy([pkg], race, vig.set_name, vig.sequence)
            if copy is not None:
                found = (f"{race}_{vig.set_name[4:]}", copy, True)
        if found is None:
            ref = _gesture_sequence(pkg, vig.set_name, vig.sequence, resolver)
            if ref is None:
                return None
            found = (vig.set_name, ref, False)
    else:
        ref = _find_in_sets(vig.sets, "", vig.sequence, resolver)
        if ref is None:
            return None
        found = (vig.sets[0][1].object_name if vig.sets else "", ref, False)
        span = vig.period * vig.rate
        if span < MIN_LOOP_SPAN:  # a Matinee that only sets a pose (a corpse's, a prop's state)
            return AmbientPose(found[0], vig.sequence, found[1], "", f"vignette {vig.kind}", found[2],
                               start_time=vig.start, playing=False, looping=False, vignette=vig.cutscene,
                               actor_matrix=vig.actor_matrix)
        return AmbientPose(found[0], vig.sequence, found[1], "", f"vignette {vig.kind}", found[2],
                           start_time=vig.start, rate=vig.rate, vignette=vig.cutscene,
                           span=span, span_wraps=vig.key_looping, actor_matrix=vig.actor_matrix)
    return AmbientPose(found[0], vig.sequence, found[1], "", f"vignette {vig.kind}", found[2],
                       start_time=vig.start, rate=vig.rate, vignette=vig.cutscene, actor_matrix=vig.actor_matrix)


def _is_sequence_node(class_name: str) -> bool:
    return "animnodeseq" in class_name.lower()  # AnimNodeSequence and the games' subclasses


def _child_anims(node: Ref) -> List[Tuple[int, float]]:
    """(child node uindex, the child's Weight) for each child of a blend node."""
    out = []
    for ch in _props(node).get("Children") or []:
        if isinstance(ch, PropertyCollection):
            out.append((ch.get("Anim", 0) or 0, float(ch.get("Weight", 0.0) or 0.0)))
    return out


def tree_idle_node(tree: Ref, resolver=None) -> Optional[Tuple[Ref, bool]]:
    """The sequence node an AnimTree idles on, and whether a BioAnimNodeRandom plays it.

    The second game's lite pawns (SFXSkeletalMeshActorMAT, its bars' and markets' crowds) have no
    animation node of their own: their mesh's AnimTreeTemplate (BIOG_AnimTree_LitePawn) is a
    BioAnimNodeBlendByAction whose Posture child is a BioAnimNodeRandom ("AmbientTwitches") over
    the idle and its twitches, or, for the dead, a lone sequence node. From the root, a random
    node passes on the child it picks most often (RandomInfo's Chance: the idle 10, each twitch
    1), any other node its heaviest child (the template's saved Weight: the action node's Posture),
    the first one that has a node when none weighs anything.
    """
    node: Optional[Ref] = tree
    under_random = False
    for _ in range(_MAX_TREE_DEPTH):
        if node is None:
            return None
        if _is_sequence_node(node[1].class_name):
            return node, under_random
        try:
            children = _child_anims(node)
        except Exception:
            return None
        if not any(uid for uid, _w in children):
            return None
        if "random" in node[1].class_name.lower():
            info = _props(node).get("RandomInfo") or []
            chance = [float(ri.get("Chance", 0.0) or 0.0) if isinstance(ri, PropertyCollection) else 0.0 for ri in info]
            weight = lambda i: chance[i] if i < len(chance) else 0.0  # noqa: E731
            under_random = True
        else:
            weight = lambda i: children[i][1]  # noqa: E731
        with_node = [i for i, (uid, _w) in enumerate(children) if uid]
        best = max(with_node, key=lambda i: (weight(i), -i))
        node = _resolve(node[0], children[best][0], resolver)
    return None


def mesh_animation_pose(pkg: ME3Package, actor: ExportEntry, resolver=None, race: str = "HMM") -> Optional[AmbientPose]:
    """The sequence the actor's SkeletalMeshComponent's AnimNodeSequence names, with its settings;
    for a component without one, the idle its AnimTreeTemplate plays (tree_idle_node)."""
    chain = _archetype_chain((pkg, actor), resolver)
    owner, comp_uid = _first(chain, "SkeletalMeshComponent")
    comp = _resolve(owner[0], comp_uid, resolver) if owner is not None else None
    if comp is None:
        return None
    c_chain = _archetype_chain(comp, resolver)
    n_owner, node_uid = _first(c_chain, "Animations")
    source, under_random = "mesh animation", False
    if n_owner is not None and node_uid:
        node = _resolve(n_owner[0], node_uid, resolver)
    else:  # no node (the engine's default is none): the tree's
        t_owner, tree_uid = _first(c_chain, "AnimTreeTemplate")
        tree = _resolve(t_owner[0], tree_uid, resolver) if t_owner is not None else None
        found_node = tree_idle_node(tree, resolver) if tree is not None else None
        node, under_random = found_node if found_node is not None else (None, False)
        source = "anim tree"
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
    if under_random:
        # The random node plays its pick and picks again when it ends: the idle loops. Every lite
        # pawn of a tree shares its node, so its saved CurrentTime would put them in step: the
        # builder takes a phase from the actor's name, as for a gesture idle.
        return AmbientPose(found[0], seq_name, found[1], "", source, found[2], rate=rate if rate > 0 else 1.0)
    return AmbientPose(
        found[0], seq_name, found[1], "", source, found[2],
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
    # The always-loaded copy first (GesturesConfig has the gesture sets' bone data that conversation
    # packages import from BIOG_HMM_DL_A and the like, which has no package of its own)
    uid = props.get("m_pBioAnimSetData", 0)
    data = _fallback(s_pkg, uid, resolver) or _resolve(s_pkg, uid, resolver) if isinstance(uid, int) and uid else None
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


def _sample(keys, at: float):
    """A track's value at source frame `at` (linear; quaternions along the short path,
    normalized), clamped to its first and last keys."""
    if len(keys) == 1 or at <= keys[0][0]:
        return keys[0][1]
    for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
        if t0 <= at <= t1:
            a = (at - t0) / (t1 - t0) if t1 > t0 else 0.0
            if len(v0) == 4 and sum(x * y for x, y in zip(v0, v1)) < 0:
                v1 = tuple(-x for x in v1)
            v = tuple(x + (y - x) * a for x, y in zip(v0, v1))
            if len(v) == 4:
                n = sum(x * x for x in v) ** 0.5 or 1.0
                v = tuple(x / n for x in v)
            return v
    return keys[-1][1]


def _source_fps(seq: AnimSequenceData) -> float:
    return seq.num_frames / seq.length if seq.length > 1e-6 and seq.num_frames > 0 else 30.0


def rig_fit(seq: AnimSequenceData, bone_names: Iterable[str]) -> float:
    """The share of the sequence's tracks whose bone the rig has (0 for a sequence with none)."""
    if not seq.tracks:
        return 0.0
    bones = set(bone_names)
    return sum(1 for t in seq.tracks if t.bone_name in bones) / len(seq.tracks)


def fits_rig(seq: AnimSequenceData, bone_names: Iterable[str]) -> bool:
    """Whether a pose's sequence was made for this rig: at least RIG_FIT_MIN of its tracks land
    on the rig's bones (see RIG_FIT_MIN)."""
    return rig_fit(seq, bone_names) >= RIG_FIT_MIN


def held_sequence(seq: AnimSequenceData, time: float) -> AnimSequenceData:
    """`seq` reduced to its pose at `time` seconds: one frame per track (a node that doesn't play)."""
    src_fps = _source_fps(seq)
    at = min(max(0.0, time * src_fps), max(0.0, seq.num_frames - 1.0))
    tracks = [
        type(t)(bone_name=t.bone_name,
                pos_keys=[(0.0, _sample(t.pos_keys, at))] if t.pos_keys else [],
                rot_keys=[(0.0, _sample(t.rot_keys, at))] if t.rot_keys else [])
        for t in seq.tracks
    ]
    return AnimSequenceData(seq.name, seq.sequence_name, 1.0 / src_fps, 1, 1.0, tracks, seq.additive)


def loop_clip(seq: AnimSequenceData, start: float, span: float, wraps: bool = False) -> AnimSequenceData:
    """What a looping Matinee shows of `seq` each pass: `span` seconds from `start`, one key a
    source frame. Past the sequence's end the last frame holds, or, when the AnimControl key
    loops (`wraps`), the sequence starts over from `start`. RateScale is left out: Matinee sets
    the position itself."""
    src_fps = _source_fps(seq)
    last = max(0.0, seq.num_frames - 1.0)
    first = min(max(0.0, start * src_fps), last)
    count = max(2, int(round(span * src_fps)) + 1)
    period = max(seq.num_frames - first, 1.0)  # a looping key wraps at the sequence's length
    ats = [first + math.fmod(k, period) if wraps else min(first + k, last) for k in range(count)]
    tracks = [
        type(t)(bone_name=t.bone_name,
                pos_keys=[(float(k), _sample(t.pos_keys, at)) for k, at in enumerate(ats)] if t.pos_keys else [],
                rot_keys=[(float(k), _sample(t.rot_keys, at)) for k, at in enumerate(ats)] if t.rot_keys else [])
        for t in seq.tracks
    ]
    return AnimSequenceData(seq.name, seq.sequence_name, count / src_fps, count, 1.0, tracks, seq.additive)


def ambient_poses(pkg: ME3Package, actors: Iterable[Tuple[ExportEntry, str]], resolver=None) -> Dict[int, AmbientPose]:
    """ambient_pose for each (actor, race) pair of a package, by actor uindex."""
    out: Dict[int, AmbientPose] = {}
    for actor, race in actors:
        pose = ambient_pose(pkg, actor, resolver, race)
        if pose is not None:
            out[actor.uindex] = pose
    return out
