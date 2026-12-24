"""Uncooked material expression graphs, from LegendaryExplorer's material graph archives.

Cooking strips a Material's expression graph: only the compiled shaders and the parameter
expressions survive. LegendaryExplorer (ME3Tweaks, GPL-3.0) ships the authored graphs of the
Legendary Edition's materials as `LE{1,2,3}MaterialGraphArchive.zip`; recompiled, they reproduce
the shipping shader maps (the LE3 corpus byte for byte). This module reads them. It is a port of
LegendaryExplorerCore/Shaders/MaterialGraph{Archive,Columns,Payload,PropertyCodec}.cs.

An archive holds blocks of up to 64 graphs from one source package. Each block is a small Unreal
package (names, imports, exports with tagged properties), its fields split into per-field columns
that are compressed together. LEX's zip stores `index.br` and `graphs.br` (Brotli). Blender's Python
has no Brotli, so `convert_lex_archive` repacks them once as `<game>.graphs.xz` (LZMA, stdlib):
b"ME3GRAPH", u32 version, u32 index length, the index, then the graph columns.

Archives are looked up in the folders of `ME3_GRAPH_ARCHIVES` (os.pathsep-separated) and in the
add-on's `material_graphs` folder: `<game>.graphs.xz`, or LEX's own zip when `brotli` imports.
"""

from __future__ import annotations

import lzma
import os
import struct
import zipfile
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple

# MaterialGraphColumns.Field (values are part of the format)
(_NameCount, _NameString, _ImportCount, _ImportPackageFile, _ImportPackageFileNumber, _ImportClass, _ImportClassNumber,
 _ImportOuter, _ImportName, _ImportNameNumber, _ExportCount, _ExportClass, _ExportParent, _ExportDescriptor, _ExportName,
 _ExportArchetype, _ExportSuper, _ExportFlags, _ExportTail, _ExportOpaque, _CollectionShape, _PropertyKind, _PropertyField,
 _PropertyNameNumber, _PropertyStaticIndex, _PropertyType, _PropertyNameValue, _PropertyNameValueNumber, _PropertyInlineName,
 _PropertyInt, _PropertyFloat, _PropertyReference, _PropertyByte, _PropertyString, _PropertyGuid, _PropertyColor, _PropertyMask,
 _PropertyCount, _PropertyBlob) = range(39)

# MaterialGraphPropertyCodec.Kind
(_K_None, _K_False, _K_True, _K_Int, _K_Float, _K_Object, _K_Interface, _K_Component, _K_Name, _K_Byte, _K_BioMask, _K_Enum,
 _K_String, _K_StringRef, _K_Delegate, _K_Struct, _K_Guid, _K_LinearColor, _K_Color, _K_Vector, _K_Vector2D, _K_ByteBlob,
 _K_ObjectArray, _K_NameArray, _K_EnumArray, _K_StructArray, _K_BoolArray, _K_StringArray, _K_FloatArray, _K_ByteArray,
 _K_StringRefArray, _K_IntArray, _K_ExpressionReference, _K_ExpressionMask) = range(34)
_ARRAY_ITEM_KIND = {
    _K_ObjectArray: _K_Object, _K_NameArray: _K_Name, _K_EnumArray: _K_Enum, _K_StringArray: _K_String,
    _K_FloatArray: _K_Float, _K_ByteArray: _K_Byte, _K_StringRefArray: _K_StringRef, _K_IntArray: _K_Int,
}
_MASK_FIELDS = ("Mask", "MaskR", "MaskG", "MaskB", "MaskA")
_FEATURE_BITS = 5
_PUBLIC, _EXTENDED_HEADER, _RAW_DATA, _ABSOLUTE_PARENT, _EXPLICIT_NAME = 1, 2, 4, 8, 16

