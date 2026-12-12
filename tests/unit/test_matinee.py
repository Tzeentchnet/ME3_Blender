"""Matinee cutscene parsing from a synthetic package: groups, tracks, curves, bindings, camera rigs."""

import struct

import pytest

from me3_io.level import actor_index, attached_actors
from me3_io.matinee import (
    AnimKey,
    CurvePoint,
    CutKey,
    DofKey,
    DofState,
    InterpCurve,
    InterpTrack,
    SwitchKey,
    anchor_matrix,
    dof_at,
    euler_to_rotator,
    find_cutscene,
    find_tagged_actor,
    group_toggle,
    group_visibility,
    light_color,
    list_cutscenes,
    locate_group_actor,
    look_at_rotator,
    material_instance_of,
    parse_cutscene,
    parse_cutscenes,
    resolve_move_camera,
    source_frame,
    switch_states,
)
from me3_io.package import ME3Package
from synth import PccBuilder, Props


def _point(b, t, v, mode="CIM_Linear", arrive=None, leave=None):
    p = Props(b).float("InVal", t)
    if isinstance(v, tuple):
        p.struct("OutVal", "Vector", struct.pack("<3f", *v))
    else:
        p.float("OutVal", v)
    if arrive is not None:
        p.float("ArriveTangent", arrive)
    if leave is not None:
        p.float("LeaveTangent", leave)
    if mode != "CIM_Linear":  # cooking leaves out the default
        p.enum("InterpMode", "EInterpCurveMode", mode)
    return p.end()


def _curve(b, *points):
    return Props(b).array("Points", len(points), b"".join(points)).end()


def _objs(*uids):
    return struct.pack(f"<{len(uids)}i", *uids)


@pytest.fixture(scope="module")
def pkg():
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Sequence", "InterpData", "InterpGroup", "InterpGroupDirector", "InterpTrackAnimControl",
        "InterpTrackFloatProp", "InterpTrackDirector", "InterpTrackMove", "SeqAct_Interp",
        "SeqVar_Object", "BioSeqVar_ObjectFindByTag", "SkeletalMeshActor", "AnimSet",
    )}
    anim_set = b.add_import("SFXGame", "AnimSet", "Camera_World")
    net = struct.pack("<i", 0)

    def export(cls_name, name, props, outer=0, number=0):
        return b.add_export(cls[cls_name], name, data=net + props, outer=outer, number=number)

    # Export indices are fixed up front so objects can point at later ones.
    SEQ, DATA, BOOM, CAM0, DIRG, BOB, CAM1 = 1, 2, 3, 4, 5, 6, 7
    T_BOOM, T_FOV, T_CUT, T_BOB, T_MOVE = 8, 9, 10, 11, 12
    ACT, VAR, TAGVAR, ACTOR = 13, 14, 15, 16

    assert export("Sequence", "ANIMCUTSCENE_test", Props(b).end()) == SEQ
    export("InterpData", "InterpData", Props(b)
           .array("InterpGroups", 5, _objs(BOOM, CAM0, DIRG, BOB, CAM1)).float("InterpLength", 10.0).end(), outer=SEQ)
    export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 1, _objs(T_BOOM))
           .array("GroupAnimSets", 1, _objs(anim_set)).name("m_nmSFXFindActor", "Cam0Boom")
           .name("GroupName", "Cam0Boom").end(), outer=DATA)
    export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 1, _objs(T_FOV))
           .name("GroupName", "Cam0Camera").end(), outer=DATA, number=2)
    export("InterpGroupDirector", "InterpGroupDirector", Props(b).array("InterpTracks", 1, _objs(T_CUT)).end(), outer=DATA)
    export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 1, _objs(T_BOB))
           .name("GroupName", "HMM_Bob_").end(), outer=DATA, number=3)
    export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 1, _objs(T_MOVE))
           .name("GroupName", "Cam1Camera").end(), outer=DATA, number=4)

    keys = [
        Props(b).name("AnimSeqName", "shot_1").end(),  # StartTime 0, rate 1: cooked defaults left out
        Props(b).name("AnimSeqName", "shot_3").float("StartTime", 4.0).float("AnimPlayRate", 2.0).end(),
    ]
    export("InterpTrackAnimControl", "Camera_anim", Props(b).array("AnimSeqs", 2, b"".join(keys))
           .str("TrackTitle", "Camera_anim").end(), outer=BOOM)
    fov = _curve(b, _point(b, 0.0, 30.0), _point(b, 2.0, 50.0, "CIM_Constant"), _point(b, 3.0, 70.0))
    export("InterpTrackFloatProp", "FOVAngle", Props(b).name("PropertyName", "FOVAngle")
           .struct("FloatTrack", "InterpCurveFloat", fov).end(), outer=CAM0)
    cuts = [
        Props(b).name("TargetCamGroup", "Cam0Camera").end(),
        Props(b).name("TargetCamGroup", "Cam1Camera").float("Time", 6.0).end(),
        Props(b).name("TargetCamGroup", "Cam0Camera").float("Time", 4.0).end(),  # out of order on purpose
    ]
    export("InterpTrackDirector", "Director", Props(b).array("CutTrack", 3, b"".join(cuts)).end(), outer=DIRG)
    export("InterpTrackAnimControl", "HMM_Bob__anim", Props(b).array("AnimSeqs", 1, keys[0]).end(), outer=BOB)
    pos = _curve(b, _point(b, 0.0, (100.0, 0.0, 50.0)))
    export("InterpTrackMove", "Move", Props(b).struct("PosTrack", "InterpCurveVector", pos)
           .struct("EulerTrack", "InterpCurveVector", _curve(b, _point(b, 0.0, (0.0, 0.0, 90.0)))).end(), outer=CAM1)

    links = [
        Props(b).str("LinkDesc", "Data").array("LinkedVariables", 1, _objs(DATA)).end(),
        Props(b).str("LinkDesc", "hmm_bob_").array("LinkedVariables", 2, _objs(VAR, TAGVAR)).end(),
        Props(b).str("LinkDesc", "Cam0Boom").end(),
    ]
    export("SeqAct_Interp", "SeqAct_Interp", Props(b).array("VariableLinks", 3, b"".join(links)).end(), outer=SEQ)
    export("SeqVar_Object", "SeqVar_Object", Props(b).object("ObjValue", ACTOR).end(), outer=SEQ)
    export("BioSeqVar_ObjectFindByTag", "BioSeqVar_ObjectFindByTag", Props(b).name("m_sObjectTagToFind", "BobTag").end(), outer=SEQ)
    export("SkeletalMeshActor", "SkeletalMeshActor", Props(b).end())
    return ME3Package("Synth.pcc", raw_bytes=b.build())


def test_list_and_find(pkg):
    infos = list_cutscenes(pkg)
    assert len(infos) == 1
    info = infos[0]
    # Two cameras: the boom camera and the Move-track one
    assert (info.name, info.interp_uindex, info.length, info.groups, info.cameras, info.cuts) == ("ANIMCUTSCENE_test", 2, 10.0, 5, 2, 3)
    assert find_cutscene(infos, "")[0] is info  # the only one with a camera
    assert find_cutscene(infos, "animcutscene_TEST")[0] is info
    assert find_cutscene(infos, "_te")[0] is info
    assert find_cutscene(infos, "nope") == (None, [])
    with pytest.raises(ValueError):
        parse_cutscene(pkg, 1)  # the Sequence, not an InterpData


def test_groups_bindings_and_cuts(pkg):
    cs = parse_cutscenes(pkg)[0]
    assert [g.name for g in cs.groups] == ["Cam0Boom", "Cam0Camera", "Director", "HMM_Bob_", "Cam1Camera"]
    assert cs.seq_act_uindex == 13 and cs.director is cs.groups[2]
    boom = cs.group("cam0boom")
    assert boom.find_actor == "Cam0Boom" and boom.anim_sets == [-14]  # the AnimSet import, after 13 class imports
    bob = cs.group("HMM_Bob_")
    assert bob.binding.actors == [16] and bob.binding.tags == ["BobTag"] and not bob.binding.player
    assert [(c.time, c.target_group) for c in cs.cuts] == [(0.0, "Cam0Camera"), (4.0, "Cam0Camera"), (6.0, "Cam1Camera")]


