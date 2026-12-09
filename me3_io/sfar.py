"""Mass Effect 3 DLC .sfar (SFAR archive) reader."""

from __future__ import annotations

import hashlib
import lzma
import os
import struct
from dataclasses import dataclass
from typing import Dict, List, Optional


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

    def _read_entry_bytes(self, entry: SfarEntry) -> bytes:
        usize = entry.uncompressed_size
        if usize == 0:
            return b""
        with open(self.path, "rb") as f:
            f.seek(entry.data_offset)
            if entry.block_size_idx < 0:
                return f.read(usize)

            out = bytearray()
            blk_idx = entry.block_size_idx
            remaining = usize
            while remaining > 0:
                expected_u = min(self._max_block_size, remaining)
                csize = self._block_sizes[blk_idx]
                blk_idx += 1
                if csize == 0 or csize == self._max_block_size or csize == expected_u:
                    # Stored raw: a full block (size 0 or max_block_size), or a final partial
                    # block whose stored size equals its uncompressed size.
                    raw = f.read(expected_u)
                    out.extend(raw)
                else:
                    raw = f.read(csize)
                    out.extend(_decompress_lzma_block(raw, expected_u))
                remaining -= expected_u
            return bytes(out)

    def read_file(self, filename_or_path: str) -> Optional[bytes]:
        key = filename_or_path.replace("\\", "/").lower()
        entry = self.entries_by_path.get(key) or self.entries_by_name.get(key.rsplit("/", 1)[-1])
        if entry is None:
            return None
        return self._read_entry_bytes(entry)

    def list_files(self, suffix: str = "") -> List[str]:
        suf = suffix.lower()
        return [e.path for e in self.entries_by_path.values() if not suf or e.path.lower().endswith(suf)]
