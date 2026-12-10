"""Mass Effect UAnimSet, BioAnimSetData, and UAnimSequence parser & decompressor."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Container, Dict, List, Optional, Tuple

from .asset_resolver import AssetResolver
from .binary_reader import BinaryReader
from .package import ExportEntry, ME3Package
from .properties import parse_export_properties


@dataclass(slots=True)
class BoneTrack:
    bone_name: str
    # Each key is (source_frame, (x, y, z)) or (source_frame, (x, y, z, w)); source frames are 1/30 s apart
    pos_keys: List[Tuple[float, Tuple[float, float, float]]]
    rot_keys: List[Tuple[float, Tuple[float, float, float, float]]]


@dataclass(slots=True)
class AnimSequenceData:
    name: str
    sequence_name: str
    length: float
    num_frames: int
    rate_scale: float
    tracks: List[BoneTrack]


@dataclass(slots=True)
class SequenceInfo:
    """An AnimSequence's header, read without decompressing its tracks."""
    sequence_name: str
    num_frames: int
    length: float
    rate_scale: float


@dataclass(slots=True)
class AnimSetInfo:
    name: str
    uindex: int  # the AnimSet's export index in its package
    sequences: List[SequenceInfo]


@dataclass(slots=True)
class AnimSetData:
    name: str
    track_bone_names: List[str]
    use_translation_bones: List[str]
    sequences: List[AnimSequenceData]


def _align4(n: int) -> int:
    return (n + 3) & ~3


def _read_key_times(bs: bytes, pos: int, num_keys: int, num_frames: int) -> List[int]:
    if num_keys <= 1:
        return [0] if num_keys == 1 else []
    if num_frames > 255:
        return list(struct.unpack_from(f"<{num_keys}H", bs, pos))
    return list(bs[pos:pos + num_keys])


def _uniform_key_times(num_keys: int, num_frames: int) -> List[float]:
    """Evenly spaced keys span the whole sequence: key k sits at source frame k * (F-1) / (K-1)."""
    if num_keys <= 1:
        return [0.0] * num_keys
    if num_keys == num_frames or num_frames <= 1:
        return [float(k) for k in range(num_keys)]
    step = (num_frames - 1) / (num_keys - 1)
    return [k * step for k in range(num_keys)]


def _finish_quat_now(x: float, y: float, z: float) -> Tuple[float, float, float, float]:
    w2 = 1.0 - (x * x + y * y + z * z)
    if w2 > 0.0:
        return (x, y, z, math.sqrt(w2))
    n = math.sqrt(x * x + y * y + z * z)
    if n > 1e-6:
        return (x / n, y / n, z / n, 0.0)
    return (0.0, 0.0, 0.0, 1.0)


def _decode_float96_now(bs: bytes, pos: int) -> Tuple[float, float, float, float]:
    x, y, z = struct.unpack_from("<3f", bs, pos)
    return _finish_quat_now(x, y, z)


def _decode_fixed48_now(bs: bytes, pos: int) -> Tuple[float, float, float, float]:
    ux, uy, uz = struct.unpack_from("<3H", bs, pos)
    x = (ux - 32767.0) / 32767.0
    y = (uy - 32767.0) / 32767.0
    z = (uz - 32767.0) / 32767.0
    return _finish_quat_now(x, y, z)


def _decode_fixed32_now(val: int) -> Tuple[float, float, float, float]:
    # 11 / 11 / 10 signed packed
    ix = val & 0x7FF
    iy = (val >> 11) & 0x7FF
    iz = (val >> 22) & 0x3FF
    x = (ix - 1023.0) / 1023.0
    y = (iy - 1023.0) / 1023.0
    z = (iz - 511.0) / 511.0
    return _finish_quat_now(x, y, z)


