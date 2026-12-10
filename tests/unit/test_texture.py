"""Block decoders, the DDS green flip and DDS headers, with synthetic blocks."""

import struct

import numpy as np
import pytest

from me3_io.bc7 import decode_bc7, flip_green_blocks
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


# --- Legendary Edition formats: BC5 and BC7 ---------------------------------------------


def _bits(*fields):
    """Pack (value, bit count) fields, lowest bit first, into a 16-byte block."""
    acc, pos = 0, 0
    for value, count in fields:
        acc |= (value & ((1 << count) - 1)) << pos
        pos += count
    assert pos <= 128
    return acc.to_bytes(16, "little")


def _bc7_mode6(e0, e1, p0, p1, indices):
    """Mode 6: one subset, 7-bit RGBA endpoints with a p-bit each, 4-bit indices."""
    fields = [(1 << 6, 7)]
    for c in range(4):
        fields += [(e0[c], 7), (e1[c], 7)]
    fields += [(p0, 1), (p1, 1), (indices[0], 3)]  # the anchor index drops its top bit
    fields += [(i, 4) for i in indices[1:]]
    return _bits(*fields)


def _bc7_mode5(rotation, e0, e1, a0, a1):
    """Mode 5: 7-bit RGB endpoints, 8-bit alpha endpoints, all indices 0 (endpoint 0)."""
    fields = [(1 << 5, 6), (rotation, 2)]
    for c in range(3):
        fields += [(e0[c], 7), (e1[c], 7)]
    fields += [(a0, 8), (a1, 8), (0, 31), (0, 31)]
    return _bits(*fields)


def test_bc7_mode6_endpoints_and_interpolation():
    block = _bc7_mode6((10, 20, 30, 127), (100, 90, 80, 127), 1, 0, [0] + [15] * 15)
    px = decode_bc7(block, 4, 4)
    assert px.shape == (4, 4, 4) and px.dtype == np.uint8
    assert px[0, 0].tolist() == [21, 41, 61, 255]  # endpoint 0: (7 bits << 1) | p-bit
    assert px[3, 3].tolist() == [200, 180, 160, 254]  # endpoint 1, p-bit 0
    mid = decode_bc7(_bc7_mode6((0, 0, 0, 127), (127, 127, 127, 127), 0, 0, [0] + [5] * 15), 4, 4)
    assert mid[1, 1, 0] == (254 * 21 + 32) >> 6  # weight 21/64 of index 5


def test_bc7_mode5_rotation():
    plain = decode_bc7(_bc7_mode5(0, (10, 20, 30), (0, 0, 0), 200, 0), 4, 4)
    assert plain[0, 0].tolist() == [20, 40, 60, 200]  # 7 bits widened to 8: (v << 1) | (v >> 6)
    # Rotation 2 swaps green with alpha
    rot = decode_bc7(_bc7_mode5(2, (10, 20, 30), (0, 0, 0), 200, 0), 4, 4)
    assert rot[0, 0].tolist() == [20, 200, 60, 40]


def _random_bc7(mode, n, seed):
    rng = np.random.default_rng(seed)
    blocks = rng.integers(0, 256, size=(n, 16), dtype=np.uint8)
    low = (1 << mode) - 1
    blocks[:, 0] = (blocks[:, 0] & ~np.uint8(low | (1 << mode))) | np.uint8(1 << mode)
    return blocks


@pytest.mark.parametrize("mode, tolerance", [(0, 8), (1, 2), (2, 0), (3, 1), (4, 0), (5, 0), (6, 1), (7, 4)])
def test_bc7_green_flip(mode, tolerance):
    """Inverting the green endpoint bits inverts green: exactly without p-bits, else within
    one step of the mode's endpoint precision. The other channels are untouched."""
    blocks = _random_bc7(mode, 256, 100 + mode)
    before = decode_bc7(blocks.tobytes(), 64, 64).astype(int)
    flipped = blocks.copy()
    flip_green_blocks(flipped)
    after = decode_bc7(flipped.tobytes(), 64, 64).astype(int)
    assert np.array_equal(after[..., [0, 2, 3]], before[..., [0, 2, 3]])
    err = np.abs(after[..., 1] - (255 - before[..., 1]))
    # one more for the rounding of the interpolation
    assert err.max() <= tolerance + 1, err.max()
    if tolerance == 0:
        assert err.max() <= 1 and np.mean(err == 0) > 0.5


