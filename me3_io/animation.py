"""Mass Effect UAnimSet, BioAnimSetData, and UAnimSequence parser & decompressor.

The third game cooks most character animation without its AnimSet: a pawn's package holds the
AnimSequences it plays, named <set>_<sequence> (RPR_BRT_CB_Brute_CB_BoostDown_Enter), each
pointing at its set's BioAnimSetData, which has the bone names. list_anim_sets lists those as
sets of their own (loose sets), keyed by the BioAnimSetData, beside the package's AnimSets.
"""

from __future__ import annotations

import math
import struct
from collections import Counter
from dataclasses import dataclass, field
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
    # bIsAdditive: the keys are offsets the game adds to the pose of another sequence (a flinch
    # over the idle), not a pose: rotation = offset x pose, translation = pose + offset
    additive: bool = False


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
    # The AnimSet's export index in its package; of a loose set (sequences cooked without their
    # AnimSet), its BioAnimSetData's (an export, or an import of another package)
    uindex: int
    sequences: List[SequenceInfo]
    track_bones: List[str] = field(default_factory=list)  # the bones its tracks key, in track order
    loose: bool = False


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
    # sampled in all four games (about 68,600; Float96NoW and BioFixed48, constant and variable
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
        additive=bool(props.get("bIsAdditive", False)),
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


def _bone_data(pkg: ME3Package, uid, resolver: Optional[AssetResolver]) -> Tuple[List[str], List[str]]:
    """(TrackBoneNames, UseTranslationBoneNames) of a BioAnimSetData, or empty lists."""
    if not isinstance(uid, int) or uid == 0:
        return [], []
    res = _resolve(pkg, uid, resolver)
    if res is None or res[1] is None:
        return [], []
    props, _ = parse_export_properties(res[0], res[1])
    return (
        [str(n) for n in props.get("TrackBoneNames", [])],
        [str(n) for n in props.get("UseTranslationBoneNames", [])],
    )


def _set_bones(pkg: ME3Package, props: dict, resolver: Optional[AssetResolver]) -> Tuple[List[str], List[str]]:
    """An AnimSet's bone names: its own, else its BioAnimSetData's."""
    track_bones = [str(n) for n in props.get("TrackBoneNames", [])]
    use_trans = [str(n) for n in props.get("UseTranslationBoneNames", [])]
    if not track_bones or not use_trans:
        d_bones, d_trans = _bone_data(pkg, props.get("m_pBioAnimSetData", 0), resolver)
        track_bones = track_bones or d_bones
        use_trans = use_trans or d_trans
    return track_bones, use_trans


def loose_set_name(data_name: str, sequences: List[Tuple[str, str]]) -> str:
    """A loose set's name: its BioAnimSetData's without the suffix (HMM_CB_PistolMelee_BioAnimSetData),
    else what its sequences' names put before their SequenceName (RPR_BRT_CB_Brute_CB_BoostDown_Enter,
    CB_BoostDown_Enter: RPR_BRT_CB_Brute). `sequences`: (export name, SequenceName)."""
    if data_name.lower().endswith("_bioanimsetdata") and len(data_name) > 15:
        return data_name[:-15]
    prefixes = Counter(
        e[: -len(q) - 1] for e, q in sequences if q and len(e) > len(q) + 1 and e.lower().endswith("_" + q.lower())
    )
    return prefixes.most_common(1)[0][0] if prefixes else data_name


