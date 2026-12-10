"""Block decoders, the DDS green flip and DDS headers, with synthetic blocks."""

import struct

import numpy as np
import pytest

from me3_io.texture import (
    cube_to_equirect,
    is_normal_map_format,
    _bc_raw_to_dds,
    decode_texture_pixels,
    encode_mip_as_dds,
    rgba_to_dds,
)


def rgb565(r, g, b):
    return (r << 11) | (g << 5) | b


def bc1_block(c0, c1, indices):
    """indices: 16 values 0-3, row-major."""
    bits = 0
    for i, v in enumerate(indices):
        bits |= v << (2 * i)
    return struct.pack("<HHI", c0, c1, bits)


def top_down(arr):
    """decode_texture_pixels returns bottom-up rows; flip back for readable assertions."""
    return arr[::-1]


def test_bc1_four_colour_palette():
    c0, c1 = rgb565(31, 0, 0), rgb565(0, 0, 31)  # red > blue: 4-colour mode
    px = top_down(decode_texture_pixels(bc1_block(c0, c1, [0, 1, 2, 3] * 4), 4, 4, "PF_DXT1"))
    row = (px[0] * 255).round().astype(int)
    assert row[0].tolist() == [255, 0, 0, 255]
    assert row[1].tolist() == [0, 0, 255, 255]
    assert row[2].tolist() == [170, 0, 85, 255]  # 2/3 c0 + 1/3 c1
    assert row[3].tolist() == [85, 0, 170, 255]


def test_bc1_three_colour_mode_has_transparent_texel():
    c0, c1 = rgb565(0, 0, 31), rgb565(31, 0, 0)  # c0 <= c1: 3 colours + transparent
    px = top_down(decode_texture_pixels(bc1_block(c0, c1, [2, 3] * 8), 4, 4, "PF_DXT1"))
    assert (px[0, 0] * 255).round().astype(int).tolist() == [128, 0, 128, 255]
    assert px[0, 1].tolist() == [0.0, 0.0, 0.0, 0.0]


def test_rows_are_flipped_for_blender():
    # Two blocks stacked vertically (4x8): top block red, bottom block blue
    red = bc1_block(rgb565(31, 0, 0), 0, [0] * 16)
    blue = bc1_block(rgb565(0, 0, 31), 0, [0] * 16)
    px = decode_texture_pixels(red + blue, 4, 8, "PF_DXT1")
    assert px[0, 0, 2] == 1.0 and px[-1, 0, 0] == 1.0  # Blender row 0 is the bottom (blue)


def test_bc3_alpha_block():
    # 8-value alpha palette: a0=255 > a1=0, index k picks a0 + (a1-a0)*k/7 for k in 2..7
    codes = [0, 1, 2, 7] * 4
    bits = 0
    for i, v in enumerate(codes):
        bits |= v << (3 * i)
    alpha = bytes([255, 0]) + bits.to_bytes(6, "little")
    color = bc1_block(rgb565(31, 63, 31), rgb565(0, 0, 0), [0] * 16)
    px = top_down(decode_texture_pixels(alpha + color, 4, 4, "PF_DXT5"))
    a = (px[0, :, 3] * 255).round().astype(int).tolist()
    assert a == [255, 0, round(255 * 6 / 7), round(255 * 1 / 7)]
    assert px[0, 0, :3].tolist() == [1.0, 1.0, 1.0]


def test_bc5_rebuilds_z_and_flips_green():
    # X block constant 255 (x = +1), Y block constant 128 (y ~ 0): normal points +X
    x = bytes([255, 255]) + b"\0" * 6
    y = bytes([128, 128]) + b"\0" * 6
    px = decode_texture_pixels(x + y, 4, 4, "PF_NormalMap_HQ")
    assert np.allclose(px[..., 0], 1.0) and np.allclose(px[..., 2], 0.5, atol=0.05)
    # Y = 0 in DirectX (pointing down) becomes up in OpenGL
    y0 = bytes([0, 0]) + b"\0" * 6
    x0 = bytes([128, 128]) + b"\0" * 6
    px = decode_texture_pixels(x0 + y0, 4, 4, "PF_BC5")
    assert np.allclose(px[..., 1], 1.0)


def test_v8u8_and_bgra():
    v8u8 = struct.pack("<2b", 127, -127) * 16
    px = decode_texture_pixels(v8u8, 4, 4, "PF_V8U8")
    assert np.allclose(px[0, 0, :2], [1.0, 1.0])  # +X, and DX -Y -> GL +Y
    bgra = bytes([10, 20, 30, 40]) * 16
    px = decode_texture_pixels(bgra, 4, 4, "PF_A8R8G8B8")
    assert (px[0, 0] * 255).round().astype(int).tolist() == [30, 20, 10, 40]
    assert decode_texture_pixels(b"", 4, 4, "PF_Unknown") is None


