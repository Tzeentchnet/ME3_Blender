"""Ambient poses: which idle a placed character plays (gesture modules, ambient performances,
race copies) or what its mesh's animation node holds, and the held-pose reduction."""

import math
import struct

from me3_io.ambient import (
    ambient_pose,
    choose_pose,
    fits_rig,
    held_sequence,
    is_ambient_actor_class,
    loop_clip,
    race_of_mesh,
    rig_fit,
    vignettes,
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


def _child(b, name, anim, weight):
    return Props(b).name("Name", name).object("Anim", anim).float("Weight", weight).end()


def _lite_pawn_package(dead: bool = False):
    """A lite pawn (SFXSkeletalMeshActorMAT): no animation node of its own, its mesh's AnimTree a
    BioAnimNodeBlendByAction whose Posture child is a BioAnimNodeRandom over a twitch and the idle
    (or, `dead`, a lone sequence node that doesn't play)."""
    b = PccBuilder()
    cls = {c: b.add_import("Engine", "Class", c) for c in (
        "AnimSequence", "BioDynamicAnimSet", "AnimTree", "BioAnimNodeBlendByAction", "BioAnimNodeRandom",
        "BioAnimNodeSequence", "AnimNodeSequence", "SkeletalMeshComponent", "SFXSkeletalMeshActorMAT")}
    idle = b.add_export(cls["AnimSequence"], "HMM_WI_Railing_WI_RailingIdle", NET + Props(b).name("SequenceName", "WI_RailingIdle").end())
    twitch = b.add_export(cls["AnimSequence"], "HMM_WI_Railing_WI_RailingTwitch00",
                          NET + Props(b).name("SequenceName", "WI_RailingTwitch00").end())
    aset = b.add_export(cls["BioDynamicAnimSet"], "BioDynamicAnimSet", NET + Props(b).name("m_nmOrigSetName", "HMM_WI_Railing")
                        .array("Sequences", 2, _objects(idle, twitch)).end())
    if dead:
        posture = b.add_export(cls["AnimNodeSequence"], "AnimNodeSequence", NET + Props(b).name("AnimSeqName", "WI_RailingTwitch00")
                               .float("CurrentTime", 1.5).end())
    else:
        n_twitch = b.add_export(cls["AnimNodeSequence"], "AnimNodeSequence", NET + Props(b).name("AnimSeqName", "WI_RailingTwitch00").end())
        n_idle = b.add_export(cls["BioAnimNodeSequence"], "BioAnimNodeSequence", NET + Props(b).name("AnimSeqName", "WI_RailingIdle")
                              .float("CurrentTime", 5.0).end())
        info = [Props(b).float("Chance", c).end() for c in (1.0, 10.0)]
        # The template saved the twitch playing: the chance, not the saved weight, picks the idle
        posture = b.add_export(cls["BioAnimNodeRandom"], "BioAnimNodeRandom", NET + Props(b)
                               .array("Children", 2, _child(b, "Child1", n_twitch, 1.0) + _child(b, "Child2", n_idle, 0.0))
                               .array("RandomInfo", 2, b"".join(info)).end())
    action = b.add_export(cls["BioAnimNodeBlendByAction"], "BioAnimNodeBlendByAction", NET + Props(b).array(
        "Children", 3, _child(b, "Posture", posture, 1.0) + _child(b, "Mount", 0, 0.0) + _child(b, "DEAD!", 0, 0.0)).end())
    tree = b.add_export(cls["AnimTree"], "BIOG_SuperLitePawn_O_Leaning01", NET + Props(b).array("Children", 1, _child(b, "Child", action, 1.0)).end())
    comp = b.add_export(cls["SkeletalMeshComponent"], "SkeletalMeshComponent0", struct.pack("<ii", 0, 0)
                        + Props(b).object("AnimTreeTemplate", tree).array("AnimSets", 1, _objects(aset)).end())
    actor = b.add_export(cls["SFXSkeletalMeshActorMAT"], "SFXSkeletalMeshActorMAT", NET + Props(b).object("SkeletalMeshComponent", comp).end())
    pkg = ME3Package("Synth.pcc", raw_bytes=b.build())
    return pkg, pkg.get_export(actor)


def test_lite_pawn_tree():
    pose = ambient_pose(*_lite_pawn_package(), race="TUR")
    assert pose is not None and pose.source == "anim tree"
    assert (pose.anim_set, pose.sequence) == ("HMM_WI_Railing", "WI_RailingIdle")
    # The random node plays its pick over and over; the phase is the builder's (start_time None)
    assert pose.playing and pose.looping and pose.start_time is None
    # A lone sequence node that doesn't play holds its pose at CurrentTime (the dead)
    pose = ambient_pose(*_lite_pawn_package(dead=True))
    assert pose.sequence == "WI_RailingTwitch00" and not pose.playing and pose.start_time == 1.5


def _vignette_package():
    """Looping Matinee vignettes: a shared sequence (played by a SequenceReference) whose gesture
    track poses the pawn its Owner pin gets through a SeqVar_External; a looping AnimControl group
    that moves its skeletal mesh actor (IMF_World) and only lasts 0.09 s; a cutscene that doesn't
    loop."""
    b = PccBuilder()
    cls = {c: b.add_import("Engine", "Class", c) for c in (
        "Level", "BioPawn", "SkeletalMeshActor", "Sequence", "SequenceReference", "SeqVar_Object", "SeqVar_External",
        "SeqAct_Interp", "InterpData", "InterpGroup", "BioEvtSysTrackGesture", "InterpTrackAnimControl",
        "InterpTrackMove", "AnimSequence", "AnimSet")}

    def export(c, name, props, outer=0):
        return b.add_export(cls[c], name, NET + props, outer=outer)

    def link(desc, *uids, var=""):
        p = Props(b).str("LinkDesc", desc).array("LinkedVariables", len(uids), _objects(*uids))
        if var:
            p.name("LinkVar", var)
        return p.end()

    def vec_curve(v):
        point = Props(b).float("InVal", 0.0).struct("OutVal", "Vector", struct.pack("<3f", *v)).end()
        return Props(b).array("Points", 1, point).end()

    level = export("Level", "PersistentLevel", Props(b).end())
    pawn = export("BioPawn", "BioPawn", Props(b).struct("Location", "Vector", struct.pack("<3f", 10.0, 20.0, 30.0)).end(), outer=level)
    mech = export("SkeletalMeshActor", "SkeletalMeshActor", Props(b).end(), outer=level)
    other = export("SkeletalMeshActor", "SkeletalMeshActor_1", Props(b).end(), outer=level)
    main = export("Sequence", "Main_Sequence", Props(b).end())
    # The shared sequence: the reference's link names the external variable (LinkVar)
    sub = export("Sequence", "Sequence_1", Props(b).array("VariableLinks", 1, link("Geth", var="SeqVar_External")).end(), outer=main)
    var = export("SeqVar_Object", "SeqVar_Object", Props(b).object("ObjValue", pawn).end(), outer=main)
    export("SequenceReference", "SequenceReference", Props(b).object("oSequenceReference", sub)
           .array("VariableLinks", 1, link("Geth", var, var="SeqVar_External")).end(), outer=main)
    ext = export("SeqVar_External", "SeqVar_External", Props(b).object("ParentSequence", sub).str("VariableLabel", "Geth").end(), outer=sub)
    asleep = export("AnimSequence", "HMM_WI_Asleep_WI_AsleepIdle", Props(b).name("SequenceName", "WI_AsleepIdle").end())
    gesture = export("BioEvtSysTrackGesture", "BioEvtSysTrackGesture", Props(b).name("nmStartingPoseSet", "HMM_WI_Asleep")
                     .name("nmStartingPoseAnim", "WI_AsleepIdle").float("m_fStartPoseOffset", 0.54).name("m_nmFindActor", "Owner")
                     .enum("m_eFindActorMode", "EActorTrackFindActorMode", "ActorTrack_UseObjectPinForActor").end())
    group = export("InterpGroup", "InterpGroup", Props(b).name("GroupName", "Geth").array("InterpTracks", 1, _objects(gesture)).end())
    data = export("InterpData", "InterpData", Props(b).array("InterpGroups", 1, _objects(group)).float("InterpLength", 8.7).end(), outer=sub)
    export("SeqAct_Interp", "SeqAct_Interp", Props(b).bool("bLooping", True).array("VariableLinks", 3, link("Data", data)
           + link("Geth") + link("Owner", ext)).end(), outer=sub)
    # A corpse's pose, set by a Matinee too short to play anything, where its Move track puts it
    dead = export("AnimSequence", "DeadPose01", Props(b).name("SequenceName", "DeadPose01").end())
    aset = export("AnimSet", "MCH_AnimSet", Props(b).array("Sequences", 1, _objects(dead)).end())
    anim = export("InterpTrackAnimControl", "InterpTrackAnimControl", Props(b).array("AnimSeqs", 1, Props(b)
                  .name("AnimSeqName", "DeadPose01").float("AnimStartOffset", 0.2).end()).end())
    move = export("InterpTrackMove", "InterpTrackMove", Props(b).struct("PosTrack", "InterpCurveVector", vec_curve((500.0, 0.0, -88.0)))
                  .struct("EulerTrack", "InterpCurveVector", vec_curve((0.0, 0.0, 90.0))).end())
    mgroup = export("InterpGroup", "InterpGroup_1", Props(b).name("GroupName", "Mech").array("InterpTracks", 2, _objects(anim, move))
                    .array("GroupAnimSets", 1, _objects(aset)).end())
    mdata = export("InterpData", "InterpData_1", Props(b).array("InterpGroups", 1, _objects(mgroup)).float("InterpLength", 0.09).end(), outer=main)
    mvar = export("SeqVar_Object", "SeqVar_Object_1", Props(b).object("ObjValue", mech).end(), outer=main)
    export("SeqAct_Interp", "SeqAct_Interp_1", Props(b).bool("bLooping", True).array("VariableLinks", 2, link("Data", mdata)
           + link("Mech", mvar)).end(), outer=main)
    # A cutscene that plays once: not a vignette
    ogroup = export("InterpGroup", "InterpGroup_2", Props(b).name("GroupName", "Other").array("InterpTracks", 1, _objects(anim))
                    .array("GroupAnimSets", 1, _objects(aset)).end())
    odata = export("InterpData", "InterpData_2", Props(b).array("InterpGroups", 1, _objects(ogroup)).float("InterpLength", 3.0).end(), outer=main)
    ovar = export("SeqVar_Object", "SeqVar_Object_2", Props(b).object("ObjValue", other).end(), outer=main)
    export("SeqAct_Interp", "SeqAct_Interp_2", Props(b).array("VariableLinks", 2, link("Data", odata) + link("Other", ovar)).end(), outer=main)
    pkg = ME3Package("Synth.pcc", raw_bytes=b.build())
    return pkg, pkg.get_export(pawn), pkg.get_export(mech), pkg.get_export(other), asleep


def test_vignettes():
    pkg, pawn, mech, other, asleep = _vignette_package()
    assert set(vignettes(pkg)) == {pawn.uindex, mech.uindex}
    # The pawn: the gesture track's starting pose, through the reference's external variable
    pose = ambient_pose(pkg, pawn)
    assert pose.source == "vignette gesture" and pose.vignette == "Sequence_1"
    assert (pose.anim_set, pose.sequence) == ("HMM_WI_Asleep", "WI_AsleepIdle") and pose.sequence_ref[1].uindex == asleep
    assert pose.playing and pose.looping and math.isclose(pose.start_time, 0.54, rel_tol=1e-6)
    assert pose.actor_matrix is None  # no Move track: the pawn stays where the level puts it
    # The corpse: 0.09 s of Matinee holds the key's first pose, where the Move track puts the actor
    pose = ambient_pose(pkg, mech)
    assert pose.source == "vignette anim control" and pose.sequence == "DeadPose01" and pose.anim_set == "MCH_AnimSet"
    assert not pose.playing and math.isclose(pose.start_time, 0.2, rel_tol=1e-6) and pose.span is None
    m = pose.actor_matrix
    assert [round(x, 3) for x in m[12:15]] == [500.0, 0.0, -88.0]
    assert [round(x, 3) for x in m[0:3]] == [0.0, 1.0, 0.0]  # yawed 90 degrees: +X turns to +Y
    assert ambient_pose(pkg, other) is None


def test_loop_clip():
    # 30 frames a second, the Root's X the source frame
    seq = AnimSequenceData("S", "S", 1.0, 30, 1.0, [
        BoneTrack("Root", [(float(f), (float(f), 0.0, 0.0)) for f in range(30)], [(0.0, (0.0, 0.0, 0.0, 1.0))]),
    ])
    # A second of Matinee from 0.5 s in: 15 frames of sequence, then its last frame holds
    clip = loop_clip(seq, 0.5, 1.0)
    xs = [v[0] for _t, v in clip.tracks[0].pos_keys]
    assert clip.num_frames == 31 and clip.rate_scale == 1.0 and math.isclose(clip.length, 31 / 30)
    assert xs[:15] == [15.0 + k for k in range(15)] and xs[15:] == [29.0] * 16
    assert clip.tracks[0].rot_keys[0] == (0.0, (0.0, 0.0, 0.0, 1.0)) and len(clip.tracks[0].rot_keys) == 31
    # A looping key starts over from its start offset when the sequence ends
    xs = [v[0] for _t, v in loop_clip(seq, 0.5, 1.0, wraps=True).tracks[0].pos_keys]
    assert xs[:15] == [15.0 + k for k in range(15)] and xs[15] == 15.0 and xs[30] == 15.0


def test_clips_of_an_additive_sequence_stay_additive():
    seq = AnimSequenceData("S", "S", 1.0, 30, 1.0, [BoneTrack("Root", [], [(0.0, (0.0, 0.0, 0.0, 1.0))])], additive=True)
    assert held_sequence(seq, 0.5).additive and loop_clip(seq, 0.0, 1.0).additive


def test_rig_fit():
    """A pose plays only on a rig that has most of its sequence's bones: the human standing idle
    that the conversation archetypes give every stunt actor twisted an Atlas through the 9 bones
    it shares with the human skeleton."""
    human_idle = AnimSequenceData("DL_Idle", "DL_Idle", 1.0, 2, 1.0, [
        BoneTrack(b, [], [(0.0, (0.0, 0.0, 0.0, 1.0))])
        for b in ("God", "Root", "Pelvis", "LowerBack", "Chest", "Neck", "Head", "LeftHip", "RightHip", "LeftShoulder",
                  "RightShoulder", "LeftElbow", "RightElbow", "LeftWrist", "RightWrist", "LeftKnee", "RightKnee",
                  "LeftAnkle", "RightAnkle", "jawBone")
    ])
    atlas = ["God", "Root", "Pelvis", "Spine", "Spine01", "LeftHip", "RightHip", "LeftShoulder", "RightShoulder",
             "LeftArm", "RightArm", "canopyTop", "rightCannon"]
    assert rig_fit(human_idle, atlas) == 7 / 20 and not fits_rig(human_idle, atlas)
    geth_like = [t.bone_name for t in human_idle.tracks if t.bone_name != "jawBone"][:12]  # no face, fewer bones
    assert fits_rig(human_idle, geth_like)
    # Half the tracks is enough (the HoverCam's two-track idle has no root bone on the rig)
    hover = AnimSequenceData("Hover", "Hover", 1.0, 2, 1.0, [BoneTrack("Root", [], []), BoneTrack("Camera", [], [])])
    assert fits_rig(hover, ["Camera"])
    assert rig_fit(AnimSequenceData("Empty", "Empty", 0.0, 0, 1.0, []), atlas) == 0.0