def test_camera_rigs(pkg):
    cs = parse_cutscenes(pkg)[0]
    rigs = cs.camera_rigs()
    assert [(r.name, r.kind) for r in rigs] == [("Cam0Camera", "anim"), ("Cam1Camera", "move")]
    cam0 = rigs[0]
    assert cam0.anim_group.name == "Cam0Boom" and cam0.fov_track is not None
    assert [(k.seq_name, k.start_time, k.play_rate) for k in cam0.anim_group.anim_track.anim_keys] == [
        ("shot_1", 0.0, 1.0), ("shot_3", 4.0, 2.0)]
    # FOV: linear, then a constant segment, clamped outside the keys
    assert cam0.fov_at(-1.0) == 30.0 and cam0.fov_at(1.0) == pytest.approx(40.0)
    assert cam0.fov_at(2.5) == 50.0 and cam0.fov_at(3.0) == 70.0 and cam0.fov_at(9.0) == 70.0
    assert rigs[1].fov_at(0.0) == 90.0  # no FOV track: UE3's default
    move = rigs[1].camera_group.move_track
    assert move.pos_curve.eval(5.0) == (100.0, 0.0, 50.0) and move.euler_curve.eval(0.0) == (0.0, 0.0, 90.0)


def test_curve_hermite():
    flat = InterpCurve([CurvePoint(0.0, 0.0, 0.0, 0.0, "CIM_CurveAuto"), CurvePoint(1.0, 1.0, 0.0, 0.0, "CIM_CurveAuto")])
    assert flat.eval(0.5) == pytest.approx(0.5) and flat.eval(0.25) == pytest.approx(0.15625)
    straight = InterpCurve([CurvePoint(0.0, 0.0, 1.0, 1.0, "CIM_CurveAuto"), CurvePoint(2.0, 2.0, 1.0, 1.0, "CIM_CurveAuto")])
    assert straight.eval(0.5) == pytest.approx(0.5)  # tangents are per second, scaled by the segment length
    vec = InterpCurve([CurvePoint(0.0, (0.0, 0.0, 0.0), (0.0,) * 3, (0.0,) * 3), CurvePoint(2.0, (2.0, 4.0, 6.0), (0.0,) * 3, (0.0,) * 3)])
    assert vec.eval(1.0) == pytest.approx((1.0, 2.0, 3.0))
    assert InterpCurve().eval(1.0, 7.0) == 7.0


def test_anim_at_and_source_frame():
    tr = InterpTrack(uindex=1, class_name="InterpTrackAnimControl", anim_keys=[
        AnimKey(0.0, "a"),
        AnimKey(4.000000095, "b", play_rate=2.0),  # float32 4.0-ish: live on the frame at 4.0
        AnimKey(8.0, "loop", looping=True),
        AnimKey(12.0, "rev", reverse=True, end_offset=0.5),
    ])
    lengths = {"a": 3.0, "b": 10.0, "loop": 1.0, "rev": 2.0}.get
    assert tr.anim_at(1.0, lengths) == (tr.anim_keys[0], 1.0)
    assert tr.anim_at(3.5, lengths)[1] == 3.0  # non-looping keys hold their last frame
    key, pos = tr.anim_at(4.0, lengths)
    assert key.seq_name == "b" and pos == 0.0
    assert tr.anim_at(5.0, lengths)[1] == pytest.approx(2.0)  # play rate 2
    assert tr.anim_at(9.25, lengths)[1] == pytest.approx(0.25)  # looping wraps
    assert tr.anim_at(12.5, lengths)[1] == pytest.approx(1.0)  # reverse: from (length - end offset) down
    assert tr.anim_at(1.0, lambda n: None)[1] == 1.0  # unknown length: unclamped
    assert InterpTrack(uindex=2, class_name="InterpTrackAnimControl").anim_at(0.0, lengths) is None

    # Keys are length / frames apart (1/30 s); a non-looping sequence holds its last key
    assert source_frame(0.0, 3.0, 90) == 0.0
    assert source_frame(1.5, 3.0, 90) == pytest.approx(45.0)
    assert source_frame(89 / 30, 3.0, 90) == pytest.approx(89.0)
    assert source_frame(3.0, 3.0, 90) == 89.0 and source_frame(5.0, 3.0, 90) == 89.0
    assert source_frame(0.5, 1.0, 30, looping=True) == pytest.approx(15.0)
    assert source_frame(1.0, 0.0, 30) == 0.0


