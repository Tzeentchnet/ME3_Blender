"""Cinematic stages (BioStage): the cameras conversations cut to and the marks performers stand on.

A stage's skeletal mesh (`ST_*_mesh`) has one bone per camera, named by the camera's tag, and
one per performer mark (`Node1`, `node11`, `pup1`, ...). A stage camera sits on its bone in the
mesh's reference pose and looks down the bone's +X, as a UE3 camera actor looks down its own +X.

Where the camera list lives:

* the third game: on the placed `BioStage` (or its archetype), `m_aCameraList`, one
  `BioStageCamera` per camera: `nmCameraTag`, `fFov`, `fNearPlane`, the focus (`tDOFData`) and
  height / pitch / yaw adjustments;
* the first two games: on the `BioStageType` the stage names in `Type`, `m_CameraList`
  (`sCameraTag`, `fFov`, `fNearPlane`, `tDOFData`), which the stage's `m_CameraCustomList`
  adjusts per camera (`m_sCameraName` and `m_fCamera*Delta`).

See docs/file-formats.md 3.14.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .asset_resolver import AssetResolver
from .package import ExportEntry, ME3Package
from .properties import PropertyCollection, parse_export_properties

_FOV = 70.0
_NEAR_PLANE = 10.0


@dataclass(slots=True, frozen=True)
class StageCamera:
    """One stage camera, with the stage's own adjustments added. Distances are in UE3 units (cm),
    angles in degrees.

    `tDOFData` holds the focus alone: whether the shot is focused (`bEnable`), the focus distance
    and the in-focus radius. How much the rest blurs is not part of the stage.

    The height, pitch and yaw adjustments (the first two games' stage types and custom lists set
    them) are applied by camera_frame: height in units up, pitch and yaw in degrees added to the
    camera's rotator. The game adds them in native code, along with a height adjustment of its
    own (off with `no_height_adjust`) that is not applied."""

    tag: str
    fov: float = _FOV
    near_plane: float = _NEAR_PLANE
    dof_enabled: bool = False
    focus_distance: float = 0.0
    focus_radius: float = 0.0
    height_delta: float = 0.0
    pitch_delta: float = 0.0
    yaw_delta: float = 0.0
    no_height_adjust: bool = False


_MARK = re.compile(r"(node|pup)_?\d", re.IGNORECASE)


def is_mark_bone(name: str) -> bool:
    """A performer mark of a stage mesh: `Node1`, `node11`, ... for the actors a conversation's
    Node links bind, `pup1`, ... for its puppets."""
    return _MARK.match(name) is not None


def _f(props: Optional[PropertyCollection], key: str, default: float = 0.0) -> float:
    v = props.get(key) if props is not None else None
    return float(v) if v is not None else default


def _camera(entry: PropertyCollection, tag_key: str) -> Optional[StageCamera]:
    tag = entry.get(tag_key)
    if tag is None or not str(tag):
        return None
    dof = entry.get("tDOFData")
    return StageCamera(
        tag=str(tag),
        fov=_f(entry, "fFov", _FOV),
        near_plane=_f(entry, "fNearPlane", _NEAR_PLANE),
        dof_enabled=bool(dof.get("bEnable", False)) if dof is not None else False,
        focus_distance=_f(dof, "fFocusDistance"),
        focus_radius=_f(dof, "fFocusInnerRadius"),
        height_delta=_f(entry, "fHeightDelta"),
        pitch_delta=_f(entry, "fPitchDelta"),
        yaw_delta=_f(entry, "fYawDelta"),
        no_height_adjust=bool(entry.get("bDisableHeightAdjustment", False)),
    )


def _customised(cam: StageCamera, c: PropertyCollection) -> StageCamera:
    """`cam` with a `BioStageCameraCustom` entry's deltas added."""
    return StageCamera(
        tag=cam.tag,
        fov=cam.fov + _f(c, "m_fCameraFOVDelta"),
        near_plane=cam.near_plane + _f(c, "m_fCameraNearPlaneDelta"),
        dof_enabled=cam.dof_enabled,
        focus_distance=cam.focus_distance + _f(c, "m_fCameraFocusDistanceDelta"),
        focus_radius=cam.focus_radius + _f(c, "m_fCameraFocusInnerRadiusDelta"),
        height_delta=cam.height_delta + _f(c, "m_fCameraHeightDelta"),
        pitch_delta=cam.pitch_delta + _f(c, "m_fCameraPitchDelta"),
        yaw_delta=cam.yaw_delta + _f(c, "m_fCameraYawDelta"),
        no_height_adjust=cam.no_height_adjust or bool(c.get("m_bDisableHeightAdjust", False)),
    )


def _resolve(pkg: ME3Package, uindex: int, resolver: Optional[AssetResolver]) -> Optional[Tuple[ME3Package, ExportEntry]]:
    if uindex == 0:
        return None
    if resolver is not None:
        hit = resolver.resolve_object(pkg, uindex)
    else:
        hit = (pkg, pkg.get_export(uindex)) if uindex > 0 else None
    return hit if hit is not None and hit[1] is not None else None


def _first_along_archetypes(
    pkg: ME3Package, exp: ExportEntry, keys: Tuple[str, ...], resolver: Optional[AssetResolver], max_depth: int
) -> Dict[str, Tuple[ME3Package, object]]:
    """The first value of each of `keys` along the archetype chain of `exp`, with its package."""
    found: Dict[str, Tuple[ME3Package, object]] = {}
    cur: Optional[Tuple[ME3Package, ExportEntry]] = (pkg, exp)
    for _ in range(max_depth + 1):
        if cur is None:
            break
        props, _ = parse_export_properties(cur[0], cur[1])
        for k in keys:
            if k not in found and props.get(k):
                found[k] = (cur[0], props.get(k))
        if all(k in found for k in keys) or "m_aCameraList" in found:
            break
        cur = _resolve(cur[0], cur[1].archetype_index, resolver)
    return found


