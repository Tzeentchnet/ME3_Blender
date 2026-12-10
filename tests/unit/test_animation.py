"""Animation key decoding helpers."""

import math
import struct

import pytest

from me3_io import animation as anim


def _norm(q):
    return math.sqrt(sum(c * c for c in q))


def test_finish_quat_rebuilds_w():
    q = anim._finish_quat_now(0.0, 0.6, 0.0)
    assert q == pytest.approx((0.0, 0.6, 0.0, 0.8))
    # Over-unit input is normalised with w = 0 instead of producing NaN
    q = anim._finish_quat_now(1.0, 1.0, 0.0)
    assert _norm(q) == pytest.approx(1.0) and q[3] == 0.0


def test_fixed48_and_fixed32():
    q = anim._decode_fixed48_now(struct.pack("<3H", 32767, 32767, 32767), 0)
    assert q == pytest.approx((0.0, 0.0, 0.0, 1.0))
    val = 1023 | (1023 << 11) | (511 << 22)  # signed 11/11/10 zero point
    assert anim._decode_fixed32_now(val) == pytest.approx((0.0, 0.0, 0.0, 1.0))


def test_interval_fixed32_translation():
    mins, rngs = (0.0, -10.0, 5.0), (100.0, 20.0, 1.0)
    val = 1023 | (0 << 10) | (2047 << 21)  # x max, y min, z max (10/11/11 bits)
    assert anim._decode_interval_fixed32_trans(val, mins, rngs) == pytest.approx((100.0, -10.0, 6.0))


def _bio_fixed48(q):
    """Encode (x, y, z, w) the way ACF_BioFixed48 stores it: drop the largest component."""
    k = max(range(4), key=lambda i: abs(q[i]))
    sign = -1.0 if q[k] < 0 else 1.0
    rest = [sign * q[i] for i in range(4) if i != k]
    enc = [int(round(((c * math.sqrt(2.0)) + 1.0) / 2.0 * 32767.0)) for c in rest]
    enc[0] |= (k >> 1) << 15
    enc[1] |= (k & 1) << 15
    return struct.pack("<3H", *enc)


@pytest.mark.parametrize("q", [(0.0, 0.0, 0.0, 1.0), (0.5, 0.5, 0.5, 0.5), (0.9, 0.1, -0.2, 0.37), (0.1, -0.95, 0.2, 0.2)])
def test_bio_fixed48_round_trip(q):
    n = _norm(q)
    q = tuple(c / n for c in q)
    # 24-byte header, then the keys (a lone key would be stored as raw floats instead)
    data = b"\0" * 24 + _bio_fixed48((0.0, 0.0, 0.0, 1.0)) + _bio_fixed48(q)
    (_, ident), (t, got) = anim._decode_rot_track(data, 0, 2, 2, "ACF_BioFixed48", var_times=False)
    assert ident == pytest.approx((0.0, 0.0, 0.0, 1.0), abs=1e-4)
    # Same rotation, either sign
    dot = abs(sum(a * b for a, b in zip(got, q)))
    assert dot == pytest.approx(1.0, abs=1e-3) and t == 1.0


def test_key_times():
    assert anim._uniform_key_times(3, 61) == [0.0, 30.0, 60.0]
    assert anim._uniform_key_times(4, 4) == [0.0, 1.0, 2.0, 3.0]
    assert anim._uniform_key_times(1, 30) == [0.0]
    assert anim._read_key_times(bytes([0, 5, 9]), 0, 3, 10) == [0, 5, 9]
    assert anim._read_key_times(struct.pack("<3H", 0, 300, 400), 0, 3, 401) == [0, 300, 400]


def test_variable_key_track_reads_aligned_times():
    # The 24-byte mins / ranges header every multi-key rotation track has (Float96NoW too), two
    # Float96NoW keys, then their frame numbers aligned to 4 bytes. The header's floats are not
    # keys: read as keys they shift every value by two and the times into the values (the Earth
    # trial's Shepard froze from frame 415).
    header = struct.pack("<6f", -0.9, -0.9, -0.9, 1.8, 1.8, 1.8)
    data = header + struct.pack("<3f", 0.0, 0.0, 0.0) + struct.pack("<3f", 0.0, 0.0, 0.6) + bytes([0, 7]) + b"\0\0"
    keys = anim._decode_rot_track(data, 0, 2, 20, "ACF_Float96NoW", var_times=True)
    assert [k[0] for k in keys] == [0, 7]
    assert keys[0][1] == pytest.approx((0.0, 0.0, 0.0, 1.0))
    assert keys[1][1] == pytest.approx((0.0, 0.0, 0.6, 0.8))


def test_single_rotation_key_has_no_header():
    data = struct.pack("<3f", 0.0, 0.6, 0.0)
    assert anim._decode_rot_track(data, 0, 1, 20, "ACF_BioFixed48", var_times=True) == [(0, pytest.approx((0.0, 0.6, 0.0, 0.8)))]