@pytest.fixture(scope="module")
def actors_pkg():
    """Groups bound the ways cutscenes bind actors: the player and a prop through SeqAct_SetObject
    (the prop over two hops that point at each other), two plot variants on one actor, a group with
    no binding and a bound group without AnimControl keys."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Sequence", "InterpData", "InterpGroup", "InterpGroupDirector", "InterpTrackAnimControl",
        "InterpTrackFloatProp", "InterpTrackDirector", "InterpTrackMove", "SeqAct_Interp",
        "SeqVar_Object", "SeqVar_Player", "SeqAct_SetObject", "SkeletalMeshActor",
    )}
    net = struct.pack("<i", 0)

    def export(cls_name, name, props, outer=0, number=0):
        return b.add_export(cls[cls_name], name, data=net + props, outer=outer, number=number)

    def link(desc, *uids):
        p = Props(b).str("LinkDesc", desc)
        if uids:
            p.array("LinkedVariables", len(uids), _objs(*uids))
        return p.end()

    SEQ, DATA = 1, 2
    BOOM, CAM0, DIRG, PC, PROP, ALTA, ALTB, NOBIND, MOVER = range(3, 12)
    T0 = 12  # tracks 12..20, one per group in the same order
    ACT, VAR_PC, VAR_E2, VAR_E3, VAR_ACTOR, PLAYER, SET1, SET2, SET3, ACTOR = range(21, 31)

    groups = [BOOM, CAM0, DIRG, PC, PROP, ALTA, ALTB, NOBIND, MOVER]
    assert export("Sequence", "ANIMCUTSCENE_actors", Props(b).end()) == SEQ
    export("InterpData", "InterpData", Props(b).array("InterpGroups", len(groups), _objs(*groups))
           .float("InterpLength", 5.0).end(), outer=SEQ)
    names = ["Cam0Boom", "Cam0Camera", None, "HMM_PC_", "Prop_", "AltA", "AltB", "NoBind_", "Mover"]
    for i, (g, n) in enumerate(zip(groups, names)):
        p = Props(b).array("InterpTracks", 1, _objs(T0 + i))
        if n is None:
            export("InterpGroupDirector", "InterpGroupDirector", p.end(), outer=DATA)
        else:
            export("InterpGroup", "InterpGroup", p.name("GroupName", n).end(), outer=DATA, number=i + 1)
    key = Props(b).name("AnimSeqName", "x").end()
    for g in groups:
        if g == CAM0:
            export("InterpTrackFloatProp", "FOVAngle", Props(b).name("PropertyName", "FOVAngle")
                   .struct("FloatTrack", "InterpCurveFloat", _curve(b, _point(b, 0.0, 40.0))).end(), outer=g)
        elif g == DIRG:
            cut = Props(b).name("TargetCamGroup", "Cam0Camera").end()
            export("InterpTrackDirector", "Director", Props(b).array("CutTrack", 1, cut).end(), outer=g)
        elif g == MOVER:
            export("InterpTrackMove", "Move", Props(b).struct(
                "PosTrack", "InterpCurveVector", _curve(b, _point(b, 0.0, (0.0, 0.0, 0.0)))).end(), outer=g)
        else:
            export("InterpTrackAnimControl", "Anim", Props(b).array("AnimSeqs", 1, key).end(), outer=g)

    links = [link("Data", DATA), link("HMM_PC_", VAR_PC), link("Prop_", VAR_E2), link("AltA", VAR_ACTOR),
             link("AltB", VAR_ACTOR), link("Mover", VAR_ACTOR), link("NoBind_")]
    assert export("SeqAct_Interp", "SeqAct_Interp", Props(b).array("VariableLinks", len(links), b"".join(links)).end(), outer=SEQ) == ACT
    for _ in range(3):  # VAR_PC, VAR_E2, VAR_E3: empty, filled at runtime
        export("SeqVar_Object", "SeqVar_Object", Props(b).end(), outer=SEQ)
    export("SeqVar_Object", "SeqVar_Object", Props(b).object("ObjValue", ACTOR).end(), outer=SEQ)
    export("SeqVar_Player", "SeqVar_Player", Props(b).end(), outer=SEQ)
    for target, values in ((VAR_PC, (PLAYER,)), (VAR_E2, (VAR_E3,)), (VAR_E3, (VAR_E2, VAR_ACTOR))):
        vl = [link("Target", target), link("Value", *values)]
        export("SeqAct_SetObject", "SeqAct_SetObject", Props(b).array("VariableLinks", 2, b"".join(vl)).end(), outer=SEQ)
    assert export("SkeletalMeshActor", "SkeletalMeshActor", Props(b).end()) == ACTOR
    return ME3Package("Actors.pcc", raw_bytes=b.build())


def test_set_object_bindings_and_actor_groups(actors_pkg):
    cs = parse_cutscenes(actors_pkg)[0]
    pc = cs.group("HMM_PC_")
    assert pc.binding.player and pc.binding.actors == []
    assert cs.group("Prop_").binding.actors == [30]  # two SetObject hops, the cycle visited once
    assert cs.group("AltA").binding.actors == cs.group("AltB").binding.actors == [30]
    assert not cs.group("NoBind_").binding.actors and not cs.group("NoBind_").binding.player
    # Booms (camera rigs), unbound groups and groups without AnimControl keys are left out;
    # plot variants on one actor are all listed, in group order
    assert [g.name for g in cs.actor_groups()] == ["HMM_PC_", "Prop_", "AltA", "AltB"]


@pytest.fixture(scope="module")
def shared_sequence_pkg():
    """The second game's way of handing a cutscene the player and the squad: the cutscene's
    sequence plays a shared sequence (SequenceReference) whose outputs PM and PF copy SeqVar_Player
    and whose H1M copies a variable only the runtime squad fills; a group named by a scoped named
    variable of the enclosing sequence; a group found by the Tag Player; an input the shared
    sequence only reads."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Sequence", "SequenceReference", "InterpData", "InterpGroup", "InterpTrackAnimControl", "InterpTrackMove",
        "SeqAct_Interp", "SeqAct_SetObject", "SeqVar_Object", "SeqVar_Player", "SeqVar_External", "SeqVar_ScopedNamed",
        "BioSeqVar_ObjectFindByTag", "SkeletalMeshActor",
    )}
    net = struct.pack("<i", 0)

    def export(cls_name, name, props, outer=0):
        return b.add_export(cls[cls_name], name, data=net + props, outer=outer)

    def link(desc, *uids, var=""):
        p = Props(b).str("LinkDesc", desc).array("LinkedVariables", len(uids), _objs(*uids))
        if var:
            p.name("LinkVar", var)
        return p.end()

    actor = export("SkeletalMeshActor", "SkeletalMeshActor", Props(b).end())
    main = export("Sequence", "Main_Sequence", Props(b).end())
    boss = export("SeqVar_Object", "SeqVar_Object_Boss", Props(b).object("ObjValue", actor).name("VarName", "oBoss").end(), outer=main)
    sub = export("Sequence", "ANIMCUTSCENE_Shared", Props(b).end(), outer=main)
    shared = export("Sequence", "Sequence_Shared", Props(b).end(), outer=main)
    ext = {label: export("SeqVar_External", f"SeqVar_External_{label}", Props(b).str("VariableLabel", label).end(), outer=shared)
           for label in ("PM", "PF", "H1M", "Hench", "Stunt")}
    player = export("SeqVar_Player", "SeqVar_Player", Props(b).end(), outer=shared)
    squad = export("SeqVar_Object", "SeqVar_Object_Squad", Props(b).end(), outer=shared)
    stunt = export("SeqVar_Object", "SeqVar_Object_Stunt", Props(b).object("ObjValue", actor).end(), outer=shared)
    for target, value in ((ext["PM"], player), (ext["PF"], player), (ext["H1M"], squad), (ext["Stunt"], stunt)):
        vl = link("Target", target) + link("Value", value)
        export("SeqAct_SetObject", "SeqAct_SetObject", Props(b).array("VariableLinks", 2, vl).end(), outer=shared)
    v = {n: export("SeqVar_Object", f"SeqVar_Object_{n}", Props(b).end(), outer=sub) for n in ("PM", "PF", "H1", "In", "St")}
    refs = [link(label, v[n], var=f"SeqVar_External_{label}")
            for label, n in (("PM", "PM"), ("PF", "PF"), ("H1M", "H1"), ("Hench", "In"), ("Stunt", "St"))]
    export("SequenceReference", "SequenceReference", Props(b).object("oSequenceReference", shared)
           .array("VariableLinks", len(refs), b"".join(refs)).end(), outer=sub)
    scoped = export("SeqVar_ScopedNamed", "SeqVar_ScopedNamed", Props(b).name("FindVarName", "oBoss").end(), outer=sub)
    find = export("BioSeqVar_ObjectFindByTag", "BioSeqVar_ObjectFindByTag", Props(b).str("m_sObjectTagToFind", "Player").end(), outer=sub)
    key = Props(b).name("AnimSeqName", "x").end()
    names = {"Shep_": v["PM"], "HMF_PCFem_": v["PF"], "HMM_Hench1_": v["H1"], "Boss_": scoped, "Input_": v["In"], "Stunt_": v["St"], "Player": find}
    groups = []
    for n in names:
        if n == "Player":
            t = export("InterpTrackMove", "Move", Props(b).struct(
                "PosTrack", "InterpCurveVector", _curve(b, _point(b, 0.0, (0.0, 0.0, 0.0)))).end())
        else:
            t = export("InterpTrackAnimControl", "Anim", Props(b).array("AnimSeqs", 1, key).end())
        groups.append(export("InterpGroup", "InterpGroup", Props(b).name("GroupName", n).array("InterpTracks", 1, _objs(t)).end()))
    data = export("InterpData", "InterpData", Props(b).array("InterpGroups", len(groups), _objs(*groups))
                  .float("InterpLength", 5.0).end(), outer=sub)
    links = [link("Data", data)] + [link(n, u) for n, u in names.items()]
    export("SeqAct_Interp", "SeqAct_Interp", Props(b).array("VariableLinks", len(links), b"".join(links)).end(), outer=sub)
    return ME3Package("Shared.pcc", raw_bytes=b.build()), actor


def test_shared_sequence_outputs(shared_sequence_pkg):
    pkg, actor = shared_sequence_pkg
    cs = parse_cutscenes(pkg)[0]
    shep, fem = cs.group("Shep_").binding, cs.group("HMF_PCFem_").binding
    assert shep.player and shep.player_kind == "HMM" and not shep.actors
    assert fem.player and fem.player_kind == "HMF"
    # The runtime squad's slot stays unbound, and so does a variable the shared sequence only reads
    for name in ("HMM_Hench1_", "Input_"):
        b = cs.group(name).binding
        assert not (b.player or b.actors or b.tags), name
    boss = cs.group("Boss_").binding
    assert boss.actors == [actor] and not boss.from_outputs  # the enclosing sequence's oBoss
    # An actor the shared sequence writes into the output (one branch's stand-in) is marked
    stunt = cs.group("Stunt_").binding
    assert stunt.actors == [actor] and stunt.from_outputs
    tagged = cs.group("Player").binding
    assert tagged.player and tagged.tags == [] and tagged.player_kind == ""
    assert [g.name for g in cs.actor_groups()] == ["Shep_", "HMF_PCFem_", "Boss_", "Stunt_"]
    assert [g.name for g in cs.placed_groups()] == []  # the player is placed by the game


