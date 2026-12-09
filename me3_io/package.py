"""Mass Effect 3 (.pcc) Unreal Engine 3 package reader (ver 684 / 194)."""

from __future__ import annotations

import os
import struct
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from .binary_reader import BinaryReader, FName


PCC_MAGIC = 0x9E2A83C1
PKG_STORE_COMPRESSED = 0x02000000

RF_HAS_STACK = 0x0200000000000000
RF_CLASS_DEFAULT_OBJECT = 0x0000001000000000


def _decompress_lzo1x(src: bytes, expected_len: int) -> bytes:
    """Pure-Python LZO1X decompressor fallback if an LZO-compressed chunk is encountered."""
    out = bytearray()
    ip = 0
    n = len(src)

    def copy_match(m_pos: int, m_len: int) -> None:
        for _ in range(m_len):
            out.append(out[m_pos])
            m_pos += 1

    if n == 0:
        return b""

    t = src[ip]
    if t > 17:
        ip += 1
        t -= 17
        if t < 4:
            out.extend(src[ip:ip + t])
            ip += t
        else:
            out.extend(src[ip:ip + t])
            ip += t
            while True:
                t = src[ip]
                ip += 1
                if t >= 16:
                    break
                m_pos = len(out) - 1 - 0x0800 - (t >> 2) - (src[ip] << 2)
                ip += 1
                copy_match(m_pos, 3)
                t &= 3
                if t == 0:
                    continue
                out.extend(src[ip:ip + t])
                ip += t
                t = src[ip]
                ip += 1
                break
    else:
        t = 0

    while ip < n:
        if t == 0:
            t = src[ip]
            ip += 1
            if t < 16:
                if t == 0:
                    while src[ip] == 0:
                        t += 255
                        ip += 1
                    t += 15 + src[ip]
                    ip += 1
                out.extend(src[ip:ip + t + 3])
                ip += t + 3
                if ip >= n:
                    break
                t = src[ip]
                ip += 1
                if t < 16:
                    m_pos = len(out) - 1 - 0x0800 - (t >> 2) - (src[ip] << 2)
                    ip += 1
                    copy_match(m_pos, 3)
                    t = t & 3
                    if t:
                        out.extend(src[ip:ip + t])
                        ip += t
                        t = 0
                    continue
        if t >= 64:
            m_pos = len(out) - 1 - ((t >> 2) & 7) - (src[ip] << 3)
            ip += 1
            m_len = (t >> 5) - 1 + 2
            copy_match(m_pos, m_len)
        elif t >= 32:
            m_len = t & 31
            if m_len == 0:
                while src[ip] == 0:
                    m_len += 255
                    ip += 1
                m_len += 31 + src[ip]
                ip += 1
            d = src[ip] | (src[ip + 1] << 8)
            ip += 2
            m_pos = len(out) - 1 - (d >> 2)
            copy_match(m_pos, m_len + 2)
            t = d & 3
            if t:
                out.extend(src[ip:ip + t])
                ip += t
                t = 0
                continue
        elif t >= 16:
            m_pos = len(out) - ((t & 8) << 11)
            m_len = t & 7
            if m_len == 0:
                while src[ip] == 0:
                    m_len += 255
                    ip += 1
                m_len += 7 + src[ip]
                ip += 1
            d = src[ip] | (src[ip + 1] << 8)
            ip += 2
            m_pos -= (d >> 2)
            if m_pos == len(out):
                break
            m_pos -= 0x4000
            copy_match(m_pos, m_len + 2)
            t = d & 3
            if t:
                out.extend(src[ip:ip + t])
                ip += t
                t = 0
                continue
        else:
            m_pos = len(out) - 1 - (t >> 2) - (src[ip] << 2)
            ip += 1
            copy_match(m_pos, 2)

        t = src[ip - 2] & 3 if t >= 64 else (src[ip - 1] & 3 if t < 16 else 0)
        if t:
            out.extend(src[ip:ip + t])
            ip += t
        t = 0

    return bytes(out[:expected_len])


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


_POOL: Optional[ThreadPoolExecutor] = None


def _decompress_pool() -> ThreadPoolExecutor:
    global _POOL
    if _POOL is None:
        _POOL = ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1), thread_name_prefix="me3_zlib")
    return _POOL


class ME3Package:
    """Represents a decompressed Mass Effect 3 .pcc package."""

    def __init__(self, path: str, raw_bytes: Optional[bytes] = None) -> None:
        self.path = path
        self.name = os.path.splitext(os.path.basename(path))[0]
        if raw_bytes is None:
            with open(path, "rb") as f:
                raw_bytes = f.read()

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

        self._parse(raw_bytes)

    def _parse(self, raw: bytes) -> None:
        r = BinaryReader(raw)
        sig = r.read_u32()
        if sig != PCC_MAGIC:
            raise ValueError(f"Invalid PCC magic {sig:#x} in {self.path}")

        self.version = r.read_u16()
        self.licensee_version = r.read_u16()
        self.total_header_size = r.read_i32()
        _folder_name = r.read_fstring()
        self.package_flags = r.read_u32()
        _unk0 = r.read_u32()

        name_count = r.read_i32()
        name_offset = r.read_i32()
        export_count = r.read_i32()
        export_offset = r.read_i32()
        import_count = r.read_i32()
        import_offset = r.read_i32()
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
            chunks = [r.unpack("<IIII") for _ in range(chunk_count)]
            max_end = max(uoff + usize for uoff, usize, _, _ in chunks)
            buf = bytearray(max_end)
            blocks: List[Tuple[int, bytes, int]] = []  # (output offset, compressed bytes, size)
            for uoff, usize, coff, _csize in chunks:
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
            if self.compression_flags == 1:
                # zlib releases the GIL, so a package's blocks decompress in parallel.
                decoded = _decompress_pool().map(zlib.decompress, [b[1] for b in blocks])
            elif self.compression_flags == 2:
                decoded = (_decompress_lzo1x(comp, bu) for _, comp, bu in blocks)
            elif self.compression_flags == 0:
                decoded = (comp for _, comp, _ in blocks)
            else:
                raise NotImplementedError(f"Unsupported PCC compression_flags={self.compression_flags}")
            for (out_pos, _comp, bu), dec in zip(blocks, decoded):
                if len(dec) != bu:
                    raise ValueError(f"Chunk block size mismatch: {len(dec)} != {bu}")
                buf[out_pos:out_pos + bu] = dec
            self._buffer = bytes(buf)
        else:
            self._buffer = raw

        br = BinaryReader(self._buffer)

        # Parse Name Table
        br.seek(name_offset)
        self.names = [br.read_fstring() for _ in range(name_count)]

        # Parse Import Table (28 bytes each)
        br.seek(import_offset)
        for i in range(import_count):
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
        br.seek(export_offset)
        for i in range(export_count):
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
        start = exp.serial_offset
        end = start + exp.serial_size
        return memoryview(self._buffer)[start:end]

    def get_export_reader(self, exp: ExportEntry) -> BinaryReader:
        return BinaryReader(self.get_export_bytes(exp), 0)