XZ_MAGIC = b"ME3GRAPH"
XZ_VERSION = 1
# LEX's zip entry folders, by game
_LEX_FOLDERS = {"LE1": "LE1Graphs-v4", "LE2": "LE2Graphs-v4", "LE3": "LE3Graphs-v4"}
# The archive a game's materials are looked up in. The 2012 game's masters share LE3's paths.
ARCHIVE_GAME = {"LE1": "LE1", "LE2": "LE2", "LE3": "LE3", "ME3": "LE3"}
_GRAPH_CLASSES = ("Material", "DecalMaterial")


class _Reader:
    __slots__ = ("b", "p")

    def __init__(self, b: bytes = b"") -> None:
        self.b = b
        self.p = 0

    def u7(self) -> int:
        """.NET Read7BitEncodedInt(64), unsigned."""
        r = s = 0
        b = self.b
        while True:
            c = b[self.p]
            self.p += 1
            r |= (c & 0x7F) << s
            if c < 0x80:
                return r
            s += 7

    def i7(self) -> int:
        v = self.u7() & 0xFFFFFFFF
        return v - (1 << 32) if v >= 1 << 31 else v

    def signed(self) -> int:
        """A zig-zag int32 (WriteSigned)."""
        v = self.u7() & 0xFFFFFFFF
        return (v >> 1) ^ -(v & 1)

    def byte(self) -> int:
        self.p += 1
        return self.b[self.p - 1]

    def take(self, n: int) -> bytes:
        self.p += n
        return self.b[self.p - n:self.p]

    def string(self) -> str:
        return self.take(self.u7()).decode("utf-8")

    def f32(self) -> float:
        return struct.unpack_from("<f", self.take(4))[0]

    def i32(self) -> int:
        return struct.unpack_from("<i", self.take(4))[0]


def _decode_columns(data: bytes) -> List[Dict[Tuple[int, str], Tuple[int, int]]]:
    """MaterialGraphColumns.Decode: each block's (field, class) -> (offset, length) in `data`."""
    r = _Reader(data)
    blocks: List[Dict[Tuple[int, str], Tuple[int, int]]] = [dict() for _ in range(r.u7())]
    channels = []
    for _ in range(r.u7()):
        field = r.byte()
        channels.append((field, r.string()))
    members = []
    for _ in channels:
        m, nxt = [], 0
        for _ in range(r.u7()):
            nxt += r.u7()
            m.append(nxt)
            nxt += 1
        members.append(m)
    lengths = [[r.u7() for _ in m] for m in members]
    off = r.p
    for ch, m, ls in zip(channels, members, lengths):
        for b, n in zip(m, ls):
            blocks[b][ch] = (off, n)
            off += n
    return blocks


class Ref(int):
    """An object reference in a graph package: > 0 an export's UIndex, < 0 an import's, 0 null."""


class GraphExport:
    __slots__ = ("uindex", "cls", "name", "number", "parent", "props", "raw")

    @property
    def obj_name(self) -> str:
        return self.name if self.number == 0 else f"{self.name}_{self.number - 1}"

    def __repr__(self) -> str:
        return f"<{self.cls} {self.obj_name} #{self.uindex}>"


class GraphPackage:
    """One block: the graphs of up to 64 materials from `source` (their package)."""

    def __init__(self, source: str, names: List[str], imports: List[dict], exports: List[GraphExport]) -> None:
        self.source = source
        self.names = names
        self.imports = imports
        self.exports = exports

    def entry(self, ref: int):
        if ref > 0:
            return self.exports[ref - 1] if ref <= len(self.exports) else None
        if ref < 0:
            return self.imports[-ref - 1] if -ref <= len(self.imports) else None
        return None

    def path(self, ref: int) -> str:
        """The object's path inside the package (without the source package's name)."""
        parts = []
        guard = 0
        while ref and guard < 64:
            e = self.entry(ref)
            if e is None:
                break
            if isinstance(e, GraphExport):
                parts.append(e.obj_name)
                ref = e.parent
            else:
                parts.append(e["name"])
                ref = e["outer"]
            guard += 1
        return ".".join(reversed(parts))

    def import_full_path(self, ref: int) -> str:
        """An import's path as the game names it. T3D exports name the source package's own root
        objects (textures) bare, without the package; those get the source package prefixed."""
        e = self.entry(ref)
        path = self.path(ref)
        if isinstance(e, dict) and "." not in path:
            return f"{self.source}.{path}"
        return path

    def class_of(self, ref: int) -> Optional[str]:
        e = self.entry(ref)
        if e is None:
            return None
        return e.cls if isinstance(e, GraphExport) else e["class"]