@pytest.fixture(scope="module")
def move_pkg():
    """Cameras keyed with their own Move track, one per MoveFrame: world (bound to a camera actor
    with its own FOV), relative to the camera actor found by tag in the level, relative to the
    SeqAct_Interp's Anchor actor, aimed at another group (IMR_LookAtGroup), relative to an actor
    the cutscene only gets at runtime, and a cut back to the player."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Sequence", "InterpData", "InterpGroup", "InterpGroupDirector", "InterpTrackDirector", "InterpTrackMove",
        "SeqAct_Interp", "SeqVar_Object", "Level", "CameraActor", "TargetPoint",
    )}
    net = struct.pack("<i", 0)

    def export(cls_name, name, props, outer=0, number=0):
        return b.add_export(cls[cls_name], name, data=net + props, outer=outer, number=number)

    def link(desc, *uids):
        return Props(b).str("LinkDesc", desc).array("LinkedVariables", len(uids), _objs(*uids)).end()

    def vec(x, y, z):
        return struct.pack("<3f", x, y, z)

    def move(pos, eul, frame=None, look_at=None):
        p = Props(b).struct("PosTrack", "InterpCurveVector", _curve(b, *(_point(b, t, v) for t, v in pos)))
        p.struct("EulerTrack", "InterpCurveVector", _curve(b, *(_point(b, t, v) for t, v in eul)))
        if frame:
            p.enum("MoveFrame", "EInterpTrackMoveFrame", frame)
        if look_at:
            p.enum("RotMode", "EInterpTrackMoveRotMode", "IMR_LookAtGroup").name("LookAtGroupName", look_at)
        return p.end()

    SEQ, DATA, DIRG = 1, 2, 3
    names = ["CamW", "CamR", "CamA", "CamL", "Target", "CamU", "Player"]
    G0 = 4  # groups 4..10 in `names` order
    T_CUT = 11
    T0 = 12  # Move tracks 12..18, one per group
    ACT, VAR_W, VAR_A, LEVEL, CAM_W, CAM_R, POINT = range(19, 26)

    assert export("Sequence", "Main_Sequence", Props(b).end()) == SEQ
    groups = [DIRG] + [G0 + i for i in range(len(names))]
    export("InterpData", "InterpData", Props(b).array("InterpGroups", len(groups), _objs(*groups))
           .float("InterpLength", 4.0).end(), outer=SEQ)
    export("InterpGroupDirector", "InterpGroupDirector", Props(b).array("InterpTracks", 1, _objs(T_CUT)).end(), outer=DATA)
    for i, n in enumerate(names):
        p = Props(b).array("InterpTracks", 1, _objs(T0 + i)).name("GroupName", n)
        if n == "CamR":
            p.name("m_nmSFXFindActor", "cam_r")
        elif n == "Player":
            p.name("m_nmSFXFindActor", "Player")
        export("InterpGroup", "InterpGroup", p.end(), outer=DATA, number=i + 1)
    cuts = [Props(b).name("TargetCamGroup", n).float("Time", float(i)).end() for i, n in enumerate(("CamW", "CamR", "CamA", "CamL", "CamU", "Player"))]
    export("InterpTrackDirector", "Director", Props(b).array("CutTrack", len(cuts), b"".join(cuts)).end(), outer=DIRG)
    tracks = [
        move([(0.0, (100.0, 200.0, 300.0)), (2.0, (300.0, 200.0, 300.0))], [(0.0, (0.0, 0.0, 90.0))]),  # CamW, world
        move([(0.0, (0.0, 0.0, 0.0)), (2.0, (100.0, 0.0, 0.0))], [(0.0, (0.0, 0.0, 0.0))], "IMF_RelativeToInitial"),
        move([(0.0, (100.0, 0.0, 0.0))], [(0.0, (0.0, 0.0, 0.0))], "IMF_AnchorObject"),
        move([(0.0, (0.0, 0.0, 0.0))], [(0.0, (0.0, 0.0, 0.0))], look_at="Target"),
        move([(0.0, (0.0, 0.0, 0.0)), (4.0, (0.0, 400.0, 0.0))], [(0.0, (0.0, 0.0, 0.0))]),  # Target walks along +Y
        move([(0.0, (0.0, 0.0, 0.0))], [(0.0, (0.0, 0.0, 0.0))], "IMF_RelativeToInitial"),  # CamU: nothing bound
        move([(0.0, (0.0, 0.0, 0.0))], [(0.0, (0.0, 0.0, 0.0))]),
    ]
    for i, t in enumerate(tracks):
        export("InterpTrackMove", "InterpTrackMove", t, outer=G0 + i)
    links = [link("Data", DATA), link("CamW", VAR_W), link("Anchor", VAR_A)]
    assert export("SeqAct_Interp", "SeqAct_Interp", Props(b).array("VariableLinks", len(links), b"".join(links)).end(), outer=SEQ) == ACT
    export("SeqVar_Object", "SeqVar_Object", Props(b).object("ObjValue", CAM_W).end(), outer=SEQ)
    export("SeqVar_Object", "SeqVar_Object", Props(b).object("ObjValue", POINT).end(), outer=SEQ, number=2)
    assert export("Level", "PersistentLevel", Props(b).end()) == LEVEL
    export("CameraActor", "CameraActor", Props(b).float("FOVAngle", 60.0).end(), outer=LEVEL)
    export("CameraActor", "CameraActor", Props(b).name("Tag", "cam_r").struct("Location", "Vector", vec(1000.0, 0.0, 0.0))
           .struct("Rotation", "Rotator", struct.pack("<3i", 0, 16384, 0)).end(), outer=LEVEL, number=2)
    assert export("TargetPoint", "TargetPoint", Props(b).struct("Location", "Vector", vec(0.0, 500.0, 0.0))
                  .struct("Rotation", "Rotator", struct.pack("<3i", 0, 32768, 0)).end(), outer=LEVEL) == POINT
    return ME3Package("Move.pcc", raw_bytes=b.build())


def _fwd_loc(m):
    """(forward = the matrix's X row, location) of a UE3 row-major matrix, rounded."""
    return tuple(round(v, 4) + 0.0 for v in m[0:3]), tuple(round(v, 3) + 0.0 for v in m[12:15])


def test_move_cameras(move_pkg):
    cs = parse_cutscenes(move_pkg)[0]
    rigs = {r.name: r for r in cs.camera_rigs()}
    assert [(r.name, r.kind) for r in cs.camera_rigs()] == [
        ("CamW", "move"), ("CamR", "move"), ("CamA", "move"), ("CamL", "move"), ("CamU", "move"), ("Player", "player")]
    assert cs.anchor.actors == [25] and list_cutscenes(move_pkg)[0].cameras == 5
    # Cuts back to the game's camera: the player's group, or the director's own (UE3 default name)
    assert [cs.is_gameplay_cut(c) for c in cs.cuts] == [False] * 5 + [True]
    assert cs.is_gameplay_cut(CutKey(0.0, "DirGroup")) and not cs.is_gameplay_cut(CutKey(0.0, "Nobody"))
    assert find_tagged_actor(move_pkg, "CAM_R") == 24 and find_tagged_actor(move_pkg, "nope") == 0

    # World: the keys are the camera's placement; yaw 90 looks down +Y. The bound actor's FOVAngle
    # is the FOV without a track.
    w, why = resolve_move_camera(move_pkg, cs, rigs["CamW"])
    assert why == "" and w.base is None and w.fov_at(0.0) == 60.0
    assert _fwd_loc(w.matrix_at(0.0)) == ((0.0, 1.0, 0.0), (100.0, 200.0, 300.0))
    assert _fwd_loc(w.matrix_at(1.0))[1] == (200.0, 200.0, 300.0)

    # Relative to the camera actor (found by tag): it starts at (1000, 0, 0) facing +Y, so moving
    # 100 along its own X ends at (1000, 100, 0)
    r, _ = resolve_move_camera(move_pkg, cs, rigs["CamR"])
    assert r.base_name == "CameraActor_1" and r.fov_at(0.0) == 90.0
    assert _fwd_loc(r.matrix_at(0.0)) == ((0.0, 1.0, 0.0), (1000.0, 0.0, 0.0))
    assert _fwd_loc(r.matrix_at(2.0))[1] == (1000.0, 100.0, 0.0)

    # Relative to the Anchor: a point at (0, 500, 0) facing -X; 100 along its X is (-100, 500, 0)
    a, _ = resolve_move_camera(move_pkg, cs, rigs["CamA"])
    assert a.base_name == "TargetPoint"
    assert _fwd_loc(a.matrix_at(0.0)) == ((-1.0, 0.0, 0.0), (-100.0, 500.0, 0.0))

    # Look-at: aims at Target wherever it walks (from the origin, at it, then up +Y)
    look, _ = resolve_move_camera(move_pkg, cs, rigs["CamL"])
    assert look.look_at is not None and look.look_at_missing == ""
    look.track.pos_curve.points[0].value = (0.0, -100.0, 0.0)  # stand off the target's path
    assert _fwd_loc(look.matrix_at(0.0))[0] == (0.0, 1.0, 0.0)
    fwd = look.matrix_at(4.0)[0:3]
    assert fwd[1] > 0.99 and abs(fwd[0]) < 1e-6

    # Nothing to be relative to: left out with the reason
    u, why = resolve_move_camera(move_pkg, cs, rigs["CamU"])
    assert u is None and "runtime" in why
    assert resolve_move_camera(move_pkg, cs, rigs["Player"]) == (None, "not a Move-track camera")


def test_look_at_rotator():
    k = 65536.0 / 360.0
    assert look_at_rotator((0, 0, 0), (0, 10, 0)) == pytest.approx((0.0, 90.0 * k, 0.0))
    assert look_at_rotator((0, 0, 0), (10, 0, 10)) == pytest.approx((45.0 * k, 0.0, 0.0))


def test_cutscene_names_unique():
    """Two sequences each holding a PrefabSequence_5.InterpData_0, and a sequence with two
    InterpData. A prefab's own sequence is a template the game never plays: not listed."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in ("Prefab", "PrefabSequence", "Sequence", "InterpData")}
    net = struct.pack("<i", 0)
    data = net + Props(b).float("InterpLength", 1.0).end()
    prefab = b.add_export(cls["Prefab"], "AlliDropShip_Full", data=net + Props(b).end())
    s = b.add_export(cls["PrefabSequence"], "PrefabSequence", data=net + Props(b).end(), outer=prefab, number=6)
    template = b.add_export(cls["InterpData"], "InterpData", data=data, outer=s, number=1)
    for parent in ("DropShip_A", "DropShip_B"):
        p = b.add_export(cls["Sequence"], parent, data=net + Props(b).end())
        s = b.add_export(cls["PrefabSequence"], "PrefabSequence", data=net + Props(b).end(), outer=p, number=6)
        b.add_export(cls["InterpData"], "InterpData", data=data, outer=s, number=1)
    s = b.add_export(cls["Sequence"], "Seq_Corpse", data=net + Props(b).end())
    corpse = [b.add_export(cls["InterpData"], "InterpData", data=data, outer=s, number=n) for n in (1, 4)]
    s = b.add_export(cls["Sequence"], "ANIMCUTSCENE_alone", data=net + Props(b).end())
    lone = b.add_export(cls["InterpData"], "InterpData", data=data, outer=s)
    pkg = ME3Package("Names.pcc", raw_bytes=b.build())
    names = [i.name for i in list_cutscenes(pkg)]
    assert names == [
        "DropShip_A.PrefabSequence_5.InterpData_0", "DropShip_B.PrefabSequence_5.InterpData_0",
        "Seq_Corpse.InterpData_0", "Seq_Corpse.InterpData_3", "ANIMCUTSCENE_alone"]
    assert parse_cutscene(pkg, lone).name == "ANIMCUTSCENE_alone"
    assert parse_cutscene(pkg, corpse[0]).name == "Seq_Corpse.InterpData_0"  # named as in the list
    assert parse_cutscene(pkg, template).name == "InterpData_0"  # still readable by index


def test_inherited_from_archetypes():
    """A level's copy of a prefab's sequence saves only its differences from the prefab's, which
    saves only its differences from the prefab's previous version: group names, the length, track
    keys and variables come from along the ObjectArchetype chain, nearest first; a variable set
    to None on the way stays None."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Prefab", "PrefabSequence", "Sequence", "InterpData", "InterpGroup", "InterpTrackMove",
        "SeqAct_Interp", "SeqVar_Object", "InterpActor")}
    net = struct.pack("<i", 0)

    def export(c, name, props, outer=0, archetype=0, number=0):
        return b.add_export(cls[c], name, data=net + props, outer=outer, archetype=archetype, number=number)

    def links(data, door, ramp):
        vl = [Props(b).str("LinkDesc", "Data").array("LinkedVariables", 1, _objs(data)).end(),
              Props(b).str("LinkDesc", "Door").array("LinkedVariables", 1, _objs(door)).end(),
              Props(b).str("LinkDesc", "Ramp").array("LinkedVariables", 1, _objs(ramp)).end()]
        return Props(b).array("VariableLinks", 3, b"".join(vl)).end()

    PREFAB, OLD_SEQ, OLD_DATA, OLD_DOOR, OLD_RAMP, OLD_TRACK, OLD_VAR, OLD_RVAR, ARC_ACTOR, OLD_ACT = range(1, 11)
    NEW_SEQ, NEW_DATA, NEW_DOOR, NEW_RAMP, NEW_TRACK, NEW_VAR, NEW_RVAR, NEW_ACT = range(11, 19)
    MAIN, SEQ, DATA, DOOR, RAMP, TRACK, VAR, RVAR, ACT, ACTOR = range(19, 29)
    # The prefab's first version: everything set
    assert export("Prefab", "Shuttle", Props(b).object("PrefabSequence", NEW_SEQ).end()) == PREFAB
    export("PrefabSequence", "PrefabSequence", Props(b).end(), outer=PREFAB, number=1)
    export("InterpData", "InterpData", Props(b).array("InterpGroups", 2, _objs(OLD_DOOR, OLD_RAMP))
           .float("InterpLength", 7.5).end(), outer=OLD_SEQ)
    export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 1, _objs(OLD_TRACK))
           .name("GroupName", "Door").end(), outer=OLD_DATA)
    export("InterpGroup", "InterpGroup", Props(b).name("GroupName", "Ramp").end(), outer=OLD_DATA, number=2)
    pos = _curve(b, _point(b, 0.0, (0.0, 0.0, 0.0)), _point(b, 2.0, (0.0, 0.0, 300.0)))
    export("InterpTrackMove", "Move", Props(b).struct("PosTrack", "InterpCurveVector", pos).end(), outer=OLD_DOOR)
    export("SeqVar_Object", "SeqVar_Object", Props(b).object("ObjValue", ARC_ACTOR).end(), outer=OLD_SEQ)
    export("SeqVar_Object", "SeqVar_Object", Props(b).object("ObjValue", ARC_ACTOR).end(), outer=OLD_SEQ, number=2)
    export("InterpActor", "Shuttle_Arc0", Props(b).end(), outer=PREFAB)
    export("SeqAct_Interp", "SeqAct_Interp", links(OLD_DATA, OLD_VAR, OLD_RVAR), outer=OLD_SEQ)
    # Its current version: copies of the first, the ramp's variable cleared
    export("PrefabSequence", "PrefabSequence", Props(b).end(), outer=PREFAB, number=2, archetype=OLD_SEQ)
    export("InterpData", "InterpData", Props(b).array("InterpGroups", 2, _objs(NEW_DOOR, NEW_RAMP)).end(),
           outer=NEW_SEQ, archetype=OLD_DATA)
    export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 1, _objs(NEW_TRACK)).end(),
           outer=NEW_DATA, archetype=OLD_DOOR)
    export("InterpGroup", "InterpGroup", Props(b).end(), outer=NEW_DATA, number=2, archetype=OLD_RAMP)
    export("InterpTrackMove", "Move", Props(b).end(), outer=NEW_DOOR, archetype=OLD_TRACK)
    export("SeqVar_Object", "SeqVar_Object", Props(b).end(), outer=NEW_SEQ, archetype=OLD_VAR)
    export("SeqVar_Object", "SeqVar_Object", Props(b).object("ObjValue", 0).end(), outer=NEW_SEQ, number=2, archetype=OLD_RVAR)
    export("SeqAct_Interp", "SeqAct_Interp", links(NEW_DATA, NEW_VAR, NEW_RVAR), outer=NEW_SEQ, archetype=OLD_ACT)
    # The level's copy, bound to the level's actor
    export("Sequence", "Main_Sequence", Props(b).end())
    export("PrefabSequence", "Shuttle_Seq", Props(b).end(), outer=MAIN, archetype=NEW_SEQ)
    export("InterpData", "InterpData", Props(b).array("InterpGroups", 2, _objs(DOOR, RAMP)).end(), outer=SEQ, archetype=NEW_DATA)
    export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 1, _objs(TRACK)).end(), outer=DATA, archetype=NEW_DOOR)
    export("InterpGroup", "InterpGroup", Props(b).end(), outer=DATA, number=2, archetype=NEW_RAMP)
    export("InterpTrackMove", "Move", Props(b).end(), outer=DOOR, archetype=NEW_TRACK)
    export("SeqVar_Object", "SeqVar_Object", Props(b).object("ObjValue", ACTOR).end(), outer=SEQ, archetype=NEW_VAR)
    export("SeqVar_Object", "SeqVar_Object", Props(b).end(), outer=SEQ, number=2, archetype=NEW_RVAR)
    export("SeqAct_Interp", "SeqAct_Interp", links(DATA, VAR, RVAR), outer=SEQ, archetype=NEW_ACT)
    assert export("InterpActor", "InterpActor", Props(b).end()) == ACTOR
    pkg = ME3Package("Prefab.pcc", raw_bytes=b.build())

    assert [i.name for i in list_cutscenes(pkg)] == ["Shuttle_Seq"]  # the templates aren't played
    cs = parse_cutscenes(pkg)[0]
    assert cs.length == 7.5 and [g.name for g in cs.groups] == ["Door", "Ramp"]
    door, ramp = cs.groups
    move = door.move_track
    assert move is not None and [p.value for p in move.pos_curve.points] == [(0.0, 0.0, 0.0), (0.0, 0.0, 300.0)]
    assert door.binding.actors == [ACTOR]  # the level's own value wins
    assert ramp.binding.actors == []  # cleared in the current version, not the first one's actor
    # The template, read by index, binds the prefab's archetype actor
    assert parse_cutscene(pkg, OLD_DATA).groups[0].binding.actors == [ARC_ACTOR]


