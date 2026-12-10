"""Cinematic light rigs: SFXLightRig light environments and the key, fill and rim lights they stand for.

A cutscene lights each character on its own. A BioEvtSysTrackLighting track on the character's
group holds keys; each key names an SFXLightRig and scales its lights (see LightingKey). The rig
is a snapshot of a UE3 light environment: every light that reached a point, summed into
third-order spherical harmonics (an FSHVectorRGB, 9 coefficients per colour channel), plus the
mean direction and total colour of the lights that cast shadows.

The game splits that environment into a key light, a fill light and an ambient rest and adds a
rim light of its own (BioDynamicLightEnvironmentComponent, native code). split_rig rebuilds the
split from what the data shows and from stock UE3's light environment:

* a light of colour C from direction d adds C * sh_basis(d) to the environment, so the colour of
  the light along d is the projection of the environment on sh_basis(d) (UE3's GetLightIntensity);
* the key light comes from the rig's ShadowDirection. Without one it is the environment's
  dominant direction, which is where UE3 puts its synthesized directional light;
* the fill light is the brightest direction of what is left (plus the rig's lights that cast no
  shadow, NonShadowedLightEnvironment), at least MIN_POLAR_ANGLE from the key (the component's
  MinPolarAngle default);
* what is left after both is the ambient rest, scaled by SH_AMBIENT_SCALE (SHAmbientScale).

Everything here is Blender-independent.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional, Tuple

from .package import ExportEntry, ME3Package
from .properties import PropertyCollection, parse_export_properties

Vec3 = Tuple[float, float, float]
SHVector = Tuple[float, ...]  # 9 coefficients
SHVectorRGB = Tuple[SHVector, SHVector, SHVector]

SH_COUNT = 9
ZERO_SH: SHVector = (0.0,) * SH_COUNT
# FLinearColor luminance weights UE3 uses to pick directions in a light environment
LUMINANCE = (0.3, 0.59, 0.11)
# BioDynamicLightEnvironmentComponent defaults
MIN_POLAR_ANGLE = 90.0
SH_AMBIENT_SCALE = 0.2
# sum of sh_basis(d)[i]^2 for any unit d (three bands)
_BASIS_NORM = SH_COUNT / (4.0 * math.pi)
# Diffuse light on a surface facing n from an environment E is sum(_COSINE[i] * E[i] * sh_basis(n)[i])
_COSINE = (math.pi,) + (2.0 * math.pi / 3.0,) * 3 + (math.pi / 4.0,) * 5


def normalized(v: Vec3) -> Optional[Vec3]:
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / n, v[1] / n, v[2] / n) if n > 1e-8 else None


def sh_basis(d: Vec3) -> SHVector:
    """UE3's SHBasisFunction for unit `d`: real spherical harmonics, bands 0-2, index L * (L + 1) + M."""
    x, y, z = d
    return (
        0.2820948,
        -0.4886025 * y,
        0.4886025 * z,
        -0.4886025 * x,
        1.0925484 * x * y,
        -1.0925484 * y * z,
        0.3153916 * (3.0 * z * z - 1.0),
        -1.0925484 * x * z,
        0.5462742 * (x * x - y * y),
    )


def _dot(a: SHVector, b: SHVector) -> float:
    return sum(p * q for p, q in zip(a, b))


def luminance(env: SHVectorRGB) -> SHVector:
    return tuple(LUMINANCE[0] * r + LUMINANCE[1] * g + LUMINANCE[2] * b for r, g, b in zip(*env))


def dominant_direction(sh: SHVector) -> Optional[Vec3]:
    """FSHVector::GetMaximumDirection: the intensity-weighted mean direction of the lights (band 1)."""
    return normalized((-sh[3], -sh[1], sh[2]))


def light_color(env: SHVectorRGB, d: Vec3) -> Vec3:
    """Colour of the light along `d` that takes the most out of `env` (never negative)."""
    y = sh_basis(d)
    return tuple(max(0.0, _dot(ch, y) / _BASIS_NORM) for ch in env)  # type: ignore[return-value]


def remove_light(env: SHVectorRGB, d: Vec3, color: Vec3) -> SHVectorRGB:
    y = sh_basis(d)
    return tuple(tuple(c - k * b for c, b in zip(ch, y)) for ch, k in zip(env, color))  # type: ignore[return-value]


def diffuse_light(env: SHVectorRGB, n: Vec3) -> Vec3:
    """Light a diffuse surface facing `n` takes from `env`, in units of a light shining straight at it."""
    y = sh_basis(n)
    return tuple(sum(a * c * b for a, c, b in zip(_COSINE, ch, y)) for ch in env)  # type: ignore[return-value]


