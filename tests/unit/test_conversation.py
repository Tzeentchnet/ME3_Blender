"""Conversations: the BioConversation tree, each node's line, the default path, a line's view
(director cuts and stage-camera keys) and the start action's bindings."""

import struct

import pytest

from me3_io.conversation import (
    OWNER,
    PLAYER,
    ViewCut,
    conversation_groups,
    find_conversation,
    list_start_conversations,
    node_of,
    parse_conversation,
    stage_actor,
    stage_cameras_used,
    view_cuts,
)
from me3_io.matinee import parse_cutscene
from me3_io.package import ME3Package
from synth import PccBuilder, Props

NET = struct.pack("<i", 0)


def _ints(*v):
    return b"".join(struct.pack("<i", x) for x in v)


def _out(b, *ops):
    links = b"".join(Props(b).object("LinkedOp", op).int("InputLinkIdx", 0).end() for op in ops)
    return Props(b).array("Links", len(ops), links).str("LinkDesc", "Out").end()


def _var_link(b, desc, *uids):
    p = Props(b).str("LinkDesc", desc)
    if uids:
        p.array("LinkedVariables", len(uids), _ints(*uids))
    return p.end()


def _named(b, prop, name, number):
    p = Props(b)
    p.buf += p._tag(prop, "NameProperty", 8) + b.fname(name, number)
    return p