def test_euler_to_rotator():
    k = 65536.0 / 360.0
    # EulerTrack is (X roll, Y pitch, Z yaw) in degrees; FRotator is (pitch, yaw, roll) in UE3 units
    assert euler_to_rotator((10.0, 20.0, 90.0)) == pytest.approx((20.0 * k, 16384.0, 10.0 * k))
    assert euler_to_rotator((0.0, 0.0, 0.5))[1] == pytest.approx(0.5 * k)  # fractional, not rounded


def test_switch_states():
    keys = [SwitchKey(1.0, "on"), SwitchKey(2.0, "off"), SwitchKey(3.0, "toggle"), SwitchKey(4.0, "hide"), SwitchKey(4.0, "show")]
    # A change is listed once; two keys on one time leave the later one's state
    assert switch_states(keys, False) == [(0.0, False), (1.0, True), (2.0, False), (3.0, True)]
    assert switch_states(keys, True) == [(0.0, True), (2.0, False), (3.0, True)]
    assert switch_states([SwitchKey(0.0, "off")], True) == [(0.0, False)]  # a key at 0 is the start state
    assert switch_states([], True) == [(0.0, True)]
    # A trigger is a one-shot burst: a pulse while off, nothing while on or without a pulse length
    burst = [SwitchKey(1.0, "trigger"), SwitchKey(1.2, "trigger"), SwitchKey(3.0, "trigger")]
    assert switch_states(burst, False, 0.5) == [(0.0, False), (1.0, True), (1.7, False), (3.0, True), (3.5, False)]
    assert switch_states(burst, True, 0.5) == [(0.0, True)] and switch_states(burst, False) == [(0.0, False)]


