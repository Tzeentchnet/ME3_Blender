"""Terrain: the height grid as triangles, the decimation step and the layer-material rules."""

from types import SimpleNamespace

import numpy as np

from me3_io.terrain import (
    HEIGHT_ZERO,
    TID_ORIENTATION_FLIP,
    TID_VISIBILITY_OFF,
    TerrainData,
    auto_step,
    layer_colour_texture,
    terrain_geometry,
    triplanar_params,
)


def _terrain(nx, ny, heights=None, info=None):
    h = np.full((ny, nx), HEIGHT_ZERO, dtype=np.uint16) if heights is None else heights
    return TerrainData(name="T", num_x=nx, num_y=ny, heights=h, info=info)


def _blender_normals(geo):
    """Face normals after Blender's Y flip (coords.ue3_positions_to_blender)."""
    p = geo.positions.astype(np.float64) * (1.0, -1.0, 1.0)
    a, b, c = (p[geo.triangles[:, i]] for i in range(3))
    return np.cross(b - a, c - a)


def test_flat_grid_faces_up():
    geo = terrain_geometry(_terrain(4, 3))
    assert geo.positions.shape == (12, 3)
    assert len(geo.triangles) == 2 * 3 * 2
    assert np.all(_blender_normals(geo)[:, 2] > 0)
    assert np.allclose(geo.positions[:, 2], 0.0)


def test_height_scale():
    h = np.full((2, 2), HEIGHT_ZERO, dtype=np.uint16)
    h[1, 1] = HEIGHT_ZERO + 256
    geo = terrain_geometry(_terrain(2, 2, heights=h))
    assert geo.positions[3, 2] == 2.0  # 1/128 of a unit per step, before DrawScale3D


def test_holes_and_flipped_patches():
    info = np.zeros((3, 3), dtype=np.uint8)
    info[0, 0] = TID_VISIBILITY_OFF
    info[1, 1] = TID_ORIENTATION_FLIP
    geo = terrain_geometry(_terrain(3, 3, info=info))
    assert len(geo.triangles) == 2 * 3  # four patches, one a hole
    assert np.all(_blender_normals(geo)[:, 2] > 0)
    # The flipped patch (corner vertex 4) splits along v10-v01 (5-7), not v00-v11 (4-8)
    patch = sorted(sorted(t) for t in geo.triangles.tolist() if set(t) <= {4, 5, 7, 8})
    assert patch == [[4, 5, 7], [5, 7, 8]]


def test_decimation_keeps_the_edges():
    geo = terrain_geometry(_terrain(6, 5), step=2)
    xs = sorted(set(geo.grid[:, 0].tolist()))
    ys = sorted(set(geo.grid[:, 1].tolist()))
    assert xs == [0, 2, 4, 5] and ys == [0, 2, 4]


def test_weight_uv_texel_centres():
    geo = terrain_geometry(_terrain(4, 2))
    assert np.allclose(geo.weight_uv[0], (0.125, 0.75))  # rows run the other way in the image
    assert np.allclose(geo.weight_uv[-1], (0.875, 0.25))


def test_auto_step():
    assert auto_step(1025, 1025) == 1
    assert auto_step(2049, 2049) == 2
    assert auto_step(4097, 4097, max_vertices=300_000) == 8


def test_triplanar_params():
    assert triplanar_params({}) is None
    assert triplanar_params({"Texture Scale": 0.0}) is None
    assert triplanar_params({"Texture Scale": 2000.0}) == (2000.0, 1.0)
    assert triplanar_params({"Texture Scale": 1500.0, "Triplanar Blend Sharpness": 10.0}) == (1500.0, 10.0)


def _ref(name):
    return SimpleNamespace(export=SimpleNamespace(object_name=name))


def test_layer_colour_skips_overlays():
    overlay, ground = _ref("pro10_green_raw01overlay_diff"), _ref("GroundRocky_DIFF")
    mdata = SimpleNamespace(diffuse_tex=overlay, referenced_textures=[overlay, _ref("GroundRocky_NORM"), ground])
    assert layer_colour_texture(mdata, lambda m: None) is ground
    plain = SimpleNamespace(diffuse_tex=ground, referenced_textures=[overlay, ground])
    assert layer_colour_texture(plain, lambda m: None) is ground
    snow = _ref("UNC10_Snow01")
    bare = SimpleNamespace(diffuse_tex=None, referenced_textures=[snow])
    assert layer_colour_texture(bare, lambda m: snow) is snow
