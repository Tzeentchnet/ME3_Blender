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


@pytest.mark.parametrize("name", ["BioD_Test.pcc", "Textures_DLC_CON_Test.tfc", "Raw.bin", "Empty.bin"])
def test_ranged_reads_match_whole_file(archive, name):
    sfar, files = archive
    data = next(d for p, (d, _m) in files.items() if p.endswith(name))
    n = len(data)
    ranges = [(0, 10), (MAX_BLOCK - 5, 10), (MAX_BLOCK, MAX_BLOCK), (1, 2 * MAX_BLOCK + 7),
              (n - 3, 100), (0, n), (n, 5), (n + 10, 5), (7, 0)]
    for off, size in ranges:
        assert sfar.read_file_range(name, off, size) == data[off:off + size], (off, size)
    # Repeat reads come from the block cache and must match too.
    assert sfar.read_file_range(name, 1, 2 * MAX_BLOCK + 7) == data[1:2 * MAX_BLOCK + 8]


def test_block_cache_is_bounded(archive):
    sfar, _files = archive
    sfar.block_cache_size = 2
    for off in range(0, 3 * MAX_BLOCK, MAX_BLOCK // 2):
        sfar.read_file_range("Textures_DLC_CON_Test.tfc", off, 16)
    assert len(sfar._block_cache) <= 2
    assert sfar.read_file_range("missing.tfc", 0, 4) is None


def test_bad_magic(tmp_path):
    p = tmp_path / "bad.sfar"
    p.write_bytes(b"\0" * 64)
    with pytest.raises(ValueError):
        SfarArchive(str(p))
