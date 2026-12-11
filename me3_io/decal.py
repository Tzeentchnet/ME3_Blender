"""DecalComponent: a projected decal and the receiver geometry the cook stored for it.

A static decal (DecalActor) is cooked with its *static receivers*: for each surface it
touches, the triangles of that surface inside the decal's box, as a vertex and index list
in the receiving component's local space, with the decal's own light-map. The layout
follows LegendaryExplorer's `DecalComponent` binary converter
(LegendaryExplorerCore/Unreal/BinaryConverters/DecalComponent.cs):

    StaticReceivers: TArray of
        Component        int32 (the receiving PrimitiveComponent)
        Vertices         bulk array (element size, count): 28 bytes in the third game and
                         the Legendary Edition, 52 in the original first two games
        Indices          bulk array of uint16
        NumTriangles     uint32
        LightMap         as a StaticMeshComponent's (lightmap.parse_light_map)
        28-byte layout only: ShadowMap1D (TArray of int32), Data int32, InstanceIndex int32

    Vertex: Position (3 floats), TangentX, TangentZ (packed normals); the 52-byte layout
    then stores ProjectedUVs (2 floats); both store LightMapCoordinate (2 floats); the
    52-byte layout ends with NormalTransform1 and 2 (2 floats each). LegendaryExplorer
    picks the layout by `Game >= ME3`, which every Legendary game passes; a survey of 150
    level packages per game found only 28-byte vertices in all three.

The decal's texture coordinates follow UE3's decal vertex factory, as LegendaryExplorer's
level editor computes them (Tools/LevelEditor/Scene3D/Geometry/DecalProjection.cs):

    UV = 0.5 + (OffsetX, OffsetY) - ((P - HitLocation) . HitTangent * TileX / Width,
                                     (P - HitLocation) . HitBinormal * TileY / Height)

for a world-space position P. The game's decal shaders (LE1 and LE3 base passes on
FLocalDecalVertexFactory, read from RefShaderCache-PC-D3D-SM5) compute exactly this in the
vertex shader, with the depth (HitLocation - P) . HitNormal, and the pixel shader discards
every pixel whose UV leaves the 0-1 square (u * (1 - u) < 0) or whose depth passes FarPlane.
decal_geometry clips the receivers' triangles to that region, so the import shows what the
game draws without changing the decal's material. (The cooked triangles already lie inside
the projector's box; the clip matters for the few receivers moved since the cook and for
decals whose Tile / Offset move the 0-1 square.)

The vertex shader also passes an angle fade, saturate((N . HitNormal - a) / (b - a)) for the
cosines of BlendRange (DecalProjection.blend_interval). Translucent and modulate decal
materials apply it, opaque and masked ones don't. No sampled decal sets BlendRange, and at its
default (89.5, 180 degrees) the fade is 1 on every surface facing the projector, which is all
the cook stores, so the import leaves it out.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .binary_reader import BinaryReader
from .game import GameProfile
from .lightmap import LightMap, LMT_NONE, parse_light_map
from .properties import PropertyCollection

Vec3 = Tuple[float, float, float]

_MAX_COUNT = 1 << 20


@dataclass(slots=True)
class StaticReceiver:
    """One surface's share of a decal: triangles in the receiving component's local space."""

    component: int  # uindex of the receiving PrimitiveComponent (in the decal's package)
    positions: np.ndarray  # float32 (N, 3)
    normals: np.ndarray  # float32 (N, 3), unpacked TangentZ
    indices: np.ndarray  # uint16 (3 * T,)
    light_map_uvs: np.ndarray  # float32 (N, 2)
    # Stored by the 52-byte layout only (the others compute them in the vertex shader)
    projected_uvs: Optional[np.ndarray] = None
    light_map: Optional[LightMap] = None
    instance_index: int = -1  # third game: the instance of an instanced receiver


@dataclass(slots=True)
class DecalProjection:
    """The projector's world-space frame and its texture mapping (all in game units)."""

    location: Vec3
    tangent: Vec3
    binormal: Vec3
    normal: Vec3
    width: float = 200.0
    height: float = 200.0
    tile: Tuple[float, float] = (1.0, 1.0)
    offset: Tuple[float, float] = (0.0, 0.0)
    near_plane: float = 0.0
    far_plane: float = 300.0
    blend_range: Tuple[float, float] = (89.5, 180.0)
    sort_order: int = 0

    def uv(self, world: np.ndarray) -> np.ndarray:
        """The decal's texture coordinates at world-space points (N, 3), as (N, 2)."""
        d = np.asarray(world, dtype=np.float64) - np.asarray(self.location)
        u = d @ np.asarray(self.tangent) * (self.tile[0] / self.width)
        v = d @ np.asarray(self.binormal) * (self.tile[1] / self.height)
        return np.stack((0.5 + self.offset[0] - u, 0.5 + self.offset[1] - v), axis=1).astype(np.float32)

    def blend_interval(self) -> Tuple[float, float]:
        """BlendRange as cosines (min, max), as UE3's decal state computes DecalBlendInterval."""
        c0 = math.cos(math.radians(self.blend_range[0]))
        c1 = math.cos(math.radians(self.blend_range[1]))
        lo, hi = min(c0, c1), max(c0, c1)
        if hi - lo < 1e-4:
            lo -= 1e-3
        return max(-1.0, min(1.0, lo)), max(-1.0, min(1.0, hi))

    def fade(self, normals: np.ndarray) -> np.ndarray:
        """The angle fade per world-space normal (N, 3): 1 inside BlendRange's start, 0 past its end."""
        lo, hi = self.blend_interval()
        c = np.asarray(normals, dtype=np.float64) @ np.asarray(self.normal)
        return np.clip((c - lo) / (hi - lo), 0.0, 1.0).astype(np.float32)


