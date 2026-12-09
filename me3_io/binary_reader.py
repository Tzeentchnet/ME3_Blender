"""Low-level little-endian binary reader and UE3 primitive deserializers."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(slots=True)
class FName:
    index: int
    number: int
    name: str = ""

    def __str__(self) -> str:
        if self.number > 0:
            return f"{self.name}_{self.number - 1}"
        return self.name


@dataclass(slots=True)
class FBulkData:
    flags: int
    element_count: int
    size_on_disk: int
    offset_in_file: int
    data: Optional[bytes] = None


class BinaryReader:
    """Fast little-endian cursor over bytes / bytearray / memoryview."""

    __slots__ = ("_data", "_mv", "pos", "size")

    def __init__(self, data: bytes | bytearray | memoryview, pos: int = 0) -> None:
        self._data = data
        self._mv = memoryview(data)
        self.pos = pos
        self.size = len(data)

    def seek(self, pos: int) -> None:
        self.pos = pos

    def skip(self, n: int) -> None:
        self.pos += n

    def tell(self) -> int:
        return self.pos

    def remaining(self) -> int:
        return self.size - self.pos

    def read_bytes(self, n: int) -> bytes:
        end = self.pos + n
        if end > self.size:
            raise EOFError(f"Read past EOF: pos={self.pos}, n={n}, size={self.size}")
        out = bytes(self._mv[self.pos:end])
        self.pos = end
        return out

    def slice_view(self, n: int) -> memoryview:
        end = self.pos + n
        if end > self.size:
            raise EOFError(f"Slice past EOF: pos={self.pos}, n={n}, size={self.size}")
        out = self._mv[self.pos:end]
        self.pos = end
        return out

    def unpack(self, fmt: str) -> tuple:
        sz = struct.calcsize(fmt)
        end = self.pos + sz
        if end > self.size:
            raise EOFError(f"Unpack {fmt} past EOF: pos={self.pos}, sz={sz}, size={self.size}")
        res = struct.unpack_from(fmt, self._mv, self.pos)
        self.pos = end
        return res

    def read_u8(self) -> int:
        v = self._mv[self.pos]
        self.pos += 1
        return v

    def read_i8(self) -> int:
        return self.unpack("<b")[0]

    def read_u16(self) -> int:
        return self.unpack("<H")[0]

    def read_i16(self) -> int:
        return self.unpack("<h")[0]

    def read_u32(self) -> int:
        return self.unpack("<I")[0]

    def read_i32(self) -> int:
        return self.unpack("<i")[0]

    def read_u64(self) -> int:
        return self.unpack("<Q")[0]

    def read_i64(self) -> int:
        return self.unpack("<q")[0]

    def read_f32(self) -> float:
        return self.unpack("<f")[0]

    def read_f16(self) -> float:
        return self.unpack("<e")[0]

    def read_bool(self) -> bool:
        return self.read_u32() != 0

    def read_guid(self) -> bytes:
        return self.read_bytes(16)

    def read_fstring(self) -> str:
        length = self.read_i32()
        if length == 0:
            return ""
        if length < 0:
            byte_len = (-length) * 2
            raw = self.read_bytes(byte_len)
            return raw.decode("utf-16le", errors="replace").rstrip("\x00")
        raw = self.read_bytes(length)
        return raw.decode("latin1", errors="replace").rstrip("\x00")

    def read_vector(self) -> Tuple[float, float, float]:
        return self.unpack("<3f")

    def read_vector2d(self) -> Tuple[float, float]:
        return self.unpack("<2f")

    def read_vector4(self) -> Tuple[float, float, float, float]:
        return self.unpack("<4f")

    def read_quat(self) -> Tuple[float, float, float, float]:
        return self.unpack("<4f")

    def read_rotator(self) -> Tuple[int, int, int]:
        """Returns (Pitch, Yaw, Roll) in UE3 integer units (65536 = 360 deg)."""
        return self.unpack("<3i")

    def read_matrix(self) -> Tuple[float, ...]:
        """Returns 16 floats (UE3 row-major 4x4)."""
        return self.unpack("<16f")

    def read_box(self) -> Tuple[Tuple[float, float, float], Tuple[float, float, float], bool]:
        mn = self.read_vector()
        mx = self.read_vector()
        is_valid = self.read_u8() != 0
        return (mn, mx, is_valid)

    def read_box_sphere_bounds(self) -> Tuple[Tuple[float, float, float], Tuple[float, float, float], float]:
        origin = self.read_vector()
        extent = self.read_vector()
        radius = self.read_f32()
        return (origin, extent, radius)

    def read_linear_color(self) -> Tuple[float, float, float, float]:
        return self.unpack("<4f")

    def read_color(self) -> Tuple[int, int, int, int]:
        """UE3 FColor is BGRA in memory."""
        b, g, r, a = self.unpack("<4B")
        return (r, g, b, a)


# UE3 BulkDataFlags
BULKDATA_STORE_IN_SEPARATE_FILE = 0x01
BULKDATA_COMPRESSED_ZLIB = 0x02
BULKDATA_COMPRESSED_LZO = 0x10
BULKDATA_UNUSED = 0x20
BULKDATA_SEPARATE_DATA = 0x40  # ME3 stores uncompressed/separate in same/TFC? Note: in UE3 0x01 = separate file


def decompress_ue3_blocks(raw: bytes) -> bytes:
    """Decompress UE3 FCompressedChunk block sequence (0x9E2A83C1 header)."""
    import zlib

    r = BinaryReader(raw)
    sig = r.read_u32()
    if sig != 0x9E2A83C1:
        # Try raw zlib directly
        return zlib.decompress(raw)
    blk_size = r.read_u32()
    _sum_c = r.read_u32()
    sum_u = r.read_u32()
    if blk_size == 0:
        blk_size = 0x20000
    num_blks = (sum_u + blk_size - 1) // blk_size
    blks = [r.unpack("<II") for _ in range(num_blks)]
    out = bytearray(sum_u)
    pos = 0
    for bc, bu in blks:
        comp = r.read_bytes(bc)
        dec = zlib.decompress(comp)
        if len(dec) != bu:
            raise ValueError(f"Block size mismatch: got {len(dec)}, expected {bu}")
        out[pos:pos + bu] = dec
        pos += bu
    return bytes(out)


def unpack_packed_normal(val: int) -> Tuple[float, float, float]:
    """Decode UE3 FPackedNormal (uint32 XYZW signed byte [-128..127] -> [-1..1])."""
    x = ((val & 0xFF) ^ 0x80) - 128 if (val & 0x80) else (val & 0xFF)
    y = (((val >> 8) & 0xFF) ^ 0x80) - 128 if ((val >> 8) & 0x80) else ((val >> 8) & 0xFF)
    z = (((val >> 16) & 0xFF) ^ 0x80) - 128 if ((val >> 16) & 0x80) else ((val >> 16) & 0xFF)
    # Wait: in UE3 FPackedNormal stores (byte)(val * 127.5 + 127.5) or signed?
    # Let's provide exact UE3 mapping: UE3 uses Bias 127.5: (b / 127.5) - 1.0!
    bx = (val & 0xFF) / 127.5 - 1.0
    by = ((val >> 8) & 0xFF) / 127.5 - 1.0
    bz = ((val >> 16) & 0xFF) / 127.5 - 1.0
    length = math.sqrt(bx * bx + by * by + bz * bz)
    if length > 1e-6:
        return (bx / length, by / length, bz / length)
    return (0.0, 0.0, 1.0)
