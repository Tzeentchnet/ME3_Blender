"""Mass Effect (.pcc) Unreal Engine 3 package reader: ME3 (684 / 194) and the Legendary Edition."""

from __future__ import annotations

import io
import os
import struct
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

from . import oodle
from .binary_reader import BinaryReader, FName
from .game import PCC_MAGIC, GameProfile, profile_for_versions


PKG_STORE_COMPRESSED = 0x02000000

COMPRESSION_NONE = 0
COMPRESSION_ZLIB = 0x1
COMPRESSION_OODLE = 0x400  # Legendary Edition

RF_HAS_STACK = 0x0200000000000000
RF_CLASS_DEFAULT_OBJECT = 0x0000001000000000


@dataclass(slots=True)
class ImportEntry:
    uindex: int  # Negative 1-based index: -(i + 1)
    class_package: str
    class_name: str
    outer_index: int
    object_name: str
    object_number: int


@dataclass(slots=True)
class ExportEntry:
    uindex: int  # Positive 1-based index: i + 1
    class_index: int
    super_index: int
    outer_index: int
    object_name: str
    object_number: int
    archetype_index: int
    object_flags: int
    serial_size: int
    serial_offset: int
    export_flags: int
    package_flags: int
    class_name: str = ""


@dataclass(slots=True)
class _Summary:
    """Where the tables are in the decompressed package, and its compressed chunks."""

    name_count: int = 0
    name_offset: int = 0
    export_count: int = 0
    export_offset: int = 0
    import_count: int = 0
    import_offset: int = 0
    # (uncompressed offset, uncompressed size, compressed offset, compressed size)
    chunks: List[Tuple[int, int, int, int]] = field(default_factory=list)


# Bytes read for a package summary when reading only its tables (more is read when it is longer)
_SUMMARY_READ = 1 << 16


_POOL: Optional[ThreadPoolExecutor] = None


def _decompress_pool() -> ThreadPoolExecutor:
    global _POOL
    if _POOL is None:
        _POOL = ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1), thread_name_prefix="me3_zlib")
    return _POOL


