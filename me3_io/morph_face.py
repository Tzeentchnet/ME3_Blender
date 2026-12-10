"""Morph heads: `BioMorphFace` objects and the morph head stored in a save.

A morph head is a base head mesh with new vertex positions, new local positions for its face
bones, and material parameters. Characters whose head is customised use one: Shepard, and most
human, asari, turian, salarian and krogan NPCs (`SFXStuntActor.MorphHead`, on the actor or its
archetype). The game applies it at run time, so the cooked head component holds only the base
head (`HMM_HED_PROAverage_MDL` for most NPCs).

`BioMorphFace` (docs/file-formats.md 3.9):
  properties   m_oBaseHead (SkeletalMesh), m_oHairMesh (SkeletalMesh, optional),
               m_aFinalSkeleton [{nName, vPos}] (each bone's local position),
               m_oMaterialOverrides (BioMaterialOverride: m_aTextureOverrides [{nName, m_pTexture}],
               m_aColorOverrides [{nName, cValue}], m_aScalarOverrides [{nName, sValue}]),
               m_aMorphFeatures [{sFeatureName, Offset}] (the sliders; already in the vertices)
  binary       int32 LOD count, then per LOD a bulk array (int32 element size = 12, int32 count,
               count FVectors): the head's vertex positions, in the base mesh's vertex order

A save's player record carries the same data as `MorphHead` (after `bool HasMorphHead`):
  string HairMesh, string[] AccessoryMeshes, {string, float}[] MorphFeatures,
  {string, FVector}[] OffsetBones, FVector[] Lod0..Lod3 vertices, {string, float}[] scalars,
  {string, FLinearColor}[] vectors, {string, string}[] textures
Strings are int32 length then Latin-1 with a terminating zero (negative: UTF-16 characters);
object references are full paths. The save names no base head: it is picked by vertex count.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .asset_resolver import AssetResolver
from .diagnostics import note_issue
from .package import ExportEntry, ME3Package
from .properties import PropertyCollection, parse_export_properties

Ref = Tuple[ME3Package, ExportEntry]

@dataclass
class ParameterOverrides:
    """Material parameter values that win over a material instance's own (BioMaterialOverride).

    Applied to every material of the head and its hair, as the game does; a material whose master
    declares no parameter of that name ignores it. `key` tells overridden materials apart."""

    key: str
    label: str = ""  # names the overridden materials: <instance>.<label>
    textures: Dict[str, Ref] = field(default_factory=dict)
    vectors: Dict[str, Tuple[float, float, float, float]] = field(default_factory=dict)
    scalars: Dict[str, float] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.textures or self.vectors or self.scalars)


@dataclass
class MorphFace:
    name: str
    base_head: Optional[Ref]
    hair_mesh: Optional[Ref] = None
    # Vertex positions per LOD, UE3 space, (N, 3) float32; LOD 0 replaces the base head's.
    lod_vertices: List[np.ndarray] = field(default_factory=list)
    # Lower-case bone name -> local position (the bone's RefSkeleton position after morphing)
    bone_positions: Dict[str, Tuple[float, float, float]] = field(default_factory=dict)
    overrides: Optional[ParameterOverrides] = None
    source: str = ""  # "Package.Object" or the save's file name

    def vertices_for(self, vertex_count: int) -> Optional[np.ndarray]:
        """LOD 0's positions when they fit a mesh of `vertex_count` vertices."""
        if self.lod_vertices and len(self.lod_vertices[0]) == vertex_count:
            return self.lod_vertices[0]
        return None


# ---------------------------------------------------------------------------
# BioMorphFace
# ---------------------------------------------------------------------------


def _resolve(pkg: ME3Package, uid: object, resolver: Optional[AssetResolver]) -> Optional[Ref]:
    if not isinstance(uid, int) or uid == 0:
        return None
    if resolver is not None:
        res = resolver.resolve_object(pkg, uid)
    else:
        res = (pkg, pkg.get_export(uid)) if uid > 0 else None
    return res if res is not None and res[1] is not None else None


def parse_lod_vertices(data: bytes) -> List[np.ndarray]:
    """The binary tail of a BioMorphFace: int32 LOD count, then per LOD a bulk FVector array."""
    if len(data) < 4:
        return []
    (n,) = struct.unpack_from("<i", data, 0)
    if not 0 <= n <= 16:
        raise ValueError(f"BioMorphFace: {n} LODs")
    o = 4
    lods: List[np.ndarray] = []
    for _ in range(n):
        es, count = struct.unpack_from("<ii", data, o)
        o += 8
        if es != 12 or count < 0 or o + 12 * count > len(data):
            raise ValueError(f"BioMorphFace: LOD array of {count} x {es} bytes")
        lods.append(np.frombuffer(data, np.float32, count * 3, o).reshape(-1, 3).copy())
        o += 12 * count
    return lods


