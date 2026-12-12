"""Mass Effect UE3 tagged property deserialization (ME3 and the Legendary Edition)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from .binary_reader import BinaryReader, FName
from .package import ExportEntry, ME3Package, RF_CLASS_DEFAULT_OBJECT, RF_HAS_STACK


# Classes that derive from Component without saying so in their name (all four games; from
# LegendaryExplorer's class tables). Their exports start with the component header.
_KNOWN_COMPONENT_PREFIXES = (
    "Distribution",
    "UIComp_",
    "SVehicleSim",
    "SVehicleWheel",
    "RB_Handle",
    "RB_Spring",
)
_KNOWN_COMPONENT_CLASSES = frozenset(
    (
        "ApexComponentBase",
        "BioAppearanceVehicleSettings",
        "Bio_Appr_Character_Base_Settings",
        "Bio_Appr_Character_Body_Settings",
        "Bio_Appr_Character_Hair_Settings",
        "Bio_Appr_Character_HeadGear_Settings",
        "Bio_Appr_Character_Head_Settings",
        "Bio_Appr_Character_Settings",
        "BioCoverCollisonCube",
        "BioSVehicleSimTank",
        "RvrComponentPCNetClientEffects",
        "SFXSkeletalMeshComponent_ThermalScope",
        "SFXVehicleSimHover",
        "WwiseAudioComponentMultiLoc",
    )
)
# Lights that store their DominantLightShadowMap (a uint16 array) ahead of everything else
_DOMINANT_LIGHT_CLASSES = frozenset(("DominantDirectionalLightComponent", "DominantSpotLightComponent"))


RF_ARCHETYPE_OBJECT = 0x0000000000000008
RF_TEMPLATE_MASK = RF_CLASS_DEFAULT_OBJECT | RF_ARCHETYPE_OBJECT


def is_component_class(class_name: str) -> bool:
    if class_name.endswith("Component") or class_name in _KNOWN_COMPONENT_CLASSES:
        return True
    return class_name.startswith(_KNOWN_COMPONENT_PREFIXES)


def _is_template_object(pkg: ME3Package, exp: ExportEntry) -> bool:
    cur: Optional[ExportEntry] = exp
    guard = 0
    while cur is not None and guard < 32:
        guard += 1
        if (cur.object_flags & RF_TEMPLATE_MASK) or cur.object_name.startswith("Default__"):
            return True
        cur = pkg.get_export(cur.outer_index) if cur.outer_index > 0 else None
    return False


def skip_object_header(pkg: ME3Package, exp: ExportEntry, r: BinaryReader) -> None:
    """Advance BinaryReader past StateFrame / TemplateOwnerClass / NetIndex to property list."""
    if exp.object_flags & RF_HAS_STACK:
        _node = r.read_i32()
        _state_node = r.read_i32()
        _probe_mask = r.read_u64()
        _latent_action = r.read_i16()
        stack_count = r.read_i32()
        if stack_count > 0:
            r.skip(stack_count * 12)
        _offset = r.read_i32()
    elif is_component_class(exp.class_name) and not (exp.object_flags & RF_CLASS_DEFAULT_OBJECT):
        if exp.class_name in _DOMINANT_LIGHT_CLASSES:
            r.skip(r.read_i32() * 2)
        _template_owner_cls = r.read_i32()
        if _is_template_object(pkg, exp):
            _template_name = pkg.read_fname(r)

    if not (exp.object_flags & RF_CLASS_DEFAULT_OBJECT):
        _net_index = r.read_i32()


@dataclass(slots=True)
class PropertyItem:
    name: str
    prop_type: str
    value: Any
    array_index: int = 0
    struct_type: str = ""
    enum_type: str = ""
    # FName number of the property's name: Cinematic_1 is "Cinematic" with number 2
    name_number: int = 0

    @property
    def full_name(self) -> str:
        return f"{self.name}_{self.name_number - 1}" if self.name_number > 0 else self.name


class PropertyCollection:
    """Ordered dictionary-like wrapper over parsed UE3 properties."""

    __slots__ = ("items", "by_name", "binary_offset")

    def __init__(self, items: List[PropertyItem], binary_offset: int) -> None:
        self.items = items
        self.binary_offset = binary_offset
        self.by_name: Dict[str, Any] = {}
        for item in items:
            if item.array_index == 0 and item.name not in self.by_name:
                self.by_name[item.name] = item.value

    def get(self, name: str, default: Any = None) -> Any:
        return self.by_name.get(name, default)

    def get_all(self, name: str) -> List[PropertyItem]:
        return [it for it in self.items if it.name == name]

    def __contains__(self, name: str) -> bool:
        return name in self.by_name

    def __getitem__(self, name: str) -> Any:
        return self.by_name[name]


# Structs whose binary layout is fixed (no tagged None-terminated inner properties)
_FIXED_STRUCT_READERS = {
    "Vector": lambda pkg, r: r.read_vector(),
    "Rotator": lambda pkg, r: r.read_rotator(),
    "Quat": lambda pkg, r: r.read_quat(),
    "LinearColor": lambda pkg, r: r.read_linear_color(),
    "Color": lambda pkg, r: r.read_color(),
    "Matrix": lambda pkg, r: r.read_matrix(),
    "Guid": lambda pkg, r: r.read_guid(),
    "Box": lambda pkg, r: r.read_box(),
    "Vector2D": lambda pkg, r: r.read_vector2d(),
    "Vector4": lambda pkg, r: r.read_vector4(),
    "IntPoint": lambda pkg, r: r.unpack("<2i"),
    "Plane": lambda pkg, r: r.unpack("<4f"),
}


# Known ArrayProperty element schemas where UE3 packs elements without outer tag wrapper
_KNOWN_STRUCT_ARRAYS = {
    "TextureParameterValues": "TextureParameterValue",
    "VectorParameterValues": "VectorParameterValue",
    "ScalarParameterValues": "ScalarParameterValue",
    "FontParameterValues": "FontParameterValue",
    "StaticSwitchParameterValues": "StaticSwitchParameterValue",
    "StaticComponentMaskParameterValues": "StaticComponentMaskParameterValue",
}

_KNOWN_PRIMITIVE_ARRAYS = {
    "Materials": ("ObjectProperty", 4),
    "StaticMeshComponents": ("ObjectProperty", 4),
    "LightComponents": ("ObjectProperty", 4),
    "Components": ("ObjectProperty", 4),
    "Sockets": ("ObjectProperty", 4),
    "StreamingLevels": ("ObjectProperty", 4),
    "Sequences": ("ObjectProperty", 4),
    "PrefabArchetypes": ("ObjectProperty", 4),
    "TrackBoneNames": ("NameProperty", 8),
    "UseTranslationBoneNames": ("NameProperty", 8),
    "ForceMeshTranslationBoneNames": ("NameProperty", 8),
    "CompressedTrackOffsets": ("IntProperty", 4),
    "Attached": ("ObjectProperty", 4),
    "Children": ("ObjectProperty", 4),
}


def _read_struct_value(pkg: ME3Package, r: BinaryReader, struct_type: str, size: int) -> Any:
    reader = _FIXED_STRUCT_READERS.get(struct_type)
    if reader is not None:
        start = r.tell()
        val = reader(pkg, r)
        # Ensure cursor advances exactly by `size`
        if r.tell() != start + size:
            r.seek(start + size)
        return val

    # Otherwise try tagged inner property list ending in None
    end = r.tell() + size
    if size >= 8:
        start = r.tell()
        try:
            inner = read_tagged_properties(pkg, r, max_pos=end)
            if r.tell() <= end:
                r.seek(end)
                return inner
        except Exception:
            pass
        r.seek(start)
    raw = r.read_bytes(size)
    return raw


def _looks_like_fname(pkg: ME3Package, data: memoryview, offset: int) -> bool:
    if offset + 8 > len(data):
        return False
    import struct

    idx, num = struct.unpack_from("<ii", data, offset)
    return 0 <= idx < len(pkg.names) and 0 <= num < 100000


_PROP_TYPE_NAMES = frozenset(
    {
        "IntProperty",
        "FloatProperty",
        "BoolProperty",
        "ByteProperty",
        "NameProperty",
        "StrProperty",
        "ObjectProperty",
        "ComponentProperty",
        "InterfaceProperty",
        "DelegateProperty",
        "StructProperty",
        "ArrayProperty",
    }
)


def _looks_like_tagged_property_start(pkg: ME3Package, r: BinaryReader, limit: int) -> bool:
    pos = r.tell()
    if pos + 8 > limit:
        return False
    idx, num = r.unpack("<ii")
    if not (0 <= idx < len(pkg.names) and 0 <= num < 100000):
        r.seek(pos)
        return False
    name = pkg.get_name_str(idx)
    if name == "None":
        r.seek(pos)
        return True
    if pos + 24 > limit:
        r.seek(pos)
        return False
    t_idx, t_num = r.unpack("<ii")
    r.seek(pos)
    return 0 <= t_idx < len(pkg.names) and t_num == 0 and pkg.get_name_str(t_idx) in _PROP_TYPE_NAMES


def _read_array_value(pkg: ME3Package, r: BinaryReader, prop_name: str, size: int) -> List[Any]:
    end = r.tell() + size
    if size < 4:
        r.seek(end)
        return []

    count = r.read_i32()
    if count <= 0:
        r.seek(end)
        return []

    rem = end - r.tell()

    # Check known primitive arrays first
    known_prim = _KNOWN_PRIMITIVE_ARRAYS.get(prop_name)
    if known_prim is not None:
        ptype, elem_sz = known_prim
        if count * elem_sz == rem:
            if ptype == "ObjectProperty":
                return [r.read_i32() for _ in range(count)]
            if ptype == "IntProperty":
                return [r.read_i32() for _ in range(count)]
            if ptype == "NameProperty":
                return [pkg.read_fname(r) for _ in range(count)]

    # Check known struct arrays (tagged property structs)
    if prop_name in _KNOWN_STRUCT_ARRAYS or (rem >= count * 8 and _looks_like_tagged_property_start(pkg, r, end)):
        items: List[Any] = []
        ok = True
        for _ in range(count):
            if r.tell() + 8 > end:
                ok = False
                break
            try:
                items.append(read_tagged_properties(pkg, r, max_pos=end))
            except Exception:
                ok = False
                break
        if ok and r.tell() == end:
            return items
        # Rewind if heuristic failed
        r.seek(end - rem)

    # Heuristic by exact byte stride per element
    if rem % count == 0:
        elem_sz = rem // count
        if elem_sz == 4:
            # ObjectProperty or IntProperty or FloatProperty — store raw int32 (caller knows type)
            return [r.read_i32() for _ in range(count)]
        if elem_sz == 8:
            # Could be FName or 2x int32
            return [pkg.read_fname(r) for _ in range(count)]
        if elem_sz == 12:
            return [r.read_vector() for _ in range(count)]
        if elem_sz == 16:
            return [r.read_bytes(16) for _ in range(count)]

    raw = r.read_bytes(rem)
    return [raw]


def read_tagged_properties(
    pkg: ME3Package,
    r: BinaryReader,
    max_pos: Optional[int] = None,
) -> PropertyCollection:
    """Read UE3 tagged properties starting at r.pos until 'None'."""
    limit = r.size if max_pos is None else min(max_pos, r.size)
    items: List[PropertyItem] = []

    while r.tell() + 8 <= limit:
        pname = pkg.read_fname(r)
        if pname.name == "None":
            break
        if r.tell() + 16 > limit:
            raise EOFError(f"Truncated property header for {pname.name}")

        ptype = pkg.read_fname(r)
        prop_size = r.read_i32()
        arr_idx = r.read_i32()

        struct_type = ""
        enum_type = ""
        val: Any

        if ptype.name == "StructProperty":
            struct_type = pkg.read_fname(r).name
            val = _read_struct_value(pkg, r, struct_type, prop_size)
        elif ptype.name == "ByteProperty":
            enum_type = pkg.read_fname(r).name
            if prop_size == 8:
                val = pkg.read_fname(r)
            elif prop_size == 1:
                val = r.read_u8()
            else:
                val = r.read_bytes(prop_size)
        elif ptype.name == "BoolProperty":
            val = r.read_u8() != 0
        elif ptype.name == "IntProperty":
            val = r.read_i32()
        elif ptype.name == "FloatProperty":
            val = r.read_f32()
        elif ptype.name in ("ObjectProperty", "ComponentProperty"):
            val = r.read_i32()
        elif ptype.name == "NameProperty":
            val = pkg.read_fname(r)
        elif ptype.name == "StrProperty":
            start = r.tell()
            val = r.read_fstring()
            if r.tell() != start + prop_size:
                r.seek(start + prop_size)
        elif ptype.name == "InterfaceProperty":
            val = r.read_i32() if prop_size == 4 else r.read_bytes(prop_size)
        elif ptype.name == "DelegateProperty":
            val = r.read_bytes(prop_size)
        elif ptype.name == "ArrayProperty":
            val = _read_array_value(pkg, r, pname.name, prop_size)
        else:
            val = r.read_bytes(prop_size)

        items.append(
            PropertyItem(
                name=pname.name,
                prop_type=ptype.name,
                value=val,
                name_number=pname.number,
                array_index=arr_idx,
                struct_type=struct_type,
                enum_type=enum_type,
            )
        )

    return PropertyCollection(items=items, binary_offset=r.tell())


def parse_export_properties(pkg: ME3Package, exp: ExportEntry) -> Tuple[PropertyCollection, BinaryReader]:
    """Read an export's properties and return (PropertyCollection, BinaryReader positioned at binary data)."""
    r = pkg.get_export_reader(exp)
    skip_object_header(pkg, exp, r)
    props = read_tagged_properties(pkg, r)
    return props, r


