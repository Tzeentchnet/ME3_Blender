"""Foliage: the engine's rotator floor, terrain foliage scattering, stored FoliageComponent
instances and their conversion to Blender rotations."""

import math
import struct

import numpy as np

from me3_io.foliage import (
    TerrainFoliageMesh,
    axes_to_blender,
    parse_foliage_component,
    scatter_terrain_foliage,
    weights_from_rgba,
)
from me3_io.level import compose_ue3_matrix, engine_rotator
from me3_io.package import ME3Package
from me3_io.terrain import HEIGHT_ZERO, TerrainData, terrain_geometry
from synth import PccBuilder, Props

IDENTITY = compose_ue3_matrix()


def _fm(**kw):
    base = dict(mesh=None, density=1.0)
    base.update(kw)
    return TerrainFoliageMesh(**base)


def test_engine_rotator_floors_to_multiples_of_4():
    assert engine_rotator((-15359, -4095, 41473)) == (-15360, -4096, 41472)
    assert engine_rotator((16384, 3, -1)) == (16384, 0, -4)


def test_integer_rotators_are_floored_fractional_kept():
    # An FRotator property goes through the sine table; Matinee's fractional rotators don't
    assert compose_ue3_matrix(rotation=(0, 4095, 0)) == compose_ue3_matrix(rotation=(0, 4092, 0))
    smooth = compose_ue3_matrix(rotation=(0.0, 4095.0, 0.0))
    assert smooth != compose_ue3_matrix(rotation=(0, 4092, 0))
    assert math.isclose(math.atan2(smooth[1], smooth[0]), 4095 / 65536 * 2 * math.pi, rel_tol=1e-9)


def test_weights_rows_run_opposite_to_the_decoded_image():
    # Decoded maps are bottom-up; vertex row y is texel row y from the top
    rgba = np.zeros((3, 2, 4), dtype=np.float32)
    rgba[2, 0, 1] = 1.0  # top row of the image, x = 0, green
    w = weights_from_rgba(rgba, 1, 2, 3)
    assert w[0, 0] == 1.0 and w.sum() == 1.0
    assert weights_from_rgba(rgba, 1, 3, 3) is None  # not grid-sized


def test_flat_full_weight_gives_density_per_quad_on_the_ground():
    h = np.zeros((5, 6))
    loc, axes = scatter_terrain_foliage(h, None, np.ones_like(h), _fm(density=3), IDENTITY)
    assert len(loc) == 3 * 4 * 5
    assert np.allclose(loc[:, 2], 0.0)
    assert np.all((loc[:, 0] >= 0) & (loc[:, 0] <= 5) & (loc[:, 1] >= 0) & (loc[:, 1] <= 4))
    assert np.allclose(axes[:, 2], (0, 0, 1))  # upright
    # Rows are a right-handed UE3 rotation (Y = Z ^ X) and deterministic
    assert np.allclose(np.cross(axes[:, 2], axes[:, 0]), axes[:, 1])
    again, _ = scatter_terrain_foliage(h, None, np.ones_like(h), _fm(density=3), IDENTITY)
    assert np.array_equal(loc, again)


def test_threshold_weight_and_holes():
    h = np.zeros((3, 3))
    w = np.zeros_like(h)
    w[:, 0] = 1.0  # the left column: only the left two quads have any weight
    loc, _ = scatter_terrain_foliage(h, None, w, _fm(density=50), IDENTITY)
    assert 0 < len(loc) < 100 and np.all(loc[:, 0] < 1.0)
    # Nothing where the weight never reaches the threshold
    loc, _ = scatter_terrain_foliage(h, None, w * 0.5, _fm(density=50, alpha_threshold=0.6), IDENTITY)
    assert len(loc) == 0
    info = np.zeros((3, 3), dtype=np.uint8)
    info[0, 0] = info[1, 0] = 0x01  # both weighted quads are holes
    loc, _ = scatter_terrain_foliage(h, info, w, _fm(density=50), IDENTITY)
    assert len(loc) == 0


def test_slope_blend_and_scale():
    # A ramp rising 1 unit per grid unit in X: normal (-1, 0, 1) / sqrt 2
    h = np.tile(np.arange(4, dtype=np.float64), (3, 1))
    fm = _fm(density=4, slope_blend=1.0, min_scale=2.0, max_scale=2.0, min_uniform_scale=0.5, max_uniform_scale=0.5)
    loc, axes = scatter_terrain_foliage(h, None, np.ones_like(h), fm, IDENTITY)
    assert np.allclose(loc[:, 2], loc[:, 0])  # on the ramp
    assert np.allclose(np.linalg.norm(axes, axis=-1), 1.0)  # 2 x 0.5
    assert np.allclose(axes[:, 2], (-math.sqrt(0.5), 0, math.sqrt(0.5)))
    _, upright = scatter_terrain_foliage(h, None, np.ones_like(h), _fm(density=4), IDENTITY)
    assert np.allclose(upright[:, 2], (0, 0, 1))


