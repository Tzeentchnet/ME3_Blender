"""Matinee cutscene parsing from a synthetic package: groups, tracks, curves, bindings, camera rigs."""

import struct

import pytest

from me3_io.matinee import (
    AnimKey,
    CurvePoint,
    InterpCurve,
    InterpTrack,
    euler_to_rotator,
    find_cutscene,
    list_cutscenes,
    parse_cutscene,
    parse_cutscenes,
    source_frame,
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
    assert (info.name, info.interp_uindex, info.length, info.groups, info.cameras, info.cuts) == ("ANIMCUTSCENE_test", 2, 10.0, 5, 1, 3)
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


def test_euler_to_rotator():
    k = 65536.0 / 360.0
    # EulerTrack is (X roll, Y pitch, Z yaw) in degrees; FRotator is (pitch, yaw, roll) in UE3 units
    assert euler_to_rotator((10.0, 20.0, 90.0)) == pytest.approx((20.0 * k, 16384.0, 10.0 * k))
    assert euler_to_rotator((0.0, 0.0, 0.5))[1] == pytest.approx(0.5 * k)  # fractional, not rounded
