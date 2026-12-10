"""ME3Package against synthetic .pcc files, plain and zlib-chunked."""

import struct

import pytest

from me3_io import oodle
from me3_io.game import LE1, LE2, LE3, ME3, UnsupportedGameError
from me3_io.package import ME3Package
from synth import PccBuilder


def _sample(compressed: bool, big: bool = False) -> bytes:
    b = PccBuilder()
    cls_tex = b.add_import("Engine", "Class", "Texture2D")
    cls_pkg = b.add_import("Core", "Class", "Package")
    cls_mesh = b.add_import("Engine", "Class", "StaticMesh")
    group = b.add_export(cls_pkg, "BioT_LevelMaster")
    b.add_export(cls_tex, "Tech_Norm01", data=b"\0" * 4, outer=group)
    b.add_export(cls_mesh, "Crate", data=(b"\x5a" * 300_000) if big else b"\0" * 4)
    b.add_export(cls_mesh, "Crate", data=b"\0" * 4, number=2)  # Crate_1
    return b.build(compressed=compressed)


@pytest.mark.parametrize("compressed", [False, True])
def test_tables_and_paths(tmp_path, compressed):
    path = tmp_path / "BioA_Test.pcc"
    path.write_bytes(_sample(compressed))
    pkg = ME3Package(str(path))
    assert pkg.name == "BioA_Test"
    assert (pkg.version, pkg.licensee_version) == (684, 194)
    assert [e.object_name for e in pkg.exports] == ["BioT_LevelMaster", "Tech_Norm01", "Crate", "Crate"]
    assert [e.class_name for e in pkg.exports] == ["Package", "Texture2D", "StaticMesh", "StaticMesh"]
    assert pkg.get_full_object_path(2) == "BioT_LevelMaster.Tech_Norm01"
    assert pkg.get_full_object_path(4) == "Crate_1"
    assert pkg.find_export_by_path("biot_levelmaster.tech_norm01").uindex == 2
    assert [e.uindex for e in pkg.find_exports_by_class("StaticMesh")] == [3, 4]
    assert pkg.get_import(-1).object_name == "Texture2D" and pkg.get_import(-4) is None
    assert pkg.get_export(0) is None and pkg.get_export(5) is None


def test_multi_block_chunk_and_raw_bytes(tmp_path):
    raw = _sample(compressed=True, big=True)  # body > one 0x20000 block
    pkg = ME3Package("BioA_Big.pcc", raw_bytes=raw)
    crate = pkg.find_exports_by_class("StaticMesh")[0]
    assert bytes(pkg.get_export_bytes(crate)) == b"\x5a" * 300_000


def test_canonical_keys_share_cooked_copies():
    # A shared asset copied under a Package export has the same key in every package;
    # an object owned by the package itself is qualified with the package name.
    a = ME3Package("BioA_One.pcc", raw_bytes=_sample(False))
    b = ME3Package("BioA_Two.pcc", raw_bytes=_sample(True))
    assert a.canonical_object_key(2) == b.canonical_object_key(2) == "biot_levelmaster.tech_norm01|texture2d"
    assert a.canonical_object_key(3) == "bioa_one.crate|staticmesh"
    assert a.canonical_object_key(3) != b.canonical_object_key(3)


def test_bad_magic_and_unsupported_compression():
    with pytest.raises(ValueError):
        ME3Package("x.pcc", raw_bytes=b"\0" * 64)
    raw = bytearray(_sample(True))
    # compression_flags sits just before the chunk count and the 16-byte chunk record
    pos = raw.index(struct.pack("<Ii", 1, 1))
    raw[pos:pos + 4] = struct.pack("<I", 2)  # LZO: never used by ME3 PC
    with pytest.raises(NotImplementedError):
        ME3Package("x.pcc", raw_bytes=bytes(raw))


@pytest.mark.parametrize("version, licensee, game", [(684, 194, ME3), (684, 171, LE1), (684, 168, LE2), (685, 205, LE3)])
def test_game_headers(version, licensee, game):
    """The header differs per game (only the third has a PackageTypeId); the tables read the same."""
    b = PccBuilder()
    cls_mesh = b.add_import("Engine", "Class", "StaticMesh")
    b.add_export(cls_mesh, "Crate", data=b"\x11" * 8)
    pkg = ME3Package("BIOA_Test.pcc", raw_bytes=b.build(version=version, licensee=licensee))
    assert pkg.game is game and (pkg.version, pkg.licensee_version) == (version, licensee)
    assert [e.class_name for e in pkg.exports] == ["StaticMesh"]
    assert bytes(pkg.get_export_bytes(pkg.exports[0])) == b"\x11" * 8


def test_unsupported_game_is_named():
    raw = PccBuilder().build(version=491, licensee=1008)
    with pytest.raises(UnsupportedGameError, match="Mass Effect 1 \\(2007\\)"):
        ME3Package("BIOA_STA00.SFM", raw_bytes=raw)


def test_oodle_package_blocks(monkeypatch):
    """A Legendary Edition package: compression flag 0x400, blocks handed to the Oodle decoder.

    The game's library can't be shipped with the tests, so zlib stands in for it."""
    import zlib

    calls = []

    def fake_decompress_into(data, out, offset, size):
        dec = zlib.decompress(bytes(data))
        assert len(dec) == size
        out[offset:offset + size] = dec
        calls.append(size)

    monkeypatch.setattr(oodle, "is_available", lambda: True)
    monkeypatch.setattr(oodle, "decompress_into", fake_decompress_into)
    b = PccBuilder()
    cls_mesh = b.add_import("Engine", "Class", "StaticMesh")
    b.add_export(cls_mesh, "Crate", data=bytes(range(256)) * 2000)
    raw = b.build(compressed=True, block_size=0x40000, version=684, licensee=171, compression_flag=0x400)
    pkg = ME3Package("BIOA_Test.pcc", raw_bytes=raw)
    assert pkg.game is LE1 and pkg.compression_flags == 0x400
    assert bytes(pkg.get_export_bytes(pkg.exports[0])) == bytes(range(256)) * 2000
    # Two blocks, the first a full 256 KiB. They decode on a thread pool, in either order.
    assert len(calls) == 2 and max(calls) == 0x40000


def test_oodle_missing_is_explained(monkeypatch, tmp_path):
    monkeypatch.delenv(oodle.ENV_VAR, raising=False)
    monkeypatch.setattr(oodle, "_candidates", [])
    monkeypatch.setattr(oodle, "_decompress", None)
    assert not oodle.is_available()
    with pytest.raises(oodle.OodleUnavailableError, match="oo2core_8_win64.dll"):
        oodle.decompress(b"\0" * 8, 16)
    # The library is looked for next to the game a package belongs to
    lib = tmp_path / "Game" / "ME2" / "Binaries" / "Win64" / "oo2core_8_win64.dll"
    lib.parent.mkdir(parents=True)
    lib.write_bytes(b"")
    pcc = tmp_path / "Game" / "ME2" / "BioGame" / "DLC" / "DLC_X" / "CookedPCConsole" / "A.pcc"
    assert oodle.find_library_near(str(pcc)) == str(lib)
    # ... and in the other games of the same Legendary Edition folder
    assert oodle.find_library_near(str(tmp_path / "Game" / "ME1" / "BioGame" / "CookedPCConsole" / "B.pcc")) == str(lib)
    assert oodle.find_library_near(str(tmp_path / "elsewhere" / "C.pcc")) == ""