@pytest.fixture(scope="module")
def effects_pkgs():
    """A cutscene that places a ship (found by tag), switches an emitter attached to it (bound),
    fires a one-shot emitter that lives in another package of the map, hides and shows a door, and
    names a pawn the game spawns at runtime. Returns (cutscene package, sibling package)."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Sequence", "InterpData", "InterpGroup", "InterpGroupDirector", "InterpTrackDirector", "InterpTrackMove",
        "InterpTrackToggle", "InterpTrackVisibility", "InterpTrackAnimControl", "SeqAct_Interp", "SeqVar_Object",
        "Level", "SkeletalMeshActor", "Emitter", "ParticleSystemComponent", "ParticleSystem", "InterpActor", "CameraActor",
    )}
    net = struct.pack("<i", 0)

    def export(cls_name, name, props, outer=0, number=0):
        return b.add_export(cls[cls_name], name, data=net + props, outer=outer, number=number)

    def move(*pos):
        return Props(b).struct("PosTrack", "InterpCurveVector", _curve(b, *(_point(b, t, v) for t, v in pos))).end()

    def keys(prop, enum, *pairs):
        out = []
        for t, action in pairs:
            k = Props(b)
            if t:
                k.float("Time", t)
            if action:  # left out: the enum's first value (ETTA_Off, EVTA_Hide)
                k.enum(prop, enum, action)
            out.append(k.end())
        return len(out), b"".join(out)

    SEQ, DATA, DIRG = 1, 2, 3
    names = ["Cam", "Ship", "Smoke", "Boom", "Door", "Husk", "Player", "Hero"]
    G0 = 4
    T_CUT, T_CAM, T_SHIP, T_SMOKE, T_BOOM, T_DOOR, T_HUSK, T_PLAYER, T_HERO = range(12, 21)
    ACT, VAR_SMOKE, VAR_DOOR, LEVEL, SHIP, EMITTER, PSC, PSYS, DOOR, CAMERA = range(21, 31)

    assert export("Sequence", "Main_Sequence", Props(b).end()) == SEQ
    groups = [DIRG] + [G0 + i for i in range(len(names))]
    export("InterpData", "InterpData", Props(b).array("InterpGroups", len(groups), _objs(*groups)).float("InterpLength", 6.0).end(), outer=SEQ)
    export("InterpGroupDirector", "InterpGroupDirector", Props(b).array("InterpTracks", 1, _objs(T_CUT)).end(), outer=DATA)
    tags = {"Cam": "cine_cam", "Ship": "cine_ship", "Boom": "boom_fx", "Husk": "spawned_husk", "Player": "Player", "Hero": "spawned_hero"}
    for i, n in enumerate(names):
        p = Props(b).array("InterpTracks", 1, _objs(T_CAM + i)).name("GroupName", n)
        if n in tags:
            p.name("m_nmSFXFindActor", tags[n])
        export("InterpGroup", "InterpGroup", p.end(), outer=DATA, number=i + 1)
    assert export("InterpTrackDirector", "Director", Props(b).array("CutTrack", 1, Props(b).name("TargetCamGroup", "Cam").end()).end(), outer=DIRG) == T_CUT
    export("InterpTrackMove", "InterpTrackMove", move((0.0, (0.0, 0.0, 0.0))), outer=G0)
    export("InterpTrackMove", "InterpTrackMove", move((0.0, (0.0, 0.0, 1000.0)), (6.0, (600.0, 0.0, 1000.0))), outer=G0 + 1, number=2)
    export("InterpTrackToggle", "InterpTrackToggle", Props(b).array("ToggleTrack", *keys("ToggleAction", "ETrackToggleAction", (1.0, "ETTA_On"), (2.0, ""))).end(), outer=G0 + 2)
    export("InterpTrackToggle", "InterpTrackToggle", Props(b).array("ToggleTrack", *keys("ToggleAction", "ETrackToggleAction", (3.0, "ETTA_Trigger"))).end(), outer=G0 + 3, number=2)
    export("InterpTrackVisibility", "InterpTrackVisibility", Props(b).array("VisibilityTrack", *keys("Action", "EVisibilityTrackAction", (2.0, ""), (3.0, "EVTA_Show"))).end(), outer=G0 + 4)
    export("InterpTrackMove", "InterpTrackMove", move((0.0, (0.0, 0.0, 0.0))), outer=G0 + 5, number=3)
    export("InterpTrackMove", "InterpTrackMove", move((0.0, (0.0, 0.0, 0.0))), outer=G0 + 6, number=4)
    assert export("InterpTrackAnimControl", "InterpTrackAnimControl", Props(b).array("AnimSeqs", 1, Props(b).name("AnimSeqName", "run").end()).end(), outer=G0 + 7) == T_HERO

    def link(desc, *uids):
        return Props(b).str("LinkDesc", desc).array("LinkedVariables", len(uids), _objs(*uids)).end()

    links = [link("Data", DATA), link("Smoke", VAR_SMOKE), link("Door", VAR_DOOR)]
    assert export("SeqAct_Interp", "SeqAct_Interp", Props(b).array("VariableLinks", len(links), b"".join(links)).end(), outer=SEQ) == ACT
    export("SeqVar_Object", "SeqVar_Object", Props(b).object("ObjValue", EMITTER).end(), outer=SEQ)
    export("SeqVar_Object", "SeqVar_Object", Props(b).object("ObjValue", DOOR).end(), outer=SEQ, number=2)
    assert export("Level", "PersistentLevel", Props(b).end()) == LEVEL
    export("SkeletalMeshActor", "SkeletalMeshActor", Props(b).name("Tag", "cine_ship").bool("bHidden", True)
           .struct("Location", "Vector", struct.pack("<3f", 0.0, 0.0, 500.0)).end(), outer=LEVEL)
    export("Emitter", "Emitter", Props(b).object("ParticleSystemComponent", PSC).object("Base", SHIP).name("BaseBoneName", "Hull")
           .struct("Location", "Vector", struct.pack("<3f", -100.0, 0.0, 500.0)).float("DrawScale", 2.0).end(), outer=LEVEL, number=5)
    # Components carry a TemplateOwnerClass int before the NetIndex
    b.add_export(cls["ParticleSystemComponent"], "ParticleSystemComponent", outer=EMITTER,
                 data=struct.pack("<ii", 0, 0) + Props(b).object("Template", PSYS).bool("bAutoActivate", False).end())
    export("ParticleSystem", "Engine_Smoke", Props(b).end())
    assert export("InterpActor", "InterpActor", Props(b).object("Base", EMITTER).end(), outer=LEVEL) == DOOR
    export("CameraActor", "CameraActor", Props(b).name("Tag", "cine_cam").end(), outer=LEVEL)
    cine = ME3Package("BioD_Map_100Cine.pcc", raw_bytes=b.build())

    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in ("Level", "Emitter", "InterpActor")}
    lvl = b.add_export(cls["Level"], "PersistentLevel", data=net + Props(b).end())
    b.add_export(cls["InterpActor"], "InterpActor", data=net + Props(b).name("Tag", "Boom_FX").end())  # not in the level
    b.add_export(cls["Emitter"], "Emitter", data=net + Props(b).name("Tag", "Boom_FX").end(), outer=lvl, number=3)
    return cine, ME3Package("BioD_Map_200.pcc", raw_bytes=b.build())


def test_toggle_and_visibility_tracks(effects_pkgs):
    cine, _ = effects_pkgs
    cs = parse_cutscenes(cine)[0]
    smoke, boom, door = cs.group("Smoke"), cs.group("Boom"), cs.group("Door")
    assert [(k.time, k.action) for k in smoke.toggle_track.toggle_keys] == [(1.0, "on"), (2.0, "off")]
    assert [(k.time, k.action) for k in boom.toggle_track.toggle_keys] == [(3.0, "trigger")]
    assert [(k.time, k.action) for k in door.visibility_track.visibility_keys] == [(2.0, "hide"), (3.0, "show")]
    assert smoke.visibility_track is None and door.toggle_track is None and cs.group("Ship").keyed_move_track is not None

    # The emitter starts as its bAutoActivate says; a track of triggers alone is a one-shot effect
    assert group_toggle(smoke, auto_activate=False) == [(0.0, False), (1.0, True), (2.0, False)]
    assert group_toggle(smoke, auto_activate=True) == [(0.0, True), (2.0, False)]
    assert group_toggle(boom, auto_activate=True, pulse=0.5) == [(0.0, False), (3.0, True), (3.5, False)]
    assert group_toggle(door) is None
    # An actor about to be hidden is on show, whatever the level says; one about to be shown is hidden
    assert group_visibility(door, hidden_in_level=True) == [(0.0, True), (2.0, False), (3.0, True)]
    door.visibility_track.visibility_keys.pop(0)
    assert group_visibility(door) == [(0.0, False), (3.0, True)]
    assert group_visibility(smoke) is None


def test_placed_groups_and_their_actors(effects_pkgs):
    cine, other = effects_pkgs
    cs = parse_cutscenes(cine)[0]
    # No camera, no player, nothing with AnimControl keys
    assert [g.name for g in cs.placed_groups()] == ["Ship", "Smoke", "Boom", "Door", "Husk"]
    assert [g.name for g in cs.actor_groups()] == ["Hero"] and cs.group("Hero").tag == "spawned_hero"
    assert anchor_matrix(cine, cs)[0] is None

    index = actor_index(cine)
    assert actor_index(cine) is index and sorted(index) == [25, 26, 29, 30]  # the level's actors, read once
    ship, emitter = index[25], index[26]
    assert (ship.name, ship.class_name, ship.tag, ship.hidden, ship.location) == ("SkeletalMeshActor", "SkeletalMeshActor", "cine_ship", True, (0.0, 0.0, 500.0))
    assert (emitter.name, emitter.base, emitter.base_bone, emitter.effect, emitter.auto_activate) == ("Emitter_4", 25, "Hull", "Engine_Smoke", False)
    assert emitter.matrix[0] == 2.0 and emitter.matrix[12:15] == (-100.0, 0.0, 500.0)
    assert index[29].auto_activate and not index[29].effect
    # Attached actors, parents first: the emitter on the ship, the door on the emitter
    assert [a.uindex for a in attached_actors(cine, 25)] == [26, 29] and attached_actors(cine, 29) == []

    def siblings():
        siblings.walked += 1
        yield other
    siblings.walked = 0

    assert locate_group_actor(cine, cs.group("Ship"), siblings()) == (cine, 25)  # by tag, here
    assert locate_group_actor(cine, cs.group("Smoke"), siblings()) == (cine, 26)  # bound
    assert siblings.walked == 0  # other packages are only opened when the actor isn't here
    assert locate_group_actor(cine, cs.group("Boom"), siblings()) == (other, 3)  # by tag, in the level of another package
    assert locate_group_actor(cine, cs.group("Boom")) is None
    assert locate_group_actor(cine, cs.group("Husk"), siblings()) is None  # spawned at runtime
    assert locate_group_actor(cine, cs.group("Player"), siblings()) is None
    assert find_tagged_actor(other, "boom_fx") == 3


@pytest.fixture(scope="module")
def keyed_pkg():
    """A cutscene that keys a lamp's brightness and colour, two parameters of a panel's
    MaterialInstanceActor (and one more on a disabled track), a fog's density, and switches an
    emitter; the director cuts to a camera that also keys its FOV."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Sequence", "InterpData", "InterpGroup", "InterpGroupDirector", "InterpTrackDirector", "InterpTrackMove",
        "InterpTrackFloatProp", "InterpTrackColorProp", "InterpTrackFloatMaterialParam",
        "InterpTrackVectorMaterialParam", "InterpTrackToggle", "Level", "MaterialInstanceActor",
        "MaterialInstanceConstant", "PointLight",
    )}
    net = struct.pack("<i", 0)

    def export(cls_name, name, props, outer=0, number=0):
        return b.add_export(cls[cls_name], name, data=net + props, outer=outer, number=number)

    def fprop(name, *pts):
        return Props(b).name("PropertyName", name).struct("FloatTrack", "InterpCurveFloat", _curve(b, *pts))

    def vprop(prop, name, *pts):
        return Props(b).name(prop, name).struct("VectorTrack", "InterpCurveVector", _curve(b, *pts))

    SEQ, DATA, DIRG, CAM, LAMP, PANEL, FOG, SMOKE = range(1, 9)
    T_CUT, T_MOVE, T_FOV, T_BRIGHT, T_COLOR, T_RADIUS, T_EMIS, T_BASE, T_OFF, T_DENSITY, T_TOGGLE = range(9, 20)
    LEVEL, MIA, MIC, LIGHT = range(20, 24)

    assert export("Sequence", "Main_Sequence", Props(b).end()) == SEQ
    export("InterpData", "InterpData", Props(b).array("InterpGroups", 6, _objs(DIRG, CAM, LAMP, PANEL, FOG, SMOKE))
           .float("InterpLength", 4.0).end(), outer=SEQ)
    export("InterpGroupDirector", "InterpGroupDirector", Props(b).array("InterpTracks", 1, _objs(T_CUT)).end(), outer=DATA)
    for i, (name, tracks) in enumerate([
        ("Cam", (T_MOVE, T_FOV)), ("Lamp", (T_BRIGHT, T_COLOR, T_RADIUS)), ("Panel", (T_EMIS, T_BASE, T_OFF)),
        ("Fog", (T_DENSITY,)), ("Smoke", (T_TOGGLE,)),
    ]):
        export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", len(tracks), _objs(*tracks))
               .name("GroupName", name).end(), outer=DATA, number=i + 1)
    assert export("InterpTrackDirector", "Director", Props(b).array("CutTrack", 1, Props(b).name("TargetCamGroup", "Cam").end()).end(), outer=DIRG) == T_CUT
    export("InterpTrackMove", "Move", Props(b).struct("PosTrack", "InterpCurveVector", _curve(b, _point(b, 0.0, (0.0, 0.0, 0.0)))).end(), outer=CAM)
    export("InterpTrackFloatProp", "FOVAngle", fprop("FOVAngle", _point(b, 0.0, 40.0)).end(), outer=CAM)
    export("InterpTrackFloatProp", "Brightness", fprop("PointLightComponent0.Brightness",
           _point(b, 0.0, 0.25), _point(b, 1.0, 1.5), _point(b, 2.0, 0.25)).end(), outer=LAMP)
    export("InterpTrackColorProp", "LightColor", vprop("PropertyName", "PointLightComponent0.LightColor",
           _point(b, 0.0, (0.41, 0.0, 0.0))).end(), outer=LAMP)
    export("InterpTrackFloatProp", "Radius", fprop("PointLightComponent0.Radius", _point(b, 0.0, 512.0)).end(), outer=LAMP)
    export("InterpTrackFloatMaterialParam", "Emis", Props(b).name("ParamName", "Emiss_Intensity")
           .struct("FloatTrack", "InterpCurveFloat", _curve(b, _point(b, 0.0, 0.05, "CIM_Constant"), _point(b, 1.0, 0.3))).end(), outer=PANEL)
    export("InterpTrackVectorMaterialParam", "Base", vprop("ParamName", "Emissive_Base_Color",
           _point(b, 0.0, (1.0, 0.5, 0.0))).end(), outer=PANEL)
    export("InterpTrackFloatMaterialParam", "Off", Props(b).name("ParamName", "Glitch_Depth").bool("bDisableTrack", True)
           .struct("FloatTrack", "InterpCurveFloat", _curve(b, _point(b, 0.0, 1.0))).end(), outer=PANEL)
    export("InterpTrackFloatProp", "Density", fprop("HeightFogComponent0.Density", _point(b, 0.0, 0.02)).end(), outer=FOG)
    export("InterpTrackToggle", "Toggle", Props(b).array("ToggleTrack", 1, Props(b).float("Time", 1.0)
           .enum("ToggleAction", "ETrackToggleAction", "ETTA_On").end()).end(), outer=SMOKE)
    assert export("Level", "PersistentLevel", Props(b).end()) == LEVEL
    export("MaterialInstanceActor", "MaterialInstanceActor", Props(b).object("MatInst", MIC).end(), outer=LEVEL)
    export("MaterialInstanceConstant", "Panel_MIC", Props(b).end())
    assert export("PointLight", "PointLight", Props(b).end(), outer=LEVEL) == LIGHT
    return ME3Package("BioD_Keyed.pcc", raw_bytes=b.build())