def _decode_interval_fixed32_now(val: int, mins: Tuple[float, float, float], rngs: Tuple[float, float, float]) -> Tuple[float, float, float, float]:
    # 11 / 11 / 10 unsigned
    ix = val & 0x7FF
    iy = (val >> 11) & 0x7FF
    iz = (val >> 22) & 0x3FF
    x = mins[0] + (ix / 2047.0) * rngs[0]
    y = mins[1] + (iy / 2047.0) * rngs[1]
    z = mins[2] + (iz / 1023.0) * rngs[2]
    return _finish_quat_now(x, y, z)


def _decode_interval_fixed32_trans(val: int, mins: Tuple[float, float, float], rngs: Tuple[float, float, float]) -> Tuple[float, float, float]:
    # 10 / 11 / 11 unsigned
    ix = val & 0x3FF
    iy = (val >> 10) & 0x7FF
    iz = (val >> 21) & 0x7FF
    return (
        mins[0] + (ix / 1023.0) * rngs[0],
        mins[1] + (iy / 2047.0) * rngs[1],
        mins[2] + (iz / 2047.0) * rngs[2],
    )


def _decode_trans_track(
    bs: bytes,
    off: int,
    num_keys: int,
    num_frames: int,
    fmt: str,
    var_times: bool,
) -> List[Tuple[float, Tuple[float, float, float]]]:
    if num_keys <= 0 or off < 0 or off >= len(bs):
        return []
    pos = off
    vals: List[Tuple[float, float, float]] = []

    if num_keys == 1 or fmt in ("None", "ACF_None", "ACF_Float96NoW", ""):
        for _ in range(num_keys):
            vals.append(struct.unpack_from("<3f", bs, pos))
            pos += 12
    elif fmt == "ACF_IntervalFixed32NoW":
        mins = struct.unpack_from("<3f", bs, pos); pos += 12
        rngs = struct.unpack_from("<3f", bs, pos); pos += 12
        for _ in range(num_keys):
            v, = struct.unpack_from("<I", bs, pos); pos += 4
            vals.append(_decode_interval_fixed32_trans(v, mins, rngs))
    elif fmt == "ACF_Identity":
        vals = [(0.0, 0.0, 0.0)] * num_keys
    else:
        # Fallback to float3
        for _ in range(num_keys):
            if pos + 12 <= len(bs):
                vals.append(struct.unpack_from("<3f", bs, pos))
                pos += 12

    if var_times and num_keys > 1:
        pos = _align4(pos)
        times = _read_key_times(bs, pos, num_keys, num_frames)
    else:
        times = _uniform_key_times(num_keys, num_frames)

    return list(zip(times, vals))