def stage_cameras(
    pkg: ME3Package,
    actor: ExportEntry,
    resolver: Optional[AssetResolver] = None,
    max_depth: int = 4,
) -> List[StageCamera]:
    """The stage actor's cameras: its own `m_aCameraList` (or its archetype's), else its
    `BioStageType`'s `m_CameraList` with the stage's `m_CameraCustomList` adjustments.
    Empty when neither is found (a `Type` in a package that isn't there)."""
    found = _first_along_archetypes(pkg, actor, ("m_aCameraList", "Type", "m_CameraCustomList"), resolver, max_depth)
    if "m_aCameraList" in found:
        return [c for c in (_camera(e, "nmCameraTag") for e in found["m_aCameraList"][1]) if c is not None]
    if "Type" not in found:
        return []
    t_pkg, t_uid = found["Type"]
    hit = _resolve(t_pkg, t_uid, resolver)
    if hit is None:
        return []
    type_props, _ = parse_export_properties(hit[0], hit[1])
    cams = [c for c in (_camera(e, "sCameraTag") for e in type_props.get("m_CameraList") or []) if c is not None]
    custom = {str(c.get("m_sCameraName", "")).lower(): c for c in (found.get("m_CameraCustomList", (None, []))[1] or [])}
    return [_customised(c, custom[c.tag.lower()]) if c.tag.lower() in custom else c for c in cams]


# ---------------------------------------------------------------------------
# The stage's bones in the world (conversation import)
# ---------------------------------------------------------------------------

Matrix = Tuple[float, ...]  # UE3 row-major 4x4: a point p maps to p * M


def _bone_local(position: Sequence[float], q: Sequence[float]) -> Matrix:
    x, y, z, w = q
    # Rows are the rotated axes (the transpose of the column-vector rotation matrix)
    return (
        1 - 2 * (y * y + z * z), 2 * (x * y + z * w), 2 * (x * z - y * w), 0.0,
        2 * (x * y - z * w), 1 - 2 * (x * x + z * z), 2 * (y * z + x * w), 0.0,
        2 * (x * z + y * w), 2 * (y * z - x * w), 1 - 2 * (x * x + y * y), 0.0,
        float(position[0]), float(position[1]), float(position[2]), 1.0,
    )


def ref_bone_frames(bones) -> Dict[str, Tuple[str, Matrix]]:
    """Each bone of a skeletal mesh's reference pose in mesh space, as UE3 row matrices, by
    lower-cased name: (bone name, matrix). `bones` are RefBones (name, parent_index, position,
    orientation as x, y, z, w), parents first, as the mesh builder reads them."""
    from .level import mul_ue3_row_matrices

    world: List[Matrix] = []
    for i, b in enumerate(bones):
        m = _bone_local(b.position, b.orientation)
        p = b.parent_index
        world.append(mul_ue3_row_matrices(m, world[p]) if i > 0 and 0 <= p < i else m)
    return {b.name.lower(): (b.name, world[i]) for i, b in enumerate(bones)}


def matrix_rotator(m: Matrix) -> Tuple[float, float, float]:
    """The (pitch, yaw, roll) rotator, in UE3 units, of a UE3 row matrix's axes (FMatrix::Rotator)."""
    from .level import ue3_rotator_to_matrix4x4

    x, y, z = m[0:3], m[4:7], m[8:11]
    pitch = math.atan2(x[2], math.hypot(x[0], x[1]))
    yaw = math.atan2(x[1], x[0])
    unit = 65536.0 / (2.0 * math.pi)
    sy = ue3_rotator_to_matrix4x4((pitch * unit, yaw * unit, 0.0))[4:7]
    roll = math.atan2(sum(a * b for a, b in zip(sy, z)), sum(a * b for a, b in zip(sy, y)))
    return pitch * unit, yaw * unit, roll * unit


def camera_frame(bone: Matrix, cam: StageCamera) -> Matrix:
    """The stage camera's frame (UE3 row matrix, in the stage mesh's space): its bone's, raised
    by the height delta and turned by the pitch and yaw deltas (degrees, added to the rotator).

    This reading of the deltas is checked against the marks, not against the game: over the
    cameras that have deltas, the view aims nearer a mark 80 units up with them than without
    (median 14.0 to 11.9 deg over 351 cameras in the first game, 12.3 to 11.8 over 887 in the
    second); lowering instead, or pitching the other way, aims worse (17 deg in the first game)."""
    if not (cam.height_delta or cam.pitch_delta or cam.yaw_delta):
        return bone
    from .level import compose_ue3_matrix

    deg = 65536.0 / 360.0
    pitch, yaw, roll = matrix_rotator(bone)
    loc = (bone[12], bone[13], bone[14] + cam.height_delta)
    return compose_ue3_matrix(loc, (pitch + cam.pitch_delta * deg, yaw + cam.yaw_delta * deg, roll))


def mark_placement(world: Matrix) -> Tuple[Tuple[float, float, float], float]:
    """A performer mark's world matrix as (location, yaw in degrees): where an actor on it stands
    and the way its +X faces, level with the floor."""
    yaw = math.degrees(math.atan2(world[1], world[0]))
    return (world[12], world[13], world[14]), yaw