def rotate_yaw(d: Vec3, degrees: float) -> Vec3:
    """Turn `d` about +Z by a UE3 yaw (from +X towards +Y)."""
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    return (d[0] * c - d[1] * s, d[0] * s + d[1] * c, d[2])


def direction_from_angles(yaw_deg: float, pitch_deg: float) -> Vec3:
    """Unit vector at a UE3 yaw (azimuth from +X towards +Y) and pitch (up from the horizon)."""
    yaw, pitch = math.radians(yaw_deg), math.radians(pitch_deg)
    cp = math.cos(pitch)
    return (cp * math.cos(yaw), cp * math.sin(yaw), math.sin(pitch))


def azimuth(d: Vec3) -> float:
    return math.degrees(math.atan2(d[1], d[0]))


# ---------------------------------------------------------------------------
# Rigs
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LightRig:
    """An SFXLightRig. Directions point from the lit character towards the light (UE3 space)."""

    name: str
    environment: SHVectorRGB = (ZERO_SH, ZERO_SH, ZERO_SH)
    non_shadowed: SHVectorRGB = (ZERO_SH, ZERO_SH, ZERO_SH)
    key_modifier: Vec3 = (1.0, 1.0, 1.0)
    fill_modifier: Vec3 = (1.0, 1.0, 1.0)
    ambient_modifier: Vec3 = (1.0, 1.0, 1.0)
    shadow_direction: Optional[Vec3] = None
    total_shadow_intensity: Vec3 = (0.0, 0.0, 0.0)


@dataclass(frozen=True, slots=True)
class RigLights:
    """A rig split into lights. Colours are linear and carry the brightness (1 = a UE3 light of
    Brightness 1); `ambient` is the even light left over, already scaled by SH_AMBIENT_SCALE."""

    key_dir: Optional[Vec3]
    key_color: Vec3
    fill_dir: Optional[Vec3]
    fill_color: Vec3
    ambient: Vec3


def _sh_vector(v) -> SHVector:
    """An SHVector struct: nine `V` floats (a static array, so nine properties with array indices)."""
    out = [0.0] * SH_COUNT
    if isinstance(v, PropertyCollection):
        i = 0
        for it in v.items:
            if it.name != "V" or not isinstance(it.value, (int, float)):
                continue
            idx = it.array_index if 0 < it.array_index < SH_COUNT else i
            if idx < SH_COUNT:
                out[idx] = float(it.value)
            i += 1
    return tuple(out)


def _sh_rgb(v) -> SHVectorRGB:
    if not isinstance(v, PropertyCollection):
        return (ZERO_SH, ZERO_SH, ZERO_SH)
    return (_sh_vector(v.get("R")), _sh_vector(v.get("G")), _sh_vector(v.get("B")))


def _rgb(v, default: Vec3) -> Vec3:
    if isinstance(v, tuple) and len(v) >= 3 and all(isinstance(c, (int, float)) for c in v[:3]):
        return (float(v[0]), float(v[1]), float(v[2]))
    return default


def parse_light_rig(pkg: ME3Package, exp: ExportEntry) -> LightRig:
    props, _ = parse_export_properties(pkg, exp)
    shadow = props.get("ShadowDirection")
    return LightRig(
        name=exp.object_name,
        environment=_sh_rgb(props.get("LightEnvironment")),
        non_shadowed=_sh_rgb(props.get("NonShadowedLightEnvironment")),
        key_modifier=_rgb(props.get("KeyLightModifier"), (1.0, 1.0, 1.0)),
        fill_modifier=_rgb(props.get("FillLightModifier"), (1.0, 1.0, 1.0)),
        ambient_modifier=_rgb(props.get("AmbientLightModifier"), (1.0, 1.0, 1.0)),
        shadow_direction=normalized(_rgb(shadow, (0.0, 0.0, 0.0))),
        total_shadow_intensity=_rgb(props.get("TotalShadowIntensity"), (0.0, 0.0, 0.0)),
    )


_SPHERE_SAMPLES = 2048
_GOLDEN_ANGLE = math.pi * (3.0 - math.sqrt(5.0))


