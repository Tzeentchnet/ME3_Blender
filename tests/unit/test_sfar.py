"""SfarArchive block logic against synthetic DLC archives."""

import os

import pytest

from me3_io.sfar import SfarArchive
from synth import build_sfar

MAX_BLOCK = 0x10000


@pytest.fixture()
def archive(tmp_path):
    rng = os.urandom
    files = {
        # 2.5 blocks of compressible data: LZMA blocks, the last one partial
        "/BIOGame/DLC/DLC_CON_Test/CookedPCConsole/BioD_Test.pcc": (b"ME3!" * (MAX_BLOCK * 5 // 8), "lzma"),
        # Incompressible: full blocks stored with size 0, partial tail stored with its own size
        "/BIOGame/DLC/DLC_CON_Test/CookedPCConsole/Textures_DLC_CON_Test.tfc": (rng(MAX_BLOCK * 2 + 1234), "lzma"),
        # Whole file stored without a block table entry
        "/BIOGame/DLC/DLC_CON_Test/CookedPCConsole/Raw.bin": (b"raw-data" * 100, "raw"),
        "/BIOGame/DLC/DLC_CON_Test/CookedPCConsole/Empty.bin": (b"", "raw"),
    }
    path = tmp_path / "Default.sfar"
    path.write_bytes(build_sfar(files, max_block=MAX_BLOCK))
    return SfarArchive(str(path)), files


def test_reads_every_block_kind(archive):
    sfar, files = archive
    for p, (data, _mode) in files.items():
        assert sfar.read_file(p) == data, p


def test_lookup_by_name_and_listing(archive):
    sfar, files = archive
    assert sfar.read_file("biod_test.pcc") == files["/BIOGame/DLC/DLC_CON_Test/CookedPCConsole/BioD_Test.pcc"][0]
    assert sfar.read_file("BIOGame\\DLC\\DLC_CON_Test\\CookedPCConsole\\Raw.bin") is not None
    assert sfar.read_file("missing.pcc") is None
    assert sorted(sfar.list_files(".pcc")) == ["/BIOGame/DLC/DLC_CON_Test/CookedPCConsole/BioD_Test.pcc"]
    assert len(sfar.list_files()) == len(files)


def test_bad_magic(tmp_path):
    p = tmp_path / "bad.sfar"
    p.write_bytes(b"\0" * 64)
    with pytest.raises(ValueError):
        SfarArchive(str(p))
