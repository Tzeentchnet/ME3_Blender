"""Cinematic stages: a BioStage's camera list (own or its archetype's) and its performer mark bones."""

import struct

import pytest

from me3_io.package import ME3Package
from me3_io.level import compose_ue3_matrix
from me3_io.stage import StageCamera, camera_frame, is_mark_bone, matrix_rotator, stage_cameras
from synth import PccBuilder, Props

NET = struct.pack("<i", 0)


def _camera(b, tag, number, fov, near, dof=None):
    p = Props(b)
    if dof is not None:
        enable, focus, radius = dof
        p.struct("tDOFData", "BioStageDOFData",
                 Props(b).float("fFocusInnerRadius", radius).float("fFocusDistance", focus).bool("bEnable", enable).end())
    p.buf += p._tag("nmCameraTag", "NameProperty", 8) + b.fname(tag, number)
    return p.float("fFov", fov).float("fNearPlane", near).end()


def _stage_package():
    """A template stage with two cameras, one placed copy of it and one with its own list."""
    b = PccBuilder()
    cls = b.add_import("SFXGame", "Class", "BioStage")
    cams = _camera(b, "cam2_1", 2, 35.0, 11.0, (True, 157.5, 120.0)) + _camera(b, "cam1_2", 3, 50.0, 48.0)
    template = b.add_export(cls, "Default_Stage", NET + Props(b).array("m_aCameraList", 2, cams).end())
    placed = b.add_export(cls, "BioStage", NET + Props(b).end(), archetype=template, number=105)
    own = b.add_export(cls, "BioStage", NET + Props(b).array("m_aCameraList", 1, _camera(b, "cam3", 0, 70.0, 10.0, (False, 0.0, 0.0))).end(),
                       archetype=template, number=106)
    pkg = ME3Package("Stage.pcc", raw_bytes=b.build())
    return pkg, pkg.get_export(placed), pkg.get_export(own)


def test_stage_cameras_own_and_archetype():
    pkg, placed, own = _stage_package()
    # The placed stage keeps no list: its template's, tags with their FName numbers
    cams = stage_cameras(pkg, placed)
    assert [c.tag for c in cams] == ["cam2_1_1", "cam1_2_2"]
    first = cams[0]
    assert first.fov == pytest.approx(35.0) and first.near_plane == pytest.approx(11.0)
    assert first.dof_enabled and first.focus_distance == pytest.approx(157.5) and first.focus_radius == pytest.approx(120.0)
    # No tDOFData: no focus
    assert not cams[1].dof_enabled and cams[1].focus_distance == 0.0 and cams[1].fov == pytest.approx(50.0)
    # Its own list wins over the template's
    assert stage_cameras(pkg, own) == [StageCamera("cam3", 70.0, 10.0, False, 0.0, 0.0)]


def test_stage_type_cameras_with_custom_deltas():
    """The first two games: the cameras of the stage's BioStageType, adjusted by its custom list."""
    b = PccBuilder()
    cls = {c: b.add_import("SFXGame", "Class", c) for c in ("BioStage", "BioStageType")}

    def type_cam(tag, number, fov, near, focus):
        p = Props(b).struct("tDOFData", "BioStageDOFData",
                            Props(b).float("fFocusInnerRadius", 50.0).float("fFocusDistance", focus).bool("bEnable", True).end())
        p.buf += p._tag("sCameraTag", "NameProperty", 8) + b.fname(tag, number)
        return p.float("fFov", fov).float("fNearPlane", near).end()

    st_type = b.add_export(cls["BioStageType"], "ST_norlm_r01_d", NET + Props(b).array(
        "m_CameraList", 2, type_cam("cam1_2", 2, 25.0, 50.0, 200.0) + type_cam("cam2_1", 2, 35.0, 10.0, 150.0)).end())
    custom = (Props(b).str("m_sCameraName", "CAM2_1_1").float("m_fCameraHeightDelta", -13.0).float("m_fCameraPitchDelta", 1.0)
              .float("m_fCameraFOVDelta", 5.0).float("m_fCameraFocusDistanceDelta", -20.0).bool("m_bDisableHeightAdjust", True).end())
    stage = b.add_export(cls["BioStage"], "BioStage", NET + Props(b).object("Type", st_type)
                         .array("m_CameraCustomList", 1, custom).end())
    pkg = ME3Package("Nor.pcc", raw_bytes=b.build())
    plain, adjusted = stage_cameras(pkg, pkg.get_export(stage))
    assert plain == StageCamera("cam1_2_1", 25.0, 50.0, True, 200.0, 50.0)
    # Matched by name, case aside: FOV and focus adjusted, height / pitch kept as read (camera_frame applies them)
    assert adjusted.tag == "cam2_1_1" and adjusted.fov == pytest.approx(40.0) and adjusted.focus_distance == pytest.approx(130.0)
    assert adjusted.height_delta == pytest.approx(-13.0) and adjusted.pitch_delta == pytest.approx(1.0) and adjusted.no_height_adjust
    # No Type and no list: no cameras
    bare = ME3Package("Bare.pcc", raw_bytes=_bare())
    assert stage_cameras(bare, bare.get_export(1)) == []


