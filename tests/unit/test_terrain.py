"""Terrain: the height grid as triangles, the decimation step and the layer-material rules."""

from types import SimpleNamespace

import numpy as np

from me3_io import terrain as terrain_mod
from me3_io.lightmap import LMT_VECTOR_TEXTURE, LMT_VECTOR_VERTEX, LightMap
from me3_io.properties import PropertyCollection, PropertyItem
from me3_io.terrain import (
    HEIGHT_ZERO,
    TID_ORIENTATION_FLIP,
    TID_VISIBILITY_OFF,
    TerrainData,
    TerrainSection,
    auto_step,
    layer_colour_texture,
    light_map_expand,
    light_map_layout,
    section_light_map_scale_bias,
    section_of_quads,
    terrain_geometry,
    triplanar_params,
    weighted_materials,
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


def _props(**values):
    return PropertyCollection([PropertyItem(name=k, prop_type="", value=v) for k, v in values.items()], 0)


def test_weighted_materials_order_hidden_and_shared(monkeypatch):
    """Layers last to first, hidden ones skipped, a TerrainMaterial listed again with the same
    Highlighted flag merged; a highlighted layer carries its colour (linear)."""
    exports = {uid: SimpleNamespace(uindex=uid, object_name=f"E{uid}") for uid in (10, 11, 12, 13, 20, 21, 22, 30)}
    props = {
        10: _props(Materials=[_props(Material=20)]),
        11: _props(Materials=[_props(Material=21)]),
        12: _props(Materials=[_props(Material=20), _props(Material=22), _props(Material=99)]),
        13: _props(Materials=[_props(Material=20)]),
        20: _props(Material=30),
        21: _props(Material=30),
        22: _props(),
    }
    pkg = SimpleNamespace(name="P", canonical_object_key=lambda uid: uid)
    monkeypatch.setattr(terrain_mod, "_resolve", lambda p, uid, r: (p, exports[uid]) if uid in exports else None)
    monkeypatch.setattr(terrain_mod, "parse_export_properties", lambda p, e: (props[e.uindex], None))
    monkeypatch.setattr(terrain_mod, "terrain_foliage_meshes", lambda p, tp, r: [])
    layers = [
        _props(Setup=10),
        _props(Setup=11, Hidden=True),
        _props(Setup=12),
        _props(Setup=13, Highlighted=True, HighlightColor=(255, 0, 0, 255)),
    ]
    refs = weighted_materials(pkg, _props(Layers=layers), None)
    assert [r.name for r in refs] == ["E20", "E20", "E22"]
    assert refs[0].highlight == (1.0, 0.0, 0.0) and refs[1].highlight is None
    assert refs[0].material == (pkg, exports[30]) and refs[2].material is None


def test_light_map_scale_bias():
    """The game's vertex shader: a section's padded light-map is (size + 2 expand) * resolution + 1
    texels across, expand = max(1, 4 // resolution) quads."""
    assert [light_map_expand(r) for r in (1, 2, 4, 8)] == [4, 2, 1, 1]
    sec = TerrainSection(base_x=16, base_y=0, size_x=16, size_y=8)
    sx, sy, bx, by = section_light_map_scale_bias(sec, 4)
    assert np.isclose(sx, 4 / 73) and np.isclose(sy, 4 / 41)
    assert np.isclose(bx, sx) and np.isclose(by, sy)
    # The section's far edge stops a texel and a padding short of its light-map's end
    assert np.isclose(16 * sx + bx, 1 - (4 * 1 + 1) / 73)


def test_light_map_layout():
    """Each triangle takes its quad's section; its corners are placed relative to that section and
    then into the section's atlas slot. A section with a vertex light-map keeps its index but gets
    no atlas UVs, and quads outside every section get -1."""
    td = _terrain(5, 3)
    td.lighting_resolution = 1
    lm = LightMap(kind=LMT_VECTOR_TEXTURE, coordinate_scale=(0.5, 0.25), coordinate_bias=(0.1, 0.2))
    td.sections = [
        TerrainSection(base_x=0, base_y=0, size_x=2, size_y=2, light_map=lm),
        TerrainSection(base_x=2, base_y=0, size_x=1, size_y=2, light_map=LightMap(kind=LMT_VECTOR_VERTEX)),
    ]
    quads = section_of_quads(td)
    assert quads.tolist() == [[0, 0, 1, -1], [0, 0, 1, -1]]
    geo = terrain_geometry(td)
    face_sec, uv = light_map_layout(td, geo)
    assert len(face_sec) == len(geo.triangles) and uv.shape == (3 * len(geo.triangles), 2)
    corner = geo.grid[geo.triangles]
    qx = corner[:, :, 0].min(1)
    assert np.array_equal(face_sec, np.select([qx < 2, qx < 3], [0, 1], -1))
    sx, sy, bx, by = section_light_map_scale_bias(td.sections[0], 1)
    first = np.flatnonzero(face_sec == 0)
    c = corner[first].reshape(-1, 2).astype(np.float64)
    want = np.stack([(c[:, 0] * sx + bx) * 0.5 + 0.1, (c[:, 1] * sy + by) * 0.25 + 0.2], -1)
    assert np.allclose(uv.reshape(-1, 3, 2)[first].reshape(-1, 2), want)
    assert np.all(uv.reshape(-1, 3, 2)[face_sec != 0] == 0)


def test_terrain_sections_skip_to_the_light_map(monkeypatch):
    """A component's collision vertices, bounding-volume nodes (41 bytes each) and patch bounds
    come before its light-map; one that doesn't parse leaves the section without a light-map."""
    import struct

    from me3_io.binary_reader import BinaryReader

    def body(kind):
        return (struct.pack("<i", 2) + bytes(24) + struct.pack("<i", 1) + bytes(41)
                + struct.pack("<i", 3) + bytes(36) + struct.pack("<i", kind))

    comps = {
        5: (_props(SectionBaseX=16, SectionBaseY=8, TrueSectionSizeX=16, TrueSectionSizeY=8), body(0)),
        6: (_props(TrueSectionSizeX=4, TrueSectionSizeY=4), body(99)),
    }
    exports = {uid: SimpleNamespace(uindex=uid, object_name=f"C{uid}") for uid in comps}
    pkg = SimpleNamespace(name="P")
    monkeypatch.setattr(terrain_mod, "_resolve", lambda p, uid, r: (p, exports[uid]) if uid in exports else None)
    monkeypatch.setattr(terrain_mod, "parse_export_properties", lambda p, e: (comps[e.uindex][0], BinaryReader(comps[e.uindex][1])))
    secs = terrain_mod.terrain_sections(pkg, _props(TerrainComponents=[5, 6, 7]), None)
    assert [(s.base_x, s.base_y, s.size_x, s.size_y) for s in secs] == [(16, 8, 16, 8), (0, 0, 4, 4)]
    assert all(s.light_map is None and s.pkg is pkg for s in secs)