@pytest.mark.parametrize("fmt", ["PF_DXT1", "PF_DXT5"])
def test_dds_green_flip_matches_decoder(fmt):
    """Flipping green at block level gives the same texels as decoding and inverting green."""
    rng = np.random.default_rng(1234)
    n = 64 * 64 // 16
    blocks = rng.integers(0, 256, size=(n, 8 if fmt == "PF_DXT1" else 16), dtype=np.uint8)
    if fmt == "PF_DXT1":
        # Cover both modes, including equal endpoints
        blocks[:8, 2:4] = blocks[:8, 0:2]
    raw = blocks.tobytes()
    dds = encode_mip_as_dds(raw, 64, 64, fmt, is_normal_map=True)
    assert dds[:4] == b"DDS " and len(dds) == 128 + len(raw)
    flipped = decode_texture_pixels(dds[128:], 64, 64, fmt)
    expected = decode_texture_pixels(raw, 64, 64, fmt, is_normal_map=True)
    opaque = expected[..., 3] > 0
    assert np.allclose(flipped[..., :3][opaque], expected[..., :3][opaque], atol=1.5 / 255)
    assert np.array_equal(flipped[..., 3], expected[..., 3])


def test_dds_headers():
    raw = bc1_block(rgb565(31, 0, 0), 0, [0] * 16) * 4
    dds = _bc_raw_to_dds(raw, 8, 8, "PF_DXT1", flip_green=False)
    size, flags, h, w, linear = struct.unpack_from("<5I", dds, 4)
    assert (size, h, w, linear) == (124, 8, 8, 32)
    assert dds[84:88] == b"DXT1" and dds[128:] == raw
    assert _bc_raw_to_dds(raw[:8], 8, 8, "PF_DXT1", flip_green=False) is None  # truncated

    rgba = np.zeros((2, 3, 4), dtype=np.float32)
    rgba[0, 0] = (1.0, 0.5, 0.0, 1.0)
    dds = rgba_to_dds(rgba)
    _, _, h, w, pitch = struct.unpack_from("<5I", dds, 4)
    assert (h, w, pitch) == (2, 3, 12)
    assert dds[128:132] == bytes([0, 128, 255, 255])  # BGRA


def test_is_normal_map_format():
    assert is_normal_map_format("PF_V8U8", "TC_NormalmapUncompressed")
    assert is_normal_map_format("PF_BC5")
    assert is_normal_map_format("PF_DXT1", "TC_Normalmap")
    assert not is_normal_map_format("PF_DXT5", "None")


def test_cube_to_equirect_orientation():
    # Each face a flat colour equal to its index: read back the face seen in each direction
    faces = [np.full((8, 8, 1), float(i), np.float32) for i in range(6)]
    out = cube_to_equirect(faces, 64)  # (32, 64, 1), row 0 at the bottom
    h, w = out.shape[:2]
    assert out[h - 1, w // 2, 0] == 4  # straight up: UE +Z
    assert out[0, w // 2, 0] == 5  # straight down: UE -Z
    assert out[h // 2, w // 2, 0] == 0  # Blender +X (the image centre) is UE +X
    assert out[h // 2, w // 4, 0] == 3  # Blender +Y is UE -Y
    assert out[h // 2, 3 * w // 4, 0] == 2  # Blender -Y is UE +Y
    assert out[h // 2, 0, 0] == 1  # Blender -X (the seam) is UE -X


def test_cube_to_equirect_face_addressing():
    # +X face: s runs along -Z and t along -Y (Direct3D): its top-left texel is seen towards (+X, +Y, +Z) in UE
    face = np.zeros((2, 2, 1), np.float32)
    face[0, 0, 0] = 1.0  # top-left
    faces = [face] + [np.zeros((2, 2, 1), np.float32) for _ in range(5)]
    out = cube_to_equirect(faces, 256)
    h, w = out.shape[:2]
    # UE (+1, +0.5, +0.5) is Blender (1, -0.5, 0.5): theta = atan2(-0.5, 1), elevation = asin(0.5 / |v|)
    import math
    theta = math.atan2(-0.5, 1.0)
    elev = math.asin(0.5 / math.sqrt(1.5))
    col = int((0.5 - theta / (2 * math.pi)) * w)
    row = int((elev / math.pi + 0.5) * h)
    assert out[row, col, 0] == 1.0
