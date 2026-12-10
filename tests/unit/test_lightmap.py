import struct

import numpy as np
import pytest

from me3_io.binary_reader import BinaryReader
from me3_io.lightmap import (
    LMT_1D,
    LMT_2D,
    LMT_SIMPLE_TEXTURE,
    LMT_SIMPLE_VERTEX,
    LMT_VECTOR_TEXTURE,
    LMT_VECTOR_VERTEX,
    parse_smc_lod_data,
    vertex_irradiance,
)

GUID_A = bytes(range(16))
GUID_B = bytes(range(16, 32))


def _lod_header(guids=(GUID_A,)) -> bytes:
    # 1 LOD, 1 shadow map, 0 shadow vertex buffers
    return struct.pack("<iii", 1, 1, 77) + struct.pack("<i", 0)


def _guids(guids) -> bytes:
    return struct.pack("<i", len(guids)) + b"".join(guids)


def _bulk(samples: bytes, elem: int) -> bytes:
    return struct.pack("<4i", 0, len(samples) // elem, len(samples), 1234) + samples


def _no_vcols() -> bytes:
    return b"\x00"


def _parse(blob: bytes):
    r = BinaryReader(blob)
    out = parse_smc_lod_data(r)
    assert r.remaining() == 0
    return out


def test_no_lod_data():
    assert _parse(b"").light_map is None
    assert _parse(struct.pack("<i", 0)).light_map is None


def test_type0_with_override_vertex_colors():
    blob = _lod_header() + struct.pack("<i", 0) + b"\x01" + struct.pack("<4i", 4, 2, 4, 2) + bytes([10, 20, 30, 255, 0, 0, 255, 128])
    out = _parse(blob)
    assert out.light_map is None
    np.testing.assert_allclose(out.override_vertex_colors[0], [30 / 255, 20 / 255, 10 / 255, 1.0])
    np.testing.assert_allclose(out.override_vertex_colors[1], [1.0, 0.0, 0.0, 128 / 255])


def test_type2_texture_directional():
    body = b""
    for tex, scale in ((5, (1.0, 1.0, 1.0)), (6, (1.0, 1.5, 2.0)), (0, (0.0, 0.0, 0.0))):
        body += struct.pack("<i3f", tex, *scale)
    body += struct.pack("<4f", 0.25, 0.5, 0.125, 0.75)
    out = _parse(_lod_header() + struct.pack("<i", LMT_2D) + _guids([GUID_A, GUID_B]) + body + _no_vcols())
    lm = out.light_map
    assert lm.kind == LMT_2D and lm.is_texture and not lm.is_vertex
    assert lm.light_guids == (GUID_A, GUID_B)
    assert lm.used_textures() == (5, 6)
    assert lm.scales[1] == (1.0, 1.5, 2.0) and lm.biases[1] == (0.0, 0.0, 0.0)
    assert lm.coordinate_scale == (0.25, 0.5) and lm.coordinate_bias == (0.125, 0.75)


@pytest.mark.parametrize("kind, used", [(LMT_VECTOR_TEXTURE, (7, 8)), (LMT_SIMPLE_TEXTURE, (7,))])
def test_type4_and_6_scale_and_bias(kind, used):
    body = b""
    for tex in (7, 8, 0):
        body += struct.pack("<i8f", tex, 0.5, 0.25, 2.0, 1.0, -0.5, 0.0, 0.125, 1.0)
    body += struct.pack("<4f", 1.0, 1.0, 0.0, 0.0)
    lm = _parse(_lod_header() + struct.pack("<i", kind) + _guids([GUID_A]) + body + _no_vcols()).light_map
    assert lm.kind == kind and lm.used_textures() == used
    assert lm.scales[0] == (0.5, 0.25, 2.0) and lm.biases[0] == (-0.5, 0.0, 0.125)


def test_type1_vertex_directional_is_bgra():
    # colour FColor B,G,R,A = (0, 0, 255): pure red; max components 255 on every basis
    samples = bytes([0, 0, 255, 255, 255, 255, 255, 255]) * 3
    body = struct.pack("<i", 99) + _bulk(samples, 8) + struct.pack("<9f", 1, 1, 1, 2, 2, 2, 1, 1, 1) + struct.pack("<4i", 0, 0, 0, 0)
    lm = _parse(_lod_header() + struct.pack("<i", LMT_1D) + _guids([GUID_A]) + body + _no_vcols()).light_map
    assert lm.is_vertex and lm.samples.shape == (3, 8)
    irr = vertex_irradiance(lm)
    # colour (1, 0, 0) * mean of max components (2, 2, 2) = 2
    np.testing.assert_allclose(irr, [[2.0, 0.0, 0.0]] * 3, atol=1e-6)


def test_type3_vertex_vector_flat_normal():
    # colour bytes R,G,B = (255, 255, 255); directions: straight along the normal, 60 degrees off, grazing
    along = [127, 127, 255, 255]
    tilted = [127 + round(127.5 * np.sin(np.pi / 3)), 127, 127 + round(127.5 * 0.5), 255]
    zero = [127, 127, 127, 255]
    samples = b"".join(bytes([255, 255, 255, 255] + d) for d in (along, tilted, zero))
    body = struct.pack("<i", 0) + _bulk(samples, 8) + struct.pack("<6f", 0.5, 0.5, 0.5, 1, 1, 1)
    lm = _parse(_lod_header() + struct.pack("<i", LMT_VECTOR_VERTEX) + _guids([GUID_A]) + body + _no_vcols()).light_map
    irr = vertex_irradiance(lm)
    assert irr[0, 0] == pytest.approx(0.5, abs=0.01)
    assert irr[1, 0] == pytest.approx(0.25, abs=0.01)  # cos 60
    # (127, 127, 127) is a tiny direction of (-0.004, ...): normalised it still points up the normal
    assert irr.shape == (3, 3)


def test_type5_vertex_simple_gamma():
    samples = bytes([255, 128, 0, 255])
    body = struct.pack("<i", 0) + _bulk(samples, 4) + struct.pack("<3f", 2.0, 2.0, 2.0)
    lm = _parse(_lod_header() + struct.pack("<i", LMT_SIMPLE_VERTEX) + _guids([]) + body + _no_vcols()).light_map
    irr = vertex_irradiance(lm)
    np.testing.assert_allclose(irr[0], [2.0, 2.0 * (128 / 255) ** 2.2, 0.0], rtol=1e-5)


def test_samples_stored_elsewhere_are_none():
    body = struct.pack("<i", 0) + struct.pack("<4i", 0x01, 3, 24, 0) + struct.pack("<6f", 1, 1, 1, 1, 1, 1)
    lm = _parse(_lod_header() + struct.pack("<i", LMT_VECTOR_VERTEX) + _guids([]) + body + _no_vcols()).light_map
    assert lm.samples is None and vertex_irradiance(lm) is None


def test_unknown_type_raises():
    with pytest.raises(ValueError):
        parse_smc_lod_data(BinaryReader(_lod_header() + struct.pack("<i", 9) + b"\x00" * 8))