def parse_material_override(
    pkg: ME3Package, exp: ExportEntry, resolver: Optional[AssetResolver], key: str, label: str = ""
) -> ParameterOverrides:
    props, _ = parse_export_properties(pkg, exp)
    out = ParameterOverrides(key=key, label=label)
    for item in props.get("m_aTextureOverrides") or []:
        if not isinstance(item, PropertyCollection):
            continue
        name = str(item.get("nName", ""))
        ref = _resolve(pkg, item.get("m_pTexture", 0), resolver)
        if name and name != "None" and ref is not None:
            out.textures[name] = ref
    for item in props.get("m_aColorOverrides") or []:
        if isinstance(item, PropertyCollection):
            val = item.get("cValue")
            if isinstance(val, tuple) and len(val) == 4:
                out.vectors[str(item.get("nName", ""))] = tuple(float(v) for v in val)
    for item in props.get("m_aScalarOverrides") or []:
        if isinstance(item, PropertyCollection):
            val = item.get("sValue")
            if isinstance(val, (int, float)):
                out.scalars[str(item.get("nName", ""))] = float(val)
    return out


def parse_morph_face(pkg: ME3Package, exp: ExportEntry, resolver: Optional[AssetResolver] = None) -> MorphFace:
    props, r = parse_export_properties(pkg, exp)
    path = pkg.get_full_object_path(exp.uindex)
    face = MorphFace(
        name=exp.object_name,
        base_head=_resolve(pkg, props.get("m_oBaseHead", 0), resolver),
        hair_mesh=_resolve(pkg, props.get("m_oHairMesh", 0), resolver),
        source=path,
    )
    for item in props.get("m_aFinalSkeleton") or []:
        if not isinstance(item, PropertyCollection):
            continue
        pos = item.get("vPos")
        if isinstance(pos, tuple) and len(pos) == 3:
            face.bone_positions[str(item.get("nName", "")).lower()] = tuple(float(v) for v in pos)
    face.lod_vertices = parse_lod_vertices(bytes(r.read_bytes(r.size - r.tell())))
    over = _resolve(pkg, props.get("m_oMaterialOverrides", 0), resolver)
    if over is not None:
        try:
            face.overrides = parse_material_override(over[0], over[1], resolver, key=f"morph:{pkg.canonical_object_key(exp.uindex)}", label=exp.object_name) or None
        except Exception as ex:
            note_issue(resolver, "morph face materials", path, ex)
    return face


def find_morph_face(resolver: AssetResolver, package: str, name: str) -> Optional[Ref]:
    pkg = resolver.get_package(package)
    if pkg is None:
        return None
    low = name.lower()
    exp = next((e for e in pkg.find_exports_by_class("BioMorphFace") if pkg.get_full_object_path(e.uindex).lower() == low), None)
    return (pkg, exp) if exp is not None else None


def actor_morph_head(pkg: ME3Package, actor: ExportEntry, props: PropertyCollection, resolver: Optional[AssetResolver]) -> Optional[Ref]:
    """The BioMorphFace an actor's MorphHead names, on the actor or along its archetype chain."""
    cur_pkg, cur_exp, cur_props = pkg, actor, props
    for _ in range(5):
        uid = cur_props.get("MorphHead")
        if isinstance(uid, int) and uid != 0:
            res = _resolve(cur_pkg, uid, resolver)
            return res if res is not None and res[1].class_name == "BioMorphFace" else None
        arch = _resolve(cur_pkg, cur_exp.archetype_index, resolver)
        if arch is None:
            return None
        cur_pkg, cur_exp = arch
        try:
            cur_props, _ = parse_export_properties(cur_pkg, cur_exp)
        except Exception:
            return None
    return None


def _quat_matrices(q: np.ndarray) -> np.ndarray:
    """(N, 4) UE3 quaternions (x, y, z, w) -> (N, 3, 3) rotation matrices (column vectors)."""
    q = q / np.maximum(np.linalg.norm(q, axis=1, keepdims=True), 1e-12)
    x, y, z, w = q.T
    return np.stack([
        np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)], -1),
        np.stack([2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)], -1),
        np.stack([2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)], -1),
    ], 1)


