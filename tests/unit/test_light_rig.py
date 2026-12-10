"""Cinematic light rigs: spherical-harmonic light environments, the key / fill / rim split and
BioEvtSysTrackLighting keys, from synthetic data."""

import math
import struct

import pytest

from me3_io.light_rig import (
    SH_AMBIENT_SCALE,
    LightingKey,
    LightRig,
    azimuth,
    brightest_direction,
    diffuse_light,
    direction_from_angles,
    dominant_direction,
    key_lights,
    light_color,
    luminance,
    parse_light_rig,
    rotate_yaw,
    sh_basis,
    split_rig,
)
from me3_io.matinee import parse_cutscenes
from me3_io.package import ME3Package
from synth import PccBuilder, Props


def _env(*lights):
    """A light environment the way UE3 builds one: colour * sh_basis(direction) per light."""
    out = [[0.0] * 9 for _ in range(3)]
    for d, color in lights:
        y = sh_basis(d)
        for ch in range(3):
            for i in range(9):
                out[ch][i] += color[ch] * y[i]
    return tuple(tuple(ch) for ch in out)


def _angle(a, b):
    return math.degrees(math.acos(max(-1.0, min(1.0, sum(p * q for p, q in zip(a, b))))))


KEY_DIR = direction_from_angles(40.0, 50.0)
# Two lights 133.62 degrees apart don't overlap in three SH bands (1 + 3c + 5(3c^2 - 1)/2 = 0),
# so each can be taken out of the environment exactly
FILL_DIR = direction_from_angles(40.0 + 180.0, 180.0 - 50.0 - 133.6168)
WARM, COOL = (0.9, 0.8, 0.6), (0.2, 0.3, 0.4)


def test_sh_basis_and_single_light():
    for d in (KEY_DIR, FILL_DIR, (0.0, 0.0, 1.0), (0.0, 0.0, -1.0), direction_from_angles(-120.0, -30.0)):
        assert sum(v * v for v in sh_basis(d)) == pytest.approx(9.0 / (4.0 * math.pi), rel=1e-5)
    env = _env((KEY_DIR, WARM))
    assert light_color(env, KEY_DIR) == pytest.approx(WARM)
    assert dominant_direction(luminance(env)) == pytest.approx(KEY_DIR)
    assert _angle(brightest_direction(luminance(env)), KEY_DIR) < 0.1
    # A surface facing the light takes all of it (three bands overshoot the clamped cosine by 6 %);
    # one facing away takes almost none
    assert diffuse_light(env, KEY_DIR) == pytest.approx(tuple(c * 1.0625 for c in WARM), rel=1e-4)
    assert max(abs(c) for c in diffuse_light(env, tuple(-v for v in KEY_DIR))) < 0.06
    # Three bands can't tell a light from one straight behind it (a third leaks through), and the
    # projection is negative at right angles, where the colour is cut off at black
    white = _env((KEY_DIR, (1.0, 1.0, 1.0)))
    assert light_color(white, tuple(-v for v in KEY_DIR)) == pytest.approx((1 / 3,) * 3, rel=1e-4)
    assert light_color(white, direction_from_angles(40.0 + 90.0, 0.0)) == (0.0, 0.0, 0.0)


def test_split_rig_key_fill_ambient():
    assert _angle(KEY_DIR, FILL_DIR) == pytest.approx(133.6168, abs=1e-3)
    rig = LightRig("TwoLights", environment=_env((KEY_DIR, WARM), (FILL_DIR, COOL)), shadow_direction=KEY_DIR,
                   fill_modifier=(2.0, 1.0, 1.0))
    s = split_rig(rig)
    assert s.key_dir == KEY_DIR and s.key_color == pytest.approx(WARM, abs=1e-4)
    assert _angle(s.fill_dir, FILL_DIR) < 0.2
    assert s.fill_color == pytest.approx((COOL[0] * 2.0, COOL[1], COOL[2]), abs=1e-3)  # FillLightModifier
    assert max(s.ambient) < 1e-3

    # No ShadowDirection: the key is the environment's dominant direction (UE3's own choice)
    alone = split_rig(LightRig("OneLight", environment=_env((KEY_DIR, WARM))))
    assert alone.key_dir == pytest.approx(KEY_DIR) and alone.key_color == pytest.approx(WARM)
    assert max(alone.fill_color) < 1e-6 and max(alone.ambient) < 1e-6

    # The fill light keeps at least 90 degrees from the key, even when a brighter light sits closer
    near = direction_from_angles(40.0 + 60.0, 50.0)
    crowded = split_rig(LightRig("Crowded", environment=_env((KEY_DIR, WARM), (near, (0.5, 0.5, 0.5)), (FILL_DIR, COOL)),
                                 shadow_direction=KEY_DIR))
    assert _angle(crowded.fill_dir, KEY_DIR) >= 90.0 - 1e-3

    # Lights that cast no shadow can only fill. An even environment (band 0 alone) loses a ninth
    # to the fill light and the rest is ambient
    side = split_rig(LightRig("NonShadowed", environment=_env((KEY_DIR, WARM)), non_shadowed=_env((FILL_DIR, COOL)),
                              shadow_direction=KEY_DIR))
    assert side.key_color == pytest.approx(WARM) and side.fill_color == pytest.approx(COOL, abs=1e-3)
    even = ((0.5 / 0.2820948,) + (0.0,) * 8,) * 3
    flat = split_rig(LightRig("Even", environment=(even[0], (0.0,) * 9, (0.0,) * 9), non_shadowed=even))
    assert flat.ambient[1] == pytest.approx(0.5 * math.pi * SH_AMBIENT_SCALE * 8 / 9, rel=1e-4)

    dark = split_rig(LightRig("Dark"))
    assert dark.key_dir is None and dark.fill_dir is None and dark.key_color == (0.0, 0.0, 0.0)