class _BlockColumns:
    def __init__(self, data: bytes, slices: Dict[Tuple[int, str], Tuple[int, int]]) -> None:
        self.data = data
        self.slices = slices
        self.open: Dict[Tuple[int, str], _Reader] = {}

    def __call__(self, field: int, cls: str = "") -> _Reader:
        key = (field, cls)
        r = self.open.get(key)
        if r is None:
            off, n = self.slices.get(key, (0, 0))
            r = self.open[key] = _Reader(self.data[off:off + n])
        return r


class _PropReader:
    """MaterialGraphPropertyCodec.Read. Properties come back as a dict in authored order: structs as
    dicts with "__struct__", ExpressionInputs as {"__struct__": "ExpressionInput", "Expression": Ref,
    "MaskR": 1, ...}, static arrays as lists, enums as their value name."""

    def __init__(self, cols: _BlockColumns, names: List[str], owner: int, cls: str) -> None:
        self.cols, self.names, self.owner, self.cls = cols, names, owner, cls

    def _f(self, field: int) -> _Reader:
        return self.cols(field, self.cls)

    def _resolve(self, i: int) -> Optional[str]:
        if i == 0:
            return None
        if i == 1:
            return self._f(_PropertyInlineName).string()
        return self.names[i - 2]

    def _name(self, field: int) -> Optional[str]:
        return self._resolve(self._f(field).u7())

    def _name_ref(self) -> str:
        code = self._f(_PropertyNameValue).u7()
        s = self._resolve(code >> 1)
        if code & 1:
            s = f"{s}_{self._f(_PropertyNameValueNumber).u7() - 1}"
        return s

    def _ref(self) -> Ref:
        code = self._f(_PropertyReference).u7()
        if code == 0:
            return Ref(0)
        if code & 1:
            return Ref(-(code >> 1) - 1)
        d = (code >> 1) - 1
        return Ref(self.owner + ((d >> 1) ^ -(d & 1)))

    def collection(self) -> dict:
        shape = self._f(_CollectionShape).u7()
        out: dict = {}
        for _ in range(shape >> 1):
            h = self._f(_PropertyKind).byte()
            kind = h & 0x3F
            name = self._name(_PropertyField)
            if h & 0x40:
                name = f"{name}_{self._f(_PropertyNameNumber).u7() - 1}"
            idx = self._f(_PropertyStaticIndex).u7() if h & 0x80 else 0
            v = self.value(kind)
            if kind == _K_None:
                continue
            prev = out.get(name)
            if idx or isinstance(prev, _StaticArray):
                if not isinstance(prev, _StaticArray):
                    prev = out[name] = _StaticArray([] if prev is None else [prev])
                while len(prev) <= idx:
                    prev.append(None)
                prev[idx] = v
            else:
                out[name] = v
        return out

    def value(self, kind: int):
        if kind == _K_None:
            return None
        if kind in (_K_False, _K_True):
            return kind == _K_True
        if kind in (_K_Int, _K_StringRef):
            return self._f(_PropertyInt).signed()
        if kind == _K_Float:
            return self._f(_PropertyFloat).f32()
        if kind in (_K_Object, _K_Interface, _K_Component):
            return self._ref()
        if kind == _K_Name:
            return self._name_ref()
        if kind in (_K_Byte, _K_BioMask):
            return self._f(_PropertyByte).byte()
        if kind == _K_Enum:
            self._name_ref()  # the enum type
            return self._name_ref()
        if kind == _K_String:
            return self._f(_PropertyString).string()
        if kind == _K_Delegate:
            return (self._ref(), self._name_ref())
        if kind == _K_Struct:
            t = self._name(_PropertyType)
            d = self.collection()
            d["__struct__"] = t
            return d
        if kind in (_K_ExpressionReference, _K_ExpressionMask):
            fields = 1 if kind == _K_ExpressionReference else self._f(_PropertyMask).byte()
            d: dict = {"__struct__": "ExpressionInput"}
            if fields & 1:
                d["Expression"] = self._ref()
            for i, m in enumerate(_MASK_FIELDS):
                if fields & (2 << i):
                    d[m] = 1
            return d
        if kind == _K_Guid:
            r = self._f(_PropertyGuid)
            return tuple(r.i32() for _ in range(4))
        if kind in (_K_LinearColor, _K_Vector, _K_Vector2D):
            r = self._f(_PropertyFloat)
            return tuple(r.f32() for _ in range({_K_LinearColor: 4, _K_Vector: 3, _K_Vector2D: 2}[kind]))
        if kind == _K_Color:
            r = self._f(_PropertyColor)
            b, g, rr, a = (r.byte() for _ in range(4))
            return (rr, g, b, a)
        if kind == _K_ByteBlob:
            self._name(_PropertyType)
            return self._f(_PropertyBlob).take(self._f(_PropertyCount).u7())
        if _K_ObjectArray <= kind <= _K_IntArray:
            self._name(_PropertyType)
            n = self._f(_PropertyCount).u7()
            fixed = _ARRAY_ITEM_KIND.get(kind)
            return [self.value(fixed if fixed is not None else self._f(_PropertyKind).byte()) for _ in range(n)]
        raise ValueError(f"bad graph property kind {kind}")


