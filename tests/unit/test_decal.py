"""DecalComponent receivers, the projector's texture mapping and the shader's clip region."""

import dataclasses
import struct

import numpy as np
import pytest

from me3_io.binary_reader import BinaryReader
from me3_io.decal import _clip_values, decal_geometry, decal_projection, parse_static_receivers
from me3_io.game import profile

LE3 = profile("LE3")
# The 52-byte layout of the original first two games (not importable, but parsed alike)
OLD = dataclasses.replace(profile("LE2"), legendary=False, number=2)


def _packed(n):
    return bytes(int(round((c + 1.0) * 127.5)) for c in n) + b"\x80"


def _vertex28(p, n=(0.0, 0.0, 1.0), lm=(0.25, 0.5)):
    return struct.pack("<3f", *p) + _packed((1.0, 0.0, 0.0)) + _packed(n) + struct.pack("<2f", *lm)


def _receiver28(component, verts, indices, instance=-1, shadow_maps=(5,)):
    return (
        struct.pack("<i", component)
        + struct.pack("<ii", 28, len(verts)) + b"".join(verts)
        + struct.pack("<ii", 2, len(indices)) + struct.pack(f"<{len(indices)}H", *indices)
        + struct.pack("<I", len(indices) // 3)
        + struct.pack("<i", 0)  # no light-map
        + struct.pack("<i", len(shadow_maps)) + struct.pack(f"<{len(shadow_maps)}i", *shadow_maps)
        + struct.pack("<ii", 0, instance)
    )


def test_parse_receivers_third_game_layout():
    tri = [_vertex28((0, 0, 0)), _vertex28((10, 0, 0)), _vertex28((0, 10, 0), lm=(0.75, 0.125))]
    blob = struct.pack("<i", 2) + _receiver28(7, tri, [0, 1, 2]) + _receiver28(9, tri, [0, 2, 1], instance=3)
    r = BinaryReader(blob)
    recs = parse_static_receivers(r, LE3)
    assert r.remaining() == 0
    assert [x.component for x in recs] == [7, 9]
    assert recs[1].instance_index == 3
    np.testing.assert_allclose(recs[0].positions[2], (0, 10, 0))
    np.testing.assert_allclose(recs[0].normals[0], (0, 0, 1), atol=0.01)
    np.testing.assert_allclose(recs[0].light_map_uvs[2], (0.75, 0.125))
    assert recs[0].projected_uvs is None and recs[0].light_map is None
    assert list(recs[1].indices) == [0, 2, 1]


def test_parse_receivers_old_layout_keeps_projected_uvs():
    v = struct.pack("<3f", 1, 2, 3) + _packed((1, 0, 0)) + _packed((0, 0, 1)) + struct.pack("<2f", 0.5, 0.25) \
        + struct.pack("<2f", 0.1, 0.2) + struct.pack("<4f", 0, 0, 0, 0)
    assert len(v) == 52
    blob = struct.pack("<ii", 1, 3) + struct.pack("<ii", 52, 1) + v + struct.pack("<ii", 2, 0) + struct.pack("<Ii", 0, 0)
    r = BinaryReader(blob)
    (rec,) = parse_static_receivers(r, OLD)
    assert r.remaining() == 0
    np.testing.assert_allclose(rec.projected_uvs[0], (0.5, 0.25))
    np.testing.assert_allclose(rec.light_map_uvs[0], (0.1, 0.2))


def test_vertex_size_mismatch_raises():
    blob = struct.pack("<ii", 1, 3) + struct.pack("<ii", 52, 1) + bytes(52)
    with pytest.raises(ValueError):
        parse_static_receivers(BinaryReader(blob), LE3)


def _frame(**kw):
    props = {
        "HitLocation": (100.0, 0.0, 0.0), "HitNormal": (0.0, 0.0, 1.0),
        "HitTangent": (1.0, 0.0, 0.0), "HitBinormal": (0.0, 1.0, 0.0),
        "Width": 200.0, "Height": 100.0, "FarPlane": 50.0,
    }
    props.update(kw)
    return decal_projection(props)


def test_projection_uv_formula():
    p = _frame(TileX=2.0, OffsetX=0.25, OffsetY=-0.5)
    # UV = 0.5 + Offset - ((P - HitLocation) . T * TileX / Width, (P - HitLocation) . B * TileY / Height)
    uv = p.uv(np.array([[100.0, 0.0, 0.0], [150.0, 25.0, 0.0]]))
    np.testing.assert_allclose(uv[0], (0.75, 0.0))
    np.testing.assert_allclose(uv[1], (0.5 + 0.25 - 50 * 2 / 200, 0.5 - 0.5 - 25 / 100))


def test_projection_needs_a_frame_and_blend_defaults():
    assert decal_projection({"Width": 10.0}) is None
    assert _frame(HitTangent=(0.0, 0.0, 0.0)) is None
    p = _frame()
    lo, hi = p.blend_interval()
    assert lo == pytest.approx(-1.0) and hi == pytest.approx(np.cos(np.radians(89.5)))
    np.testing.assert_allclose(p.fade(np.array([[0, 0, 1.0], [0, 0, -1.0]])), (1.0, 0.0))


IDENTITY = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)