def _decode_rot_track(
    bs: bytes,
    off: int,
    num_keys: int,
    num_frames: int,
    fmt: str,
    var_times: bool,
) -> List[Tuple[float, Tuple[float, float, float, float]]]:
    if num_keys <= 0 or off < 0 or off >= len(bs):
        return []
    pos = off
    vals: List[Tuple[float, float, float, float]] = []

    # A track with more than one key starts with a 24-byte header (float3 mins, float3 ranges)
    # whatever its format: BioWare's compressor writes it for Float96NoW and BioFixed48 too, where
    # stock UE3 writes it for IntervalFixed32NoW only. Checked on every multi-key rotation track
    # sampled in all four games (about 45,000; Float96NoW and BioFixed48, constant and variable
    # keys). A single key is always Float96NoW, without the header.
    mins = rngs = (0.0, 0.0, 0.0)
    if num_keys > 1:
        mins = struct.unpack_from("<3f", bs, pos)
        rngs = struct.unpack_from("<3f", bs, pos + 12)
        pos += 24

    if num_keys == 1 or fmt == "ACF_Float96NoW":
        for _ in range(num_keys):
            vals.append(_decode_float96_now(bs, pos))
            pos += 12
    elif fmt in ("None", "ACF_None"):
        for _ in range(num_keys):
            vals.append(struct.unpack_from("<4f", bs, pos))
            pos += 16
    elif fmt == "ACF_BioFixed48":
        # 3 uint16s per key using 15-bit smallest-three encoding (the header's ranges go unused).
        # Top bits of u0 and u1 select the omitted largest component (0=X, 1=Y, 2=Z, 3=W).
        inv_sqrt2 = 1.0 / math.sqrt(2.0)
        for _ in range(num_keys):
            u0, u1, u2 = struct.unpack_from("<3H", bs, pos); pos += 6
            shift = ((u0 >> 15) << 1) | (u1 >> 15)
            a = ((u0 & 0x7FFF) / 32767.0 * 2.0 - 1.0) * inv_sqrt2
            b = ((u1 & 0x7FFF) / 32767.0 * 2.0 - 1.0) * inv_sqrt2
            c = ((u2 & 0x7FFF) / 32767.0 * 2.0 - 1.0) * inv_sqrt2
            rem = math.sqrt(max(0.0, 1.0 - (a * a + b * b + c * c)))
            if shift == 0:
                vals.append((rem, a, b, c))
            elif shift == 1:
                vals.append((a, rem, b, c))
            elif shift == 2:
                vals.append((a, b, rem, c))
            else:
                vals.append((a, b, c, rem))
    elif fmt == "ACF_Fixed48NoW":
        for _ in range(num_keys):
            vals.append(_decode_fixed48_now(bs, pos))
            pos += 6
    elif fmt == "ACF_IntervalFixed32NoW":
        for _ in range(num_keys):
            v, = struct.unpack_from("<I", bs, pos); pos += 4
            vals.append(_decode_interval_fixed32_now(v, mins, rngs))
    elif fmt == "ACF_Fixed32NoW":
        for _ in range(num_keys):
            v, = struct.unpack_from("<I", bs, pos); pos += 4
            vals.append(_decode_fixed32_now(v))
    elif fmt == "ACF_Identity":
        vals = [(0.0, 0.0, 0.0, 1.0)] * num_keys
    else:
        for _ in range(num_keys):
            if pos + 12 <= len(bs):
                vals.append(_decode_float96_now(bs, pos))
                pos += 12

    if var_times and num_keys > 1:
        pos = _align4(pos)
        times = _read_key_times(bs, pos, num_keys, num_frames)
    else:
        times = _uniform_key_times(num_keys, num_frames)

    return list(zip(times, vals))


def _sequence_header(props: dict, exp: ExportEntry) -> SequenceInfo:
    return SequenceInfo(
        sequence_name=str(props.get("SequenceName", exp.object_name)),
        num_frames=int(props.get("NumFrames", 1) or 1),
        length=float(props.get("SequenceLength", 1.0) or 1.0),
        rate_scale=float(props.get("RateScale", 1.0) or 1.0),
    )


def _decode_sequence(
    pkg: ME3Package, exp: ExportEntry, props: dict, r: BinaryReader, track_bone_names: List[str]
) -> AnimSequenceData:
    head = _sequence_header(props, exp)
    num_frames = head.num_frames

    trans_fmt = str(props.get("TranslationCompressionFormat", "ACF_None"))
    rot_fmt = str(props.get("RotationCompressionFormat", "ACF_Float96NoW"))
    key_fmt = str(props.get("KeyEncodingFormat", "AKF_ConstantKeyLerp"))
    var_times = "VariableKeyLerp" in key_fmt

    offsets = props.get("CompressedTrackOffsets", [])
    bs = b""
    if pkg.game.number == 2 and r.remaining() >= 16:
        # The second game keeps an (empty) bulk-data header ahead of the compressed keys
        r.skip(16)
    if r.remaining() >= 4:
        bs_len = r.read_i32()
        if 0 < bs_len <= r.remaining():
            bs = r.read_bytes(bs_len)

    num_tracks = len(offsets) // 4
    tracks: List[BoneTrack] = []
    for t_idx in range(num_tracks):
        bname = track_bone_names[t_idx] if t_idx < len(track_bone_names) else f"Bone_{t_idx}"
        t_off, n_trans, r_off, n_rot = offsets[t_idx * 4 : t_idx * 4 + 4]
        pos_keys = _decode_trans_track(bs, t_off, n_trans, num_frames, trans_fmt, var_times) if bs else []
        rot_keys = _decode_rot_track(bs, r_off, n_rot, num_frames, rot_fmt, var_times) if bs else []
        tracks.append(BoneTrack(bone_name=bname, pos_keys=pos_keys, rot_keys=rot_keys))

    return AnimSequenceData(
        name=exp.object_name,
        sequence_name=head.sequence_name,
        length=head.length,
        num_frames=num_frames,
        rate_scale=head.rate_scale,
        tracks=tracks,
    )