def test_keyed_material_and_light_tracks(keyed_pkg):
    cs = parse_cutscenes(keyed_pkg)[0]
    lamp, panel, fog = cs.group("Lamp"), cs.group("Panel"), cs.group("Fog")
    # Brightness and LightColor of a light component; its Radius is not keyed
    assert [(t.class_name, t.light_property) for t in lamp.light_tracks] == [
        ("InterpTrackFloatProp", "brightness"), ("InterpTrackColorProp", "color")]
    assert lamp.material_param_tracks == [] and fog.light_tracks == [] and fog.material_param_tracks == []
    assert lamp.light_tracks[0].float_curve.eval(1.0) == pytest.approx(1.5)
    # ParamName names the parameter; the disabled track is left out
    assert [(t.property_name, t.is_material_param) for t in panel.material_param_tracks] == [
        ("Emiss_Intensity", True), ("Emissive_Base_Color", True)]
    assert panel.material_param_tracks[0].float_curve.eval(0.5) == pytest.approx(0.05)  # stepped
    assert not cs.group("Cam").tracks[1].light_property  # FOVAngle
    # The camera (it has a FOV track) and the fog are left out; the toggle may switch a light
    assert [g.name for g in cs.keyed_groups()] == ["Lamp", "Panel", "Smoke"]