def _quad_receiver(half=300.0, z=0.0):
    from me3_io.decal import StaticReceiver
    pos = np.array([[100 - half, -half, z], [100 + half, -half, z], [100 + half, half, z], [100 - half, half, z]], np.float32)
    return StaticReceiver(
        component=1, positions=pos, normals=np.tile(np.float32([0, 0, 1]), (4, 1)),
        indices=np.array([0, 1, 2, 0, 2, 3], np.uint16), light_map_uvs=pos[:, :2] / 1000.0,
    )


def _area(g):
    a, b, c = (g.positions[g.triangles[:, k]].astype(np.float64) for k in range(3))
    return float(np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2)


def test_geometry_clipped_to_the_uv_square():
    p = _frame()
    rec = _quad_receiver()
    g = decal_geometry(p, rec, IDENTITY, extra=[rec.positions[:, :1]], bias=0.5)
    assert g is not None and g.clipped == 2 and g.dropped == 0
    assert _area(g) == pytest.approx(200 * 100, rel=1e-4)
    assert g.uvs.min() >= -1e-4 and g.uvs.max() <= 1 + 1e-4
    np.testing.assert_allclose(g.positions[:, 2], 0.5)  # lifted along the normal
    # Attributes interpolate with the vertices: the extra x equals the clipped x
    np.testing.assert_allclose(g.extra[0][:, 0], g.positions[:, 0], atol=1e-3)
    np.testing.assert_allclose(g.light_map_uvs[:, 0], g.positions[:, 0] / 1000.0, atol=1e-5)


def test_geometry_beyond_far_plane_is_dropped():
    p = _frame()  # depth = (HitLocation - P) . N; FarPlane 50
    assert decal_geometry(p, _quad_receiver(half=50, z=-60.0), IDENTITY) is None
    assert decal_geometry(p, _quad_receiver(half=50, z=-40.0), IDENTITY) is not None


def test_geometry_offset_square_can_leave_nothing():
    # Offset moves the 0-1 square off the cooked triangles, as with the first game's tiled potholes
    assert decal_geometry(_frame(OffsetX=1.0, TileX=0.35), _quad_receiver(half=100), IDENTITY) is None


def test_geometry_mirrored_receiver_keeps_winding():
    p = _frame()
    rec = _quad_receiver(half=50)
    mirror = (-1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 200, 0, 0, 1)  # x -> 200 - x, around the decal
    g = decal_geometry(p, rec, mirror, bias=0.0)
    plain = decal_geometry(p, rec, IDENTITY, bias=0.0)
    a, b, c = (g.positions[g.triangles[:, k]] for k in range(3))
    a0, b0, c0 = (plain.positions[plain.triangles[:, k]] for k in range(3))
    # The quad faces +z (counter-clockwise from above) both ways
    assert (np.cross(b0 - a0, c0 - a0)[:, 2] > 0).all()
    assert (np.cross(b - a, c - a)[:, 2] > 0).all()


def test_clip_values_order():
    d = _clip_values(_frame(), np.array([[100.0, 0.0, 0.0]]))
    np.testing.assert_allclose(d[0], (0.5, 0.5, 0.5, 0.5, 50.0))
