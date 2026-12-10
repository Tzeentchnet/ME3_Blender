"""StaticMeshComponent LOD data: baked light-maps and override vertex colours.

ME3 has seven light-map types. 0-2 are stock UE3; 3-6 are BioWare's. The layouts and
decoding below follow the observations in LegendaryExplorer's light-map codec notes,
and the layouts are checked against every StaticMeshComponent of 40 ME3 levels (each
parse ends exactly at the end of its export).

    0  none
    1  vertex, directional: per-vertex (NormalizedAverageColor, DirectionalMaxComponent)
    2  texture, directional: the same two coefficients in two atlas textures
    3  vertex, "vector": per-vertex colour + tangent-space dominant light direction
    4  texture, "vector": colour atlas + world-space light direction atlas
    5  vertex, simple: per-vertex colour
    6  texture, simple: colour atlas

Texture coefficients are decoded as `texel * scale + bias` (bias is 0 for type 2). Colour
atlases are sRGB textures; type 4's direction atlas is linear. Vertex samples are bytes
decoded with a 2.2 power curve.

The maths here follows the game's base-pass shaders for each light-map policy, read from
RefShaderCache-PC-D3D-SM3.upk (docs/file-formats.md 3.6). Irradiance per type, for the
normal-mapped normal n:
    1, 2  colour * sum_i M_i * max(1e-6, saturate(n . B_i)^2)   (tangent space, HL2 basis)
    3     colour * saturate(n . normalize(L))                    (tangent space)
    4     colour * saturate(n . L), L not normalised              (world space)
    5, 6  max(|colour|, 1e-6)
The shaders also add a specular term with the same light-map colour and direction; the
import leaves it out, as it depends on each master material's specular maths.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np

from .binary_reader import BULKDATA_STORE_IN_SEPARATE_FILE, BULKDATA_UNUSED, BinaryReader

LMT_NONE = 0
LMT_1D = 1
LMT_2D = 2
LMT_VECTOR_VERTEX = 3
LMT_VECTOR_TEXTURE = 4
LMT_SIMPLE_VERTEX = 5
LMT_SIMPLE_TEXTURE = 6

VERTEX_TYPES = (LMT_1D, LMT_VECTOR_VERTEX, LMT_SIMPLE_VERTEX)
TEXTURE_TYPES = (LMT_2D, LMT_VECTOR_TEXTURE, LMT_SIMPLE_TEXTURE)

# How many of a texture light-map's three texture slots the shaders sample. Type 2's third
# slot is UE3's simple light-map, unused by the directional shaders; type 4's third is empty.
TEXTURES_USED = {LMT_2D: 2, LMT_VECTOR_TEXTURE: 2, LMT_SIMPLE_TEXTURE: 1}

Vec3 = Tuple[float, float, float]
_ONE: Vec3 = (1.0, 1.0, 1.0)
_ZERO: Vec3 = (0.0, 0.0, 0.0)

_MAX_COUNT = 1 << 16  # sanity bound on array counts


@dataclass(slots=True)
class LightMap:
    kind: int
    light_guids: Tuple[bytes, ...] = ()
    # Texture types: package uindex of each texture slot (0 = none), with its decode
    # scale and bias. Vertex types: the per-coefficient scale (biases stay 0).
    textures: Tuple[int, ...] = ()
    scales: Tuple[Vec3, ...] = ()
    biases: Tuple[Vec3, ...] = ()
    coordinate_scale: Tuple[float, float] = (1.0, 1.0)
    coordinate_bias: Tuple[float, float] = (0.0, 0.0)
    # Vertex types: raw samples, (num_vertices, bytes per sample) uint8. None when the
    # samples are not stored in the package.
    samples: Optional[np.ndarray] = None

    @property
    def is_texture(self) -> bool:
        return self.kind in TEXTURE_TYPES

    @property
    def is_vertex(self) -> bool:
        return self.kind in VERTEX_TYPES

    def used_textures(self) -> Tuple[int, ...]:
        """The texture uindices the shader samples, in role order (colour first)."""
        return self.textures[: TEXTURES_USED.get(self.kind, 0)]


@dataclass(slots=True)
class SmcLodData:
    """What a StaticMeshComponent stores for its LOD 0 after its tagged properties."""

    light_map: Optional[LightMap] = None
    override_vertex_colors: Optional[np.ndarray] = None  # float32 (N, 4) RGBA


def _count(r: BinaryReader, what: str) -> int:
    n = r.read_i32()
    if n < 0 or n > _MAX_COUNT:
        raise ValueError(f"implausible {what} count {n}")
    return n


def _bulk_samples(r: BinaryReader) -> Optional[np.ndarray]:
    """An FBulkData of fixed-size samples, as (count, element size) uint8."""
    flags, count, size, _offset = r.unpack("<4i")
    if flags & (BULKDATA_UNUSED | BULKDATA_STORE_IN_SEPARATE_FILE) or size <= 0:
        return None
    raw = r.read_bytes(size)
    if count <= 0 or size % count:
        return None
    return np.frombuffer(raw, dtype=np.uint8).reshape(count, size // count)


def _vec3(r: BinaryReader) -> Vec3:
    return tuple(float(x) for x in r.unpack("<3f"))  # type: ignore[return-value]


def parse_light_map(r: BinaryReader) -> LightMap:
    kind = r.read_i32()
    if kind == LMT_NONE:
        return LightMap(kind)
    if kind > LMT_SIMPLE_TEXTURE or kind < 0:
        raise ValueError(f"unknown light-map type {kind}")
    guids = tuple(r.read_bytes(16) for _ in range(_count(r, "light GUID")))
    lm = LightMap(kind, light_guids=guids)

    if kind == LMT_2D:
        texs, scales = [], []
        for _ in range(3):
            texs.append(r.read_i32())
            scales.append(_vec3(r))
        lm.textures, lm.scales, lm.biases = tuple(texs), tuple(scales), (_ZERO,) * 3
        lm.coordinate_scale = r.unpack("<2f")
        lm.coordinate_bias = r.unpack("<2f")
    elif kind in (LMT_VECTOR_TEXTURE, LMT_SIMPLE_TEXTURE):
        texs, scales, biases = [], [], []
        for _ in range(3):
            texs.append(r.read_i32())
            f = r.unpack("<8f")  # scale RGB, 1, bias RGB, 1
            scales.append((f[0], f[1], f[2]))
            biases.append((f[4], f[5], f[6]))
        lm.textures, lm.scales, lm.biases = tuple(texs), tuple(scales), tuple(biases)
        lm.coordinate_scale = r.unpack("<2f")
        lm.coordinate_bias = r.unpack("<2f")
    elif kind == LMT_1D:
        r.read_i32()  # owning component
        lm.samples = _bulk_samples(r)
        lm.scales = (_vec3(r), _vec3(r), _vec3(r))
        _bulk_samples(r)  # UE3's simple samples, empty in ME3
    elif kind == LMT_VECTOR_VERTEX:
        r.read_i32()
        lm.samples = _bulk_samples(r)
        lm.scales = (_vec3(r), _vec3(r))
    else:  # LMT_SIMPLE_VERTEX
        r.read_i32()
        lm.samples = _bulk_samples(r)
        lm.scales = (_vec3(r),)
    return lm


def parse_smc_lod_data(r: BinaryReader) -> SmcLodData:
    """Parse LODData[0] (shadow maps, light-map, override vertex colours).

    The reader is positioned just after the component's tagged properties. Returns an
    empty result for components without LOD data; raises on data that does not parse.
    """
    if r.remaining() < 4:
        return SmcLodData()
    if _count(r, "LOD") == 0:
        return SmcLodData()
    r.skip(_count(r, "shadow map") * 4)
    r.skip(_count(r, "shadow vertex buffer") * 4)
    lm = parse_light_map(r)
    out = SmcLodData(light_map=lm if lm.kind != LMT_NONE else None)
    if r.read_u8():
        stride, num_v = r.unpack("<2i")
        if num_v > 0:
            es, ec = r.unpack("<2i")
            raw = r.read_bytes(es * ec)
            if stride == 4 and es == 4 and ec == num_v:
                bgra = np.frombuffer(raw, dtype=np.uint8).reshape(ec, 4).astype(np.float32) / 255.0
                out.override_vertex_colors = np.ascontiguousarray(bgra[:, [2, 1, 0, 3]])
    return out


def _gamma22(b: np.ndarray) -> np.ndarray:
    """Vertex sample bytes -> linear: (b / 255) ^ 2.2, with byte 0 exactly 0."""
    return np.power(b.astype(np.float32) / 255.0, 2.2)


# UE3's HL2 basis for directional light-maps (types 1 and 2), in tangent space. The game's
# shaders weight coefficient i by max(1e-6, saturate(n . B_i) ^ 2).
HL2_BASIS = np.array(
    [
        [0.0, np.sqrt(2.0 / 3.0), 1.0 / np.sqrt(3.0)],
        [-1.0 / np.sqrt(2.0), -1.0 / np.sqrt(6.0), 1.0 / np.sqrt(3.0)],
        [1.0 / np.sqrt(2.0), -1.0 / np.sqrt(6.0), 1.0 / np.sqrt(3.0)],
    ],
    dtype=np.float32,
)
FLAT_NORMAL = np.array([0.0, 0.0, 1.0], dtype=np.float32)


def hl2_weights(n_tangent: np.ndarray) -> np.ndarray:
    """(N, 3) basis weights for unit tangent-space normals (UE3's own tangent space)."""
    d = np.clip(np.asarray(n_tangent, np.float32) @ HL2_BASIS.T, 0.0, 1.0)
    return np.maximum(d * d, 1e-6)


def vertex_coefficients(lm: LightMap) -> Optional[Tuple[np.ndarray, Optional[np.ndarray]]]:
    """A vertex light-map's decoded samples: (colour, second), each (N, 3) float32 or None.

    Decoded as the game's vertex shaders do: max(|v|, 1e-6) ^ 2.2 * scale for colours, and
    v * 2/255 - 1 for type 3's direction (a UBYTE4 stream).
      type 1: colour, and the three HL2 max components. Stock UE3 FColors, bytes B, G, R, A,
              which D3DCOLOR streams read as R, G, B (confirmed by the light colours of
              single-hue light-maps: 329 against 172 components in 173 levels).
      type 3: colour (bytes 0-2) and the dominant light direction, normalised, in UE3's
              tangent space (bytes 4-6; byte 6, z, is >= 127 in every lit sample checked).
              The colour's order makes no visible difference: these colours are near grey.
      type 5: colour (bytes 0-2, as type 3), no second coefficient. 2 components in 173 levels.
    """
    s = lm.samples
    if s is None or not lm.is_vertex or not lm.scales:
        return None
    if lm.kind == LMT_SIMPLE_VERTEX:
        if s.shape[1] < 3:
            return None
        return (_gamma22(s[:, 0:3]) * np.asarray(lm.scales[0], np.float32)).astype(np.float32), None
    if s.shape[1] < 8 or len(lm.scales) < 2:
        return None
    if lm.kind == LMT_1D:
        colour = _gamma22(s[:, [2, 1, 0]]) * np.asarray(lm.scales[0], np.float32)
        max_comp = _gamma22(s[:, [6, 5, 4]]) * np.asarray(lm.scales[1], np.float32)
        return colour.astype(np.float32), max_comp.astype(np.float32)
    colour = _gamma22(s[:, 0:3]) * np.asarray(lm.scales[0], np.float32)
    d = s[:, 4:7].astype(np.float32) / 127.5 - 1.0
    length = np.linalg.norm(d, axis=1, keepdims=True)
    d = np.where(length > 1e-6, d / np.maximum(length, 1e-6), 0.0)
    return colour.astype(np.float32), d.astype(np.float32)


def vertex_irradiance(lm: LightMap, n_tangent: Optional[np.ndarray] = None) -> Optional[np.ndarray]:
    """Per-vertex linear RGB irradiance, (N, 3) float32, as the game's pixel shaders compute it.

    `n_tangent` is the shading normal in UE3's tangent space, (3,) or (N, 3), unit length; by
    default the surface's own normal (0, 0, 1). The Blender materials do the same per pixel
    with the normal map's texel.
      type 1: colour * dot(max components, hl2_weights(n)); 1/3 each for the flat normal.
      type 3: colour * saturate(n . L).
      type 5: colour.
    """
    coeffs = vertex_coefficients(lm)
    if coeffs is None:
        return None
    colour, second = coeffs
    if second is None:
        return colour
    n = FLAT_NORMAL if n_tangent is None else np.asarray(n_tangent, np.float32)
    n = np.broadcast_to(n, second.shape)
    if lm.kind == LMT_1D:
        w = (second * hl2_weights(n)).sum(axis=1, keepdims=True)
    else:
        w = np.clip((second * n).sum(axis=1, keepdims=True), 0.0, 1.0)
    return (colour * w).astype(np.float32)
