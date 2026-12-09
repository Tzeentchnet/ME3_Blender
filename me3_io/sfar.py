"""Mass Effect 3 DLC .sfar (SFAR archive) reader."""

from __future__ import annotations

import hashlib
import lzma
import os
import struct
from collections import OrderedDict
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


SFAR_MAGIC = 0x53464152
SFAR_FILELIST_MD5 = bytes.fromhex("b55019cbf9d3da65d55b321c0019697c")


def _decompress_lzma_block(raw: bytes, size: int) -> bytes:
    """Decode one SFAR block: 5 LZMA property bytes, then the stream (no 8-byte size field).

    Wrapped as an .lzma ("alone") stream of unknown size and decoded up to `size` bytes, so
    streams with or without an end-of-stream marker both work.
    """
    alone = raw[:5] + b"\xff" * 8 + raw[5:]
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(alone, max_length=size)
    if len(dec) != size:
        raise ValueError(f"SFAR block decoded to {len(dec)} bytes, expected {size}")
    return dec


@dataclass(slots=True)
class SfarEntry:
    md5: bytes
    block_size_idx: int
    uncompressed_size: int
    data_offset: int
    path: str = ""


class SfarArchive:
    """Reads files on demand from an ME3 DLC Default.sfar archive."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.entries_by_md5: Dict[bytes, SfarEntry] = {}
        self.entries_by_name: Dict[str, SfarEntry] = {}  # lower basename -> entry
        self.entries_by_path: Dict[str, SfarEntry] = {}  # lower normalized path -> entry
        self._block_sizes: List[int] = []
        self._max_block_size: int = 65536
        self._comp_type: int = 0
        # Per-entry file offsets of each block, built on first ranged read.
        self._block_offsets: Dict[bytes, List[int]] = {}
        # (entry md5, block number) -> decompressed block. TFC reads ask for one texture
        # mip at a time, often from neighbouring offsets, so a few blocks go a long way.
        self._block_cache: "OrderedDict[Tuple[bytes, int], bytes]" = OrderedDict()
        self.block_cache_size = 64  # blocks; 64 x 64 KiB = 4 MiB
        self._read_header()

    def _read_header(self) -> None:
        with open(self.path, "rb") as f:
            hdr = f.read(32)
            if len(hdr) < 32:
                raise ValueError(f"Truncated SFAR header: {self.path}")
            magic, ver, data_off, entry_off, file_cnt, blk_off, max_blk, comp_type = struct.unpack_from("<IIIIIIII", hdr, 0)
            if magic != SFAR_MAGIC:
                raise ValueError(f"Invalid SFAR magic {magic:#x} in {self.path}")
            self._max_block_size = max_blk
            self._comp_type = comp_type

            f.seek(entry_off)
            raw_entries = f.read(file_cnt * 30)
            entries: List[SfarEntry] = []
            for i in range(file_cnt):
                off = i * 30
                md5 = raw_entries[off:off + 16]
                blk_idx = struct.unpack_from("<i", raw_entries, off + 16)[0]
                usize = int.from_bytes(raw_entries[off + 20:off + 25], "little")
                doff = int.from_bytes(raw_entries[off + 25:off + 30], "little")
                entry = SfarEntry(md5=md5, block_size_idx=blk_idx, uncompressed_size=usize, data_offset=doff)
                entries.append(entry)
                self.entries_by_md5[md5] = entry

            # Read block size table up to data_off
            num_blocks = (data_off - blk_off) // 2
            f.seek(blk_off)
            raw_blks = f.read(num_blocks * 2)
            self._block_sizes = list(struct.unpack_from(f"<{num_blocks}H", raw_blks, 0))

        # Decode internal file list if present
        fl_entry = self.entries_by_md5.get(SFAR_FILELIST_MD5)
        if fl_entry is not None:
            fl_bytes = self._read_entry_bytes(fl_entry)
            text = fl_bytes.decode("utf-8", errors="replace")
            for line in text.splitlines():
                p = line.strip()
                if not p:
                    continue
                md5 = hashlib.md5(p.lower().encode("ascii", errors="ignore")).digest()
                entry = self.entries_by_md5.get(md5)
                if entry is not None:
                    entry.path = p
                    norm = p.replace("\\", "/").lower()
                    self.entries_by_path[norm] = entry
                    base = norm.rsplit("/", 1)[-1]
                    self.entries_by_name[base] = entry

    def _block_is_stored(self, csize: int, expected_u: int) -> bool:
        # Stored raw: a full block (size 0 or max_block_size), or a final partial block
        # whose stored size equals its uncompressed size.
        return csize == 0 or csize == self._max_block_size or csize == expected_u

    def _entry_block_offsets(self, entry: SfarEntry) -> List[int]:
        """File offset of every block of a block-compressed entry, plus the end offset."""
        offs = self._block_offsets.get(entry.md5)
        if offs is None:
            offs = [entry.data_offset]
            remaining = entry.uncompressed_size
            blk_idx = entry.block_size_idx
            pos = entry.data_offset
            while remaining > 0:
                expected_u = min(self._max_block_size, remaining)
                csize = self._block_sizes[blk_idx]
                pos += expected_u if self._block_is_stored(csize, expected_u) else csize
                offs.append(pos)
                blk_idx += 1
                remaining -= expected_u
            self._block_offsets[entry.md5] = offs
        return offs

    def _decode_block(self, f, entry: SfarEntry, n: int, offs: List[int]) -> bytes:
        expected_u = min(self._max_block_size, entry.uncompressed_size - n * self._max_block_size)
        csize = self._block_sizes[entry.block_size_idx + n]
        f.seek(offs[n])
        if self._block_is_stored(csize, expected_u):
            return f.read(expected_u)
        return _decompress_lzma_block(f.read(csize), expected_u)

    def _read_entry_bytes(self, entry: SfarEntry) -> bytes:
        usize = entry.uncompressed_size
        if usize == 0:
            return b""
        with open(self.path, "rb") as f:
            if entry.block_size_idx < 0:
                f.seek(entry.data_offset)
                return f.read(usize)
            offs = self._entry_block_offsets(entry)
            return b"".join(self._decode_block(f, entry, n, offs) for n in range(len(offs) - 1))

    def _read_entry_range(self, entry: SfarEntry, offset: int, size: int) -> bytes:
        usize = entry.uncompressed_size
        if offset < 0 or size <= 0 or offset >= usize:
            return b""
        end = min(usize, offset + size)
        with open(self.path, "rb") as f:
            if entry.block_size_idx < 0:
                f.seek(entry.data_offset + offset)
                return f.read(end - offset)
            offs = self._entry_block_offsets(entry)
            bs = self._max_block_size
            parts: List[bytes] = []
            for n in range(offset // bs, (end - 1) // bs + 1):
                key = (entry.md5, n)
                block = self._block_cache.get(key)
                if block is None:
                    block = self._decode_block(f, entry, n, offs)
                    self._block_cache[key] = block
                    while len(self._block_cache) > self.block_cache_size:
                        self._block_cache.popitem(last=False)
                else:
                    self._block_cache.move_to_end(key)
                lo = max(offset - n * bs, 0)
                hi = min(end - n * bs, len(block))
                parts.append(block[lo:hi])
            return b"".join(parts)

    def _lookup(self, filename_or_path: str) -> Optional[SfarEntry]:
        key = filename_or_path.replace("\\", "/").lower()
        return self.entries_by_path.get(key) or self.entries_by_name.get(key.rsplit("/", 1)[-1])

    def read_file(self, filename_or_path: str) -> Optional[bytes]:
        entry = self._lookup(filename_or_path)
        if entry is None:
            return None
        return self._read_entry_bytes(entry)

    def read_file_range(self, filename_or_path: str, offset: int, size: int) -> Optional[bytes]:
        """Read `size` bytes at `offset` of a file, decompressing only the blocks it spans."""
        entry = self._lookup(filename_or_path)
        if entry is None:
            return None
        return self._read_entry_range(entry, offset, size)

    def list_files(self, suffix: str = "") -> List[str]:
        suf = suffix.lower()
        return [e.path for e in self.entries_by_path.values() if not suf or e.path.lower().endswith(suf)]