def bone_world_positions(bones: Sequence, local_positions: Optional[np.ndarray] = None) -> np.ndarray:
    """(B, 3) mesh-space origin of each RefSkeleton bone, chained the way the armature builder
    does it (P = P_parent + R_parent . local position, R = R_parent . R(local orientation)).
    `local_positions` replaces the bones' own local positions."""
    n = len(bones)
    rots = _quat_matrices(np.array([b.orientation for b in bones], np.float64).reshape(-1, 4)) if n else np.zeros((0, 3, 3))
    local = np.array([b.position for b in bones], np.float64).reshape(-1, 3) if local_positions is None else np.asarray(local_positions, np.float64)
    world_r = np.zeros((n, 3, 3))
    world_p = np.zeros((n, 3))
    for i, b in enumerate(bones):
        p = b.parent_index
        if i == 0 or p < 0 or p >= i:
            world_r[i], world_p[i] = rots[i], local[i]
        else:
            world_r[i] = world_r[p] @ rots[i]
            world_p[i] = world_p[p] + world_r[p] @ local[i]
    return world_p


def bone_offsets(bones: Sequence, final_positions: Dict[str, Tuple[float, float, float]]) -> np.ndarray:
    """(B, 3): how far each bone of a RefSkeleton moves, in mesh space, when the bones named in
    `final_positions` (lower-case) take those local positions. Rotations don't change, so each
    bone's transform moves by a pure translation: the change of its mesh-space origin."""
    base = np.array([b.position for b in bones], np.float64).reshape(-1, 3)
    final = base.copy()
    for i, b in enumerate(bones):
        pos = final_positions.get(b.name.lower())
        if pos is not None:
            final[i] = pos
    return (bone_world_positions(bones, final) - bone_world_positions(bones, base)).astype(np.float32)


def skinned_offsets(bone_indices: np.ndarray, bone_weights: np.ndarray, offsets: np.ndarray) -> np.ndarray:
    """(N, 3) per-vertex displacement: the bones' offsets blended by the vertex weights."""
    if len(offsets) == 0:
        return np.zeros((len(bone_indices), 3), np.float32)
    idx = np.clip(bone_indices, 0, len(offsets) - 1)
    return (offsets[idx] * bone_weights[..., None]).sum(axis=1).astype(np.float32)


# ---------------------------------------------------------------------------
# Saves
# ---------------------------------------------------------------------------


@dataclass
class SaveMorphHead:
    """A save's MorphHead, with object references still as paths."""

    hair_mesh: str
    accessory_meshes: List[str]
    morph_features: List[Tuple[str, float]]
    offset_bones: List[Tuple[str, Tuple[float, float, float]]]
    lod_vertices: List[np.ndarray]
    scalars: List[Tuple[str, float]]
    vectors: List[Tuple[str, Tuple[float, float, float, float]]]
    textures: List[Tuple[str, str]]
    offset: int  # where the struct starts in the file


class _Reader:
    __slots__ = ("data", "pos", "end")

    def __init__(self, data: bytes, pos: int, end: Optional[int] = None) -> None:
        self.data = data
        self.pos = pos
        self.end = len(data) if end is None else end

    def i32(self) -> int:
        if self.pos + 4 > self.end:
            raise ValueError("eof")
        (v,) = struct.unpack_from("<i", self.data, self.pos)
        self.pos += 4
        return v

    def floats(self, n: int) -> Tuple[float, ...]:
        if self.pos + 4 * n > self.end:
            raise ValueError("eof")
        v = struct.unpack_from(f"<{n}f", self.data, self.pos)
        self.pos += 4 * n
        if not all(abs(x) < 1e6 for x in v):  # also rejects NaN
            raise ValueError("float out of range")
        return v

    def string(self) -> str:
        n = self.i32()
        if n == 0:
            return ""
        if 0 < n <= 1024:
            raw = self.data[self.pos:self.pos + n]
            if len(raw) != n or raw[-1] != 0 or any(b < 32 for b in raw[:-1]):
                raise ValueError("not a string")
            self.pos += n
            return raw[:-1].decode("latin-1")
        if -1024 <= n < 0:
            size = -2 * n
            raw = self.data[self.pos:self.pos + size]
            if len(raw) != size or raw[-2:] != b"\0\0":
                raise ValueError("not a string")
            self.pos += size
            text = raw[:-2].decode("utf-16-le")
            if any(ord(c) < 32 for c in text):
                raise ValueError("not a string")
            return text
        raise ValueError("not a string")

    def count(self, limit: int) -> int:
        n = self.i32()
        if not 0 <= n <= limit:
            raise ValueError("bad count")
        return n


def _vertex_runs(data: bytes, min_vertices: int = 200, max_vertices: int = 60000) -> Iterable[Tuple[int, List[int]]]:
    """Offsets where four FVector arrays follow each other with falling counts (Lod0..Lod3)."""
    size = len(data)
    unpack = struct.unpack_from
    for p in range(0, size - 16):
        (n0,) = unpack("<i", data, p)
        if not min_vertices <= n0 <= max_vertices:
            continue
        counts = [n0]
        o = p + 4 + 12 * n0
        ok = True
        for _ in range(3):
            if o + 4 > size:
                ok = False
                break
            (n,) = unpack("<i", data, o)
            if not 0 <= n <= counts[-1]:
                ok = False
                break
            counts.append(n)
            o += 4 + 12 * n
        if ok and o <= size:
            yield p, counts