def _bare():
    b = PccBuilder()
    b.add_export(b.add_import("SFXGame", "Class", "BioStage"), "BioStage", NET + Props(b).end())
    return b.build()


def test_mark_bones():
    for name in ("Node1", "node11", "Node_2", "pup1", "Pup_3"):
        assert is_mark_bone(name), name
    for name in ("cam1_2_1", "dummy1", "Nodes", "StageBoundingPlane", "puppet", "ST_1P"):
        assert not is_mark_bone(name), name


def test_ref_bone_frames_and_marks():
    """Bone frames compose child onto parent (row matrices); a mark faces its bone's +X."""
    import math
    from types import SimpleNamespace as Bone

    from me3_io.level import mul_ue3_row_matrices
    from me3_io.stage import mark_placement, ref_bone_frames

    s = math.sin(math.radians(45.0))
    bones = [
        Bone(name="Root", parent_index=0, position=(10.0, 0.0, 0.0), orientation=(0.0, 0.0, s, s)),  # 90 deg about Z
        Bone(name="Node1", parent_index=0, position=(100.0, 0.0, 5.0), orientation=(0.0, 0.0, 0.0, 1.0)),
    ]
    frames = ref_bone_frames(bones)
    name, node = frames["node1"]
    assert name == "Node1"
    # The child's offset turns with the parent: +X becomes +Y
    assert node[12:15] == pytest.approx((10.0, 100.0, 5.0), abs=1e-6)
    loc, yaw = mark_placement(node)
    assert loc == pytest.approx((10.0, 100.0, 5.0), abs=1e-6) and yaw == pytest.approx(90.0)
    # Placed in the world: a stage turned another 90 degrees and moved
    c = 0.0
    stage = (c, 1.0, 0.0, 0.0, -1.0, c, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 500.0, 0.0, 0.0, 1.0)
    loc, yaw = mark_placement(mul_ue3_row_matrices(node, stage))
    assert loc == pytest.approx((400.0, 10.0, 5.0), abs=1e-6) and abs(yaw) == pytest.approx(180.0)


def test_camera_frame_applies_the_deltas():
    bone = compose_ue3_matrix((10.0, 20.0, 30.0), (1000.0, 5000.0, 300.0))
    assert [round(v, 3) for v in matrix_rotator(bone)] == [1000.0, 5000.0, 300.0]
    # No deltas: the bone's own frame
    assert camera_frame(bone, StageCamera("cam1")) is bone
    moved = camera_frame(bone, StageCamera("cam1", height_delta=15.0, pitch_delta=-4.0, yaw_delta=3.0))
    # Raised along the world's up, pitch and yaw added in degrees, roll kept
    assert moved[12:15] == (10.0, 20.0, 45.0)
    deg = 65536.0 / 360.0
    assert [round(v, 2) for v in matrix_rotator(moved)] == [round(1000.0 - 4 * deg, 2), round(5000.0 + 3 * deg, 2), 300.0]
