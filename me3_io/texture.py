"""Mass Effect Texture2D parser, TFC streamer, and vectorized NumPy decoders."""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np

from .asset_resolver import AssetResolver
from .bc7 import decode_bc7, flip_green_blocks as _flip_green_bc7_blocks
from .binary_reader import (
    BULKDATA_COMPRESSED_LZO,
    BULKDATA_COMPRESSED_OODLE,
    BULKDATA_COMPRESSED_ZLIB,
    BULKDATA_STORE_IN_SEPARATE_FILE,
    BULKDATA_UNUSED,
    decompress_ue3_blocks,
    skip_bulk_data,
)
from .package import ExportEntry, ME3Package
from .properties import parse_export_properties


_NAME_TOKEN_RE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")
_NORMAL_TOKENS = frozenset(("norm", "normal", "normals", "normalmap", "nrm", "nrml"))
_DIFFUSE_TOKENS = frozenset(("diff", "diffuse", "dif", "albedo", "basecolor"))
_DISTORTION_TOKENS = frozenset(("distort", "distortion", "refract", "refraction"))


def name_tokens(name: str) -> List[str]:
    """Split an asset name into lower-case words on '_', digits and CamelCase."""
    return [t.lower() for t in _NAME_TOKEN_RE.findall(name)]


def name_suggests_normal_map(name: str) -> bool:
    """True for names like Wall_Norm, Tech_Norm01, HeadNormal, Rock_N.

    Matches whole words only, so Normandy_Door02_Diff is not a normal map. A diffuse
    word (Diff, Diffuse, Albedo) always wins.
    """
    toks = name_tokens(name)
    if not toks or any(t in _DIFFUSE_TOKENS for t in toks):
        return False
    return any(t in _NORMAL_TOKENS for t in toks) or toks[-1] == "n"


_NORMAL_MAP_FORMATS = ("PF_NormalMap_HQ", "PF_BC5", "PF_ATI2", "PF_V8U8")
_BC5_FORMATS = ("PF_NormalMap_HQ", "PF_BC5", "PF_ATI2")


def is_normal_map_format(pixel_format: str, compression_settings: str = "") -> bool:
    """True when a texture's own format or compression marks it as a normal map.

    That outranks its name: DreamTree01_NormDreamTree01_Diff (Thessia's tree trunks) is a
    PF_V8U8 / TC_NormalmapUncompressed normal map whose name ends in Diff.
    """
    return pixel_format in _NORMAL_MAP_FORMATS or "Normalmap" in compression_settings


def name_suggests_distortion(name: str) -> bool:
    """True for UV-offset textures like distort_06 or Refract_Noise: they warp another
    texture's coordinates and are never a colour themselves."""
    return any(t in _DISTORTION_TOKENS for t in name_tokens(name))


@dataclass(slots=True)
class TextureMip:
    flags: int
    element_count: int
    size_on_disk: int
    offset_in_file: int
    width: int
    height: int
    inline_data: Optional[bytes] = None


@dataclass(slots=True)
class Texture2DData:
    name: str
    full_path: str
    width: int
    height: int
    pixel_format: str
    tfc_name: Optional[str]
    srgb: bool
    is_normal_map: bool
    rgba: Optional[np.ndarray]  # float32 (H, W, 4), bottom-up for Blender
    dds: Optional[bytes] = None  # DDS file bytes of the chosen mip (as_dds=True)