def test_world_placement_through_the_actor_matrix():
    h = np.zeros((2, 2))
    m = compose_ue3_matrix((1000.0, 2000.0, 300.0), (0, 0, 0), 1.0, (256.0, 256.0, 256.0))
    loc, axes = scatter_terrain_foliage(h, None, np.ones_like(h), _fm(density=20), m)
    assert np.all((loc[:, 0] >= 1000) & (loc[:, 0] <= 1256) & (loc[:, 1] >= 2000) & (loc[:, 1] <= 2256))
    assert np.allclose(loc[:, 2], 300.0)
    assert np.allclose(np.linalg.norm(axes, axis=-1), 1.0)  # the actor's scale doesn't scale the meshes


def test_stands_on_the_decimated_mesh():
    rng = np.random.default_rng(3)
    raw = (HEIGHT_ZERO + rng.integers(-2000, 2000, size=(9, 9))).astype(np.uint16)
    td = TerrainData(name="T", num_x=9, num_y=9, heights=raw, info=None)
    geo = terrain_geometry(td, step=2)
    h = (raw.astype(np.float64) - HEIGHT_ZERO) / 128.0
    loc, _ = scatter_terrain_foliage(h, None, np.ones_like(h), _fm(density=2), IDENTITY, step=2)
    p = geo.positions.astype(np.float64)
    for x, y, z in loc[:40]:
        # The triangle of the decimated mesh under (x, y), by barycentric coordinates
        for tri in geo.triangles:
            a, b, c = p[tri]
            d = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
            l1 = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / d
            l2 = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / d
            l3 = 1 - l1 - l2
            if min(l1, l2, l3) >= -1e-9:
                assert math.isclose(z, l1 * a[2] + l2 * b[2] + l3 * c[2], abs_tol=1e-6)
                break
        else:
            raise AssertionError("no triangle under the instance")


def test_axes_to_blender():
    q, s = axes_to_blender(np.array([np.eye(3) * 2.0]))
    assert np.allclose(q, [(1, 0, 0, 0)]) and np.allclose(s, [(2, 2, 2)])
    # Yaw 90 in UE3 turns X to +Y; after the Y flip that is X to -Y in Blender: -90 about Z
    ue = np.array([[[0, 1, 0], [-1, 0, 0], [0, 0, 1]]], dtype=float)
    q, _ = axes_to_blender(ue)
    assert np.allclose(q, [(math.sqrt(0.5), 0, 0, -math.sqrt(0.5))])


def test_parse_foliage_component():
    b = PccBuilder()
    cls_mesh = b.add_import("Engine", "Class", "StaticMesh")
    cls_comp = b.add_import("Engine", "Class", "FoliageComponent")
    mesh = b.add_export(cls_mesh, "Plant", Props(b).end())

    def vec(*v):
        return struct.pack("<3f", *v)

    inst = (Props(b).struct("location", "Vector", vec(10.0, 20.0, 30.0))
            .struct("XAxis", "Vector", vec(0.0, 2.0, 0.0)).struct("YAxis", "Vector", vec(-2.0, 0.0, 0.0))
            .struct("ZAxis", "Vector", vec(0.0, 0.0, 1.5)).float("DistanceFactorSquared", 1.0).end())
    data = struct.pack("<ii", 0, 0) + (Props(b).array("LitInstances", 2, inst + inst)
                                        .object("InstanceStaticMesh", mesh).end())
    comp = b.add_export(cls_comp, "FoliageComponent", data)
    pkg = ME3Package("Synth.pcc", raw_bytes=b.build())
    fi =parse_foliage_component(pkg, pkg.get_export(comp))
    assert fi is not None and fi.name == "Plant" and fi.exact
    assert fi.locations.shape == (2, 3) and np.allclose(fi.locations[0], (10, 20, 30))
    assert np.allclose(fi.axes[0], [(0, 2, 0), (-2, 0, 0), (0, 0, 1.5)])
    _, s = axes_to_blender(fi.axes)
    assert np.allclose(s[0], (2, 2, 1.5))