def brightest_direction(sh: SHVector, away_from: Optional[Vec3] = None, min_angle: float = 0.0) -> Optional[Vec3]:
    """The direction in which `sh` is highest, at least `min_angle` degrees from `away_from`.

    A spiral of samples over the sphere, then a local search around the best one.
    """
    limit = math.cos(math.radians(min_angle)) + 1e-9

    def allowed(d: Vec3) -> bool:
        return away_from is None or d[0] * away_from[0] + d[1] * away_from[1] + d[2] * away_from[2] <= limit

    best_d: Optional[Vec3] = None
    best_v = -math.inf
    for i in range(_SPHERE_SAMPLES):
        z = 1.0 - 2.0 * (i + 0.5) / _SPHERE_SAMPLES
        r = math.sqrt(max(0.0, 1.0 - z * z))
        d = (r * math.cos(i * _GOLDEN_ANGLE), r * math.sin(i * _GOLDEN_ANGLE), z)
        if not allowed(d):
            continue
        v = _dot(sh, sh_basis(d))
        if v > best_v:
            best_d, best_v = d, v
    if best_d is None:
        return None
    step = 0.05
    while step > 1e-4:
        moved = False
        for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
            d = normalized((best_d[0] + dx * step, best_d[1] + dy * step, best_d[2] + dz * step))
            if d is None or not allowed(d):
                continue
            v = _dot(sh, sh_basis(d))
            if v > best_v + 1e-12:
                best_d, best_v, moved = d, v, True
        if not moved:
            step *= 0.5
    return best_d


@lru_cache(maxsize=256)
def split_rig(rig: LightRig) -> RigLights:
    """Key light, fill light and ambient rest of a rig (see the module notes)."""
    env = rig.environment
    black = (0.0, 0.0, 0.0)
    if not any(any(ch) for ch in env):
        return RigLights(None, black, None, black, black)
    key_dir = rig.shadow_direction or dominant_direction(luminance(env)) or brightest_direction(luminance(env))
    key_color = black
    if key_dir is not None:
        key_color = light_color(env, key_dir)
        env = remove_light(env, key_dir, key_color)
    # Lights that cast no shadow are kept apart (48 of the 174 rigs in the BioD packages have some):
    # they can only be fill or ambient light
    rest = tuple(tuple(a + b for a, b in zip(ch, ns)) for ch, ns in zip(env, rig.non_shadowed))
    fill_dir = brightest_direction(luminance(rest), key_dir, MIN_POLAR_ANGLE)
    fill_color = black
    if fill_dir is not None:
        fill_color = light_color(rest, fill_dir)
        rest = remove_light(rest, fill_dir, fill_color)
    # The even part of what is left: its mean over all surface directions
    ambient = tuple(max(0.0, _COSINE[0] * ch[0] * sh_basis((0.0, 0.0, 1.0))[0]) * SH_AMBIENT_SCALE * m
                    for ch, m in zip(rest, rig.ambient_modifier))
    return RigLights(
        key_dir,
        tuple(c * m for c, m in zip(key_color, rig.key_modifier)),  # type: ignore[arg-type]
        fill_dir,
        tuple(c * m for c, m in zip(fill_color, rig.fill_modifier)),  # type: ignore[arg-type]
        ambient,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------
# Lighting keys
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class LightingKey:
    """One BioEvtSysTrackLighting key (a BioConvLightingData and its key time).

    The key holds from `time` to the next key. `rig` is the SFXLightRig's object index in the
    cutscene's package (0: none). Only ConvLighting_Cinematic keys light from the rig; the other
    types light the character from the level, which the game works out as it runs.
    """

    time: float
    rig: int = 0
    orientation: float = 0.0  # degrees: the rig turned about the vertical axis
    key_scale: Vec3 = (1.0, 1.0, 1.0)
    fill_scale: Vec3 = (1.0, 1.0, 1.0)
    rim_color: Vec3 = (1.0, 1.0, 1.0)  # linear
    rim_scale: float = 0.0
    rim_yaw: float = 0.0  # degrees from the key light (RLCT_Key) or from the camera (RLCT_Camera)
    rim_pitch: float = 0.0  # degrees above the horizon
    rim_control: str = "RLCT_Key"
    lighting_type: str = "ConvLighting_Cinematic"
    target_bone: str = ""
    cast_shadows: bool = True
    bounced_intensity: float = 0.0
    lock_environment: bool = False
    use_for_next_camera: bool = False  # takes effect at the next camera cut

    @property
    def cinematic(self) -> bool:
        return self.lighting_type == "ConvLighting_Cinematic"


@dataclass(frozen=True, slots=True)
class KeyLights:
    """The lights of one lighting key: unit directions towards each light (UE3 space, None when the
    light is off) and linear colours that carry the brightness."""

    key_dir: Optional[Vec3]
    key_color: Vec3
    fill_dir: Optional[Vec3]
    fill_color: Vec3
    rim_dir: Optional[Vec3]
    rim_color: Vec3
    ambient: Vec3


def _mul(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] * b[0], a[1] * b[1], a[2] * b[2])


