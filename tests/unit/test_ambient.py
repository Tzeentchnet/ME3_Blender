"""Ambient poses: which idle a placed character plays (gesture modules, ambient performances,
race copies) or what its mesh's animation node holds, and the held-pose reduction."""

import math
import struct

from me3_io.ambient import (
    ambient_pose,
    choose_pose,
    held_sequence,
    is_ambient_actor_class,
    race_of_mesh,
)
from me3_io.animation import AnimSequenceData, BoneTrack
from me3_io.package import ME3Package
from synth import PccBuilder, Props


def test_choose_pose():
    idles = ["WI_TypeStanding1Idle", "DL_Idle", "FC_Communicator_Idle"]
    assert choose_pose(idles, 1) == (1, "start pose")
    # The actor's own default pose picks its pose of the performance
    assert choose_pose(idles, 1, "wi_typestanding1idle") == (0, "own default pose")
    # A default pose the performance doesn't have leaves the start pose
    assert choose_pose(idles, 1, "FC_AfraidIdle") == (1, "start pose")
    # -1: the game picks; the first pose stands in
    assert choose_pose(idles, -1) == (0, "first pose")


def test_race_of_mesh_and_actor_classes():
    assert race_of_mesh("HMM_ARM_CTHb_MDL") == "HMM"
    assert race_of_mesh("HMF_ARM_CTHd_MDL") == "HMF"
    assert race_of_mesh("RPR_HSK_NKDa_MDL") == "HSK"
    assert race_of_mesh("ASA_ARM_CTHa_MDL") == "HMF"  # asari share the female skeleton
    assert race_of_mesh("KRO_ARM_MEDa_MDL") == "KRO"
    assert is_ambient_actor_class("SFXStuntActor") and is_ambient_actor_class("SFXPawn_Garrus")
    assert not is_ambient_actor_class("SFXSeqAct_ToggleCombatPawn")
    assert not is_ambient_actor_class("SFXSkeletalMeshActor")


NET = struct.pack("<i", 0)  # a plain object's net index, ahead of its properties


def _objects(*uids):
    return struct.pack(f"<{len(uids)}i", *uids)


def _gesture_package(own_default: str = "", female_copy: bool = False):
    """A stunt actor whose gesture module names a two-pose performance starting at pose 1."""
    b = PccBuilder()
    cls = {c: b.add_import("SFXGame", "Class", c) for c in (
        "AnimSequence", "BioDynamicAnimSet", "SFXAmbPerfGameData", "SFXModule_Gestures", "SFXStuntActor")}
    typing = b.add_export(cls["AnimSequence"], "HMM_WI_StandTyping_WI_TypeStanding1Idle",
                          NET + Props(b).name("SequenceName", "WI_TypeStanding1Idle").end())
    idle = b.add_export(cls["AnimSequence"], "HMM_DL_StandingDefault_DL_Idle",
                        NET + Props(b).name("SequenceName", "DL_Idle").end())
    if female_copy:
        b.add_export(cls["AnimSequence"], "HMF_DL_StandingDefault_DL_Idle", NET + Props(b).name("SequenceName", "DL_Idle").end())
    set_typing = b.add_export(cls["BioDynamicAnimSet"], "BioDynamicAnimSet_1",
                              NET + Props(b).name("m_nmOrigSetName", "HMM_WI_StandTyping").array("Sequences", 1, _objects(typing)).end())
    set_idle = b.add_export(cls["BioDynamicAnimSet"], "BioDynamicAnimSet_2",
                            NET + Props(b).name("m_nmOrigSetName", "HMM_DL_StandingDefault").array("Sequences", 1, _objects(idle)).end())
    poses = (Props(b).name("nmAnimSet", "HMM_WI_StandTyping").name("nmAnimSeq", "WI_TypeStanding1Idle").end()
             + Props(b).name("nmAnimSet", "HMM_DL_StandingDefault").name("nmAnimSeq", "DL_Idle").end())
    perf = b.add_export(cls["SFXAmbPerfGameData"], "Working_on_Console",
                        NET + Props(b).array("m_aPoses", 2, poses).array("m_aAnimsets", 2, _objects(set_typing, set_idle))
                        .int("m_nStartPoseIndex", 1).end())
    mod = Props(b).object("m_pPerfGameData", perf)
    if own_default:
        mod = mod.name("m_nmDefaultPoseAnim", own_default)
    module = b.add_export(cls["SFXModule_Gestures"], "GestMod01", NET + mod.end())
    actor = b.add_export(cls["SFXStuntActor"], "SFXStuntActor", NET + Props(b).array("Modules", 1, _objects(module)).end())
    pkg = ME3Package("Synth.pcc", raw_bytes=b.build())
    return pkg, pkg.get_export(actor)


def test_performance_start_pose():
    pkg, actor = _gesture_package()
    pose = ambient_pose(pkg, actor)
    assert pose is not None and pose.source == "start pose" and pose.performance == "Working_on_Console"
    assert (pose.anim_set, pose.sequence) == ("HMM_DL_StandingDefault", "DL_Idle")
    assert pose.sequence_ref[1].object_name == "HMM_DL_StandingDefault_DL_Idle"
    assert pose.start_time is None  # a gesture idle: the importer picks the phase