class _StaticArray(list):
    pass


def _decode_package(cols: _BlockColumns, source: str) -> GraphPackage:
    """MaterialGraphPayload.Decode."""
    names: List[str] = []
    lookup: Dict[str, int] = {}
    for _ in range(cols(_NameCount).u7()):
        s = cols(_NameString).string()
        if s.lower() not in lookup:  # FindNameOrAdd
            lookup[s.lower()] = len(names)
            names.append(s)

    def numbered(i: int, n: int) -> str:
        return names[i] if n == 0 else f"{names[i]}_{n - 1}"

    imports: List[dict] = []
    fields = (_ImportPackageFile, _ImportPackageFileNumber, _ImportClass, _ImportClassNumber, _ImportOuter, _ImportName,
              _ImportNameNumber)
    for _ in range(cols(_ImportCount).u7()):
        pf, pfn, cl, cln, outer, on, onn = (cols(f).signed() for f in fields)
        imports.append({"class": numbered(cl, cln), "outer": outer, "name": numbered(on, onn), "package_file": numbered(pf, pfn)})

    exports: List[GraphExport] = []
    previous: Dict[int, Tuple[int, int]] = {}
    for i in range(1, cols(_ExportCount).u7() + 1):
        ci = cols(_ExportClass).signed()
        cls = imports[-ci - 1]["name"] if ci < 0 else ""
        parent = cols(_ExportParent).signed()
        packed = cols(_ExportDescriptor).u7()
        features = packed & ((1 << _FEATURE_BITS) - 1)
        name_i = cols(_ExportName).i7() if features & _EXPLICIT_NAME else lookup[cls.lower()]
        prev_number, prev_arch = previous.get(ci, (0, 0))
        delta = packed >> _FEATURE_BITS
        number = prev_number + ((delta >> 1) ^ -(delta & 1))
        archetype = (prev_arch + cols(_ExportArchetype).signed()) & 0xFFFFFFFF
        archetype = archetype - (1 << 32) if archetype >= 1 << 31 else archetype
        previous[ci] = (number, archetype)
        if features & _EXTENDED_HEADER:
            cols(_ExportSuper).signed()
            cols(_ExportFlags).take(8)
            tail = cols(_ExportTail)
            tail.take(tail.u7())
        e = GraphExport()
        e.uindex = i
        e.cls = cls
        e.name = names[name_i]
        e.number = number
        e.parent = parent if parent == 0 or features & _ABSOLUTE_PARENT else i - parent
        e.props = None
        e.raw = None
        if features & _RAW_DATA:
            r = cols(_ExportOpaque)
            e.raw = r.take(r.u7())
        else:
            e.props = _PropReader(cols, names, i, cls).collection()
        exports.append(e)
    return GraphPackage(source, names, imports, exports)