def test_key_lights():
    rig = LightRig("TwoLights", environment=_env((KEY_DIR, WARM), (FILL_DIR, COOL)), shadow_direction=KEY_DIR)
    key = LightingKey(time=1.0, rig=5, orientation=90.0, key_scale=(2.0, 2.0, 2.0), fill_scale=(0.5, 0.5, 0.0),
                      rim_color=(1.0, 0.5, 0.25), rim_scale=3.0, rim_yaw=120.0, rim_pitch=-10.0)
    lights = key_lights(key, rig)
    # The rig turns about the vertical axis: yaw from +X towards +Y
    assert rotate_yaw((1.0, 0.0, 0.0), 90.0) == pytest.approx((0.0, 1.0, 0.0))
    assert azimuth(lights.key_dir) == pytest.approx(130.0) and lights.key_dir[2] == pytest.approx(KEY_DIR[2])
    assert _angle(lights.key_dir, lights.fill_dir) == pytest.approx(133.6, abs=0.3)
    assert lights.key_color == pytest.approx(tuple(c * 2.0 for c in WARM), abs=1e-4)
    assert lights.fill_color == pytest.approx((COOL[0] * 0.5, COOL[1] * 0.5, 0.0), abs=1e-3)
    # Rim: RimLightYaw round from the key light, RimLightPitch above the horizon
    assert lights.rim_dir == pytest.approx(direction_from_angles(130.0 + 120.0, -10.0))
    assert lights.rim_color == pytest.approx((3.0, 1.5, 0.75))

    # Scales of 0 switch a light off; a camera-relative rim is measured from the camera
    off = key_lights(LightingKey(time=0.0, rig=5, key_scale=(0.0, 0.0, 0.0), rim_control="RLCT_Camera",
                                 rim_color=(1.0, 1.0, 1.0), rim_scale=1.0, rim_yaw=30.0), rig, camera_azimuth=-90.0)
    assert off.key_dir is None and off.fill_dir is not None
    assert off.rim_dir == pytest.approx(direction_from_angles(-60.0, 0.0))
    assert key_lights(key, rig).rim_dir != off.rim_dir

    # No rig, or a key that lights from the level: only the rim light
    for k, r in ((LightingKey(time=0.0, rim_scale=1.0, orientation=45.0), None),
                 (LightingKey(time=0.0, rig=5, rim_scale=1.0, orientation=45.0, lighting_type="ConvLighting_Exploration"), rig)):
        bare = key_lights(k, r)
        assert bare.key_dir is None and bare.fill_dir is None and bare.key_color == (0.0, 0.0, 0.0)
        assert bare.rim_dir == pytest.approx(direction_from_angles(45.0, 0.0))
    assert key_lights(LightingKey(time=0.0, rig=5, rim_scale=0.0), rig).rim_dir is None


def _sh_struct(b, values):
    p = Props(b)
    for i, v in enumerate(values):
        p.float("V", v, index=i)
    return p.end()