def test_material_instance_of(keyed_pkg):
    assert material_instance_of(keyed_pkg, 21) == 22
    assert material_instance_of(keyed_pkg, 23) == 0  # a light, not a MaterialInstanceActor
    assert material_instance_of(keyed_pkg, 0) == 0 and material_instance_of(keyed_pkg, -1) == 0


def test_light_color():
    assert light_color((0.41, 0.0, 0.0)) == pytest.approx((0.41, 0.0, 0.0))
    assert light_color((2.0, -0.5, 0.5, 1.0)) == (1.0, 0.0, 0.5)


@pytest.fixture(scope="module")
def dof_pkg():
    """A cutscene whose director keys depth of field (stored out of time order), with a second DOF
    track on a plain group named DOF, as BioD_Kro001_702AtlasIntro has."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Sequence", "InterpData", "InterpGroup", "InterpGroupDirector", "InterpTrackDirector", "BioEvtSysTrackDOF")}
    net = struct.pack("<i", 0)

    def export(cls_name, name, props, outer=0, number=0):
        return b.add_export(cls[cls_name], name, data=net + props, outer=outer, number=number)

    def data(enable, focus, radius, near, far, blend=0.0):
        return (Props(b).struct("vFocusPosition", "Vector", struct.pack("<3f", 0.0, 0.0, 0.0))
                .float("fFalloffExponent", 2.0).float("fBlurKernelSize", 2.9).float("fMaxNearBlurAmount", near)
                .float("fMaxFarBlurAmount", far).struct("cModulateBlurColor", "Color", bytes((128, 128, 128, 255)))
                .float("fFocusInnerRadius", radius).float("fFocusDistance", focus).float("fInterpolateSeconds", blend)
                .bool("bEnableDOF", enable).end())

    def track(keys):
        times = [Props(b).name("KeyName", "DOF").float("fTime", t).end() for t, _ in keys]
        return (Props(b).array("m_aDOFData", len(keys), b"".join(d for _, d in keys))
                .array("m_aTrackKeys", len(keys), b"".join(times)).end())

    SEQ, DATA, DIRG, GRP, T_CUT, T_DOF, T_DOF2 = range(1, 8)
    export("Sequence", "Main_Sequence", Props(b).end())
    export("InterpData", "InterpData", Props(b).array("InterpGroups", 2, _objs(GRP, DIRG)).float("InterpLength", 6.0).end(), outer=SEQ)
    export("InterpGroupDirector", "InterpGroupDirector", Props(b).array("InterpTracks", 2, _objs(T_CUT, T_DOF)).end(), outer=DATA)
    export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 1, _objs(T_DOF2)).name("GroupName", "DOF").end(), outer=DATA)
    export("InterpTrackDirector", "Director", Props(b).array("CutTrack", 1, Props(b).name("TargetCamGroup", "Cam").end()).end(), outer=DIRG)
    export("BioEvtSysTrackDOF", "BioEvtSysTrackDOF", track([
        (2.0, data(True, 600.0, 300.0, 0.5, 1.0, blend=1.0)),
        (0.0, data(True, 200.0, 600.0, 1.0, 1.0)),
        (4.0, data(False, 0.0, 0.0, 0.0, 0.0)),
    ]), outer=DIRG)
    export("BioEvtSysTrackDOF", "BioEvtSysTrackDOF", track([(0.0, data(True, 100.0, 50.0, 1.0, 1.0))]), outer=GRP, number=2)
    return ME3Package("BioD_Dof.pcc", raw_bytes=b.build())


def test_dof_track_keys(dof_pkg):
    cs = parse_cutscenes(dof_pkg)[0]
    tracks = cs.dof_tracks()
    # The director's track comes first even though the DOF group is listed before it
    assert len(tracks) == 2 and cs.dof_track is tracks[0] is cs.director.dof_track
    keys = cs.dof_track.dof_keys
    assert [k.time for k in keys] == [0.0, 2.0, 4.0]
    first = keys[0]
    assert (first.enabled, first.focus_distance, first.inner_radius, first.near_blur, first.far_blur) == (True, 200.0, 600.0, 1.0, 1.0)
    assert first.kernel == pytest.approx(2.9) and first.falloff == 2.0 and first.blend == 0.0
    assert keys[1].blend == 1.0 and not keys[2].enabled
    assert tracks[1].dof_keys[0].focus_distance == 100.0


def test_dof_at():
    keys = [
        DofKey(0.0, True, 200.0, 600.0, 1.0, 1.0, 2.9),
        DofKey(2.0, True, 600.0, 300.0, 0.5, 1.0, 2.0, blend=1.0),
        DofKey(4.0, False),
    ]
    assert dof_at([], 1.0) is None
    st = dof_at(keys, 1.0)
    assert st == DofState(200.0, 600.0, 1.0, 1.0, 2.9) and st.on
    # Half way through the second key's one-second blend
    mid = dof_at(keys, 2.5)
    assert (mid.focus_distance, mid.inner_radius, mid.near_blur, mid.far_blur) == pytest.approx((400.0, 450.0, 0.75, 1.0))
    assert mid.kernel == pytest.approx(2.45)
    assert dof_at(keys, 3.0) == DofState(600.0, 300.0, 0.5, 1.0, 2.0)
    # Switched off: the blur goes, the focus stays
    off = dof_at(keys, 4.0)
    assert not off.on and off.focus_distance == 600.0
    # Off before a first key that comes later, and a first key's blend fades in from no blur
    late = [DofKey(1.0, True, 300.0, 300.0, 1.0, 1.0, 2.0, blend=2.0)]
    assert not dof_at(late, 0.5).on
    assert dof_at(late, 2.0).far_blur == pytest.approx(0.5)
    # A key arriving mid-blend starts from where the blend has got to
    chain = [DofKey(0.0, True, 100.0, 100.0, 0.0, 0.0, 2.0), DofKey(0.0, True, 100.0, 100.0, 1.0, 1.0, 2.0, blend=2.0),
             DofKey(1.0, True, 100.0, 100.0, 0.0, 0.0, 2.0, blend=1.0)]
    assert dof_at(chain, 1.0).far_blur == pytest.approx(0.5)
    assert dof_at(chain, 1.5).far_blur == pytest.approx(0.25)


def test_gesture_groups():
    from me3_io.matinee import Cutscene, GestureKey, GroupBinding, InterpGroup

    def gesture(uid, find="", pose=""):
        return InterpTrack(uindex=uid, class_name="BioEvtSysTrackGesture", find_actor=find, pose_anim=pose,
                           gesture_keys=[] if pose else [GestureKey(0.0, "HMM_DL_HandChop", "DL_HandChop")])

    move = InterpTrack(uindex=90, class_name="InterpTrackMove",
                       pos_curve=InterpCurve([CurvePoint(0.0, (0.0,) * 3, (0.0,) * 3, (0.0,) * 3)]))
    groups = [
        InterpGroup(1, "Guard", "InterpGroup", [gesture(11)], binding=GroupBinding(actors=[5])),  # in place
        InterpGroup(2, "Liara", "InterpGroup", [gesture(12, "hench_liara", "WI_Idle")], find_actor="hench_liara"),
        InterpGroup(3, "Player", "InterpGroup", [gesture(13, "Player"), move], binding=GroupBinding(player=True)),
        InterpGroup(4, "PlayerStill", "InterpGroup", [gesture(14)], binding=GroupBinding(player=True)),
        InterpGroup(5, "Walker", "InterpGroup", [gesture(15), move], binding=GroupBinding(actors=[6])),
        InterpGroup(6, "Puppet", "InterpGroup", [gesture(16, "someone_else")], binding=GroupBinding(actors=[7])),
    ]
    off = gesture(17)
    off.disabled = True
    groups.append(InterpGroup(7, "Off", "InterpGroup", [off], binding=GroupBinding(actors=[8])))
    cs = Cutscene("cs", 1, 0, 5.0, groups=groups)
    # Walker is a placed group already; the still player stands wherever it is; Puppet's track
    # plays on another actor; Off's track is disabled
    assert [g.name for g in cs.placed_groups()] == ["Walker"]
    assert [g.name for g in cs.gesture_groups()] == ["Guard", "Liara", "Player"]