def _index_path(r: _Reader, prev: bytes) -> bytes:
    pre = r.u7()
    return prev[:pre] + r.take(r.u7())


class MaterialGraph:
    """One material's authored graph."""

    def __init__(self, package: GraphPackage, material: GraphExport, full_path: str) -> None:
        self.package = package
        self.material = material
        self.full_path = full_path

    @property
    def props(self) -> dict:
        return self.material.props or {}

    def expression(self, ref: int) -> Optional[GraphExport]:
        e = self.package.entry(ref)
        return e if isinstance(e, GraphExport) else None

    def expressions(self) -> Iterator[GraphExport]:
        """The material's expression exports (its children)."""
        for e in self.package.exports:
            if e.parent == self.material.uindex and e.props is not None and e.cls not in _GRAPH_CLASSES:
                yield e

    def parameter_names(self) -> Set[str]:
        """Lower-case names of the graph's parameter expressions."""
        out = set()
        for e in self.expressions():
            name = (e.props or {}).get("ParameterName")
            if isinstance(name, str) and name and name != "None":
                out.add(name.lower())
        return out


class MaterialGraphArchive:
    def __init__(self, index: bytes, graphs: bytes) -> None:
        r = _Reader(index)
        self.blocks: List[Tuple[str, int]] = []
        self.index: Dict[str, int] = {}  # lower-case full path -> block ordinal
        prev_pkg = prev_path = b""
        for i in range(r.u7()):
            prev_pkg = _index_path(r, prev_pkg)
            pkg = prev_pkg.decode("utf-8")
            number = self.blocks[-1][1] + 1 if self.blocks and self.blocks[-1][0] == pkg else 0
            self.blocks.append((pkg, number))
            for _ in range(r.u7()):
                prev_path = _index_path(r, prev_path)
                self.index[f"{pkg}.{prev_path.decode('utf-8')}".lower()] = i
        self._graphs = graphs
        self._columns: Optional[List[Dict[Tuple[int, str], Tuple[int, int]]]] = None
        self._packages: Dict[int, GraphPackage] = {}
        self._found: Dict[str, Optional[MaterialGraph]] = {}

    @classmethod
    def from_lex_zip(cls, path: str, game: str, decompress: Callable[[bytes], bytes]) -> "MaterialGraphArchive":
        folder = _LEX_FOLDERS[game]
        with zipfile.ZipFile(path) as z:
            return cls(decompress(z.read(f"{folder}/index.br")), decompress(z.read(f"{folder}/graphs.br")))

    @classmethod
    def from_xz(cls, path: str) -> "MaterialGraphArchive":
        with open(path, "rb") as f:
            data = lzma.decompress(f.read())
        if data[:8] != XZ_MAGIC:
            raise ValueError(f"{path}: not a material graph archive")
        version, n_index = struct.unpack_from("<II", data, 8)
        if version != XZ_VERSION:
            raise ValueError(f"{path}: graph archive version {version}, expected {XZ_VERSION}")
        return cls(data[16:16 + n_index], data[16 + n_index:])

    def __contains__(self, full_path: str) -> bool:
        return full_path.lower() in self.index

    def __len__(self) -> int:
        return len(self.index)

    def package(self, ordinal: int) -> GraphPackage:
        pkg = self._packages.get(ordinal)
        if pkg is None:
            if self._columns is None:
                self._columns = _decode_columns(self._graphs)
            pkg = self._packages[ordinal] = _decode_package(
                _BlockColumns(self._graphs, self._columns[ordinal]), self.blocks[ordinal][0])
        return pkg

    def find(self, full_path: str) -> Optional[MaterialGraph]:
        """The graph of the Material at `full_path` (`BioT_LevelMaster.Materials.Opaque_MM`), or None."""
        want = full_path.lower()
        if want in self._found:
            return self._found[want]
        hit = None
        ordinal = self.index.get(want)
        if ordinal is not None:
            pkg = self.package(ordinal)
            prefix = pkg.source.lower() + "."
            for e in pkg.exports:
                if e.cls in _GRAPH_CLASSES and (prefix + pkg.path(e.uindex)).lower() == want:
                    hit = MaterialGraph(pkg, e, full_path)
                    break
        self._found[want] = hit
        return hit