def _decode_rgb565(c: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    r = ((c >> 11) & 0x1F).astype(np.float32) * (255.0 / 31.0)
    g = ((c >> 5) & 0x3F).astype(np.float32) * (255.0 / 63.0)
    b = (c & 0x1F).astype(np.float32) * (255.0 / 31.0)
    return r, g, b


def _decode_bc1_blocks(blocks: np.ndarray, width: int, height: int, has_alpha: bool = True) -> np.ndarray:
    """Vectorized BC1 (DXT1) decoder returning uint8 (H, W, 4).

    has_alpha=False decodes the colour half of a DXT3/DXT5 block, which always uses the
    4-colour palette whatever the endpoint order.
    """
    bw = max(1, (width + 3) // 4)
    bh = max(1, (height + 3) // 4)
    nblk = bw * bh
    b = np.frombuffer(blocks, dtype=np.uint8)[: nblk * 8].reshape(nblk, 8)

    c0 = b[:, 0].astype(np.uint16) | (b[:, 1].astype(np.uint16) << 8)
    c1 = b[:, 2].astype(np.uint16) | (b[:, 3].astype(np.uint16) << 8)
    idx = (
        b[:, 4].astype(np.uint32)
        | (b[:, 5].astype(np.uint32) << 8)
        | (b[:, 6].astype(np.uint32) << 16)
        | (b[:, 7].astype(np.uint32) << 24)
    )

    r0, g0, b0 = _decode_rgb565(c0)
    r1, g1, b1 = _decode_rgb565(c1)

    pal = np.zeros((nblk, 4, 4), dtype=np.float32)
    pal[:, 0, 0], pal[:, 0, 1], pal[:, 0, 2], pal[:, 0, 3] = r0, g0, b0, 255.0
    pal[:, 1, 0], pal[:, 1, 1], pal[:, 1, 2], pal[:, 1, 3] = r1, g1, b1, 255.0

    gt = (c0 > c1) if has_alpha else np.ones(nblk, dtype=bool)
    pal[gt, 2, 0] = (2.0 * r0[gt] + r1[gt]) / 3.0
    pal[gt, 2, 1] = (2.0 * g0[gt] + g1[gt]) / 3.0
    pal[gt, 2, 2] = (2.0 * b0[gt] + b1[gt]) / 3.0
    pal[gt, 2, 3] = 255.0

    pal[gt, 3, 0] = (r0[gt] + 2.0 * r1[gt]) / 3.0
    pal[gt, 3, 1] = (g0[gt] + 2.0 * g1[gt]) / 3.0
    pal[gt, 3, 2] = (b0[gt] + 2.0 * b1[gt]) / 3.0
    pal[gt, 3, 3] = 255.0

    le = ~gt
    pal[le, 2, 0] = 0.5 * (r0[le] + r1[le])
    pal[le, 2, 1] = 0.5 * (g0[le] + g1[le])
    pal[le, 2, 2] = 0.5 * (b0[le] + b1[le])
    pal[le, 2, 3] = 255.0

    pal[le, 3, 0] = 0.0
    pal[le, 3, 1] = 0.0
    pal[le, 3, 2] = 0.0
    pal[le, 3, 3] = 0.0

    shifts = (np.arange(16, dtype=np.uint32) * 2)[None, :]
    codes = ((idx[:, None] >> shifts) & 0x3).astype(np.intp)
    pixels = pal[np.arange(nblk)[:, None], codes]  # (nblk, 16, 4)
    pixels = pixels.reshape(bh, bw, 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(bh * 4, bw * 4, 4)
    return np.clip(pixels[:height, :width] + 0.5, 0, 255).astype(np.uint8)


def _decode_bc4_channel(alpha_blocks: np.ndarray, nblk: int) -> np.ndarray:
    """Decode nblk 8-byte BC4/DXT5-alpha blocks to float32 (nblk, 16) in [0..255]."""
    a0 = alpha_blocks[:, 0].astype(np.float32)
    a1 = alpha_blocks[:, 1].astype(np.float32)

    bits = np.zeros((nblk,), dtype=np.uint64)
    for k in range(6):
        bits |= alpha_blocks[:, 2 + k].astype(np.uint64) << np.uint64(8 * k)

    pal = np.zeros((nblk, 8), dtype=np.float32)
    pal[:, 0] = a0
    pal[:, 1] = a1

    gt = a0 > a1
    for i in range(1, 7):
        pal[gt, i + 1] = ((7 - i) * a0[gt] + i * a1[gt]) / 7.0

    le = ~gt
    for i in range(1, 5):
        pal[le, i + 1] = ((5 - i) * a0[le] + i * a1[le]) / 5.0
    pal[le, 6] = 0.0
    pal[le, 7] = 255.0

    shifts = (np.arange(16, dtype=np.uint64) * 3)[None, :]
    codes = ((bits[:, None] >> shifts) & np.uint64(0x7)).astype(np.intp)
    return pal[np.arange(nblk)[:, None], codes]


def _decode_bc3(raw: bytes, width: int, height: int) -> np.ndarray:
    bw = max(1, (width + 3) // 4)
    bh = max(1, (height + 3) // 4)
    nblk = bw * bh
    b = np.frombuffer(raw, dtype=np.uint8)[: nblk * 16].reshape(nblk, 16)

    alpha = _decode_bc4_channel(b[:, :8], nblk)
    alpha_img = alpha.reshape(bh, bw, 4, 4).transpose(0, 2, 1, 3).reshape(bh * 4, bw * 4)[:height, :width]

    color_blocks = np.ascontiguousarray(b[:, 8:]).tobytes()
    rgba = _decode_bc1_blocks(color_blocks, width, height, has_alpha=False)
    rgba[:, :, 3] = np.clip(alpha_img + 0.5, 0, 255).astype(np.uint8)
    return rgba


def _decode_bc2(raw: bytes, width: int, height: int) -> np.ndarray:
    bw = max(1, (width + 3) // 4)
    bh = max(1, (height + 3) // 4)
    nblk = bw * bh
    b = np.frombuffer(raw, dtype=np.uint8)[: nblk * 16].reshape(nblk, 16)

    a_bits = np.zeros((nblk,), dtype=np.uint64)
    for k in range(8):
        a_bits |= b[:, k].astype(np.uint64) << np.uint64(8 * k)
    shifts = (np.arange(16, dtype=np.uint64) * 4)[None, :]
    a4 = ((a_bits[:, None] >> shifts) & np.uint64(0xF)).astype(np.float32) * (255.0 / 15.0)
    alpha_img = a4.reshape(bh, bw, 4, 4).transpose(0, 2, 1, 3).reshape(bh * 4, bw * 4)[:height, :width]

    color_blocks = np.ascontiguousarray(b[:, 8:]).tobytes()
    rgba = _decode_bc1_blocks(color_blocks, width, height, has_alpha=False)
    rgba[:, :, 3] = np.clip(alpha_img + 0.5, 0, 255).astype(np.uint8)
    return rgba


def _decode_bc5(raw: bytes, width: int, height: int) -> np.ndarray:
    """Decode BC5 / ATI2 / PF_NormalMap_HQ into OpenGL tangent-space RGBA float32."""
    bw = max(1, (width + 3) // 4)
    bh = max(1, (height + 3) // 4)
    nblk = bw * bh
    b = np.frombuffer(raw, dtype=np.uint8)[: nblk * 16].reshape(nblk, 16)

    x_u8 = _decode_bc4_channel(b[:, :8], nblk).reshape(bh, bw, 4, 4).transpose(0, 2, 1, 3).reshape(bh * 4, bw * 4)[:height, :width]
    y_u8 = _decode_bc4_channel(b[:, 8:], nblk).reshape(bh, bw, 4, 4).transpose(0, 2, 1, 3).reshape(bh * 4, bw * 4)[:height, :width]

    nx = (x_u8 / 255.0) * 2.0 - 1.0
    ny = (y_u8 / 255.0) * 2.0 - 1.0
    # Convert DirectX normal Y (down) -> OpenGL/Blender normal Y (up)
    ny_gl = -ny
    nz = np.sqrt(np.maximum(0.0, 1.0 - nx * nx - ny_gl * ny_gl))

    out = np.empty((height, width, 4), dtype=np.float32)
    out[:, :, 0] = nx * 0.5 + 0.5
    out[:, :, 1] = ny_gl * 0.5 + 0.5
    out[:, :, 2] = nz * 0.5 + 0.5
    out[:, :, 3] = 1.0
    return out


def decode_texture_pixels(raw: bytes, width: int, height: int, pixel_format: str, is_normal_map: bool = False) -> Optional[np.ndarray]:
    """Decode raw mip bytes to bottom-up float32 (H, W, 4) in [0, 1]."""
    fmt = pixel_format
    if fmt == "PF_DXT1":
        u8 = _decode_bc1_blocks(raw, width, height, has_alpha=True)
        out = u8.astype(np.float32) / 255.0
    elif fmt == "PF_DXT3":
        u8 = _decode_bc2(raw, width, height)
        out = u8.astype(np.float32) / 255.0
    elif fmt == "PF_DXT5":
        u8 = _decode_bc3(raw, width, height)
        out = u8.astype(np.float32) / 255.0
    elif fmt in _BC5_FORMATS:
        out = _decode_bc5(raw, width, height)
    elif fmt == "PF_BC7":
        out = decode_bc7(raw, width, height).astype(np.float32) / 255.0
    elif fmt == "PF_V8U8":
        arr = np.frombuffer(raw, dtype=np.int8)[: width * height * 2].reshape(height, width, 2).astype(np.float32)
        nx = arr[:, :, 0] / 127.0
        ny_gl = -arr[:, :, 1] / 127.0
        nz = np.sqrt(np.maximum(0.0, 1.0 - nx * nx - ny_gl * ny_gl))
        out = np.empty((height, width, 4), dtype=np.float32)
        out[:, :, 0] = np.clip(nx * 0.5 + 0.5, 0.0, 1.0)
        out[:, :, 1] = np.clip(ny_gl * 0.5 + 0.5, 0.0, 1.0)
        out[:, :, 2] = np.clip(nz * 0.5 + 0.5, 0.0, 1.0)
        out[:, :, 3] = 1.0
    elif fmt == "PF_G8":
        g = np.frombuffer(raw, dtype=np.uint8)[: width * height].reshape(height, width).astype(np.float32) / 255.0
        out = np.empty((height, width, 4), dtype=np.float32)
        out[:, :, 0] = g
        out[:, :, 1] = g
        out[:, :, 2] = g
        out[:, :, 3] = 1.0
    elif fmt in ("PF_A8R8G8B8", "PF_B8G8R8A8"):
        bgra = np.frombuffer(raw, dtype=np.uint8)[: width * height * 4].reshape(height, width, 4).astype(np.float32) / 255.0
        out = bgra[:, :, [2, 1, 0, 3]]
    elif fmt == "PF_R8G8B8":
        rgb = np.frombuffer(raw, dtype=np.uint8)[: width * height * 3].reshape(height, width, 3).astype(np.float32) / 255.0
        out = np.ones((height, width, 4), dtype=np.float32)
        out[:, :, :3] = rgb
    elif fmt == "PF_FloatRGBA":
        out = np.frombuffer(raw, dtype=np.float16)[: width * height * 4].reshape(height, width, 4).astype(np.float32)
    else:
        return None

    # If a DXT1/DXT5 texture is flagged as a normal map (e.g. CompressionSettings=TC_Normalmap), flip green channel DX->GL
    if is_normal_map and fmt in ("PF_DXT1", "PF_DXT3", "PF_DXT5", "PF_BC7", "PF_A8R8G8B8", "PF_B8G8R8A8"):
        out[:, :, 1] = 1.0 - out[:, :, 1]

    # Flip vertically because UE3 is top-down and Blender images are bottom-up
    return np.ascontiguousarray(out[::-1, :, :])


# ---------------------------------------------------------------------------
# DDS container output
#
# Blender reads DDS natively, so handing it the game's own block-compressed mip
# (wrapped in a DDS header and packed into the .blend as-is) avoids decoding in
# Python and PNG-encoding in img.pack(). Blender also decodes packed images
# lazily: nothing is decompressed until the image is actually displayed.
# ---------------------------------------------------------------------------

_DDS_FOURCC = {"PF_DXT1": b"DXT1", "PF_DXT3": b"DXT3", "PF_DXT5": b"DXT5"}
# Formats written with a DX10 header extension: their DXGI_FORMAT (BC5_UNORM, BC7_UNORM)
_DDS_DXGI = {"PF_NormalMap_HQ": 83, "PF_BC5": 83, "PF_ATI2": 83, "PF_BC7": 98}
_DDS_BLOCK_BYTES = {"PF_DXT1": 8, "PF_DXT3": 16, "PF_DXT5": 16, "PF_NormalMap_HQ": 16, "PF_BC5": 16, "PF_ATI2": 16, "PF_BC7": 16}
_DDSD_CAPS, _DDSD_HEIGHT, _DDSD_WIDTH, _DDSD_PITCH = 0x1, 0x2, 0x4, 0x8
_DDSD_PIXELFORMAT, _DDSD_LINEARSIZE = 0x1000, 0x80000
_DDPF_ALPHAPIXELS, _DDPF_FOURCC, _DDPF_RGB = 0x1, 0x4, 0x40
_DDSCAPS_TEXTURE = 0x1000
_D3D10_RESOURCE_DIMENSION_TEXTURE2D = 3


def _dds_header(width: int, height: int, flags: int, pitch_or_linear: int, pixel_format: bytes) -> bytes:
    hdr = (
        struct.pack("<7I", 124, flags, height, width, pitch_or_linear, 0, 1)
        + b"\0" * 44
        + pixel_format
        + struct.pack("<5I", _DDSCAPS_TEXTURE, 0, 0, 0, 0)
    )
    return b"DDS " + hdr


def _flip_green_bc1_color_blocks(colors: np.ndarray, always_four_color: bool) -> None:
    """Invert the green channel of BC1 colour blocks in place (DirectX -> OpenGL normal maps).

    colors is a writable uint8 (N, 8) view: two RGB565 endpoints and 32 bits of 2-bit
    indices. Every palette entry is a linear blend of the endpoints, so inverting G in
    both endpoints inverts it in every texel. In DXT1 the endpoint order selects the
    block mode (c0 > c1: 4 colours, else 3 colours + transparent), and the flip can
    change the order; those blocks get their endpoints swapped and indices remapped
    so they keep their mode. DXT3/DXT5 colour blocks are always 4-colour
    (always_four_color), so their order doesn't matter.
    """
    c0 = colors[:, 0].astype(np.uint16) | (colors[:, 1].astype(np.uint16) << 8)
    c1 = colors[:, 2].astype(np.uint16) | (colors[:, 3].astype(np.uint16) << 8)
    four_color = c0 > c1
    g_mask = np.uint16(0x07E0)
    n0 = (c0 & ~g_mask) | (g_mask - (c0 & g_mask))
    n1 = (c1 & ~g_mask) | (g_mask - (c1 & g_mask))
    if always_four_color:
        swap = np.zeros(len(colors), dtype=bool)
    else:
        # Keep the mode: 4-colour blocks need n0 > n1, 3-colour blocks need n0 <= n1.
        # (The flip is a bijection, so endpoints that differed still differ.)
        swap = np.where(four_color, n0 <= n1, n0 > n1)
    e0 = np.where(swap, n1, n0)
    e1 = np.where(swap, n0, n1)
    colors[:, 0] = (e0 & 0xFF).astype(np.uint8)
    colors[:, 1] = (e0 >> 8).astype(np.uint8)
    colors[:, 2] = (e1 & 0xFF).astype(np.uint8)
    colors[:, 3] = (e1 >> 8).astype(np.uint8)
    if np.any(swap):
        idx = colors[swap, 4:8].copy().view("<u4").ravel()
        # Swapping endpoints maps index 0<->1 (bit pattern xor 1) in both modes, and
        # 2<->3 in 4-colour mode only (3-colour: 2 = midpoint, 3 = transparent).
        lo = idx & 0x55555555
        hi = (idx >> 1) & 0x55555555
        sw4 = four_color[swap]
        flip_lo = np.where(sw4, np.uint32(0x55555555), ~hi & np.uint32(0x55555555))
        idx = (idx & ~np.uint32(0x55555555)) | (lo ^ flip_lo)
        colors[swap, 4:8] = idx.astype("<u4").view(np.uint8).reshape(-1, 4)


# How a BC4 channel block's 3-bit codes map when both endpoints are inverted and swapped:
# with endpoint 0 the larger (eight interpolated values), and otherwise (six, then 0 and 255)
_BC4_FLIP_8 = np.array((1, 0, 7, 6, 5, 4, 3, 2), dtype=np.uint64)
_BC4_FLIP_6 = np.array((1, 0, 5, 4, 3, 2, 7, 6), dtype=np.uint64)


def _flip_bc4_channel_blocks(chan: np.ndarray) -> None:
    """Invert a BC4 channel (one half of a BC5 block) in place. chan: writable uint8 (N, 8).

    The inverted endpoints are swapped so the block keeps its mode (which the endpoint
    order selects), and each texel's code is remapped to the same place on the reversed
    ramp, so every texel becomes 255 minus its old value.
    """
    a0 = chan[:, 0].copy()
    a1 = chan[:, 1].copy()
    eight = a0 > a1
    chan[:, 0] = 255 - a1
    chan[:, 1] = 255 - a0
    bits = np.zeros(len(chan), dtype=np.uint64)
    for k in range(6):
        bits |= chan[:, 2 + k].astype(np.uint64) << np.uint64(8 * k)
    shifts = (np.arange(16, dtype=np.uint64) * np.uint64(3))[None, :]
    codes = ((bits[:, None] >> shifts) & np.uint64(7)).astype(np.intp)
    codes = np.where(eight[:, None], _BC4_FLIP_8[codes], _BC4_FLIP_6[codes])
    bits = (codes << shifts).sum(axis=1, dtype=np.uint64)
    for k in range(6):
        chan[:, 2 + k] = ((bits >> np.uint64(8 * k)) & np.uint64(0xFF)).astype(np.uint8)


def _bc_raw_to_dds(raw: bytes, width: int, height: int, pixel_format: str, flip_green: bool) -> Optional[bytes]:
    """Wrap block-compressed mip data in a DDS file, inverting green in the blocks if asked."""
    bw = max(1, (width + 3) // 4)
    bh = max(1, (height + 3) // 4)
    block = _DDS_BLOCK_BYTES[pixel_format]
    size = bw * bh * block
    if len(raw) < size:
        return None
    data = raw[:size]
    if flip_green:
        blocks = np.frombuffer(data, dtype=np.uint8).reshape(-1, block).copy()
        if pixel_format in _BC5_FORMATS:
            _flip_bc4_channel_blocks(blocks[:, 8:])
        elif pixel_format == "PF_BC7":
            _flip_green_bc7_blocks(blocks)
        else:
            _flip_green_bc1_color_blocks(blocks[:, block - 8:], always_four_color=pixel_format != "PF_DXT1")
        data = blocks.tobytes()
    flags = _DDSD_CAPS | _DDSD_HEIGHT | _DDSD_WIDTH | _DDSD_PIXELFORMAT | _DDSD_LINEARSIZE
    dxgi = _DDS_DXGI.get(pixel_format)
    if dxgi is not None:
        pf = struct.pack("<II4s5I", 32, _DDPF_FOURCC, b"DX10", 0, 0, 0, 0, 0)
        dx10 = struct.pack("<5I", dxgi, _D3D10_RESOURCE_DIMENSION_TEXTURE2D, 0, 1, 0)
        return _dds_header(width, height, flags, size, pf) + dx10 + data
    pf = struct.pack("<II4s5I", 32, _DDPF_FOURCC, _DDS_FOURCC[pixel_format], 0, 0, 0, 0, 0)
    return _dds_header(width, height, flags, size, pf) + data


def rgba_to_dds(rgba_top_down: np.ndarray) -> bytes:
    """Wrap float (H, W, 4) RGBA in [0, 1] (top row first) as an uncompressed 32-bit BGRA DDS."""
    h, w = rgba_top_down.shape[:2]
    bgra = np.clip(rgba_top_down[:, :, [2, 1, 0, 3]] * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    pf = struct.pack("<8I", 32, _DDPF_RGB | _DDPF_ALPHAPIXELS, 0, 32, 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    flags = _DDSD_CAPS | _DDSD_HEIGHT | _DDSD_WIDTH | _DDSD_PIXELFORMAT | _DDSD_PITCH
    return _dds_header(w, h, flags, w * 4, pf) + bgra.tobytes()


def encode_mip_as_dds(raw: bytes, width: int, height: int, pixel_format: str, is_normal_map: bool) -> Optional[bytes]:
    """DDS file bytes for one mip, with the same channel conventions as decode_texture_pixels.

    DXT1/3/5, BC5 and BC7 pass through compressed (normal maps get their green channel
    inverted at block level; BC5 is always a normal map, and Blender rebuilds its blue
    channel when it reads the file). Other formats are decoded and stored as uncompressed BGRA.
    """
    if pixel_format in _DDS_BLOCK_BYTES:
        return _bc_raw_to_dds(
            raw, width, height, pixel_format, flip_green=is_normal_map or pixel_format in _BC5_FORMATS
        )
    decoded = decode_texture_pixels(raw, width, height, pixel_format, is_normal_map=is_normal_map)
    if decoded is None:
        return None
    return rgba_to_dds(decoded[::-1])


def _load_mip_bytes(mip: TextureMip, tfc_name: Optional[str], resolver: Optional[AssetResolver]) -> Optional[bytes]:
    if mip.flags & BULKDATA_UNUSED:
        return None
    raw: Optional[bytes] = None
    if mip.flags & BULKDATA_STORE_IN_SEPARATE_FILE:
        if tfc_name and resolver is not None and mip.size_on_disk > 0:
            raw = resolver.read_tfc_slice(tfc_name, mip.offset_in_file, mip.size_on_disk)
    else:
        raw = mip.inline_data

    if raw is None or len(raw) == 0:
        return None

    if mip.flags & BULKDATA_COMPRESSED_LZO:
        raise NotImplementedError("LZO-compressed texture data (console builds only)")
    if mip.flags & BULKDATA_COMPRESSED_OODLE:
        return decompress_ue3_blocks(raw, oodle=True)
    if mip.flags & BULKDATA_COMPRESSED_ZLIB:
        return decompress_ue3_blocks(raw)
    return raw


def parse_texture2d(
    pkg: ME3Package,
    exp: ExportEntry,
    resolver: Optional[AssetResolver] = None,
    max_size: int = 2048,
    decode: bool = True,
    as_dds: bool = False,
) -> Texture2DData:
    """Parse a Texture2D export and optionally decode the best mip <= max_size.

    With as_dds the chosen mip is returned as DDS file bytes (Texture2DData.dds)
    instead of decoded pixels; see encode_mip_as_dds.
    """
    props, r = parse_export_properties(pkg, exp)

    fmt_prop = props.get("Format")
    pixel_format = str(fmt_prop) if fmt_prop is not None else "PF_Unknown"
    tfc_prop = props.get("TextureFileCacheName")
    tfc_name = str(tfc_prop) if tfc_prop is not None and str(tfc_prop) != "None" else None

    comp_settings = str(props.get("CompressionSettings", ""))
    is_normal = is_normal_map_format(pixel_format, comp_settings) or name_suggests_normal_map(exp.object_name)
    srgb = bool(props.get("SRGB", True)) and not is_normal

    if pkg.game.number != 3:
        # UTexture's SourceArt bulk data: serialized (empty when cooked) by the first two games
        skip_bulk_data(r)
    mip_count = r.read_i32()
    mips: List[TextureMip] = []
    for _ in range(mip_count):
        flags, elem_cnt, size_on_disk, offset_in_file = r.unpack("<iiii")
        inline_data: Optional[bytes] = None
        if not (flags & BULKDATA_UNUSED) and not (flags & BULKDATA_STORE_IN_SEPARATE_FILE) and size_on_disk > 0:
            inline_data = r.read_bytes(size_on_disk)
        sx, sy = r.unpack("<ii")
        mips.append(
            TextureMip(
                flags=flags,
                element_count=elem_cnt,
                size_on_disk=size_on_disk,
                offset_in_file=offset_in_file,
                width=sx,
                height=sy,
                inline_data=inline_data,
            )
        )

    chosen_w = int(props.get("SizeX", 0) or 0)
    chosen_h = int(props.get("SizeY", 0) or 0)
    rgba: Optional[np.ndarray] = None
    dds: Optional[bytes] = None

    if decode and mips:
        # Filter usable mips (prefer <= max_size; fallback to smallest available if all exceed)
        usable = [m for m in mips if not (m.flags & BULKDATA_UNUSED) and m.width > 0 and m.height > 0]
        within = [m for m in usable if max(m.width, m.height) <= max_size] if max_size > 0 else usable
        candidates = within if within else usable[-1:]
        for mip in candidates:
            raw_bytes = _load_mip_bytes(mip, tfc_name, resolver)
            if raw_bytes is None:
                continue
            if as_dds:
                dds = encode_mip_as_dds(raw_bytes, mip.width, mip.height, pixel_format, is_normal_map=is_normal)
                ok = dds is not None
            else:
                rgba = decode_texture_pixels(raw_bytes, mip.width, mip.height, pixel_format, is_normal_map=is_normal)
                ok = rgba is not None
            if ok:
                chosen_w = mip.width
                chosen_h = mip.height
                break

    return Texture2DData(
        name=exp.object_name,
        full_path=pkg.get_full_object_path(exp.uindex),
        width=chosen_w,
        height=chosen_h,
        pixel_format=pixel_format,
        tfc_name=tfc_name,
        srgb=srgb,
        is_normal_map=is_normal,
        rgba=rgba,
        dds=dds,
    )


# TextureCube face properties, in D3D face order (+X, -X, +Y, -Y, +Z, -Z)
CUBE_FACE_PROPS = ("FacePosX", "FaceNegX", "FacePosY", "FaceNegY", "FacePosZ", "FaceNegZ")


def cube_to_equirect(faces: List[np.ndarray], width: int = 512) -> np.ndarray:
    """Resample a UE3 cube map into an equirectangular image for Blender's Environment Texture.

    faces: the six faces in CUBE_FACE_PROPS order, each (h, w, C) with row 0 at the top.
    Returns (width // 2, width, C) with row 0 at the bottom (Blender's pixel order), laid out
    the way Blender maps a Blender-space direction onto an equirectangular image. Shaders
    sample the cube with UE world directions, which are Blender's with Y negated; the face
    and its (s, t) follow Direct3D's cube addressing.
    """
    height = width // 2
    u = (np.arange(width) + 0.5) / width
    v = (np.arange(height) + 0.5) / height
    uu, vv = np.meshgrid(u, v)
    theta = (0.5 - uu) * 2.0 * np.pi
    elev = (vv - 0.5) * np.pi
    rx = np.cos(elev) * np.cos(theta)
    ry = -np.cos(elev) * np.sin(theta)  # Blender Y -> UE Y
    rz = np.sin(elev)
    ax, ay, az = np.abs(rx), np.abs(ry), np.abs(rz)
    face = np.where(
        (ax >= ay) & (ax >= az),
        np.where(rx > 0, 0, 1),
        np.where(ay >= az, np.where(ry > 0, 2, 3), np.where(rz > 0, 4, 5)),
    )
    major = np.choose(face, [ax, ax, ay, ay, az, az])
    sc = np.choose(face, [-rz, rz, rx, rx, rx, -rx])
    tc = np.choose(face, [-ry, -ry, rz, -rz, -ry, -ry])
    s = (sc / major + 1.0) * 0.5
    t = (tc / major + 1.0) * 0.5
    out = np.zeros((height, width, faces[0].shape[2]), dtype=np.float32)
    for i, img in enumerate(faces):
        m = face == i
        h, w = img.shape[:2]
        out[m] = img[np.clip((t[m] * h).astype(int), 0, h - 1), np.clip((s[m] * w).astype(int), 0, w - 1)]
    return out