@pytest.fixture(scope="module")
def loc_pkg():
    """The _LOC_ side: a conversation of two entries and a reply. E0's line starts from its event
    directly, R0's through a Delay; E1 has no line, and an event outside the conversation's
    sequence with E1's id is not its line."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Package", "Sequence", "BioConversation", "BioSeqEvt_ConvNode", "SeqAct_Interp", "SeqAct_Delay",
        "InterpData", "InterpGroup", "InterpGroupDirector", "InterpTrackDirector", "InterpTrackMove",
        "BioEvtSysTrackSwitchCamera",
    )}

    def export(c, name, props, outer=0, number=0):
        return b.add_export(cls[c], name, data=NET + props, outer=outer, number=number)

    PKG, SEQ, CONV = 1, 2, 3
    EVT_A, ACT_A, DATA_A, EVT_B, DELAY, ACT_B, DATA_B, EVT_X, ACT_X, DATA_X = range(4, 14)
    G_CONV, G_DIR, G_CAM, T_SWITCH, T_CUT, T_MOVE = range(14, 20)
    G_B, T_SWITCH_B = 20, 21

    assert export("Package", "test_d", b"") == PKG
    assert export("Sequence", "Node_Data_Sequence", Props(b).end(), outer=PKG) == SEQ
    entries = (
        Props(b).array("ReplyListNew", 1, Props(b).int("nIndex", 0).end()).int("nSpeakerIndex", OWNER)
        .int("nExportID", 1001).bool("bAmbient", False).end()
        + Props(b).int("nSpeakerIndex", 0).int("nExportID", 1003).end()
    )
    reply = Props(b).array("EntryList", 1, _ints(1)).int("nExportID", 1002).end()
    speakers = b.fname("hench_liara") + b.fname("global_pilot")
    assert export("BioConversation", "test_dlg", Props(b).array("m_StartingList", 1, _ints(0))
                  .array("m_EntryList", 2, entries).array("m_ReplyList", 1, reply)
                  .array("m_aSpeakerList", 2, speakers).object("MatineeSequence", SEQ).end(), outer=PKG) == CONV

    def event(node_id, op, outer):
        return export("BioSeqEvt_ConvNode", "BioSeqEvt_ConvNode", Props(b).int("m_nNodeID", node_id)
                      .array("OutputLinks", 1, _out(b, op)).end(), outer=outer)

    def action(data, outer):
        return export("SeqAct_Interp", "SeqAct_Interp", Props(b).array("VariableLinks", 2, _var_link(b, "Data", data)
                      + _var_link(b, "Anchor")).end(), outer=outer)

    assert event(1001, ACT_A, SEQ) == EVT_A
    assert action(DATA_A, SEQ) == ACT_A
    assert export("InterpData", "InterpData", Props(b).array("InterpGroups", 3, _ints(G_CONV, G_DIR, G_CAM))
                  .float("InterpLength", 4.0).end(), outer=SEQ) == DATA_A
    assert event(1002, DELAY, SEQ) == EVT_B
    assert export("SeqAct_Delay", "SeqAct_Delay", Props(b).array("OutputLinks", 1, _out(b, ACT_B)).end(), outer=SEQ) == DELAY
    assert action(DATA_B, SEQ) == ACT_B
    assert export("InterpData", "InterpData", Props(b).array("InterpGroups", 1, _ints(G_B))
                  .float("InterpLength", 2.0).end(), outer=SEQ, number=2) == DATA_B
    assert event(1003, ACT_X, 0) == EVT_X  # another conversation's event
    assert action(DATA_X, 0) == ACT_X
    assert export("InterpData", "InterpData", Props(b).end(), number=3) == DATA_X

    # Line A: cut to Cam1, to the conversation (stage camera cam1_2_1, then cam2_1_1), back to Cam1
    assert export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 1, _ints(T_SWITCH))
                  .name("GroupName", "Conversation").end(), outer=DATA_A) == G_CONV
    assert export("InterpGroupDirector", "InterpGroupDirector", Props(b).array("InterpTracks", 1, _ints(T_CUT)).end(),
                  outer=DATA_A) == G_DIR
    assert export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 1, _ints(T_MOVE)).name("GroupName", "Cam1")
                  .name("m_nmSFXFindActor", "shuttle_cam1").end(), outer=DATA_A, number=2) == G_CAM
    cams = _named(b, "nmStageSpecificCam", "cam1_2", 2).end() + _named(b, "nmStageSpecificCam", "cam2_1", 2).end()
    keys = Props(b).name("KeyName", "Camera").float("fTime", 0.0).end() + Props(b).name("KeyName", "Camera").float("fTime", 2.0).end()
    assert export("BioEvtSysTrackSwitchCamera", "Switch", Props(b).array("m_aCameras", 2, cams)
                  .array("m_aTrackKeys", 2, keys).end(), outer=G_CONV) == T_SWITCH
    cut = lambda t, g: Props(b).name("TargetCamGroup", g).float("Time", t).end()  # noqa: E731
    assert export("InterpTrackDirector", "Director", Props(b).array(
        "CutTrack", 3, cut(0.0, "Cam1") + cut(1.0, "Conversation") + cut(3.0, "Cam1")).end(), outer=G_DIR) == T_CUT
    assert export("InterpTrackMove", "Move", Props(b).end(), outer=G_CAM) == T_MOVE
    # Line B: no cuts, one stage camera from 0.5 s
    assert export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 1, _ints(T_SWITCH_B))
                  .name("GroupName", "Conversation").end(), outer=DATA_B, number=3) == G_B
    assert export("BioEvtSysTrackSwitchCamera", "Switch", Props(b).array("m_aCameras", 1, _named(b, "nmStageSpecificCam", "cam3", 0).end())
                  .array("m_aTrackKeys", 1, Props(b).name("KeyName", "Camera").float("fTime", 0.5).end()).end(),
                  outer=G_B, number=2) == T_SWITCH_B
    pkg = ME3Package("BioD_Test_LOC_INT.pcc", raw_bytes=b.build())
    return pkg, {"conv": CONV, "data_a": DATA_A, "data_b": DATA_B}


def test_conversation_tree_and_lines(loc_pkg):
    pkg, ids = loc_pkg
    conv = parse_conversation(pkg, pkg.get_export(ids["conv"]))
    assert conv.name == "test_dlg" and conv.starting == [0] and conv.speakers == ["hench_liara", "global_pilot"]
    e0, e1 = conv.entries
    (r0,) = conv.replies
    assert (e0.label, e0.links, e0.speaker, e0.export_id) == ("E0", [0], OWNER, 1001)
    assert (r0.label, r0.links, r0.speaker) == ("R0", [1], PLAYER)
    assert conv.speaker_name(e0) == "Owner" and conv.speaker_name(r0) == "Player" and conv.speaker_name(e1) == "hench_liara"
    # Lines: directly, through a Delay; E1's id belongs to another sequence's event
    assert e0.interp_uindex == ids["data_a"] and r0.interp_uindex == ids["data_b"] and e1.interp_uindex == 0
    assert [n.label for n in conv.lines()] == ["E0", "R0"]
    assert [n.label for n in conv.default_path()] == ["E0", "R0", "E1"]
    assert conv.node("r0") is r0 and conv.node("E7") is None and conv.node("X1") is None


def test_view_cuts(loc_pkg):
    pkg, ids = loc_pkg
    cs = parse_cutscene(pkg, ids["data_a"])
    assert [(k.time, k.tag) for k in cs.stage_camera_keys()] == [(0.0, "cam1_2_1"), (2.0, "cam2_1_1")]
    assert conversation_groups(cs) == {"conversation"}
    cuts = view_cuts(cs)
    # The key at 0 picks the stage camera while Cam1 is live; the cut at 1 s shows it, the key at
    # 2 s switches it, the cut at 3 s leaves the stage
    assert cuts == [ViewCut(0.0, group="Cam1"), ViewCut(1.0, stage_camera="cam1_2_1"),
                    ViewCut(2.0, stage_camera="cam2_1_1"), ViewCut(3.0, group="Cam1")]
    assert stage_cameras_used(cuts) == ["cam1_2_1", "cam2_1_1"]
    # No cuts: the stage camera is live from the start; nothing before the first key
    assert view_cuts(parse_cutscene(pkg, ids["data_b"])) == [ViewCut(0.5, stage_camera="cam3")]


@pytest.fixture(scope="module")
def level_pkg():
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "SFXSeqAct_StartConversation", "SeqVar_Object", "SeqVar_Player", "BioSeqVar_ObjectFindByTag", "BioStage", "Sequence",
        "SFXSeqVar_Hench",
    )}
    conv_pkg = b.add_import("Core", "Package", "test_d")
    conv = b.add_import("SFXGame", "BioConversation", "test_dlg", outer=conv_pkg)

    def export(c, name, props, outer=0):
        return b.add_export(cls[c], name, data=NET + props, outer=outer)

    SEQ, STAGE, V_STAGE, V_PLAYER, V_LIARA, V_EMPTY = range(1, 7)
    assert export("Sequence", "Main_Sequence", Props(b).end()) == SEQ
    assert export("BioStage", "BioStage", Props(b).end()) == STAGE
    assert export("SeqVar_Object", "SeqVar_Object", Props(b).object("ObjValue", STAGE).end(), outer=SEQ) == V_STAGE
    assert export("SeqVar_Player", "SeqVar_Player", Props(b).end(), outer=SEQ) == V_PLAYER
    assert export("BioSeqVar_ObjectFindByTag", "FindByTag", Props(b).name("m_sObjectTagToFind", "hench_liara").end(), outer=SEQ) == V_LIARA
    assert export("SeqVar_Object", "SeqVar_Object", Props(b).end(), outer=SEQ) == V_EMPTY
    # A squad mate by priority: the first of these in the squad
    names = b.fname("hench_garrus") + b.fname("hench_kaidan")
    v_hench = export("SFXSeqVar_Hench", "SFXSeqVar_Hench", Props(b).array("m_aRealPriorities", 2, names).end(), outer=SEQ)
    links = [_var_link(b, "Owner", V_LIARA), _var_link(b, "Stage", V_STAGE), _var_link(b, "Node1", V_PLAYER),
             _var_link(b, "Node2", V_LIARA), _var_link(b, "Node11", V_EMPTY), _var_link(b, "Node3"),
             _var_link(b, "Node4", v_hench)]
    assert export("SFXSeqAct_StartConversation", "SFXSeqAct_StartConversation", Props(b).object("Conv", conv)
                  .array("VariableLinks", len(links), b"".join(links)).end(), outer=SEQ) == v_hench + 1
    return ME3Package("BioD_Test.pcc", raw_bytes=b.build()), STAGE


def test_start_conversation(level_pkg, loc_pkg):
    pkg, stage = level_pkg
    (start,) = list_start_conversations(pkg)
    assert start.name == "Main_Sequence.SFXSeqAct_StartConversation" and start.conv_path == "test_d.test_dlg"
    assert start.conv_name == "test_dlg"
    # The third game's start action: its lines' actors are bound here, not named by tag
    assert start.class_name == "SFXSeqAct_StartConversation" and not start.first_game
    # Empty links are left out
    assert sorted(start.performers) == ["node1", "node2", "node4", "owner"]
    assert start.performers["node1"].player and start.performers["owner"].tags == ["hench_liara"]
    assert start.performers["node4"].tags == ["hench_garrus", "hench_kaidan"]
    assert stage_actor(pkg, start) == (pkg, stage)
    # The owner stands on the node that binds the same actor
    assert node_of(start, "Owner") == "node2" and node_of(start, "node1") == "node1" and node_of(start, "node5") == ""

    loc, ids = loc_pkg

    class Resolver:
        def get_package(self, name):
            return loc if name == "BioD_Test_LOC_INT" else None

        def resolve_object(self, pkg, uindex):
            return None

    hit = find_conversation(Resolver(), pkg, start)
    assert hit is not None and hit[0] is loc and hit[1].uindex == ids["conv"]


def test_first_game_gesture_actor_tags():
    """The first game's lines have one Conversation group whose gesture tracks name their actors
    in sActorTag (a string): read into actor_tag, apart from find_actor, which other cutscenes'
    tracks use for the actor; a track without one (the player's) reads as empty."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in ("SeqAct_Interp", "InterpData", "InterpGroup", "BioEvtSysTrackGesture")}

    def export(c, name, props, outer=0, number=0):
        return b.add_export(cls[c], name, data=NET + props, outer=outer, number=number)

    ACT, DATA, GROUP, T_OWNER, T_PLAYER, T_HENCH = range(1, 7)
    assert export("SeqAct_Interp", "SeqAct_Interp", Props(b).array("VariableLinks", 1, _var_link(b, "Data", DATA)).end()) == ACT
    assert export("InterpData", "InterpData", Props(b).array("InterpGroups", 1, _ints(GROUP)).float("InterpLength", 3.0).end()) == DATA
    assert export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 3, _ints(T_OWNER, T_PLAYER, T_HENCH))
                  .name("GroupName", "Conversation").end(), outer=DATA) == GROUP

    def gesture(tag, number):
        p = Props(b).name("nmStartingPoseSet", "HMM_DL_StandingDefault").name("nmStartingPoseAnim", "DL_Idle")
        if tag:
            p.str("sActorTag", tag)
        return export("BioEvtSysTrackGesture", "BioEvtSysTrackGesture", p.end(), outer=GROUP, number=number)

    assert gesture("Owner", 0) == T_OWNER
    assert gesture("", 2) == T_PLAYER
    assert gesture("hench_humanmale", 3) == T_HENCH
    pkg = ME3Package("BIOA_Test_LOC_INT.pcc", raw_bytes=b.build())
    cs = parse_cutscene(pkg, DATA)
    (group,) = cs.groups
    assert [t.actor_tag for t in group.tracks] == ["Owner", "", "hench_humanmale"]
    assert all(t.find_actor == "" and t.pose_anim == "DL_Idle" for t in group.tracks)
