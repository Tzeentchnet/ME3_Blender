"""Material graph archives (me3_io.material_graph): the container, index and column formats with
synthetic bytes, then real lookups when an archive is installed (ME3_GRAPH_ARCHIVES or the add-on's
material_graphs folder; see tools/convert_graph_archives.py), skipped otherwise."""

import lzma
import struct

import pytest

from me3_io import material_graph as mg


def u7(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def s7(text: str) -> bytes:
    raw = text.encode("utf-8")
    return u7(len(raw)) + raw


def test_reader_varints():
    r = mg._Reader(u7(5) + u7(300) + u7(0xFFFFFFFF) + u7(3) + u7(4) + s7("Opaque_MM") + struct.pack("<fi", 0.5, -7))
    assert r.u7() == 5
    assert r.u7() == 300
    assert r.i7() == -1
    assert r.signed() == -2  # zig-zag: 3 -> -2
    assert r.signed() == 2
    assert r.string() == "Opaque_MM"
    assert r.f32() == 0.5 and r.i32() == -7


def test_decode_columns():
    # two blocks, two channels: (field 1, "") in blocks 0 and 1, (field 2, "Material") in block 1 only
    data = (u7(2) + u7(2) + bytes([1]) + s7("") + bytes([2]) + s7("Material")
            + u7(2) + u7(0) + u7(0)    # channel 0 members: 0, then 0 + 0 + 1 = 1
            + u7(1) + u7(1)             # channel 1 members: 1
            + u7(3) + u7(2) + u7(4)     # lengths
            + b"abc" + b"de" + b"fghi")
    blocks = mg._decode_columns(data)
    off = len(data) - 9
    assert blocks[0] == {(1, ""): (off, 3)}
    assert blocks[1] == {(1, ""): (off + 3, 2), (2, "Material"): (off + 5, 4)}


def _index(entries):
    """Index bytes for [(package, [paths])], prefix-compressed against the previous entry."""
    out = bytearray(u7(len(entries)))
    prev_pkg = prev_path = b""
    for pkg, paths in entries:
        raw = pkg.encode()
        pre = next((i for i, (a, b) in enumerate(zip(prev_pkg, raw)) if a != b), min(len(prev_pkg), len(raw)))
        out += u7(pre) + u7(len(raw) - pre) + raw[pre:]
        prev_pkg = raw
        out += u7(len(paths))
        for path in paths:
            raw = path.encode()
            pre = next((i for i, (a, b) in enumerate(zip(prev_path, raw)) if a != b), min(len(prev_path), len(raw)))
            out += u7(pre) + u7(len(raw) - pre) + raw[pre:]
            prev_path = raw
    return bytes(out)


INDEX = _index([
    ("BioT_LevelMaster", ["Materials.Opaque_MM", "Materials.Opaque_MM_2"]),
    ("BioT_LevelMaster", ["Tech_Border_MM"]),
    ("BioT_Volumetric", ["LAG_MM_FalloffSphere_1Sided"]),
])


def test_archive_index():
    a = mg.MaterialGraphArchive(INDEX, b"")
    assert len(a) == 4
    assert a.blocks == [("BioT_LevelMaster", 0), ("BioT_LevelMaster", 1), ("BioT_Volumetric", 0)]
    assert a.index["biot_levelmaster.materials.opaque_mm_2"] == 0
    assert a.index["biot_levelmaster.tech_border_mm"] == 1
    assert "BIOT_VOLUMETRIC.LAG_MM_FalloffSphere_1Sided" in a
    assert a.find("BioT_LevelMaster.Missing") is None


def _write_xz(path, index=INDEX, magic=mg.XZ_MAGIC, version=mg.XZ_VERSION):
    path.write_bytes(lzma.compress(magic + struct.pack("<II", version, len(index)) + index + b"graphs"))


def test_xz_container(tmp_path):
    p = tmp_path / "LE3.graphs.xz"
    _write_xz(p)
    a = mg.MaterialGraphArchive.from_xz(str(p))
    assert len(a) == 4 and a._graphs == b"graphs"
    _write_xz(p, magic=b"NOTGRAPH")
    with pytest.raises(ValueError):
        mg.MaterialGraphArchive.from_xz(str(p))
    _write_xz(p, version=mg.XZ_VERSION + 1)
    with pytest.raises(ValueError):
        mg.MaterialGraphArchive.from_xz(str(p))


def test_archive_lookup(tmp_path, monkeypatch):
    _write_xz(tmp_path / "LE3.graphs.xz")
    monkeypatch.setenv("ME3_GRAPH_ARCHIVES", str(tmp_path))
    monkeypatch.setattr(mg, "_ARCHIVES", {})
    assert mg.archive_folders()[0] == str(tmp_path)
    # the 2012 game is looked up in LE3's archive; unknown keys never are
    assert mg.archive_installed("LE3") and mg.archive_installed("ME3")
    assert not mg.archive_installed("XX")
    assert mg.get_archive("ME3") is mg.get_archive("LE3")
    assert "biot_levelmaster.tech_border_mm" in mg.get_archive("LE3")
    assert mg.find_graph("LE3", "") is None


def test_find_graph_in_the_masters_own_package(monkeypatch):
    """A master read from the package it was made in has a path without that package's name."""
    class Archive:
        graphs = {"biog_a.hvya.mat": "a", "biog_b.mat": "b"}

        def find(self, path):
            return self.graphs.get(path.lower())

    monkeypatch.setattr(mg, "get_archive", lambda key: Archive() if key == "LE1" else None)
    assert mg.find_graph("LE1", "HVYa.MAT") is None
    assert mg.find_graph("LE1", "HVYa.MAT", "BIOG_A") == "a"
    assert mg.find_graph("LE1", "BIOG_A.HVYa.MAT", "BioA_Nor_100") == "a"  # a cooked copy: its own path first
    assert mg.find_graph("LE1", "", "BIOG_A") is None and mg.find_graph("LE2", "HVYa.MAT", "BIOG_A") is None


# ---- real archives ------------------------------------------------------------------------------

def _real(game):
    mg.reset_archives()
    a = mg.get_archive(game)
    if a is None or len(a) < 1000:
        pytest.skip(f"no {game} material graph archive installed")
    return a


def test_real_opaque_mm():
    g = _real("LE3").find("BioT_LevelMaster.Materials.Opaque_MM")
    assert g is not None
    names = g.parameter_names()
    assert {"diffuse", "material_tile", "cubemap_switch", "specular_power"} <= names
    diffuse = g.props["DiffuseColor"]
    assert diffuse["__struct__"] == "ColorMaterialInput"
    assert g.expression(diffuse["Expression"]).cls == "MaterialExpressionStaticSwitchParameter"


def test_real_spec_power_le2():
    # the second game's turian head scales its Phong power by BioSpecPower like the other two games
    g = _real("LE2").find("BIOG_Humanoid_MASTER_MTR_R.Turian.TUR_HED_PRO_MASTER_MAT")
    assert g is not None
    sp = g.expression(g.props["SpecularPower"]["Expression"])
    assert sp.cls == "BioMaterialExpressionSpecPower"
    assert g.expression(sp.props["Input"]["Expression"]).cls == "MaterialExpressionAdd"