@pytest.fixture(scope="module")
def pkg():
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Sequence", "InterpData", "InterpGroup", "BioEvtSysTrackLighting", "InterpTrackAnimControl", "SFXLightRig")}
    net = struct.pack("<i", 0)

    def export(cls_name, name, props, outer=0):
        return b.add_export(cls[cls_name], name, data=net + props, outer=outer)

    SEQ, DATA, GROUP, T_LIGHT, T_ANIM, RIG = 1, 2, 3, 4, 5, 6
    export("Sequence", "ANIMCUTSCENE_lit", Props(b).end())
    export("InterpData", "InterpData", Props(b).array("InterpGroups", 1, struct.pack("<i", GROUP))
           .float("InterpLength", 10.0).end(), outer=SEQ)
    export("InterpGroup", "InterpGroup", Props(b).array("InterpTracks", 2, struct.pack("<2i", T_LIGHT, T_ANIM))
           .name("GroupName", "HMM_Bob_").end(), outer=DATA)

    def key(orientation, rig=RIG, **extra):
        p = (Props(b).name("TargetBoneName", "Chest2")
             .float("KeyLight_Scale_Red", 2.0).float("KeyLight_Scale_Green", 1.0).float("KeyLight_Scale_Blue", 0.5)
             .float("FillLight_Scale_Red", 0.5).float("FillLight_Scale_Green", 0.5).float("FillLight_Scale_Blue", 0.5)
             .struct("RimLightColor", "Color", bytes((0, 128, 255, 0)))  # BGRA: full red, half green
             .float("RimLightScale", 2.0).float("RimLightYaw", 300.0).float("RimLightPitch", 5.0)
             .object("LightRig", rig).float("LightRigOrientation", orientation).bool("bCastShadows", True)
             .enum("RimLightControl", "ERimLightControlType", "RLCT_Key"))
        p.enum("LightingType", "EConvLightingType", extra.get("lighting_type", "ConvLighting_Cinematic"))
        return p.end()

    keys = [key(40.0), key(10.0, rig=0, lighting_type="ConvLighting_Exploration")]  # stored out of time order
    times = [Props(b).name("KeyName", "Lighting").float("fTime", 6.5).end(),
             Props(b).name("KeyName", "Lighting").float("fTime", 0.0).end()]
    export("BioEvtSysTrackLighting", "BioEvtSysTrackLighting", Props(b)
           .array("m_aLightingKeys", 2, b"".join(keys)).array("m_aTrackKeys", 2, b"".join(times))
           .str("TrackTitle", "Lighting -- Group Actor").end(), outer=GROUP)
    export("InterpTrackAnimControl", "Anim", Props(b).array("AnimSeqs", 1, Props(b).name("AnimSeqName", "x").end()).end(), outer=GROUP)

    env = _env((KEY_DIR, WARM), (FILL_DIR, COOL))
    sh = Props(b)
    for ch, values in zip("RGB", env):
        sh.struct(ch, "SHVector", _sh_struct(b, values))
    export("SFXLightRig", "Trial_Rig", Props(b).struct("LightEnvironment", "SHVectorRGB", sh.end())
           .struct("FillLightModifier", "LinearColor", struct.pack("<4f", 1.2, 1.7, 1.7, 1.0))
           .struct("TotalShadowIntensity", "LinearColor", struct.pack("<4f", *WARM, 0.0))
           .struct("ShadowDirection", "Vector", struct.pack("<3f", *KEY_DIR)).end())
    return ME3Package("Lit.pcc", raw_bytes=b.build())


def test_parse_lighting_track_and_rig(pkg):
    cs = parse_cutscenes(pkg)[0]
    group = cs.group("HMM_Bob_")
    track = group.lighting_track
    assert track is not None and track.class_name == "BioEvtSysTrackLighting"
    first, second = track.lighting_keys
    assert (first.time, first.rig, first.lighting_type, first.cinematic) == (0.0, 0, "ConvLighting_Exploration", False)
    assert (second.time, second.rig, second.orientation, second.cinematic) == (6.5, 6, 40.0, True)
    assert second.key_scale == (2.0, 1.0, 0.5) and second.fill_scale == (0.5, 0.5, 0.5)
    assert second.rim_color == pytest.approx((1.0, (128 / 255) ** 2.2, 0.0)) and second.rim_scale == 2.0
    assert (second.rim_yaw, second.rim_pitch, second.rim_control) == (300.0, 5.0, "RLCT_Key")
    assert second.target_bone == "Chest2" and second.cast_shadows and not second.use_for_next_camera
    assert group.anim_track is not None  # the lighting track sits beside the group's other tracks

    rig = parse_light_rig(pkg, pkg.get_export(second.rig))
    assert rig.name == "Trial_Rig" and rig.shadow_direction == pytest.approx(KEY_DIR)
    assert rig.fill_modifier == pytest.approx((1.2, 1.7, 1.7)) and rig.key_modifier == (1.0, 1.0, 1.0)
    assert rig.total_shadow_intensity == pytest.approx(WARM)
    assert rig.environment[0] == pytest.approx(_env((KEY_DIR, WARM), (FILL_DIR, COOL))[0], abs=1e-6)
    assert not any(any(ch) for ch in rig.non_shadowed)
    lights = key_lights(second, rig)
    assert azimuth(lights.key_dir) == pytest.approx(80.0)  # the rig's 40 degrees plus the key's 40
    assert lights.key_color == pytest.approx((WARM[0] * 2.0, WARM[1], WARM[2] * 0.5), abs=1e-4)
    assert lights.fill_color == pytest.approx((COOL[0] * 0.6, COOL[1] * 0.85, COOL[2] * 0.85), abs=2e-3)
    assert azimuth(lights.rim_dir) == pytest.approx(80.0 + 300.0 - 360.0)
    assert split_rig(rig) is split_rig(rig)  # cached per rig