def merge_properties(own: PropertyCollection, base: PropertyCollection) -> PropertyCollection:
    """`own`'s properties, then those of `base` (its archetype's) that `own` doesn't set.

    UE3 saves an object's properties as differences from its ObjectArchetype: a property is
    matched by name and array index; an array is replaced whole; a struct is itself saved as
    differences, so two structs read as PropertyCollections are merged the same way.
    """
    if not base.items:
        return own
    mine = {(it.name, it.array_index): it for it in own.items}
    items: List[PropertyItem] = []
    for it in own.items:
        b = next((x for x in base.items if x.name == it.name and x.array_index == it.array_index), None) \
            if isinstance(it.value, PropertyCollection) else None
        if b is not None and isinstance(b.value, PropertyCollection):
            it = PropertyItem(it.name, it.prop_type, merge_properties(it.value, b.value), it.array_index,
                              it.struct_type, it.enum_type, it.name_number)
        items.append(it)
    items.extend(it for it in base.items if (it.name, it.array_index) not in mine)
    return PropertyCollection(items=items, binary_offset=own.binary_offset)


def export_properties_inherited(pkg: ME3Package, exp: ExportEntry, max_depth: int = 64) -> PropertyCollection:
    """The export's properties with those it inherits along its ObjectArchetype chain in `pkg`.

    Kismet and Matinee objects copied from a template keep only their differences from it: a
    prefab's sequence in a level is a copy of the prefab's, which is a copy of the prefab's
    previous version, and so on (17 deep in BioD_Cat002_100Intro), so a group's name, an
    InterpData's length, a track's keys and a variable's object can be several links away.
    A chain into another package, or to a class default, ends there. Memoised per package.
    """
    memo = pkg.memo.setdefault("inherited_properties", {})
    hit = memo.get(exp.uindex)
    if hit is not None:
        return hit
    props, _ = parse_export_properties(pkg, exp)
    arch = exp.archetype_index
    if arch > 0 and max_depth > 0:
        a_exp = pkg.get_export(arch)
        if a_exp is not None and a_exp.uindex != exp.uindex and not (a_exp.object_flags & RF_CLASS_DEFAULT_OBJECT):
            props = merge_properties(props, export_properties_inherited(pkg, a_exp, max_depth - 1))
    memo[exp.uindex] = props
    return props
