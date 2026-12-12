"""Writers for small synthetic ME3 files: .pcc packages, tagged properties and .sfar archives.

They follow the layouts in docs/file-formats.md closely enough for the readers in me3_io,
so the readers can be tested without game data.
"""

from __future__ import annotations

import hashlib
import lzma
import struct
import zlib
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

PCC_MAGIC = 0x9E2A83C1
PKG_STORE_COMPRESSED = 0x02000000
SFAR_MAGIC = 0x53464152
SFAR_FILELIST_MD5 = bytes.fromhex("b55019cbf9d3da65d55b321c0019697c")


def fstring(s: str) -> bytes:
    raw = s.encode("latin1") + b"\0"
    return struct.pack("<i", len(raw)) + raw


def fstring_utf16(s: str) -> bytes:
    raw = s.encode("utf-16le") + b"\0\0"
    return struct.pack("<i", -(len(raw) // 2)) + raw


# ---------------------------------------------------------------------------
# Packages
# ---------------------------------------------------------------------------


@dataclass
class _Export:
    class_index: int
    outer: int
    name: str
    number: int
    archetype: int
    flags: int
    data: bytes
    export_flags: int = 0  # 1: EF_ForcedExport (a cooked copy's source package)


@dataclass
class PccBuilder:
    names: List[str] = field(default_factory=lambda: ["None"])
    imports: List[Tuple[str, str, int, str]] = field(default_factory=list)  # class pkg, class, outer, name
    exports: List[_Export] = field(default_factory=list)

    def name(self, s: str) -> int:
        if s not in self.names:
            self.names.append(s)
        return self.names.index(s)

    def fname(self, s: str, number: int = 0) -> bytes:
        return struct.pack("<ii", self.name(s), number)

    def add_import(self, class_package: str, class_name: str, object_name: str, outer: int = 0) -> int:
        for s in (class_package, class_name, object_name):
            self.name(s)
        self.imports.append((class_package, class_name, outer, object_name))
        return -len(self.imports)

    def add_export(
        self,
        class_index: int,
        name: str,
        data: bytes = b"",
        outer: int = 0,
        flags: int = 0,
        archetype: int = 0,
        number: int = 0,
        export_flags: int = 0,
    ) -> int:
        self.name(name)
        self.exports.append(_Export(class_index, outer, name, number, archetype, flags, data, export_flags))
        return len(self.exports)

    def build(
        self,
        compressed: bool = False,
        block_size: int = 0x20000,
        version: int = 684,
        licensee: int = 194,
        compression_flag: int = 1,
    ) -> bytes:
        """`version` / `licensee` pick the game (684/194 Mass Effect 3; the Legendary Edition:
        684/171, 684/168, 685/205). `compression_flag` is written for a compressed package
        (1 zlib, 0x400 Oodle); its blocks are zlib either way, so a test of the Oodle path
        swaps the decoder for zlib."""
        # Only the third game's header has a PackageTypeId after the package flags
        has_type_id = licensee in (194, 205)

        # Body: name table, import table, export table, export data. Offsets are absolute
        # in the (decompressed) package buffer, which starts with the header.
        def header(name_off: int, imp_off: int, exp_off: int, chunks: List[Tuple[int, int, int, int]]) -> bytes:
            h = struct.pack("<IHHi", PCC_MAGIC, version, licensee, 0)
            h += fstring("None")
            h += struct.pack("<I", PKG_STORE_COMPRESSED if compressed else 0)
            if has_type_id:
                h += struct.pack("<I", 0)
            h += struct.pack(
                "<8i",
                len(self.names), name_off, len(self.exports), exp_off, len(self.imports), imp_off, 0, 0,
            )
            h += b"\0" * 12 + b"\0" * 16  # 3 unknown int32s, package GUID
            h += struct.pack("<i", 0)  # generation count
            h += struct.pack("<ii", 0, 0) + b"\0" * 8  # engine, cooker, unknown
            h += struct.pack("<Ii", compression_flag if compressed else 0, len(chunks))
            for c in chunks:
                h += struct.pack("<IIII", *c)
            return h

        chunk_count = 1 if compressed else 0
        hdr_len = len(header(0, 0, 0, [(0, 0, 0, 0)] * chunk_count))
        name_tbl = b"".join(fstring(n) for n in self.names)
        imp_tbl = b"".join(
            struct.pack("<iiiiiii", self.name(cp), 0, self.name(cl), 0, outer, self.name(nm), 0)
            for cp, cl, outer, nm in self.imports
        )
        exp_entry_size = 4 * 6 + 8 + 4 * 4 + 16 + 4
        name_off = hdr_len
        imp_off = name_off + len(name_tbl)
        exp_off = imp_off + len(imp_tbl)
        data_off = exp_off + exp_entry_size * len(self.exports)
        exp_tbl = b""
        blobs = b""
        for e in self.exports:
            exp_tbl += struct.pack(
                "<iiiiiiQIIii",
                e.class_index, 0, e.outer, self.name(e.name), e.number, e.archetype, e.flags,
                len(e.data), data_off + len(blobs), e.export_flags, 0,
            )
            exp_tbl += b"\0" * 16 + struct.pack("<I", 0)
            blobs += e.data
        body = name_tbl + imp_tbl + exp_tbl + blobs

        if not compressed:
            return header(name_off, imp_off, exp_off, []) + body

        blocks = [body[i:i + block_size] for i in range(0, len(body), block_size)] or [b""]
        comp = [zlib.compress(b) for b in blocks]
        chunk_hdr = struct.pack("<IIII", PCC_MAGIC, block_size, sum(map(len, comp)), len(body))
        chunk_hdr += b"".join(struct.pack("<II", len(c), len(b)) for c, b in zip(comp, blocks))
        chunk = chunk_hdr + b"".join(comp)
        coff = hdr_len
        return header(name_off, imp_off, exp_off, [(hdr_len, len(body), coff, len(chunk))]) + chunk


# ---------------------------------------------------------------------------
# Tagged properties
# ---------------------------------------------------------------------------


class Props:
    """Builds a tagged property list against a PccBuilder's name table."""

    def __init__(self, pcc: PccBuilder) -> None:
        self.pcc = pcc
        self.buf = b""

    def _tag(self, name: str, ptype: str, size: int, index: int = 0) -> bytes:
        return self.pcc.fname(name) + self.pcc.fname(ptype) + struct.pack("<ii", size, index)

    def int(self, name: str, v: int, index: int = 0) -> "Props":
        self.buf += self._tag(name, "IntProperty", 4, index) + struct.pack("<i", v)
        return self

    def float(self, name: str, v: float, index: int = 0) -> "Props":
        self.buf += self._tag(name, "FloatProperty", 4, index) + struct.pack("<f", v)
        return self

    def bool(self, name: str, v: bool) -> "Props":
        self.buf += self._tag(name, "BoolProperty", 0) + bytes([1 if v else 0])
        return self

    def object(self, name: str, uindex: int) -> "Props":
        self.buf += self._tag(name, "ObjectProperty", 4) + struct.pack("<i", uindex)
        return self

    def name(self, name: str, value: str) -> "Props":
        self.buf += self._tag(name, "NameProperty", 8) + self.pcc.fname(value)
        return self

    def str(self, name: str, value: str) -> "Props":
        raw = fstring(value)
        self.buf += self._tag(name, "StrProperty", len(raw)) + raw
        return self

    def str16(self, name: str, value: str) -> "Props":
        raw = fstring_utf16(value)
        self.buf += self._tag(name, "StrProperty", len(raw)) + raw
        return self

    def enum(self, name: str, enum_type: str, value: str) -> "Props":
        self.buf += self._tag(name, "ByteProperty", 8) + self.pcc.fname(enum_type) + self.pcc.fname(value)
        return self

    def struct(self, name: str, struct_type: str, payload: bytes) -> "Props":
        self.buf += self._tag(name, "StructProperty", len(payload)) + self.pcc.fname(struct_type) + payload
        return self

    def array(self, name: str, count: int, payload: bytes) -> "Props":
        body = struct.pack("<i", count) + payload
        self.buf += self._tag(name, "ArrayProperty", len(body)) + body
        return self

    def end(self) -> bytes:
        return self.buf + self.pcc.fname("None")


# ---------------------------------------------------------------------------
# SFAR archives
# ---------------------------------------------------------------------------


def _lzma_block(data: bytes) -> bytes:
    """ME3 SFAR block: 5 LZMA property bytes then the raw stream (no 8-byte size)."""
    alone = lzma.compress(data, format=lzma.FORMAT_ALONE)
    return alone[:5] + alone[13:]


def build_sfar(files: Dict[str, Tuple[bytes, str]], max_block: int = 0x10000) -> bytes:
    """Build an SFAR. files maps path -> (data, mode), mode 'lzma' (blocks, stored when that is
    not smaller) or 'raw' (no block table entry). A file list entry is added automatically."""
    entries: List[Tuple[bytes, int, int, bytes]] = []  # md5, block index, size, stored bytes
    block_sizes: List[int] = []

    def add(md5: bytes, data: bytes, mode: str) -> None:
        if mode == "raw":
            entries.append((md5, -1, len(data), data))
            return
        first = len(block_sizes)
        stored = b""
        for i in range(0, max(1, len(data)), max_block):
            chunk = data[i:i + max_block]
            comp = _lzma_block(chunk)
            if len(comp) < len(chunk):
                block_sizes.append(len(comp))
                stored += comp
            else:
                # Stored blocks: a full block is written with size 0, a partial tail with its own size
                block_sizes.append(0 if len(chunk) == max_block else len(chunk))
                stored += chunk
        entries.append((md5, first, len(data), stored))

    file_list = "\r\n".join(files).encode("utf-8")
    add(SFAR_FILELIST_MD5, file_list, "lzma")
    for path, (data, mode) in files.items():
        add(hashlib.md5(path.lower().encode("ascii")).digest(), data, mode)

    entry_off = 32
    blk_off = entry_off + 30 * len(entries)
    data_off = blk_off + 2 * len(block_sizes)
    out = struct.pack("<8I", SFAR_MAGIC, 0x10000, data_off, entry_off, len(entries), blk_off, max_block, 0x6C7A6D61)
    blobs = b""
    for md5, blk, size, stored in entries:
        out += md5 + struct.pack("<i", blk) + size.to_bytes(5, "little") + (data_off + len(blobs)).to_bytes(5, "little")
        blobs += stored
    out += struct.pack(f"<{len(block_sizes)}H", *block_sizes)
    return out + blobs