def parse_anim_sequence(
    pkg: ME3Package,
    exp: ExportEntry,
    track_bone_names: List[str],
) -> AnimSequenceData:
    """Parse and decompress a single UAnimSequence."""
    props, r = parse_export_properties(pkg, exp)
    return _decode_sequence(pkg, exp, props, r, track_bone_names)


def _resolve(pkg: ME3Package, uid: int, resolver: Optional[AssetResolver]):
    if resolver is not None:
        return resolver.resolve_object(pkg, uid)
    return (pkg, pkg.get_export(uid)) if uid > 0 else None


def _sequence_exports(pkg: ME3Package, props: dict, resolver: Optional[AssetResolver]):
    """Yield (package, export) for each entry of an AnimSet's Sequences array."""
    for seq_uid in props.get("Sequences", []):
        if not isinstance(seq_uid, int) or seq_uid == 0:
            continue
        s_res = _resolve(pkg, seq_uid, resolver)
        if s_res is not None and s_res[1] is not None:
            yield s_res


def list_anim_sets(pkg: ME3Package, resolver: Optional[AssetResolver] = None) -> List[AnimSetInfo]:
    """List the package's AnimSets and their sequence headers, without decoding any keys."""
    out: List[AnimSetInfo] = []
    for exp in pkg.find_exports_by_class("AnimSet"):
        props, _ = parse_export_properties(pkg, exp)
        seqs = []
        for s_pkg, s_exp in _sequence_exports(pkg, props, resolver):
            s_props, _ = parse_export_properties(s_pkg, s_exp)
            seqs.append(_sequence_header(s_props, s_exp))
        out.append(AnimSetInfo(name=exp.object_name, uindex=exp.uindex, sequences=seqs))
    return out


def parse_anim_set(
    pkg: ME3Package,
    exp: ExportEntry,
    resolver: Optional[AssetResolver] = None,
    only: Optional[Container[str]] = None,
) -> AnimSetData:
    """Parse a UAnimSet and its AnimSequences (resolving m_pBioAnimSetData for TrackBoneNames).

    With `only`, sequences whose SequenceName is not in it are skipped before their keys are decoded.
    """
    props, _ = parse_export_properties(pkg, exp)

    track_bones = [str(n) for n in props.get("TrackBoneNames", [])]
    use_trans = [str(n) for n in props.get("UseTranslationBoneNames", [])]

    bio_data_uid = props.get("m_pBioAnimSetData", 0)
    if isinstance(bio_data_uid, int) and bio_data_uid != 0:
        res = _resolve(pkg, bio_data_uid, resolver)
        if res is not None and res[1] is not None:
            bprops, _ = parse_export_properties(res[0], res[1])
            if not track_bones:
                track_bones = [str(n) for n in bprops.get("TrackBoneNames", [])]
            if not use_trans:
                use_trans = [str(n) for n in bprops.get("UseTranslationBoneNames", [])]

    sequences: List[AnimSequenceData] = []
    for s_pkg, s_exp in _sequence_exports(pkg, props, resolver):
        s_props, r = parse_export_properties(s_pkg, s_exp)
        if only is not None and str(s_props.get("SequenceName", s_exp.object_name)) not in only:
            continue
        sequences.append(_decode_sequence(s_pkg, s_exp, s_props, r, track_bones))

    return AnimSetData(
        name=exp.object_name,
        track_bone_names=track_bones,
        use_translation_bones=use_trans,
        sequences=sequences,
    )