def test_own_default_pose_wins():
    pkg, actor = _gesture_package(own_default="WI_TypeStanding1Idle")
    pose = ambient_pose(pkg, actor)
    assert pose.source == "own default pose" and pose.sequence == "WI_TypeStanding1Idle"
    assert pose.sequence_ref[1].object_name == "HMM_WI_StandTyping_WI_TypeStanding1Idle"


def test_race_copy():
    pkg, actor = _gesture_package(female_copy=True)
    pose = ambient_pose(pkg, actor, race="HMF")
    assert pose.race_copy and pose.anim_set == "HMF_DL_StandingDefault"
    assert pose.sequence_ref[1].object_name == "HMF_DL_StandingDefault_DL_Idle"
    # No copy cooked: the human sequence, as the game plays it on any body
    pkg, actor = _gesture_package()
    pose = ambient_pose(pkg, actor, race="KRO")
    assert not pose.race_copy and pose.sequence_ref[1].object_name == "HMM_DL_StandingDefault_DL_Idle"


def _mesh_actor_package(**node):
    """A skeletal mesh actor whose component's AnimNodeSequence names a sequence of its AnimSets."""
    b = PccBuilder()
    cls = {c: b.add_import("Engine", "Class", c) for c in (
        "AnimSequence", "BioDynamicAnimSet", "AnimNodeSequence", "SkeletalMeshComponent", "SkeletalMeshActor")}
    seq = b.add_export(cls["AnimSequence"], "HMM_DP_Rifle_DP_RifleIdle", NET + Props(b).name("SequenceName", "DP_RifleIdle").end())
    aset = b.add_export(cls["BioDynamicAnimSet"], "BioDynamicAnimSet",
                        NET + Props(b).name("m_nmOrigSetName", "HMM_DP_Rifle").array("Sequences", 1, _objects(seq)).end())
    p = Props(b).name("AnimSeqName", "DP_RifleIdle")
    for key, value in node.items():
        p = p.float(key, value) if isinstance(value, float) else p.bool(key, value)
    anim = b.add_export(cls["AnimNodeSequence"], "AnimNodeSeq0", NET + p.end())
    comp = b.add_export(cls["SkeletalMeshComponent"], "SkeletalMeshComponent0", struct.pack("<ii", 0, 0)
                        + Props(b).object("Animations", anim).array("AnimSets", 1, _objects(aset)).end())
    actor = b.add_export(cls["SkeletalMeshActor"], "SFXSkeletalMeshActor", NET + Props(b).object("SkeletalMeshComponent", comp).end())
    pkg = ME3Package("Synth.pcc", raw_bytes=b.build())
    return pkg, pkg.get_export(actor)


def test_mesh_animation_node():
    pkg, actor = _mesh_actor_package(CurrentTime=2.5, Rate=0.5, bPlaying=True, bLooping=True)
    pose = ambient_pose(pkg, actor, race="TUR")
    assert pose is not None and pose.source == "mesh animation"
    assert (pose.anim_set, pose.sequence) == ("HMM_DP_Rifle", "DP_RifleIdle")
    assert math.isclose(pose.start_time, 2.5) and math.isclose(pose.rate, 0.5)
    assert pose.playing and pose.looping
    # The engine's defaults: a node that isn't told to play holds its pose at CurrentTime
    pose = ambient_pose(*_mesh_actor_package())
    assert pose is not None and not pose.playing and not pose.looping and pose.start_time == 0.0


def test_held_sequence():
    q0 = (0.0, 0.0, 0.0, 1.0)
    q1 = (0.0, 0.0, -math.sqrt(0.5), -math.sqrt(0.5))  # 90 degrees, stored in the far hemisphere
    # 30 frames a second, as the game's sequences (NumFrames / SequenceLength)
    seq = AnimSequenceData("S", "S", 1.0, 30, 1.0, [
        BoneTrack("Root", [(0.0, (0.0, 0.0, 0.0)), (30.0, (30.0, 0.0, 0.0))], [(0.0, q0), (30.0, q1)]),
        BoneTrack("Spine", [], [(0.0, q0)]),
    ])
    held = held_sequence(seq, 0.5)  # 15 source frames in
    assert held.num_frames == 1 and len(held.tracks) == 2
    (t, pos), = held.tracks[0].pos_keys
    assert t == 0.0 and math.isclose(pos[0], 15.0)
    (_, rot), = held.tracks[0].rot_keys
    # Halfway along the short path: 45 degrees about Z, unit length
    assert math.isclose(sum(x * x for x in rot), 1.0, rel_tol=1e-9)
    assert math.isclose(abs(rot[2]), math.sin(math.radians(22.5)), rel_tol=1e-6)
    assert held.tracks[1].pos_keys == [] and held.tracks[1].rot_keys == [(0.0, q0)]
    # Past the end: clamped to the last frame (29), between the keys
    assert math.isclose(held_sequence(seq, 5.0).tracks[0].pos_keys[0][1][0], 29.0)