class ME3Package:
    """A decompressed Mass Effect .pcc package (the name predates Legendary Edition support).

    `game` is the profile of the game it was cooked for, read from the header versions.
    """

    def __init__(self, path: str, raw_bytes: Optional[bytes] = None, tables_only: bool = False) -> None:
        """`tables_only`: read just the name, import and export tables (decoding only the blocks
        that hold them), for indexing a whole install; the exports' data is then not available."""
        self.path = path
        self.name = os.path.splitext(os.path.basename(path))[0]
        self.tables_only = tables_only

        self.game: GameProfile = None  # type: ignore[assignment]  # set by _parse
        self.version: int = 0
        self.licensee_version: int = 0
        self.package_flags: int = 0
        self.total_header_size: int = 0
        self.engine_version: int = 0
        self.cooker_version: int = 0
        self.compression_flags: int = 0

        self.names: List[str] = []
        self.imports: List[ImportEntry] = []
        self.exports: List[ExportEntry] = []
        self._buffer: bytes = b""
        self._exports_by_class: Dict[str, List[ExportEntry]] = {}
        self._exports_by_path: Dict[str, ExportEntry] = {}
        self._canon_keys: Dict[int, str] = {}
        self._path_cache: Dict[int, str] = {}
        # Derived data readers keep with the package, so it lives exactly as long (level.actor_index)
        self.memo: Dict[str, object] = {}

        if tables_only:
            try:
                if raw_bytes is not None:
                    self._parse_tables_only(io.BytesIO(raw_bytes))
                else:
                    with open(path, "rb") as f:
                        self._parse_tables_only(f)
                return
            except (EOFError, struct.error, IndexError):
                # The tables ran past the blocks read for them (a header size that understates
                # them): read the whole package, then drop its data
                self.names, self.imports, self.exports = [], [], []
                self._exports_by_class, self._exports_by_path, self._path_cache = {}, {}, {}
        if raw_bytes is None:
            with open(path, "rb") as f:
                raw_bytes = f.read()
        self._parse(raw_bytes)

    def _read_summary(self, r: BinaryReader) -> "_Summary":
        """The package summary up to the compressed chunk table; sets the header fields."""
        sig = r.read_u32()
        if sig != PCC_MAGIC:
            raise ValueError(f"Invalid PCC magic {sig:#x} in {self.path}")

        self.version = r.read_u16()
        self.licensee_version = r.read_u16()
        self.game = profile_for_versions(self.version, self.licensee_version, self.path)
        self.total_header_size = r.read_i32()
        _folder_name = r.read_fstring()
        self.package_flags = r.read_u32()
        if self.game.package_type_id:
            _package_type_id = r.read_u32()

        sm = _Summary()
        sm.name_count = r.read_i32()
        sm.name_offset = r.read_i32()
        sm.export_count = r.read_i32()
        sm.export_offset = r.read_i32()
        sm.import_count = r.read_i32()
        sm.import_offset = r.read_i32()
        _depends_offset = r.read_i32()
        _unk_offset = r.read_i32()

        r.skip(12)  # 3 unknown int32s (0, 0, 0)
        _guid = r.read_guid()

        gen_count = r.read_i32()
        r.skip(gen_count * 12)  # ExportCount, NameCount, NetObjectCount

        self.engine_version = r.read_i32()
        self.cooker_version = r.read_i32()
        r.skip(8)  # unknown / package source fields before compression flags

        self.compression_flags = r.read_u32()
        chunk_count = r.read_i32()
        if (self.package_flags & PKG_STORE_COMPRESSED) and chunk_count > 0:
            sm.chunks = [r.unpack("<IIII") for _ in range(chunk_count)]
        return sm

    def _decode_blocks(self, buf: bytearray, blocks: List[Tuple[int, bytes, int]]) -> None:
        """Decompress (output offset, compressed bytes, size) blocks into `buf`."""
        if self.compression_flags == COMPRESSION_ZLIB:
            # zlib releases the GIL, so a package's blocks decompress in parallel.
            decoded = _decompress_pool().map(zlib.decompress, [b[1] for b in blocks])
            for (out_pos, _comp, bu), dec in zip(blocks, decoded):
                if len(dec) != bu:
                    raise ValueError(f"Chunk block size mismatch: {len(dec)} != {bu}")
                buf[out_pos:out_pos + bu] = dec
        elif self.compression_flags == COMPRESSION_OODLE:
            if not oodle.is_available():
                near = oodle.find_library_near(self.path)
                if near:
                    oodle.register_library(near)
            # Blocks decode straight into the package buffer, in parallel (ctypes releases the GIL)
            list(_decompress_pool().map(lambda b: oodle.decompress_into(b[1], buf, b[0], b[2]), blocks))
        elif self.compression_flags == COMPRESSION_NONE:
            for out_pos, comp, bu in blocks:
                buf[out_pos:out_pos + bu] = comp
        else:
            # 2 = LZO, 4 = LZX, 8 = LZMA: the 2007 / 2010 games and console builds
            raise NotImplementedError(f"Unsupported PCC compression_flags={self.compression_flags} in {self.path}")

    def _parse(self, raw: bytes) -> None:
        sm = self._read_summary(BinaryReader(raw))
        if sm.chunks:
            max_end = max(uoff + usize for uoff, usize, _, _ in sm.chunks)
            buf = bytearray(max_end)
            blocks: List[Tuple[int, bytes, int]] = []  # (output offset, compressed bytes, size)
            for uoff, usize, coff, _csize in sm.chunks:
                cr = BinaryReader(raw, coff)
                csig = cr.read_u32()
                if csig != PCC_MAGIC:
                    raise ValueError(f"Invalid chunk signature {csig:#x} in {self.path}")
                blk_size = cr.read_u32()
                _sum_c = cr.read_u32()
                sum_u = cr.read_u32()
                if blk_size == 0:
                    blk_size = 0x20000
                num_blks = (sum_u + blk_size - 1) // blk_size
                blks = [cr.unpack("<II") for _ in range(num_blks)]
                out_pos = uoff
                for bc, bu in blks:
                    blocks.append((out_pos, cr.read_bytes(bc), bu))
                    out_pos += bu
            self._decode_blocks(buf, blocks)
            self._buffer = bytes(buf)
        else:
            self._buffer = raw
        self._parse_tables(sm)

    def _parse_tables_only(self, f) -> None:
        """Read the summary, then decode only the blocks that overlap the tables."""
        head = f.read(_SUMMARY_READ)
        try:
            sm = self._read_summary(BinaryReader(head))
        except (struct.error, IndexError, ValueError) as ex:
            if len(head) < _SUMMARY_READ or "magic" in str(ex):
                raise
            f.seek(0)  # a summary past the first read (thousands of generations or chunks)
            head = f.read()
            sm = self._read_summary(BinaryReader(head))
        lo = min(sm.name_offset, sm.import_offset, sm.export_offset)
        # The tables end by the first export's data (the header size); an export entry is at least
        # 68 bytes, an import 28, in case a header understates them
        hi = max(
            self.total_header_size,
            sm.name_offset + 1,
            sm.import_offset + sm.import_count * 28,
            sm.export_offset + sm.export_count * 72,
        )
        if not sm.chunks:
            f.seek(0)
            self._buffer = f.read(hi)
            self._parse_tables(sm)
            return
        first_u = min(uoff for uoff, _, _, _ in sm.chunks)
        blocks: List[Tuple[int, bytes, int]] = []
        for uoff, usize, coff, _csize in sm.chunks:
            if uoff >= hi or uoff + usize <= lo:
                continue
            f.seek(coff)
            ch = f.read(16)
            csig, blk_size, _sum_c, sum_u = struct.unpack("<IIII", ch)
            if csig != PCC_MAGIC:
                raise ValueError(f"Invalid chunk signature {csig:#x} in {self.path}")
            if blk_size == 0:
                blk_size = 0x20000
            num_blks = (sum_u + blk_size - 1) // blk_size
            table = f.read(num_blks * 8)
            data_pos = coff + 16 + num_blks * 8
            out_pos = uoff
            for i in range(num_blks):
                bc, bu = struct.unpack_from("<II", table, i * 8)
                if out_pos < hi and out_pos + bu > lo:
                    f.seek(data_pos)
                    blocks.append((out_pos, f.read(bc), bu))
                data_pos += bc
                out_pos += bu
        end = max([hi] + [b[0] + b[2] for b in blocks])
        buf = bytearray(end)
        pre = min(first_u, len(head), end)
        buf[:pre] = head[:pre]  # a summary region the chunks don't cover is stored as is
        self._decode_blocks(buf, blocks)
        self._buffer = bytes(buf)
        self._parse_tables(sm)

    def _parse_tables(self, sm: "_Summary") -> None:
        br = BinaryReader(self._buffer)

        # Parse Name Table
        br.seek(sm.name_offset)
        self.names = [br.read_fstring() for _ in range(sm.name_count)]

        # Parse Import Table (28 bytes each)
        br.seek(sm.import_offset)
        for i in range(sm.import_count):
            cp_idx, _cp_num, cl_idx, _cl_num, outer_idx, obj_idx, obj_num = br.unpack("<iiiiiii")
            self.imports.append(
                ImportEntry(
                    uindex=-(i + 1),
                    class_package=self.get_name_str(cp_idx),
                    class_name=self.get_name_str(cl_idx),
                    outer_index=outer_idx,
                    object_name=self.get_name_str(obj_idx),
                    object_number=obj_num,
                )
            )

        # Parse Export Table
        br.seek(sm.export_offset)
        for i in range(sm.export_count):
            cls_i, sup_i, out_i, name_i, name_n, arch_i, flags, size, off, eflags, gcnt = br.unpack("<iiiiiiQIIii")
            if gcnt > 0:
                br.skip(gcnt * 4)
            _pguid = br.read_guid()
            pflags = br.read_u32()
            self.exports.append(
                ExportEntry(
                    uindex=i + 1,
                    class_index=cls_i,
                    super_index=sup_i,
                    outer_index=out_i,
                    object_name=self.get_name_str(name_i),
                    object_number=name_n,
                    archetype_index=arch_i,
                    object_flags=flags,
                    serial_size=size,
                    serial_offset=off,
                    export_flags=eflags,
                    package_flags=pflags,
                )
            )
        if self.tables_only:
            self._buffer = b""  # the tables are read; the rest of the buffer is not the package's

        # Resolve export class names & build lookup tables
        for exp in self.exports:
            cname = self.resolve_object_name(exp.class_index) if exp.class_index != 0 else "Class"
            exp.class_name = cname
            self._exports_by_class.setdefault(cname, []).append(exp)

        for exp in self.exports:
            full = self.get_full_object_path(exp.uindex).lower()
            self._exports_by_path[full] = exp

    def get_name_str(self, idx: int) -> str:
        if 0 <= idx < len(self.names):
            return self.names[idx]
        return f"Name_{idx}"

    def read_fname(self, r: BinaryReader) -> FName:
        idx, num = r.unpack("<ii")
        return FName(index=idx, number=num, name=self.get_name_str(idx))

    def get_export(self, uindex: int) -> Optional[ExportEntry]:
        if 1 <= uindex <= len(self.exports):
            return self.exports[uindex - 1]
        return None

    def get_import(self, uindex: int) -> Optional[ImportEntry]:
        if uindex < 0:
            idx = -uindex - 1
            if 0 <= idx < len(self.imports):
                return self.imports[idx]
        return None

    def resolve_object_name(self, uindex: int) -> str:
        if uindex == 0:
            return "None"
        if uindex > 0:
            exp = self.get_export(uindex)
            if exp is None:
                return f"Export_{uindex}"
            return f"{exp.object_name}_{exp.object_number - 1}" if exp.object_number > 0 else exp.object_name
        imp = self.get_import(uindex)
        if imp is None:
            return f"Import_{-uindex}"
        return f"{imp.object_name}_{imp.object_number - 1}" if imp.object_number > 0 else imp.object_name

    def get_full_object_path(self, uindex: int) -> str:
        """Return dot-separated object path within package (e.g. 'Group.Sub.Name').

        Memoised: each entry's path is its outer's path plus its own name, so building
        the path table for a whole package is linear instead of O(exports x depth).
        """
        cache = self._path_cache
        hit = cache.get(uindex)
        if hit is not None:
            return hit
        chain: List[Tuple[int, str]] = []
        visited = set()
        cur = uindex
        while cur != 0 and cur not in cache and cur not in visited and len(chain) < 64:
            entry = self.get_export(cur) if cur > 0 else self.get_import(cur)
            if entry is None:
                break
            visited.add(cur)
            nm = f"{entry.object_name}_{entry.object_number - 1}" if entry.object_number > 0 else entry.object_name
            chain.append((cur, nm))
            cur = entry.outer_index
        base = cache.get(cur, "")
        for uid, nm in reversed(chain):
            base = f"{base}.{nm}" if base else nm
            cache[uid] = base
        return cache.get(uindex, "")

    def find_exports_by_class(self, class_name: str) -> List[ExportEntry]:
        return self._exports_by_class.get(class_name, [])

    def find_export_by_path(self, path: str) -> Optional[ExportEntry]:
        return self._exports_by_path.get(path.lower())

    def canonical_object_key(self, uindex: int) -> str:
        """Package-independent identity of an export, for de-duplicating built assets.

        ME3 cooks a private copy of each shared asset into every package that uses it,
        nested under a Package export named after its source (e.g. BioT_LevelMaster.Tex).
        Those copies share a key ("biot_levelmaster.tex|texture2d"). Objects that belong
        to this package itself (top-level, not under a Package export) are qualified with
        the package name so equal names in different packages stay distinct.
        """
        cached = self._canon_keys.get(uindex)
        if cached is not None:
            return cached
        exp = self.get_export(uindex)
        path = self.get_full_object_path(uindex)
        root = exp
        guard = 0
        while root is not None and root.outer_index > 0 and guard < 64:
            root = self.get_export(root.outer_index)
            guard += 1
        if exp is None or root is None or root is exp or root.class_name != "Package":
            path = f"{self.name}.{path}"
        key = f"{path}|{exp.class_name if exp is not None else ''}".lower()
        self._canon_keys[uindex] = key
        return key

    def export_paths(self) -> Iterable[str]:
        """Lower-cased full object paths of all exports."""
        return self._exports_by_path.keys()

    @property
    def buffer_size(self) -> int:
        """Size of the decompressed package data held in memory."""
        return len(self._buffer)

    def get_export_bytes(self, exp: ExportEntry) -> memoryview:
        if self.tables_only:
            raise ValueError(f"{self.name} was read for its tables only: export data is not available")
        start = exp.serial_offset
        end = start + exp.serial_size
        return memoryview(self._buffer)[start:end]

    def get_export_reader(self, exp: ExportEntry) -> BinaryReader:
        return BinaryReader(self.get_export_bytes(exp), 0)