def convert_lex_archive(zip_path: str, game: str, out_path: str, decompress: Callable[[bytes], bytes]) -> int:
    """Repack LEX's `LE<n>MaterialGraphArchive.zip` (Brotli) as `<game>.graphs.xz`. Returns the
    material count. Needs a Brotli decompressor (`brotli.decompress`) outside Blender."""
    folder = _LEX_FOLDERS[game]
    with zipfile.ZipFile(zip_path) as z:
        index = decompress(z.read(f"{folder}/index.br"))
        graphs = decompress(z.read(f"{folder}/graphs.br"))
    count = len(MaterialGraphArchive(index, graphs))
    blob = XZ_MAGIC + struct.pack("<II", XZ_VERSION, len(index)) + index + graphs
    with open(out_path, "wb") as f:
        f.write(lzma.compress(blob, preset=9 | lzma.PRESET_EXTREME))
    return count


# Loaded archives by archive game; None once a lookup found nothing
_ARCHIVES: Dict[str, Optional[MaterialGraphArchive]] = {}


def archive_folders() -> List[str]:
    folders = [p for p in os.environ.get("ME3_GRAPH_ARCHIVES", "").split(os.pathsep) if p]
    folders.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "material_graphs"))
    return folders


def _load_archive(game: str) -> Optional[MaterialGraphArchive]:
    for folder in archive_folders():
        xz = os.path.join(folder, f"{game}.graphs.xz")
        if os.path.isfile(xz):
            return MaterialGraphArchive.from_xz(xz)
        lex = os.path.join(folder, f"{game}MaterialGraphArchive.zip")
        if os.path.isfile(lex):
            try:
                import brotli  # type: ignore[import-not-found]
            except ImportError:
                continue
            return MaterialGraphArchive.from_lex_zip(lex, game, brotli.decompress)
    return None


def archive_installed(game_key: str) -> bool:
    """Whether a graph archive for the game is in one of archive_folders (without loading it)."""
    game = ARCHIVE_GAME.get(game_key)
    if game is None:
        return False
    if _ARCHIVES.get(game) is not None:
        return True
    return any(os.path.isfile(os.path.join(f, f"{game}.graphs.xz")) or os.path.isfile(os.path.join(f, f"{game}MaterialGraphArchive.zip"))
               for f in archive_folders())


def get_archive(game_key: str) -> Optional[MaterialGraphArchive]:
    """The graph archive for a game (GameProfile.key: LE1, LE2, LE3, or ME3 for the 2012 game, which
    is looked up in LE3's), loaded on first use; None when it isn't installed."""
    game = ARCHIVE_GAME.get(game_key)
    if game is None:
        return None
    if game not in _ARCHIVES:
        _ARCHIVES[game] = _load_archive(game)
    return _ARCHIVES[game]


def reset_archives() -> None:
    """Forget loaded archives (after installing one, or in tests)."""
    _ARCHIVES.clear()


def find_graph(game_key: str, root_path: str, package_name: str = "") -> Optional[MaterialGraph]:
    """The authored graph of the master at `root_path` in package `package_name`, or None.

    The archives' paths start with the package a master was made in. So does a cooked copy's path
    (BioT_LevelMaster.Materials.Opaque_MM, in any package), but in that package itself the path
    lacks its name (HVYa.Breather.TUR_BRT_HVYa_MAT_1a in BIOG_TUR_HGR_HVY_R): `package_name` in
    front is tried second."""
    archive = get_archive(game_key)
    if archive is None or not root_path:
        return None
    graph = archive.find(root_path)
    if graph is None and package_name:
        graph = archive.find(f"{package_name}.{root_path}")
    return graph
