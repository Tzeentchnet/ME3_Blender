"""Conversations: the BioConversation tree, its lines' Matinee, and the stage it plays on.

A conversation is started in the level package by a `SFXSeqAct_StartConversation` (the first
game: `BioSeqAct_StartConversation`), whose variable links name:

* `Conv`, an import of the `BioConversation`, which lives in the level's `_LOC_` package;
* `Stage`, the placed `BioStage` (bound, or found by its Tag);
* `Owner` and `Node1` to `Node11`, the actors who perform it: the player (`SeqVar_Player`), stunt
  actors placed in the level, squad mates by tag (`hench_*`, given at runtime);
* `Puppet*` and `Extras`.

The `BioConversation` holds entries (what the other characters say) and replies (what the player
says): each entry lists its replies (`ReplyListNew`, by index into `m_ReplyList`), each reply the
entries it leads to (`EntryList`), and `m_StartingList` names the entries it can open with. Which
branch plays is up to plot conditions this reader doesn't evaluate (default_path takes the first).

Each node's `nExportID` is the `m_nNodeID` of a `BioSeqEvt_ConvNode` in the conversation's
sequence (`MatineeSequence`; the first game's `m_pEvtSystemSeq`), which starts the line's
`SeqAct_Interp`: one `InterpData` per line, a cutscene like the others (matinee.py) except that

* its groups find their actors by name at runtime: `Owner`, `Player`, `Node1` ..., squad mates
  (`hench_*`) and level actors by tag;
* its empty `Anchor` link stands for the stage, so `IMF_AnchorObject` Move keys sit on it;
* a `BioEvtSysTrackSwitchCamera` (on the group named `Conversation`) picks the stage camera, which
  the view shows whenever the director cuts to that group, or always when the line has no cuts
  (view_cuts).

Everything here is Blender-independent; blender_import/conversation_builder.py builds the scene.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .matinee import TIME_EPS, Cutscene, GroupBinding, _obj_name, _set_object_sources, _uids, _variable_binding, find_tagged_actor
from .package import ExportEntry, ME3Package
from .properties import PropertyCollection, export_properties_inherited, parse_export_properties

START_CLASSES = ("SFXSeqAct_StartConversation", "BioSeqAct_StartConversation")
OWNER = -1  # nSpeakerIndex of the conversation's owner
PLAYER = -2  # ... and of the player


def _str_ref(v) -> int:
    """A StrRefProperty as an int (the parser gives its four bytes)."""
    if isinstance(v, (bytes, bytearray, memoryview)) and len(v) >= 4:
        return int.from_bytes(bytes(v[:4]), "little", signed=True)
    return int(v) if isinstance(v, int) else -1


def _name(v) -> str:
    return "" if v is None or str(v) == "None" else str(v)


# ---------------------------------------------------------------------------
# The tree
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class ConvNode:
    """An entry (`kind` "entry", spoken by `speaker`) or a reply (`kind` "reply", the player's)."""

    kind: str
    index: int
    export_id: int  # nExportID: the m_nNodeID of the line's BioSeqEvt_ConvNode
    links: List[int] = field(default_factory=list)  # entry: reply indices; reply: entry indices
    speaker: int = PLAYER  # OWNER, PLAYER or an index into the speaker list
    listener: int = OWNER
    text_ref: int = -1  # srText: the line's string in the game's talk tables
    ambient: bool = False
    non_text: bool = False
    interp_uindex: int = 0  # the line's InterpData in the conversation's package, 0 if none

    @property
    def label(self) -> str:
        """E3 for entry 3, R5 for reply 5."""
        return f"{'E' if self.kind == 'entry' else 'R'}{self.index}"


@dataclass(slots=True)
class Conversation:
    name: str  # the BioConversation's object name (cat002_shuttle_ride_m_dlg)
    uindex: int
    entries: List[ConvNode] = field(default_factory=list)
    replies: List[ConvNode] = field(default_factory=list)
    starting: List[int] = field(default_factory=list)  # entry indices
    speakers: List[str] = field(default_factory=list)  # tags, for speaker indices >= 0
    sequence_uindex: int = 0

    def node(self, label: str) -> Optional[ConvNode]:
        """The node labelled E<n> or R<n> (case ignored), or None."""
        low = label.strip().lower()
        if len(low) < 2 or low[0] not in "er" or not low[1:].isdigit():
            return None
        nodes = self.entries if low[0] == "e" else self.replies
        i = int(low[1:])
        return nodes[i] if 0 <= i < len(nodes) else None

    def speaker_name(self, node: ConvNode) -> str:
        """Who says the line: Owner, Player or a speaker tag."""
        if node.kind == "reply" or node.speaker == PLAYER:
            return "Player"
        if node.speaker == OWNER:
            return "Owner"
        return self.speakers[node.speaker] if 0 <= node.speaker < len(self.speakers) else f"Speaker{node.speaker}"

    def lines(self) -> List[ConvNode]:
        """The nodes with a Matinee, entries first."""
        return [n for n in self.entries + self.replies if n.interp_uindex]

    def default_path(self, max_nodes: int = 400) -> List[ConvNode]:
        """The conversation played through taking the first branch everywhere: the first starting
        entry, its first reply, that reply's first entry, ..., until a node has no link or comes
        round again. The game picks branches by plot conditions and the player's choices."""
        out: List[ConvNode] = []
        seen: Set[Tuple[str, int]] = set()
        node = self.entries[self.starting[0]] if self.starting and 0 <= self.starting[0] < len(self.entries) else None
        while node is not None and len(out) < max_nodes and (node.kind, node.index) not in seen:
            seen.add((node.kind, node.index))
            out.append(node)
            nxt = None
            targets = self.replies if node.kind == "entry" else self.entries
            for i in node.links:
                if 0 <= i < len(targets):
                    nxt = targets[i]
                    break
            node = nxt
        return out


def _entry(i: int, p: PropertyCollection) -> ConvNode:
    links = []
    for r in p.get("ReplyListNew") or []:
        if isinstance(r, PropertyCollection):
            links.append(int(r.get("nIndex", -1)))
    return ConvNode(
        "entry", i, int(p.get("nExportID", 0) or 0), links,
        speaker=int(p.get("nSpeakerIndex", OWNER)), listener=int(p.get("nListenerIndex", PLAYER)),
        text_ref=_str_ref(p.get("srText")), ambient=bool(p.get("bAmbient", False)),
        non_text=bool(p.get("bNonTextLine", False)),
    )


def _reply(i: int, p: PropertyCollection) -> ConvNode:
    return ConvNode(
        "reply", i, int(p.get("nExportID", 0) or 0), [int(x) for x in p.get("EntryList") or [] if isinstance(x, int)],
        speaker=PLAYER, listener=int(p.get("nListenerIndex", OWNER)),
        text_ref=_str_ref(p.get("srText")), ambient=bool(p.get("bAmbient", False)),
        non_text=bool(p.get("bNonTextLine", False)),
    )


def _in_sequence(pkg: ME3Package, exp: ExportEntry, seq_uid: int) -> bool:
    e, seen = exp, set()
    while e is not None and e.outer_index > 0 and e.uindex not in seen:
        seen.add(e.uindex)
        if e.outer_index == seq_uid:
            return True
        e = pkg.get_export(e.outer_index)
    return False


def _interp_data_of(pkg: ME3Package, act: ExportEntry) -> int:
    props = export_properties_inherited(pkg, act)
    for vl in props.get("VariableLinks") or []:
        if not isinstance(vl, PropertyCollection):
            continue
        for u in _uids(vl.get("LinkedVariables")):
            v = pkg.get_export(u) if u > 0 else None
            if v is not None and v.class_name == "InterpData":
                return u
    return 0


def _line_interps(pkg: ME3Package, seq_uid: int, max_hops: int = 4) -> Dict[int, int]:
    """m_nNodeID -> the InterpData its BioSeqEvt_ConvNode starts, for the events in sequence
    `seq_uid`: the first SeqAct_Interp along the event's output links (a Delay or a Gate may stand
    in between)."""
    out: Dict[int, int] = {}
    for evt in pkg.find_exports_by_class("BioSeqEvt_ConvNode"):
        if not _in_sequence(pkg, evt, seq_uid):
            continue
        props = export_properties_inherited(pkg, evt)
        node_id = int(props.get("m_nNodeID", 0) or 0)
        if not node_id or node_id in out:
            continue
        todo: List[Tuple[int, int]] = [(evt.uindex, 0)]
        seen: Set[int] = set()
        while todo:
            uid, hops = todo.pop(0)
            if uid in seen:
                continue
            seen.add(uid)
            op = pkg.get_export(uid)
            if op is None:
                continue
            if uid != evt.uindex and op.class_name.endswith("SeqAct_Interp"):
                data = _interp_data_of(pkg, op)
                if data:
                    out[node_id] = data
                    break
                continue
            if hops >= max_hops:
                continue
            op_props = props if uid == evt.uindex else export_properties_inherited(pkg, op)
            for ol in op_props.get("OutputLinks") or []:
                if not isinstance(ol, PropertyCollection):
                    continue
                for link in ol.get("Links") or []:
                    if isinstance(link, PropertyCollection):
                        nxt = link.get("LinkedOp", 0)
                        if isinstance(nxt, int) and nxt > 0:
                            todo.append((nxt, hops + 1))
    return out


def parse_conversation(pkg: ME3Package, exp: ExportEntry) -> Conversation:
    """The conversation's tree, with each node's line (its InterpData in `pkg`)."""
    props, _ = parse_export_properties(pkg, exp)
    conv = Conversation(_obj_name(exp), exp.uindex)
    conv.entries = [_entry(i, p) for i, p in enumerate(props.get("m_EntryList") or []) if isinstance(p, PropertyCollection)]
    conv.replies = [_reply(i, p) for i, p in enumerate(props.get("m_ReplyList") or []) if isinstance(p, PropertyCollection)]
    conv.starting = [int(x) for x in props.get("m_StartingList") or [] if isinstance(x, int)]
    for s in props.get("m_aSpeakerList") or props.get("m_SpeakerList") or []:
        conv.speakers.append(_name(s.get("sSpeakerTag")) if isinstance(s, PropertyCollection) else _name(s))
    seq = props.get("MatineeSequence") or props.get("m_pEvtSystemSeq") or 0
    conv.sequence_uindex = seq if isinstance(seq, int) and seq > 0 else 0
    if conv.sequence_uindex:
        by_id = _line_interps(pkg, conv.sequence_uindex)
        for n in conv.entries + conv.replies:
            n.interp_uindex = by_id.get(n.export_id, 0)
    return conv


# ---------------------------------------------------------------------------
# Starting a conversation: the level package's side
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class StartConversation:
    """A start action of the level package, with what it binds."""

    uindex: int
    name: str  # the action's Kismet path, from the level's main sequence down
    conv_uindex: int  # the Conv link: an import (or export) in the level package
    conv_path: str  # its full object path (cat002_shuttle_ride_m_d.cat002_shuttle_ride_m_dlg)
    stage: GroupBinding = field(default_factory=GroupBinding)
    # owner, node1 .. node11, puppet1 ..., extras (lower-cased link names) -> what they bind
    performers: Dict[str, GroupBinding] = field(default_factory=dict)
    class_name: str = ""

    @property
    def conv_name(self) -> str:
        return self.conv_path.rsplit(".", 1)[-1]

    @property
    def first_game(self) -> bool:
        """The first game's start action (BioSeqAct_StartConversation): it binds only the Owner
        and the stage, and its lines' gesture tracks name their actors (sActorTag)."""
        return self.class_name == "BioSeqAct_StartConversation"


def _sequence_path(pkg: ME3Package, exp: ExportEntry) -> str:
    path = pkg.get_full_object_path(exp.uindex)
    for prefix in ("TheWorld.PersistentLevel.",):
        if path.startswith(prefix):
            path = path[len(prefix):]
    return path


def list_start_conversations(pkg: ME3Package) -> List[StartConversation]:
    """Every start action of the level package that names a conversation."""
    out: List[StartConversation] = []
    set_sources: Optional[Dict[int, List[int]]] = None
    for cls in START_CLASSES:
        for act in pkg.find_exports_by_class(cls):
            props = export_properties_inherited(pkg, act)
            conv = props.get("Conv", 0)
            if not isinstance(conv, int) or conv == 0:
                continue
            if set_sources is None:
                set_sources = _set_object_sources(pkg)
            sc = StartConversation(act.uindex, _sequence_path(pkg, act), conv, pkg.get_full_object_path(conv), class_name=cls)
            for vl in props.get("VariableLinks") or []:
                if not isinstance(vl, PropertyCollection):
                    continue
                desc = str(vl.get("LinkDesc", "") or "").lower()
                uids = _uids(vl.get("LinkedVariables"))
                if not uids:
                    continue
                b = _variable_binding(pkg, uids, set_sources)
                if not (b.actors or b.tags or b.player):
                    continue
                if desc == "stage":
                    sc.stage = b
                elif desc == "owner" or desc.startswith(("node", "puppet", "extra")):
                    sc.performers[desc] = b
            out.append(sc)
    out.sort(key=lambda s: s.name.lower())
    return out


def stage_actor(
    pkg: ME3Package, start: StartConversation, siblings: Iterable[ME3Package] = (),
    find_tagged: Optional[Callable[[Sequence[str]], Optional[Tuple[ME3Package, int]]]] = None,
) -> Optional[Tuple[ME3Package, int]]:
    """(package, export uindex) of the stage the conversation plays on: bound in `pkg`, or found by
    its Tag there or in one of `siblings` (the other packages of the map, walked lazily up to the
    one that has it), or by `find_tagged` (tags -> the map's actor, ActorFinder.find_tagged) in
    their place."""
    for uid in start.stage.actors:
        if uid > 0 and pkg.get_export(uid) is not None:
            return pkg, uid
    for tag in start.stage.tags:
        uid = find_tagged_actor(pkg, tag)
        if uid:
            return pkg, uid
    if find_tagged is not None:
        return find_tagged(start.stage.tags) if start.stage.tags else None
    for p in siblings:
        for tag in start.stage.tags:
            uid = find_tagged_actor(p, tag)
            if uid:
                return p, uid
    return None


def loc_package_names(level_name: str) -> List[str]:
    """The localized packages a level's conversations may be in, English first."""
    return [f"{level_name}_LOC_INT", f"{level_name}_LOC_DEU", f"{level_name}_LOC_FRA", f"{level_name}_LOC_DE", f"{level_name}_LOC_FR"]


def find_conversation(resolver, level_pkg: ME3Package, start: StartConversation) -> Optional[Tuple[ME3Package, ExportEntry]]:
    """The BioConversation the start action names: in the level's `_LOC_INT` package (or another
    language's), else wherever the resolver finds the import."""
    if start.conv_uindex > 0:
        exp = level_pkg.get_export(start.conv_uindex)
        return (level_pkg, exp) if exp is not None else None
    if resolver is None:
        return None
    for name in loc_package_names(level_pkg.name):
        p = resolver.get_package(name)
        exp = p.find_export_by_path(start.conv_path) if p is not None else None
        if exp is not None and exp.class_name == "BioConversation":
            return p, exp
    hit = resolver.resolve_object(level_pkg, start.conv_uindex)
    if hit is not None and hit[1] is not None and hit[1].class_name == "BioConversation":
        return hit
    return None


# ---------------------------------------------------------------------------
# A line's view: director cuts and stage cameras
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class ViewCut:
    """From `time`, the view is stage camera `stage_camera`, or else camera group `group`."""

    time: float
    stage_camera: str = ""
    group: str = ""


def conversation_groups(cs: Cutscene) -> Set[str]:
    """The groups (lower-cased names) a cut to hands the view to the stage camera: the one named
    Conversation, and any that carries a SwitchCamera track."""
    out = {"conversation"}
    for g in cs.groups:
        if any(t.stage_camera_keys for t in g.tracks if not t.disabled):
            out.add(g.name.lower())
    return out


def view_cuts(cs: Cutscene) -> List[ViewCut]:
    """What the view shows over the line, from its director cuts and its stage-camera keys.

    The stage camera is live when the director has cut to the Conversation group (see
    conversation_groups), and from the start when the line has no cut there before its first
    one; while it is live, each SwitchCamera key cuts to its camera. A cut to any other group
    shows that group's camera. Keys and cuts at the same time are taken together, so a cut to the
    Conversation group at the time of a key shows the key's camera. Before the line's first key
    the stage camera is whatever the previous line left, which isn't known: no cut is made."""
    cuts = cs.cuts
    keys = cs.stage_camera_keys()
    conv = conversation_groups(cs)
    times = sorted({round(c.time, 6) for c in cuts} | {round(k.time, 6) for k in keys})
    out: List[ViewCut] = []
    live = not cuts or cuts[0].time > TIME_EPS
    group = ""
    tag = ""
    ci = ki = 0
    for t in times:
        while ki < len(keys) and keys[ki].time <= t + TIME_EPS:
            tag = keys[ki].tag
            ki += 1
        while ci < len(cuts) and cuts[ci].time <= t + TIME_EPS:
            live = cuts[ci].target_group.lower() in conv
            group = "" if live else cuts[ci].target_group
            ci += 1
        cut = ViewCut(t, stage_camera=tag) if live and tag else ViewCut(t, group=group) if not live and group else None
        if cut is None:
            continue
        if out and out[-1].stage_camera == cut.stage_camera and out[-1].group == cut.group:
            continue
        out.append(cut)
    return out


def stage_cameras_used(cuts: Sequence[ViewCut]) -> List[str]:
    """The stage camera tags the cuts show, in order of first use."""
    return list(dict.fromkeys(c.stage_camera for c in cuts if c.stage_camera))


# ---------------------------------------------------------------------------
# A line's actors
# ---------------------------------------------------------------------------

# The names a line's groups and gesture tracks find their actors by, which the start action binds
PERFORMER_NAMES = ("owner",) + tuple(f"node{i}" for i in range(1, 12))


def performer_for(start: StartConversation, name: str) -> Optional[GroupBinding]:
    """What the start action binds to a line's actor name (Owner, Node1 ...; case ignored)."""
    return start.performers.get(name.strip().lower())


def node_of(start: StartConversation, name: str) -> str:
    """The stage mark (node1 ...) the start action puts the actor `name` binds on: the node link
    itself, or, for Owner, the node link that binds the same actor; "" when none does."""
    low = name.strip().lower()
    if low.startswith("node"):
        return low if low in start.performers else ""
    b = start.performers.get(low)
    if b is None:
        return ""
    for key, other in start.performers.items():
        if key.startswith("node") and (
            (b.player and other.player)
            or (b.actors and set(b.actors) & set(other.actors))
            or (b.tags and {t.lower() for t in b.tags} & {t.lower() for t in other.tags})
        ):
            return key
    return ""
