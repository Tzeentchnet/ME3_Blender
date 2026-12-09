"""ME3Package against synthetic .pcc files, plain and zlib-chunked."""

import struct

import pytest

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
