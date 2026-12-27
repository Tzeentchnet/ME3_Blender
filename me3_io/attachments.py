"""The separate pieces a character wears: armour plates, a shield, the Atlas's canopy.

The third game's `SFXModule_Armour` (one of an actor's `Modules`) holds up to eight
`ActiveArmour` pieces (`SFXArmourPiece`), each a mesh the game attaches to the body when the actor
spawns and can shoot off later. No component carries them, so a body built from its components
alone lacks them: the Atlas its canopy and plates, the Guardian its shield, the Engineer its
turret pack, the Brute its armour. Read with the 2026-12-26 Legendary Edition:

    Mesh                  a StaticMesh, or a SkeletalMesh rigged on the body's skeleton
    DestroyedMesh         what replaces it once shot (the Atlas's shattered canopy glass)
    AttachSocket          the body mesh's socket it sits on, or
    BoneName              the bone, with RelativeBoneLocation / Rotation / Scale
    bStartsDetached       not worn at first (the armour of armoured Husks and Cannibals)
    bMeshStartsHidden     never seen: a shape to shoot at (the Ravager's sacks)

A placed or conversation copy of an actor leaves what it doesn't change to its archetype, so the
modules and pieces are read along their archetype chains.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .asset_resolver import AssetResolver
from .package import ExportEntry, ME3Package
from .properties import PropertyCollection, parse_export_properties

Ref = Tuple[ME3Package, ExportEntry]

_MAX_CHAIN = 6
_PIECE_KEYS = (
    "Mesh", "DestroyedMesh", "AttachSocket", "BoneName", "ArmourName", "RelativeBoneLocation", "RelativeBoneRotation",
    "RelativeBoneScale", "bStartsDetached", "bMeshStartsHidden",
)


@dataclass(slots=True)
class AttachedPiece:
    """A piece of an actor's armour module, as the actor spawns with it."""

    name: str  # its ArmourName ("Canopy"), else its mesh's name
    mesh_pkg: ME3Package
    mesh_export: ExportEntry  # a StaticMesh or a SkeletalMesh
    socket: str = ""  # the body mesh's socket it sits on
    bone: str = ""  # else the bone, at the transform below
    location: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation: Tuple[int, int, int] = (0, 0, 0)
    scale: Tuple[float, float, float] = (1.0, 1.0, 1.0)

    @property
    def skinned(self) -> bool:
        """A mesh rigged on the body's own skeleton: built onto its armature, not placed on a bone."""
        return self.mesh_export.class_name == "SkeletalMesh"


def is_damage_property(name: str) -> bool:
    """Whether an actor's property names a component the game shows only once the actor is damaged or
    shielded: PSC_BrokenCockpit (the Atlas's shattered canopy), InvisShieldMesh (the shape a biotic
    barrier or a shield effect is drawn on)."""
    low = name.lower()
    return "broken" in low or low == "invisshieldmesh"


def _resolve(resolver: Optional[AssetResolver], pkg: ME3Package, uid: object) -> Optional[Ref]:
    if not isinstance(uid, int) or uid == 0:
        return None
    if resolver is not None:
        res = resolver.resolve_object(pkg, uid)
    else:
        res = (pkg, pkg.get_export(uid)) if uid > 0 else None
    return res if res is not None and res[1] is not None else None


def _inherited(
    pkg: ME3Package,
    exp: ExportEntry,
    keys: Sequence[str],
    resolver: Optional[AssetResolver],
    props: Optional[PropertyCollection] = None,
) -> Dict[str, Dict[int, Tuple[ME3Package, object]]]:
    """key -> array index -> (the package that sets it, value), each from the nearest link of the
    archetype chain that sets it. A native array's elements are inherited one by one."""
    out: Dict[str, Dict[int, Tuple[ME3Package, object]]] = {}
    cur: Optional[Ref] = (pkg, exp)
    seen = set()
    for _ in range(_MAX_CHAIN):
        if cur is None or (id(cur[0]), cur[1].uindex) in seen:
            break
        seen.add((id(cur[0]), cur[1].uindex))
        if props is None:
            props = parse_export_properties(cur[0], cur[1])[0]
        for it in props.items:
            if it.name in keys:
                out.setdefault(it.name, {}).setdefault(it.array_index, (cur[0], it.value))
        props = None
        cur = _resolve(resolver, cur[0], cur[1].archetype_index)
    return out


def actor_pieces(
    pkg: ME3Package,
    actor: ExportEntry,
    props: PropertyCollection,
    resolver: Optional[AssetResolver] = None,
) -> List[AttachedPiece]:
    """The armour pieces `actor` (whose own properties are `props`) wears as it spawns; without the
    ones that start detached or hidden."""
    modules = _inherited(pkg, actor, ("Modules",), resolver, props).get("Modules", {})
    out: List[AttachedPiece] = []
    for m_pkg, uids in modules.values():
        for uid in uids if isinstance(uids, list) else [uids]:
            # The class is known without loading another package for it
            if not isinstance(uid, int) or not _is_armour_module(m_pkg, uid):
                continue
            module = _resolve(resolver, m_pkg, uid)
            if module is None:
                continue
            slots = _inherited(module[0], module[1], ("ActiveArmour",), resolver).get("ActiveArmour", {})
            for _slot, (p_pkg, value) in sorted(slots.items()):
                for p_uid in value if isinstance(value, list) else [value]:
                    piece = _piece(_resolve(resolver, p_pkg, p_uid), resolver)
                    if piece is not None:
                        out.append(piece)
    return out


def _is_armour_module(pkg: ME3Package, uid: int) -> bool:
    if uid > 0:
        exp = pkg.get_export(uid)
        return exp is not None and exp.class_name.startswith("SFXModule_Armour")
    imp = pkg.get_import(uid) if uid < 0 else None
    return imp is not None and imp.class_name.startswith("SFXModule_Armour")


def _piece(ref: Optional[Ref], resolver: Optional[AssetResolver]) -> Optional[AttachedPiece]:
    if ref is None:
        return None
    keys = _inherited(ref[0], ref[1], _PIECE_KEYS, resolver)

    def value(name: str, default=None):
        hit = keys.get(name, {}).get(0)
        return hit[1] if hit is not None else default

    if value("bStartsDetached", False) or value("bMeshStartsHidden", False):
        return None
    m = keys.get("Mesh", {}).get(0)
    mesh = _resolve(resolver, m[0], m[1]) if m is not None else None
    if mesh is None or mesh[1].class_name not in ("StaticMesh", "SkeletalMesh"):
        return None

    def text(name: str) -> str:
        s = str(value(name, "") or "")
        return "" if s == "None" else s

    def vec(name: str, default):
        v = value(name)
        return tuple(v) if isinstance(v, tuple) and len(v) == 3 else default

    return AttachedPiece(
        name=text("ArmourName") or mesh[1].object_name,
        mesh_pkg=mesh[0],
        mesh_export=mesh[1],
        socket=text("AttachSocket"),
        bone=text("BoneName"),
        location=vec("RelativeBoneLocation", (0.0, 0.0, 0.0)),
        rotation=vec("RelativeBoneRotation", (0, 0, 0)),
        scale=vec("RelativeBoneScale", (1.0, 1.0, 1.0)),
    )