def _read_head_tail(r: _Reader) -> Tuple[List[np.ndarray], list, list, list]:
    lods = []
    for _ in range(4):
        n = r.count(60000)
        start = r.pos
        r.floats(3 * n)
        lods.append(np.frombuffer(r.data, np.float32, 3 * n, start).reshape(-1, 3).copy())
    scalars = [(r.string(), r.floats(1)[0]) for _ in range(r.count(512))]
    vectors = [(r.string(), tuple(r.floats(4))) for _ in range(r.count(512))]
    textures = [(r.string(), r.string()) for _ in range(r.count(512))]
    return lods, scalars, vectors, textures


def _read_head_front(r: _Reader) -> Tuple[str, list, list, list]:
    hair = r.string()
    accessories = [r.string() for _ in range(r.count(64))]
    features = [(r.string(), r.floats(1)[0]) for _ in range(r.count(512))]
    bones = [(r.string(), tuple(r.floats(3))) for _ in range(r.count(512))]
    return hair, accessories, features, bones


def read_save_morph_head(data: bytes) -> Optional[SaveMorphHead]:
    """Find the player's MorphHead in a Mass Effect 3 (or Legendary Edition) save, or None.

    The fields ahead of the player record vary in size with the save's contents, so the struct is
    found from its vertex arrays: four FVector arrays with falling counts, then the parameter
    lists must parse, and so must the hair, accessory, feature and bone lists ending exactly
    where the vertices start, after a true HasMorphHead (int32 1)."""
    for p, _counts in _vertex_runs(data):
        try:
            tail = _read_head_tail(_Reader(data, p))
        except (ValueError, struct.error):
            continue
        lods, scalars, vectors, textures = tail
        # Walk back for the front half: it must end exactly at p
        for s in range(p - 8, max(3, p - 65536) - 1, -1):
            if struct.unpack_from("<i", data, s - 4)[0] != 1:
                continue
            r = _Reader(data, s, p)
            try:
                hair, accessories, features, bones = _read_head_front(r)
            except (ValueError, struct.error):
                continue
            if r.pos != p:
                continue
            return SaveMorphHead(hair, accessories, features, bones, lods, scalars, vectors, textures, s)
    return None


def resolve_path(resolver: AssetResolver, path: str, class_name: str) -> Optional[Ref]:
    """An object named by its full path (`Package.Group.Name`), as saves store references."""
    if not path or path.lower() == "none":
        return None
    parts = path.split(".")
    root, sub = parts[0], ".".join(parts[1:])
    for pkg_name in (root, *resolver.game.shared_packages):
        pkg = resolver.get_package(pkg_name)
        if pkg is None:
            continue
        exp = pkg.find_export_by_path(path) or (pkg.find_export_by_path(sub) if sub else None)
        if exp is not None and (not class_name or exp.class_name == class_name):
            return pkg, exp
    return None


def morph_face_from_save(
    head: SaveMorphHead,
    resolver: AssetResolver,
    base_heads: Sequence[Tuple[str, Ref, int]],
    source: str,
) -> Tuple[Optional[str], MorphFace]:
    """A MorphFace for a save's head. `base_heads`: (kind, head mesh, LOD 0 vertex count) to pick
    from; returns the kind whose head fits LOD 0 (None when none does) and the face."""
    n = len(head.lod_vertices[0]) if head.lod_vertices else -1
    kind, base = next(((k, ref) for k, ref, count in base_heads if count == n), (None, None))
    over = ParameterOverrides(key=f"save:{source}", label=source.rsplit(".", 1)[0])
    for name, path in head.textures:
        ref = resolve_path(resolver, path, "Texture2D")
        if ref is not None:
            over.textures[name] = ref
        else:
            note_issue(resolver, "save morph head", f"{source}: texture {name}", FileNotFoundError(path))
    over.vectors.update((name, val) for name, val in head.vectors)
    over.scalars.update((name, val) for name, val in head.scalars)
    hair = resolve_path(resolver, head.hair_mesh, "SkeletalMesh")
    if hair is None and head.hair_mesh and head.hair_mesh.lower() != "none":
        note_issue(resolver, "save morph head", f"{source}: hair", FileNotFoundError(head.hair_mesh))
    face = MorphFace(
        name=source,
        base_head=base,
        hair_mesh=hair,
        lod_vertices=[v for v in head.lod_vertices if len(v)],
        bone_positions={name.lower(): pos for name, pos in head.offset_bones},
        overrides=over or None,
        source=source,
    )
    return kind, face