@dataclass(slots=True)
class DecalGeometry:
    """One receiver's share of a decal, clipped, in UE3 world space."""

    positions: np.ndarray  # float32 (N, 3), pushed `bias` units along the normals
    normals: np.ndarray  # float32 (N, 3), unit
    uvs: np.ndarray  # float32 (N, 2), the decal's texture coordinates (game convention)
    light_map_uvs: np.ndarray  # float32 (N, 2)
    triangles: np.ndarray  # int32 (T, 3), UE3 winding
    extra: List[np.ndarray] = field(default_factory=list)  # per-vertex arrays, clipped alike
    clipped: int = 0  # triangles cut by the clip region
    dropped: int = 0  # triangles wholly outside it


_CLIP_EPS = 1e-4


def _clip_values(proj: DecalProjection, world: np.ndarray) -> np.ndarray:
    """(N, 5) signed distances to the shader's discard region: u, 1 - u, v, 1 - v, far - depth."""
    uv = proj.uv(world).astype(np.float64)
    depth = (np.asarray(proj.location) - world) @ np.asarray(proj.normal)
    return np.stack((uv[:, 0], 1.0 - uv[:, 0], uv[:, 1], 1.0 - uv[:, 1], proj.far_plane - depth), axis=1)


def decal_geometry(
    proj: DecalProjection,
    receiver: StaticReceiver,
    local_to_world: Sequence[float],
    extra: Sequence[np.ndarray] = (),
    bias: float = 0.1,
) -> Optional[DecalGeometry]:
    """A receiver's triangles in world space (its component's `local_to_world`, UE3 row-major),
    clipped to what the decal shader draws. `extra` arrays (one row per receiver vertex, such as
    light-map coefficients) are interpolated like the vertices. None when nothing is left."""
    n = len(receiver.positions)
    if n == 0 or len(receiver.indices) < 3:
        return None
    m = np.asarray(local_to_world, dtype=np.float64).reshape(4, 4)
    world = receiver.positions.astype(np.float64) @ m[:3, :3] + m[3, :3]
    m3 = m[:3, :3]
    det = float(np.linalg.det(m3))
    if not math.isfinite(det) or abs(det) < 1e-12:
        return None
    normals = receiver.normals.astype(np.float64) @ np.linalg.inv(m3).T
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    tris = receiver.indices[: len(receiver.indices) // 3 * 3].astype(np.int64).reshape(-1, 3)
    if tris.size and int(tris.max()) >= n:
        tris = tris[(tris < n).all(axis=1)]
    if det < 0:  # a mirrored receiver: keep the faces' winding (as LegendaryExplorer does)
        tris = tris[:, [0, 2, 1]]
    lm = receiver.light_map_uvs.astype(np.float64)
    ext = [np.asarray(a, dtype=np.float64).reshape(n, -1) for a in extra]

    d = _clip_values(proj, world)
    inside_v = (d >= -_CLIP_EPS).all(axis=1)
    tri_in = inside_v[tris].all(axis=1)
    # Outside one plane with all three corners: gone
    tri_out = (d[tris] < -_CLIP_EPS).all(axis=1).any(axis=1)
    keep = tris[tri_in]
    todo = tris[~tri_in & ~tri_out]

    pos_l, nor_l, lm_l, ext_l = [world], [normals], [lm], [[a] for a in ext]
    new_tris = [keep]
    base = n
    for tri in todo:
        # Sutherland-Hodgman on the five planes; a vertex is (position, normal, lm, extras, d)
        poly = [(world[i], normals[i], lm[i], [a[i] for a in ext], d[i]) for i in tri]
        for plane in range(5):
            if not poly:
                break
            out = []
            for k in range(len(poly)):
                a, b = poly[k], poly[(k + 1) % len(poly)]
                da, db = a[4][plane], b[4][plane]
                if da >= -_CLIP_EPS:
                    out.append(a)
                if (da >= -_CLIP_EPS) != (db >= -_CLIP_EPS):
                    t = da / (da - db)
                    out.append(tuple(
                        [x + (y - x) * t for x, y in zip(a[3], b[3])] if j == 3 else a[j] + (b[j] - a[j]) * t
                        for j in range(5)
                    ))
            poly = out
        if len(poly) < 3:
            continue
        pos_l.append(np.array([v[0] for v in poly]))
        nor_l.append(np.array([v[1] for v in poly]))
        lm_l.append(np.array([v[2] for v in poly]))
        for j in range(len(ext)):
            ext_l[j].append(np.array([v[3][j] for v in poly]))
        new_tris.append(np.array([(base, base + k, base + k + 1) for k in range(1, len(poly) - 1)]))
        base += len(poly)

    tris_all = np.concatenate([t.reshape(-1, 3) for t in new_tris]) if new_tris else np.zeros((0, 3), np.int64)
    if not len(tris_all):
        return None
    world = np.concatenate(pos_l)
    normals = np.concatenate(nor_l)
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    # Keep only the vertices the triangles use
    used = np.unique(tris_all)
    remap = np.full(len(world), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    world, normals = world[used], normals[used]
    return DecalGeometry(
        positions=(world + normals * bias).astype(np.float32),
        normals=normals.astype(np.float32),
        uvs=proj.uv(world),
        light_map_uvs=np.concatenate(lm_l)[used].astype(np.float32),
        triangles=remap[tris_all].astype(np.int32),
        extra=[np.concatenate(parts)[used].astype(np.float32) for parts in ext_l],
        clipped=len(todo),
        dropped=int(tri_out.sum()),
    )


def _unpack_normals(raw: np.ndarray) -> np.ndarray:
    """UE3 FPackedNormal bytes (N, 4) -> float32 (N, 3) in [-1, 1]."""
    return (raw[:, :3].astype(np.float32) / 127.5 - 1.0)


def _count(r: BinaryReader, what: str) -> int:
    n = r.read_i32()
    if n < 0 or n > _MAX_COUNT:
        raise ValueError(f"implausible {what} count {n}")
    return n


def _bulk(r: BinaryReader, element: int, what: str) -> bytes:
    size = r.read_i32()
    count = _count(r, what)
    if count and size != element:
        raise ValueError(f"{what} element size {size}, expected {element}")
    return r.read_bytes(size * count) if count else b""


def parse_static_receivers(r: BinaryReader, game: GameProfile) -> List[StaticReceiver]:
    """The DecalComponent's binary after its tagged properties."""
    if r.remaining() < 4:
        return []
    third = game.legendary or game.number >= 3
    stride = 28 if third else 52
    vdtype = np.dtype([
        ("pos", "<f4", 3), ("tx", "u1", 4), ("tz", "u1", 4),
        *(() if third else (("proj", "<f4", 2),)),
        ("lm", "<f4", 2),
        *(() if third else (("nt", "<f4", 4),)),
    ])
    assert vdtype.itemsize == stride
    out: List[StaticReceiver] = []
    for _ in range(_count(r, "static receiver")):
        component = r.read_i32()
        verts = np.frombuffer(_bulk(r, stride, "decal vertex"), dtype=vdtype)
        idx = np.frombuffer(_bulk(r, 2, "decal index"), dtype="<u2")
        r.read_u32()  # NumTriangles (len(indices) // 3)
        lm = parse_light_map(r)
        inst = -1
        if third:
            r.skip(_count(r, "shadow map") * 4)
            r.read_i32()  # Data
            inst = r.read_i32()
        out.append(StaticReceiver(
            component=component,
            positions=np.ascontiguousarray(verts["pos"], dtype=np.float32),
            normals=_unpack_normals(np.ascontiguousarray(verts["tz"])),
            indices=np.array(idx, dtype=np.uint16),
            light_map_uvs=np.ascontiguousarray(verts["lm"], dtype=np.float32),
            projected_uvs=None if third else np.ascontiguousarray(verts["proj"], dtype=np.float32),
            light_map=lm if lm.kind != LMT_NONE else None,
            instance_index=inst,
        ))
    return out


def _f(props: PropertyCollection, name: str, default: float) -> float:
    v = props.get(name)
    return float(v) if isinstance(v, (int, float)) else default


def _v3(props: PropertyCollection, name: str) -> Optional[Vec3]:
    v = props.get(name)
    if isinstance(v, tuple) and len(v) == 3 and all(isinstance(x, (int, float)) and math.isfinite(x) for x in v):
        return (float(v[0]), float(v[1]), float(v[2]))
    return None


def decal_projection(props: PropertyCollection) -> Optional[DecalProjection]:
    """The cooked projector frame of a DecalComponent's properties (HitLocation, HitTangent, ...),
    with Width / Height / Tile / Offset; None when the frame is missing or degenerate."""
    loc, tan, bi, nor = (_v3(props, n) for n in ("HitLocation", "HitTangent", "HitBinormal", "HitNormal"))
    if loc is None or tan is None or bi is None or nor is None:
        return None
    if min(sum(c * c for c in v) for v in (tan, bi, nor)) < 0.5:
        return None
    width, height = _f(props, "Width", 200.0), _f(props, "Height", 200.0)
    if not (width > 0 and height > 0 and math.isfinite(width) and math.isfinite(height)):
        return None
    blend = props.get("BlendRange")
    if not (isinstance(blend, tuple) and len(blend) == 2):
        blend = (89.5, 180.0)
    sort = props.get("SortOrder")
    return DecalProjection(
        location=loc, tangent=tan, binormal=bi, normal=nor,
        width=width, height=height,
        tile=(_f(props, "TileX", 1.0), _f(props, "TileY", 1.0)),
        offset=(_f(props, "OffsetX", 0.0), _f(props, "OffsetY", 0.0)),
        near_plane=_f(props, "NearPlane", 0.0), far_plane=_f(props, "FarPlane", 300.0),
        blend_range=(float(blend[0]), float(blend[1])),
        sort_order=int(sort) if isinstance(sort, int) else 0,
    )