def key_lights(key: LightingKey, rig: Optional[LightRig], camera_azimuth: Optional[float] = None) -> KeyLights:
    """Lights for `key` on `rig` (None: no rig, so only the rim light).

    The rig is turned by the key's orientation and its key and fill lights scaled per channel.
    The rim light sits at RimLightPitch above the horizon, RimLightYaw round from the key light.
    RLCT_Camera rims are measured from `camera_azimuth` (the direction from the character to the
    camera, degrees) when it is given.
    """
    black = (0.0, 0.0, 0.0)
    split = split_rig(rig) if rig is not None and key.cinematic else RigLights(None, black, None, black, black)
    key_dir = rotate_yaw(split.key_dir, key.orientation) if split.key_dir is not None else None
    fill_dir = rotate_yaw(split.fill_dir, key.orientation) if split.fill_dir is not None else None
    key_color = _mul(split.key_color, key.key_scale)
    fill_color = _mul(split.fill_color, key.fill_scale)
    if key.rim_control == "RLCT_Camera" and camera_azimuth is not None:
        base = camera_azimuth
    else:
        base = azimuth(key_dir) if key_dir is not None else key.orientation
    rim_color = (key.rim_color[0] * key.rim_scale, key.rim_color[1] * key.rim_scale, key.rim_color[2] * key.rim_scale)
    rim_dir = direction_from_angles(base + key.rim_yaw, key.rim_pitch) if any(c > 0.0 for c in rim_color) else None
    return KeyLights(
        key_dir if any(c > 0.0 for c in key_color) else None,
        key_color,
        fill_dir if any(c > 0.0 for c in fill_color) else None,
        fill_color,
        rim_dir,
        rim_color,
        split.ambient,
    )


def _srgb_byte_to_linear(c) -> float:
    """UE3 converts FColor to FLinearColor with a 2.2 power curve."""
    return (max(0, min(255, int(c))) / 255.0) ** 2.2


def _f(p: PropertyCollection, name: str, default: float) -> float:
    v = p.get(name, default)
    return float(v) if isinstance(v, (int, float)) else default


def parse_lighting_keys(props: PropertyCollection) -> list:
    """The keys of a BioEvtSysTrackLighting: m_aLightingKeys paired with m_aTrackKeys' times, by time.

    Cooked keys carry every field; one left out takes the BioConvLightingData default (scales of 0,
    a black rim, shadows on, RLCT_Key, ConvLighting_Cinematic)."""
    datas = [d for d in (props.get("m_aLightingKeys", []) or []) if isinstance(d, PropertyCollection)]
    times = [k for k in (props.get("m_aTrackKeys", []) or []) if isinstance(k, PropertyCollection)]
    out = []
    for d, tk in zip(datas, times):
        col = d.get("RimLightColor")
        rig = d.get("LightRig", 0)
        out.append(
            LightingKey(
                time=_f(tk, "fTime", 0.0),
                rig=rig if isinstance(rig, int) else 0,
                orientation=_f(d, "LightRigOrientation", 0.0),
                key_scale=(_f(d, "KeyLight_Scale_Red", 0.0), _f(d, "KeyLight_Scale_Green", 0.0), _f(d, "KeyLight_Scale_Blue", 0.0)),
                fill_scale=(_f(d, "FillLight_Scale_Red", 0.0), _f(d, "FillLight_Scale_Green", 0.0), _f(d, "FillLight_Scale_Blue", 0.0)),
                rim_color=tuple(_srgb_byte_to_linear(c) for c in col[:3]) if isinstance(col, tuple) and len(col) >= 3 else (0.0, 0.0, 0.0),
                rim_scale=_f(d, "RimLightScale", 0.0),
                rim_yaw=_f(d, "RimLightYaw", 0.0),
                rim_pitch=_f(d, "RimLightPitch", 0.0),
                rim_control=str(d.get("RimLightControl", "RLCT_Key")),
                lighting_type=str(d.get("LightingType", "ConvLighting_Cinematic")),
                target_bone=str(d.get("TargetBoneName", "") or ""),
                cast_shadows=bool(d.get("bCastShadows", True)),
                bounced_intensity=_f(d, "BouncedLightingIntensity", 0.3),
                lock_environment=bool(d.get("bLockEnvironment", False)),
                use_for_next_camera=bool(d.get("bUseForNextCamera", False)),
            )
        )
    out.sort(key=lambda k: k.time)
    return out