def test_bc7_dds_passes_through():
    blocks = _random_bc7(6, 16, 5)
    raw = blocks.tobytes()
    dds = encode_mip_as_dds(raw, 16, 16, "PF_BC7", is_normal_map=False)
    assert dds[84:88] == b"DX10" and struct.unpack_from("<I", dds, 128)[0] == 98  # DXGI_FORMAT_BC7_UNORM
    assert dds[148:] == raw
    flipped = encode_mip_as_dds(raw, 16, 16, "PF_BC7", is_normal_map=True)
    want = blocks.copy()
    flip_green_blocks(want)
    assert flipped[148:] == want.tobytes()
    # The decoder applies the same flip to normal maps, to within the block flip's tolerance
    a = decode_texture_pixels(flipped[148:], 16, 16, "PF_BC7")
    b = decode_texture_pixels(raw, 16, 16, "PF_BC7", is_normal_map=True)
    assert np.allclose(a, b, atol=2.5 / 255)


@pytest.mark.parametrize("fmt", ["PF_BC5", "PF_NormalMap_HQ"])
def test_bc5_dds_green_flip_is_exact(fmt):
    """BC5 passes through with its Y block inverted in place: same X, Y mirrored, to the last bit."""
    rng = np.random.default_rng(77)
    blocks = rng.integers(0, 256, size=(64, 16), dtype=np.uint8)
    blocks[:8, 9] = blocks[:8, 8]  # equal endpoints
    blocks[8:16, 8], blocks[8:16, 9] = 10, 200  # the 6-value mode (first endpoint <= second)
    raw = blocks.tobytes()
    dds = encode_mip_as_dds(raw, 32, 32, fmt, is_normal_map=False)  # BC5 is always a normal map
    assert dds[84:88] == b"DX10" and struct.unpack_from("<I", dds, 128)[0] == 83  # DXGI_FORMAT_BC5_UNORM
    out = np.frombuffer(dds[148:], dtype=np.uint8).reshape(-1, 16)
    assert np.array_equal(out[:, :8], blocks[:, :8])  # X untouched
    # decode_texture_pixels inverts green itself, so decoding the flipped blocks gives the raw Y back
    flipped = decode_texture_pixels(dds[148:], 32, 32, fmt)
    plain = decode_texture_pixels(raw, 32, 32, fmt)
    assert np.allclose(flipped[..., 0], plain[..., 0])
    assert np.allclose(flipped[..., 1], 1.0 - plain[..., 1], atol=1e-6)


def _texture_package(version, licensee, mip_flags=0, mip_payload=None):
    """One 4x4 DXT1 Texture2D laid out as that game writes it."""
    from me3_io.package import ME3Package
    from synth import PccBuilder, Props

    b = PccBuilder()
    cls = b.add_import("Engine", "Class", "Texture2D")
    block = bc1_block(rgb565(31, 0, 0), 0, [0] * 16)
    payload = block if mip_payload is None else mip_payload
    data = struct.pack("<i", 0)
    data += Props(b).int("SizeX", 4).int("SizeY", 4).enum("Format", "EPixelFormat", "PF_DXT1").end()
    if licensee in (171, 168):
        data += struct.pack("<iiii", 0, 0, 0, 0)  # SourceArt bulk data, empty when cooked
    data += struct.pack("<i", 1)
    data += struct.pack("<iiii", mip_flags, len(block), len(payload), 0) + payload + struct.pack("<ii", 4, 4)
    exp = b.add_export(cls, "Crate_Diff", data=data)
    pkg = ME3Package("BIOA_Test.pcc", raw_bytes=b.build(version=version, licensee=licensee))
    return pkg, pkg.get_export(exp)


@pytest.mark.parametrize("version, licensee", [(684, 194), (684, 171), (684, 168), (685, 205)])
def test_texture2d_layout_per_game(version, licensee):
    """The first two games serialize a SourceArt bulk data before the mips; the third does not."""
    from me3_io.texture import parse_texture2d

    pkg, exp = _texture_package(version, licensee)
    tex = parse_texture2d(pkg, exp)
    assert (tex.width, tex.height, tex.pixel_format) == (4, 4, "PF_DXT1")
    assert tex.rgba is not None and tex.rgba[0, 0, :3].tolist() == [1.0, 0.0, 0.0]


def test_texture2d_oodle_mip(monkeypatch):
    """Legendary Edition mips are Oodle-compressed (bulk data flag 0x1000); zlib stands in here."""
    import zlib

    from me3_io import oodle
    from me3_io.texture import parse_texture2d

    def fake_decompress_into(data, out, offset, size):
        out[offset:offset + size] = zlib.decompress(bytes(data))

    monkeypatch.setattr(oodle, "decompress_into", fake_decompress_into)
    block = bc1_block(rgb565(0, 63, 0), 0, [0] * 16)
    comp = zlib.compress(block)
    chunk = struct.pack("<IIII", 0x9E2A83C1, 0x40000, len(comp), len(block)) + struct.pack("<II", len(comp), len(block)) + comp
    pkg, exp = _texture_package(685, 205, mip_flags=0x1000, mip_payload=chunk)
    tex = parse_texture2d(pkg, exp)
    assert tex.rgba is not None and tex.rgba[0, 0, :3].tolist() == [0.0, 1.0, 0.0]