def _loose_sets(pkg: ME3Package) -> Dict[int, List[Tuple[ExportEntry, dict]]]:
    """The package's AnimSequences no AnimSet of it lists, by their BioAnimSetData (kept with the
    package: listing and importing both ask)."""
    memo = pkg.memo.get("loose_anim_sets")
    if memo is not None:
        return memo  # type: ignore[return-value]
    in_sets = set()
    for exp in pkg.find_exports_by_class("AnimSet"):
        props, _ = parse_export_properties(pkg, exp)
        in_sets.update(u for u in props.get("Sequences", []) if isinstance(u, int))
    groups: Dict[int, List[Tuple[ExportEntry, dict]]] = {}
    for exp in pkg.find_exports_by_class("AnimSequence"):
        if exp.uindex in in_sets or exp.object_flags & 0x0000001000000000:  # a set's, or a class default
            continue
        outer = pkg.get_export(exp.outer_index) if exp.outer_index > 0 else None
        if outer is not None and outer.class_name == "AnimSet":
            continue
        props, _ = parse_export_properties(pkg, exp)
        uid = props.get("m_pBioAnimSetData", 0)
        if isinstance(uid, int) and uid != 0:
            groups.setdefault(uid, []).append((exp, props))
    pkg.memo["loose_anim_sets"] = groups
    return groups


def _loose_name(pkg: ME3Package, uid: int, members: List[Tuple[ExportEntry, dict]]) -> str:
    return loose_set_name(
        pkg.resolve_object_name(uid),
        [(e.object_name, str(p.get("SequenceName", ""))) for e, p in members],
    )


def list_anim_sets(pkg: ME3Package, resolver: Optional[AssetResolver] = None) -> List[AnimSetInfo]:
    """List the package's AnimSets, then its loose sets, with their sequence headers and bone
    names, without decoding any keys."""
    out: List[AnimSetInfo] = []
    for exp in pkg.find_exports_by_class("AnimSet"):
        props, _ = parse_export_properties(pkg, exp)
        seqs = []
        for s_pkg, s_exp in _sequence_exports(pkg, props, resolver):
            s_props, _ = parse_export_properties(s_pkg, s_exp)
            seqs.append(_sequence_header(s_props, s_exp))
        bones, _ = _set_bones(pkg, props, resolver)
        out.append(AnimSetInfo(name=exp.object_name, uindex=exp.uindex, sequences=seqs, track_bones=bones))
    loose = []
    for uid, members in _loose_sets(pkg).items():
        bones, _ = _bone_data(pkg, uid, resolver)
        seqs = [_sequence_header(p, e) for e, p in members]
        loose.append(AnimSetInfo(_loose_name(pkg, uid, members), uid, seqs, bones, loose=True))
    out.extend(sorted(loose, key=lambda a: a.name.lower()))
    return out


def anim_set_keys(pkg: ME3Package) -> List[int]:
    """Every set of the package, as load_anim_set takes them: its AnimSets, then its loose sets."""
    return [e.uindex for e in pkg.find_exports_by_class("AnimSet")] + list(_loose_sets(pkg))


def load_anim_set(
    pkg: ME3Package,
    uindex: int,
    resolver: Optional[AssetResolver] = None,
    only: Optional[Container[str]] = None,
) -> AnimSetData:
    """parse_anim_set of an AnimSet export, or the same of a loose set (`uindex` its BioAnimSetData)."""
    exp = pkg.get_export(uindex) if uindex > 0 else None
    if exp is not None and exp.class_name == "AnimSet":
        return parse_anim_set(pkg, exp, resolver=resolver, only=only)
    members = _loose_sets(pkg).get(uindex)
    if members is None:
        raise LookupError(f"{pkg.name}: no AnimSet or loose set {pkg.get_full_object_path(uindex)}")
    track_bones, use_trans = _bone_data(pkg, uindex, resolver)
    sequences: List[AnimSequenceData] = []
    for s_exp, s_props in members:
        if only is not None and str(s_props.get("SequenceName", s_exp.object_name)) not in only:
            continue
        _, r = parse_export_properties(pkg, s_exp)
        sequences.append(_decode_sequence(pkg, s_exp, s_props, r, track_bones))
    return AnimSetData(
        name=_loose_name(pkg, uindex, members),
        track_bone_names=track_bones,
        use_translation_bones=use_trans,
        sequences=sequences,
    )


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
    track_bones, use_trans = _set_bones(pkg, props, resolver)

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
