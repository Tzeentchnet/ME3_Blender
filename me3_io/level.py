"""Mass Effect Level, StreamingLevels, CollectionActors, Actors, and Lights parser."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Collection, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

import numpy as np

from .asset_resolver import AssetResolver
from .attachments import AttachedPiece, actor_pieces, is_damage_property
from .binary_reader import BinaryReader
from .decal import DecalProjection, StaticReceiver, decal_projection, parse_static_receivers
from .package import ExportEntry, ME3Package
from .diagnostics import note_issue
from .game import ME3, GameProfile
from .lightmap import LightMap, SmcLodData, parse_smc_lod_data
from .morph_face import actor_morph_head
from .properties import PropertyCollection, parse_export_properties
from .skeletal_mesh import is_character_skeleton, parse_skeletal_mesh_bone_names


def ue3_rotator_to_matrix4x4(rot: Tuple[int, int, int]) -> List[float]:
    """Convert UE3 FRotator (Pitch, Yaw, Roll in 65536=360deg) to UE3 row-major 4x4 matrix."""
    pitch = (rot[0] / 65536.0) * (2.0 * math.pi)
    yaw = (rot[1] / 65536.0) * (2.0 * math.pi)
    roll = (rot[2] / 65536.0) * (2.0 * math.pi)

    sp, cp = math.sin(pitch), math.cos(pitch)
    sy, cy = math.sin(yaw), math.cos(yaw)
    sr, cr = math.sin(roll), math.cos(roll)

    # Unreal Engine FRotationMatrix (row-vector convention):
    # Row 0 (X axis): (cp*cy, cp*sy, sp)
    # Row 1 (Y axis): (sr*sp*cy - cr*sy, sr*sp*sy + cr*cy, -sr*cp)
    # Row 2 (Z axis): (-(cr*sp*cy + sr*sy), cy*sr - cr*sp*sy, cr*cp)
    return [
        cp * cy, cp * sy, sp, 0.0,
        sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp, 0.0,
        -(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]


def engine_rotator(rot: Sequence[int]) -> Tuple[int, int, int]:
    """The rotator the engine actually turns by. FRotationMatrix reads its sines and cosines from a
    16384-entry table (GMath.SinTab: index rot >> 2), so each component is floored to a multiple
    of 4 units. Mass Effect 2's Firewalker terrains at yaw -15359, -4095 and 41473 match their
    cached collision vertices only so (up to 0.7 m off otherwise)."""
    return tuple((int(r) >> 2) << 2 for r in rot)  # type: ignore[return-value]


def compose_ue3_matrix(
    location: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    rotation: Tuple[int, int, int] = (0, 0, 0),
    scale: float = 1.0,
    scale3d: Tuple[float, float, float] = (1.0, 1.0, 1.0),
) -> Tuple[float, ...]:
    """Compose UE3 row-major 4x4 matrix from Location, Rotator, DrawScale, DrawScale3D.

    An integer rotator (as properties store them) is floored as the engine does (engine_rotator);
    a fractional one (Matinee curves, look-at aims) is used as given, so animation stays smooth."""
    if all(isinstance(r, int) for r in rotation):
        rotation = engine_rotator(rotation)
    sx = scale * scale3d[0]
    sy = scale * scale3d[1]
    sz = scale * scale3d[2]
    rm = ue3_rotator_to_matrix4x4(rotation)
    return (
        rm[0] * sx, rm[1] * sx, rm[2] * sx, 0.0,
        rm[4] * sy, rm[5] * sy, rm[6] * sy, 0.0,
        rm[8] * sz, rm[9] * sz, rm[10] * sz, 0.0,
        location[0], location[1], location[2], 1.0,
    )


def mul_ue3_row_matrices(a: Sequence[float], b: Sequence[float]) -> Tuple[float, ...]:
    """Multiply two UE3 4x4 row-major matrices (a * b)."""
    out = [0.0] * 16
    for r in range(4):
        r4 = r * 4
        a0, a1, a2, a3 = a[r4], a[r4 + 1], a[r4 + 2], a[r4 + 3]
        for c in range(4):
            out[r4 + c] = a0 * b[c] + a1 * b[4 + c] + a2 * b[8 + c] + a3 * b[12 + c]
    return tuple(out)


@dataclass(slots=True)
class StaticMeshInstance:
    name: str
    mesh_pkg: ME3Package
    mesh_export: ExportEntry
    local_to_world: Tuple[float, ...]  # 16 floats (UE3 row-major)
    material_overrides: List[Optional[Tuple[ME3Package, ExportEntry]]] = field(default_factory=list)
    hidden: bool = False
    override_vertex_colors: Optional[np.ndarray] = None
    # Baked lighting; its texture uindices belong to light_map_pkg (the level package).
    light_map: Optional[LightMap] = None
    light_map_pkg: Optional[ME3Package] = None
    # Lighting channels the mesh is in (see primitive_lighting_channels)
    lighting_channels: FrozenSet[str] = frozenset(("Static",))
    # The actor export the component belongs to (0 inside a collection actor), its class, and the
    # component's own transform relative to it (None: identity). Cutscenes move the actor.
    actor_uid: int = 0
    actor_class: str = ""
    component_local: Optional[Tuple[float, ...]] = None
    # The StaticMeshComponent export (decals name their receivers by it)
    component_uid: int = 0


@dataclass(slots=True)
class SkeletalMeshInstance:
    name: str
    mesh_pkg: ME3Package
    mesh_export: ExportEntry
    local_to_world: Tuple[float, ...]
    material_overrides: List[Optional[Tuple[ME3Package, ExportEntry]]] = field(default_factory=list)
    hidden: bool = False
    component_uid: int = 0
    parent_component_uid: int = 0
    actor_class: str = ""
    # A cinematic BioStage rig (see is_cinematic_stage)
    stage: bool = False
    # The actor's MorphHead (BioMorphFace), on its head component (the one whose mesh is the
    # morph's base head) and on the hair the morph adds. The game applies it at run time
    # (see morph_face.py).
    morph_head: Optional[Tuple[ME3Package, ExportEntry]] = None
    # The morph's material parameters go onto material_overrides too: they are an appearance's
    # plain instances (appearance.py), not ones cooked for this pawn with the morph's values
    morph_materials: bool = False
    # The actor export the component belongs to, and the component's own transform relative to
    # it (None: identity). Cutscenes move the actor and keep the component offset (pawn bodies
    # sit 88 units below the actor).
    actor_uid: int = 0
    component_local: Optional[Tuple[float, ...]] = None
    lighting_channels: FrozenSet[str] = frozenset(("Dynamic", "CompositeDynamic"))
    # On an actor's body: the armour pieces placed on its sockets and bones (attachments.py).
    # Pieces rigged on the body's skeleton are instances of their own, attached to the body.
    pieces: List[AttachedPiece] = field(default_factory=list)


def is_cinematic_stage(actor_name: str, actor_class: str) -> bool:
    """A BioStage actor: the stage rig (ST_*_mesh) that cinematics play their actors and
    cameras on. Its class is BioStage and its actors are named BioStage_<n>."""
    return actor_class.lower() == "biostage" or "biostage" in actor_name.lower()


def stage_component_uids(instances: Sequence[SkeletalMeshInstance]) -> Set[int]:
    """Component uids of stage rigs and of everything attached to one, at any depth."""
    by_uid = {s.component_uid: s for s in instances if s.component_uid}
    memo: Dict[int, bool] = {}

    def on_stage(inst: SkeletalMeshInstance, depth: int = 0) -> bool:
        if inst.stage:
            return True
        parent = by_uid.get(inst.parent_component_uid)
        if parent is None or depth > 32:
            return False
        hit = memo.get(parent.component_uid)
        if hit is None:
            hit = memo[parent.component_uid] = on_stage(parent, depth + 1)
        return hit

    return {s.component_uid for s in instances if s.component_uid and on_stage(s)}


@dataclass(slots=True)
class LightInstance:
    name: str
    light_type: str  # "POINT" | "SPOT" | "DIRECTIONAL"
    local_to_world: Tuple[float, ...]
    color: Tuple[float, float, float]  # linear RGB [0..1] (LightColor through a 2.2 power curve)
    brightness: float = 1.0
    radius: float = 1024.0  # UE3 units (cm); light has no effect beyond it
    falloff_exponent: float = 2.0  # UE3 attenuation: (1 - (d / radius)^2) ^ falloff_exponent
    inner_cone_deg: float = 0.0
    outer_cone_deg: float = 44.0
    enabled: bool = True
    lightmap_guid: Optional[bytes] = None  # light-maps list the GUIDs of the lights baked into them
    # Lighting channels the light reaches: it lights a mesh only if their channels overlap
    lighting_channels: FrozenSet[str] = frozenset(("BSP", "Static", "Dynamic", "CompositeDynamic"))


@dataclass(slots=True)
class StreamingLevelRef:
    package_name: str
    offset: Tuple[float, float, float] = (0.0, 0.0, 0.0)


# Engine.Default__Terrain (all three games): a terrain that keeps it has no DrawScale3D of its own
# (Mass Effect 2's Unc1Explore)
TERRAIN_DEFAULT_SCALE3D = (256.0, 256.0, 256.0)


@dataclass(slots=True)
class TerrainActor:
    """A Terrain actor to build (me3_io.terrain parses it when the builder needs it)."""

    name: str
    pkg: ME3Package
    export: ExportEntry
    local_to_world: Tuple[float, ...]
    hidden: bool = False
    lighting_channels: FrozenSet[str] = frozenset(("Static",))


@dataclass(slots=True)
class FoliageComponentRef:
    """A FoliageFactory's FoliageComponent: stored foliage instances (me3_io.foliage parses them)."""

    name: str  # the factory actor's name
    pkg: ME3Package
    export: ExportEntry
    hidden: bool = False
    lighting_channels: FrozenSet[str] = frozenset(("Static",))


@dataclass(slots=True)
class DecalReceiverRef:
    """One cooked receiver of a decal, with the static mesh it lies on."""

    data: StaticReceiver
    local_to_world: Tuple[float, ...]  # the receiving component's (UE3 row-major)
    receiver: "StaticMeshInstance"


@dataclass(slots=True)
class DecalInstance:
    """A DecalActor: its projector and the receiver geometry the cook stored (see me3_io.decal)."""

    name: str  # the actor's name
    pkg: ME3Package
    component: ExportEntry
    projection: DecalProjection
    material: Optional[Tuple[ME3Package, ExportEntry]] = None
    receivers: List[DecalReceiverRef] = field(default_factory=list)
    hidden: bool = False
    actor_uid: int = 0
    # Receivers whose component isn't among the level's static meshes (left out, hidden, or a
    # mesh that doesn't resolve)
    missing_receivers: int = 0


@dataclass(slots=True)
class LevelData:
    package_name: str
    streaming_levels: List[StreamingLevelRef] = field(default_factory=list)
    static_instances: List[StaticMeshInstance] = field(default_factory=list)
    skeletal_instances: List[SkeletalMeshInstance] = field(default_factory=list)
    lights: List[LightInstance] = field(default_factory=list)
    terrains: List[TerrainActor] = field(default_factory=list)
    foliage: List[FoliageComponentRef] = field(default_factory=list)
    decals: List[DecalInstance] = field(default_factory=list)
    skipped_characters: int = 0  # character actors left out by ignore_characters


@dataclass(slots=True)
class ActorInfo:
    """What a cutscene needs to know about a level actor (see actor_index)."""

    uindex: int
    name: str  # object name with its number, as Kismet shows it (InterpActor_3)
    class_name: str
    tag: str = ""
    location: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation: Tuple[int, int, int] = (0, 0, 0)
    draw_scale: float = 1.0
    draw_scale3d: Tuple[float, float, float] = (1.0, 1.0, 1.0)
    hidden: bool = False  # bHidden: shown by Kismet or a cutscene's Visibility track
    # The actor this one is attached to (it follows when that one moves), and the bone on it
    base: int = 0
    base_bone: str = ""
    # Emitter / LensFlareSource: the ParticleSystem or LensFlare it plays, and whether it starts on
    effect: str = ""
    auto_activate: bool = True

    @property
    def matrix(self) -> Tuple[float, ...]:
        return compose_ue3_matrix(self.location, self.rotation, self.draw_scale, self.draw_scale3d)


def _vec3(v, default):
    return tuple(v) if isinstance(v, tuple) and len(v) == 3 else default


def actor_index(pkg: ME3Package) -> Dict[int, ActorInfo]:
    """Every actor of the package's levels by export uindex, read once per package.

    Actors are the exports directly inside a Level. Cutscenes find theirs by Kismet binding (the
    uindex) or by Tag, move them, and take along the actors attached to them (Base)."""
    hit = pkg.memo.get("actor_index")
    if hit is not None:
        return hit  # type: ignore[return-value]
    out: Dict[int, ActorInfo] = {}
    levels = {e.uindex for e in pkg.find_exports_by_class("Level")}
    for exp in pkg.exports:
        if exp.outer_index not in levels:
            continue
        try:
            props, _ = parse_export_properties(pkg, exp)
        except Exception:
            continue
        tag = props.get("Tag")
        base = props.get("Base", 0)
        bone = props.get("BaseBoneName")
        inherited = archetype_actor_props(pkg, exp, props)
        ds = _actor_prop(props, inherited, "DrawScale", default=1.0)
        info = ActorInfo(
            uindex=exp.uindex,
            name=f"{exp.object_name}_{exp.object_number - 1}" if exp.object_number > 0 else exp.object_name,
            class_name=exp.class_name,
            tag=str(tag) if tag is not None and str(tag) != "None" else "",
            location=_vec3(_actor_prop(props, inherited, "Location"), (0.0, 0.0, 0.0)),
            rotation=_vec3(_actor_prop(props, inherited, "Rotation"), (0, 0, 0)),
            draw_scale=float(ds) if isinstance(ds, (int, float)) else 1.0,
            draw_scale3d=_vec3(_actor_prop(props, inherited, "DrawScale3D"), (1.0, 1.0, 1.0)),
            hidden=bool(_actor_prop(props, inherited, "bHidden", default=False)),
            base=base if isinstance(base, int) and base > 0 else 0,
            base_bone=str(bone) if bone is not None and str(bone) != "None" else "",
        )
        for comp_prop in ("ParticleSystemComponent", "LensFlareComp"):
            c_uid = props.get(comp_prop, 0)
            c_exp = pkg.get_export(c_uid) if isinstance(c_uid, int) and c_uid > 0 else None
            if c_exp is None:
                continue
            try:
                cprops, _ = parse_export_properties(pkg, c_exp)
            except Exception:
                continue
            template = cprops.get("Template", 0)
            if isinstance(template, int) and template != 0:
                info.effect = pkg.resolve_object_name(template)
            info.auto_activate = bool(cprops.get("bAutoActivate", True))
        out[exp.uindex] = info
    pkg.memo["actor_index"] = out
    return out


def attached_actors(pkg: ME3Package, actor_uid: int) -> List[ActorInfo]:
    """The actors attached to `actor_uid` (their Base), at any depth, parents first."""
    index = actor_index(pkg)
    children: Dict[int, List[ActorInfo]] = {}
    for info in index.values():
        if info.base:
            children.setdefault(info.base, []).append(info)
    out: List[ActorInfo] = []
    seen = {actor_uid}
    todo = [actor_uid]
    while todo:
        for child in children.get(todo.pop(0), ()):
            if child.uindex not in seen:
                seen.add(child.uindex)
                out.append(child)
                todo.append(child.uindex)
    return out


def _prop_ci(props: PropertyCollection, *names: str, default=None):
    for n in names:
        if n in props:
            return props.get(n)
    low_map = {it.name.lower(): it.value for it in props.items if it.array_index == 0}
    for n in names:
        if n.lower() in low_map:
            return low_map[n.lower()]
    return default


# What a placed actor takes from its archetype when it does not save its own (lower case)
_ARCHETYPE_ACTOR_KEYS = ("location", "rotation", "drawscale", "drawscale3d", "prepivot", "bhidden")


def in_level(pkg: ME3Package, exp: ExportEntry) -> bool:
    """True for an actor placed in a level (its outers reach a Level). The actors of a Prefab
    (BioVFX_Env_Galaxymap.Prefabs.<prefab>.<prefab>_Arc0) and archetypes kept in a package folder
    are templates: the game spawns only the level's copies of them."""
    seen = set()
    e: Optional[ExportEntry] = exp
    while e is not None and e.uindex not in seen:
        seen.add(e.uindex)
        if e.class_name == "Level":
            return True
        e = pkg.get_export(e.outer_index) if e.outer_index > 0 else None
    return False


def prefab_actors(pkg: ME3Package, prefab: ExportEntry) -> List[ExportEntry]:
    """A Prefab's template actors: its PrefabArchetypes in this package (an archetype the prefab
    takes from another package is left out), else the actors saved inside it. They are placed in
    the prefab's own frame: a level's copy is the template moved by its PrefabInstance."""
    try:
        props, _ = parse_export_properties(pkg, prefab)
    except Exception:
        props = None
    out: List[ExportEntry] = []
    seen: Set[int] = set()
    for item in props.get_all("PrefabArchetypes") if props is not None else ():
        for uid in item.value if isinstance(item.value, list) else [item.value]:
            exp = pkg.get_export(uid) if isinstance(uid, int) and uid > 0 and uid not in seen else None
            if exp is not None:
                seen.add(uid)
                out.append(exp)
    if not out and (props is None or "PrefabArchetypes" not in props):
        sequences = ("Sequence", "PrefabSequence")
        out = [e for e in pkg.exports if e.outer_index == prefab.uindex and e.class_name not in sequences]
    return out


def archetype_actor_props(
    pkg: ME3Package,
    exp: ExportEntry,
    props: PropertyCollection,
    resolver: Optional[AssetResolver] = None,
) -> Dict[str, object]:
    """The transform keys and bHidden (lower case) an actor leaves to its archetype chain.

    A package saves only what differs from the archetype, so a prefab's copy of an actor keeps
    the prefab's DrawScale3D, Rotation, ... there: BioA_Nor_210CIC's Normandy hologram
    (SkeletalMeshActor_2) has its 0.035 scale only on Nor2_Deck_Hologram_wUpgrades_Prefab_Arc0.
    Class defaults (Default__*) are left to the callers' own defaults."""
    own = {it.name.lower() for it in props.items if it.array_index == 0}
    want = [k for k in _ARCHETYPE_ACTOR_KEYS if k not in own]
    out: Dict[str, object] = {}
    cur_pkg, cur_exp = pkg, exp
    seen = set()
    for _ in range(8):
        if not want:
            break
        arch_uid = cur_exp.archetype_index
        if arch_uid == 0 or (id(cur_pkg), arch_uid) in seen:
            break
        seen.add((id(cur_pkg), arch_uid))
        if cur_pkg.resolve_object_name(arch_uid).startswith("Default__"):
            break  # not resolved: that would load the class's package for every actor
        ares = (
            resolver.resolve_object(cur_pkg, arch_uid)
            if resolver
            else ((cur_pkg, cur_pkg.get_export(arch_uid)) if arch_uid > 0 else None)
        )
        if ares is None or ares[1] is None:
            break
        cur_pkg, cur_exp = ares
        try:
            aprops, _ = parse_export_properties(cur_pkg, cur_exp)
        except Exception as ex:
            note_issue(resolver, "actor archetype", f"{cur_pkg.name}.{cur_exp.object_name}", ex)
            break
        alow = {it.name.lower(): it.value for it in aprops.items if it.array_index == 0}
        for k in list(want):
            if k in alow:
                out[k] = alow[k]
                want.remove(k)
    return out


_MISSING = object()


def _actor_prop(props: PropertyCollection, inherited: Optional[Dict[str, object]], name: str, default=None):
    """`name` from the actor's own properties, else from its archetypes (archetype_actor_props)."""
    v = _prop_ci(props, name, default=_MISSING)
    if v is _MISSING:
        v = (inherited or {}).get(name.lower(), default)
    return v


def _actor_matrix(
    props: PropertyCollection,
    default_scale3d: Tuple[float, float, float] = (1.0, 1.0, 1.0),
    inherited: Optional[Dict[str, object]] = None,
) -> Tuple[float, ...]:
    """`default_scale3d`: the class's DrawScale3D, for an actor that does not set its own.
    `inherited`: what its archetypes set (archetype_actor_props)."""
    loc = _actor_prop(props, inherited, "Location", default=(0.0, 0.0, 0.0))
    rot = _actor_prop(props, inherited, "Rotation", default=(0, 0, 0))
    ds = float(_actor_prop(props, inherited, "DrawScale", default=1.0) or 1.0)
    ds3 = _actor_prop(props, inherited, "DrawScale3D", default=default_scale3d)
    if not isinstance(loc, tuple) or len(loc) != 3:
        loc = (0.0, 0.0, 0.0)
    if not isinstance(rot, tuple) or len(rot) != 3:
        rot = (0, 0, 0)
    if not isinstance(ds3, tuple) or len(ds3) != 3:
        ds3 = default_scale3d
    base_mat = compose_ue3_matrix(loc, rot, ds, ds3)
    pre_pivot = _actor_prop(props, inherited, "PrePivot", default=None)
    if isinstance(pre_pivot, tuple) and len(pre_pivot) == 3 and any(abs(v) > 1e-6 for v in pre_pivot):
        pre_mat = (
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            -pre_pivot[0], -pre_pivot[1], -pre_pivot[2], 1.0,
        )
        return mul_ue3_row_matrices(pre_mat, base_mat)
    return base_mat


def _component_local_matrix(props: "PropertyCollection | Dict[str, object]") -> Optional[Tuple[float, ...]]:
    trans = props.get("Translation")
    rot = props.get("Rotation")
    sc = props.get("Scale")
    sc3 = props.get("Scale3D")
    if trans is None and rot is None and sc is None and sc3 is None:
        return None
    t = trans if isinstance(trans, tuple) and len(trans) == 3 else (0.0, 0.0, 0.0)
    r = rot if isinstance(rot, tuple) and len(rot) == 3 else (0, 0, 0)
    s = float(sc) if isinstance(sc, (int, float)) else 1.0
    s3 = sc3 if isinstance(sc3, tuple) and len(sc3) == 3 else (1.0, 1.0, 1.0)
    return compose_ue3_matrix(t, r, s, s3)


def _lod_data(r: BinaryReader, owner: object, what: str) -> SmcLodData:
    """A StaticMeshComponent's light-map and override vertex colours; empty if they don't parse."""
    try:
        return parse_smc_lod_data(r)
    except Exception as ex:
        note_issue(owner, "light-map / vertex colours", what, ex)
        return SmcLodData()


def _resolve_component_props_with_archetype(
    pkg: ME3Package,
    c_exp: ExportEntry,
    resolver: Optional[AssetResolver],
) -> Tuple[PropertyCollection, BinaryReader, Dict[str, Tuple[ME3Package, object]]]:
    """Parse component properties and inherit missing mesh/material/transform keys along archetype chain."""
    cprops, c_rem = parse_export_properties(pkg, c_exp)
    merged: Dict[str, Tuple[ME3Package, object]] = {}
    track_keys = ("StaticMesh", "SkeletalMesh", "Materials", "Translation", "Rotation", "Scale", "Scale3D", "HiddenGame", "LightingChannels")
    for k in track_keys:
        if k in cprops:
            merged[k] = (pkg, cprops.get(k))

    cur_pkg, cur_exp = pkg, c_exp
    for _ in range(4):
        if all(k in merged for k in ("StaticMesh", "Materials", "Translation")):
            break
        arch_uid = cur_exp.archetype_index
        if arch_uid == 0:
            break
        ares = (
            resolver.resolve_object(cur_pkg, arch_uid)
            if resolver
            else ((cur_pkg, cur_pkg.get_export(arch_uid)) if arch_uid > 0 else None)
        )
        if ares is None or ares[1] is None:
            break
        cur_pkg, cur_exp = ares
        try:
            aprops, _ = parse_export_properties(cur_pkg, cur_exp)
        except Exception:
            break
        for k in track_keys:
            if k not in merged and k in aprops:
                merged[k] = (cur_pkg, aprops.get(k))

    return cprops, c_rem, merged


def _ref_path(ref: Tuple[ME3Package, ExportEntry]) -> str:
    return ref[0].get_full_object_path(ref[1].uindex).lower()


def morph_meshes(
    pkg: ME3Package, exp: ExportEntry, resolver: Optional[AssetResolver]
) -> Tuple[Optional[str], Optional[Tuple[ME3Package, ExportEntry]]]:
    """A BioMorphFace's base head (lower-case full path) and hair mesh, without its vertices."""
    props, _ = parse_export_properties(pkg, exp)
    out = []
    for name in ("m_oBaseHead", "m_oHairMesh"):
        uid = props.get(name, 0)
        res = (resolver.resolve_object(pkg, uid) if resolver else ((pkg, pkg.get_export(uid)) if uid > 0 else None)) if isinstance(uid, int) and uid else None
        out.append(res if res is not None and res[1] is not None and res[1].class_name == "SkeletalMesh" else None)
    return (_ref_path(out[0]) if out[0] is not None else None), out[1]


def _add_morph_hair(
    instances: List["SkeletalMeshInstance"],
    first: int,
    hair: Tuple[ME3Package, ExportEntry],
    name: str,
) -> None:
    """The game puts the morph head's hair on the pawn's hair component at run time. When the
    actor's instances (from `first` on) have a morph head but no hair mesh (`_HIR_` in the name),
    add one attached like the head."""
    mine = instances[first:]
    head = next((i for i in mine if i.morph_head is not None), None)
    if head is None or any("_hir_" in i.mesh_export.object_name.lower() for i in mine):
        return
    instances.append(
        SkeletalMeshInstance(
            name=name,
            mesh_pkg=hair[0],
            mesh_export=hair[1],
            local_to_world=head.local_to_world,
            hidden=head.hidden,
            parent_component_uid=head.parent_component_uid,
            actor_class=head.actor_class,
            actor_uid=head.actor_uid,
            component_local=head.component_local,
            lighting_channels=head.lighting_channels,
            morph_head=head.morph_head,
        )
    )


def _add_pieces(instances: List["SkeletalMeshInstance"], first: int, pieces: Sequence[AttachedPiece], body_uid: int) -> None:
    """Give the actor's body (the instance of component `body_uid`, else its first that hangs on no
    other) its armour pieces: those rigged on its skeleton as instances attached to it, the others
    in its `pieces`."""
    mine = instances[first:]
    body = next((i for i in mine if i.component_uid == body_uid), None) or next(
        (i for i in mine if not i.parent_component_uid), None
    )
    if body is None:
        return
    for piece in pieces:
        if not piece.skinned:
            body.pieces.append(piece)
            continue
        instances.append(
            SkeletalMeshInstance(
                name=f"{body.name}_{piece.name}",
                mesh_pkg=piece.mesh_pkg,
                mesh_export=piece.mesh_export,
                local_to_world=body.local_to_world,
                hidden=body.hidden,
                parent_component_uid=body.component_uid,
                actor_class=body.actor_class,
                actor_uid=body.actor_uid,
                component_local=body.component_local,
                lighting_channels=body.lighting_channels,
            )
        )


def _resolve_material_overrides(
    pkg: ME3Package,
    mats: object,
    resolver: Optional[AssetResolver],
) -> List[Optional[Tuple[ME3Package, ExportEntry]]]:
    if not isinstance(mats, list) or not mats:
        return []
    out: List[Optional[Tuple[ME3Package, ExportEntry]]] = []
    for uid in mats:
        if not isinstance(uid, int) or uid == 0:
            out.append(None)
            continue
        res = resolver.resolve_object(pkg, uid) if resolver else ((pkg, pkg.get_export(uid)) if uid > 0 else None)
        if res is not None and res[1] is not None:
            out.append((res[0], res[1]))
        else:
            out.append(None)
    return out


# Native class defaults (Engine.pcc Default__*LightComponent) for keys a component and its
# archetypes leave unset.
_LIGHT_DEFAULTS: Dict[str, object] = {
    "LightColor": (255, 255, 255, 255),
    "Brightness": 1.0,
    "bEnabled": True,
    "Radius": 1024.0,
    "FalloffExponent": 2.0,
    "InnerConeAngle": 0.0,
    "OuterConeAngle": 44.0,
}


# Engine.Default__LightComponent: lights reach BSP, static and dynamic primitives and
# character light environments (CompositeDynamic) unless a template or the light says not.
LIGHT_CHANNEL_DEFAULTS: Dict[str, bool] = {"BSP": True, "Static": True, "Dynamic": True, "CompositeDynamic": True}
# Actor classes whose meshes move, so UE3 puts them in the Dynamic channel by default
_MOVABLE_ACTOR_TOKENS = ("interp", "kactor", "mover", "pawn", "stunt", "skeletal", "stage")


def lighting_channel_flags(pc: Optional[PropertyCollection]) -> Dict[str, bool]:
    """The fields a LightingChannels struct stores (only those that differ from its template),
    keyed by full name (Cinematic_1, Unnamed_3, ...)."""
    if not isinstance(pc, PropertyCollection):
        return {}
    return {it.full_name: bool(it.value) for it in pc.items}


def light_lighting_channels(chain: Sequence[Optional[PropertyCollection]]) -> FrozenSet[str]:
    """A light's channels: per field, the first of the light, its archetypes, then the class default."""
    flags: Dict[str, bool] = {}
    for pc in chain:
        for k, v in lighting_channel_flags(pc).items():
            flags.setdefault(k, v)
    for k, v in LIGHT_CHANNEL_DEFAULTS.items():
        flags.setdefault(k, v)
    return frozenset(k for k, v in flags.items() if v and k != "bInitialized")


def primitive_lighting_channels(
    pc: Optional[PropertyCollection], movable: bool, light_environment: bool = False
) -> FrozenSet[str]:
    """A mesh's channels. Until bInitialized is set, UE3 adds Static to meshes that don't move
    and Dynamic to those that do, keeping any channel already ticked. Meshes with a light
    environment (skeletal props) also take the lights composited into it (CompositeDynamic)."""
    flags = lighting_channel_flags(pc)
    on = {k for k, v in flags.items() if v and k != "bInitialized"}
    if not flags.get("bInitialized"):
        on.add("Dynamic" if movable else "Static")
    if light_environment:
        on.add("CompositeDynamic")
    return frozenset(on)


def is_movable_actor_class(actor_class: str) -> bool:
    low = actor_class.lower()
    return any(t in low for t in _MOVABLE_ACTOR_TOKENS)


def _srgb_byte_to_linear(c: int) -> float:
    """UE3 converts FColor to FLinearColor with a 2.2 power curve."""
    return (max(0, min(255, int(c))) / 255.0) ** 2.2


def _light_props_with_archetype(
    pkg: ME3Package,
    c_exp: ExportEntry,
    cprops: PropertyCollection,
    resolver: Optional[AssetResolver],
) -> Dict[str, object]:
    """Light settings from the component, then its archetype chain, then the class defaults.

    Lights placed from a template (e.g. a light actor archetype in the same package) only
    store the values that differ from that template.
    """
    out: Dict[str, object] = {k: cprops.get(k) for k in _LIGHT_DEFAULTS if cprops.get(k) is not None}
    channel_chain = [cprops.get("LightingChannels")]
    cur_pkg, cur_exp = pkg, c_exp
    for _ in range(4):
        if cur_exp.archetype_index == 0:
            break
        arch_uid = cur_exp.archetype_index
        ares = (
            resolver.resolve_object(cur_pkg, arch_uid)
            if resolver
            else ((cur_pkg, cur_pkg.get_export(arch_uid)) if arch_uid > 0 else None)
        )
        if ares is None or ares[1] is None:
            break
        cur_pkg, cur_exp = ares
        try:
            aprops, _ = parse_export_properties(cur_pkg, cur_exp)
        except Exception as ex:
            note_issue(resolver, "light archetype", f"{cur_pkg.name}.{cur_exp.object_name}", ex)
            break
        for k in _LIGHT_DEFAULTS:
            if k not in out and aprops.get(k) is not None:
                out[k] = aprops.get(k)
        channel_chain.append(aprops.get("LightingChannels"))
    for k, v in _LIGHT_DEFAULTS.items():
        out.setdefault(k, v)
    out["LightingChannels"] = light_lighting_channels(channel_chain)
    return out


def _extract_light_from_component(
    name: str,
    pkg: ME3Package,
    c_exp: ExportEntry,
    cprops: PropertyCollection,
    l2w: Tuple[float, ...],
    resolver: Optional[AssetResolver] = None,
) -> Optional[LightInstance]:
    low = c_exp.class_name.lower()
    if "spot" in low:
        ltype = "SPOT"
    elif "directional" in low:
        ltype = "DIRECTIONAL"
    elif "point" in low:
        ltype = "POINT"
    else:
        return None

    lp = _light_props_with_archetype(pkg, c_exp, cprops, resolver)
    col_raw = lp["LightColor"]
    if isinstance(col_raw, tuple) and len(col_raw) >= 3:
        color = tuple(_srgb_byte_to_linear(c) for c in col_raw[:3])
    else:
        color = (1.0, 1.0, 1.0)

    def _num(key: str) -> float:
        v = lp[key]
        return float(v) if isinstance(v, (int, float)) else float(_LIGHT_DEFAULTS[key])

    return LightInstance(
        name=name,
        light_type=ltype,
        local_to_world=l2w,
        color=color,
        brightness=_num("Brightness"),
        radius=_num("Radius"),
        falloff_exponent=_num("FalloffExponent"),
        inner_cone_deg=_num("InnerConeAngle"),
        outer_cone_deg=_num("OuterConeAngle"),
        enabled=bool(lp["bEnabled"]),
        # The component's own: an archetype's GUID belongs to the template, not this light
        lightmap_guid=bytes(guid) if isinstance(guid := cprops.get("LightmapGuid"), (bytes, bytearray)) else None,
        lighting_channels=lp["LightingChannels"],
    )


def _parse_decal_actor(
    pkg: ME3Package,
    a_exp: ExportEntry,
    aprops: PropertyCollection,
    actor_hidden: bool,
    resolver: Optional[AssetResolver],
) -> Optional[DecalInstance]:
    """A DecalActor's decal: its component's projector frame, material and cooked receivers.
    The receivers' meshes are looked up once every actor is read (_attach_decal_receivers)."""
    c_uid = aprops.get("Decal", 0)
    c_exp = pkg.get_export(c_uid) if isinstance(c_uid, int) and c_uid > 0 else None
    if c_exp is None:
        return None
    what = f"{pkg.name}.{a_exp.object_name}"
    try:
        cprops, c_rem = parse_export_properties(pkg, c_exp)
        projection = decal_projection(cprops)
        if projection is None:
            return None
        receivers = parse_static_receivers(c_rem, pkg.game)
    except Exception as ex:
        note_issue(resolver, "decal", what, ex)
        return None
    hidden = actor_hidden or bool(cprops.get("HiddenGame", False))
    material = None
    m_uid = cprops.get("DecalMaterial", 0)
    if isinstance(m_uid, int) and m_uid != 0:
        material = resolver.resolve_object(pkg, m_uid) if resolver else ((pkg, pkg.get_export(m_uid)) if m_uid > 0 else None)
        if material is not None and material[1] is None:
            material = None
    inst = DecalInstance(
        name=f"{a_exp.object_name}_{a_exp.uindex}", pkg=pkg, component=c_exp, projection=projection,
        material=material, hidden=hidden, actor_uid=a_exp.uindex,
    )
    inst.receivers = [DecalReceiverRef(r, (), None) for r in receivers]  # type: ignore[arg-type]
    return inst


def _attach_decal_receivers(level_data: LevelData) -> None:
    """Pair each decal's receivers with the static meshes they lie on, dropping the others."""
    if not level_data.decals:
        return
    by_component = {s.component_uid: s for s in level_data.static_instances if s.component_uid}
    for decal in level_data.decals:
        kept = []
        for ref in decal.receivers:
            inst = by_component.get(ref.data.component)
            if inst is None:
                decal.missing_receivers += 1
                continue
            kept.append(DecalReceiverRef(ref.data, inst.local_to_world, inst))
        decal.receivers = kept


def parse_streaming_levels(pkg: ME3Package) -> List[StreamingLevelRef]:
    """Read only the World's StreamingLevels list (package names + offsets)."""
    refs: List[StreamingLevelRef] = []
    for w_cls in ("BioWorldInfo", "WorldInfo"):
        for w_exp in pkg.find_exports_by_class(w_cls):
            try:
                wprops, _ = parse_export_properties(pkg, w_exp)
            except Exception:
                continue
            for sl_uid in wprops.get("StreamingLevels", []):
                if not isinstance(sl_uid, int) or sl_uid <= 0:
                    continue
                sl_exp = pkg.get_export(sl_uid)
                if sl_exp is None:
                    continue
                try:
                    sl_props, _ = parse_export_properties(pkg, sl_exp)
                except Exception:
                    continue
                pname = sl_props.get("PackageName")
                if pname is None:
                    continue
                pname_str = str(pname)
                if pname_str and pname_str != "None":
                    off = sl_props.get("Offset", (0.0, 0.0, 0.0))
                    if not isinstance(off, tuple) or len(off) != 3:
                        off = (0.0, 0.0, 0.0)
                    refs.append(StreamingLevelRef(package_name=pname_str, offset=off))
    return refs


def select_streaming_levels(
    refs: Sequence[StreamingLevelRef],
    root_name: str,
    include_design_levels: bool = True,
    only: Optional[Collection[str]] = None,
    max_levels: int = 0,
    game: GameProfile = ME3,
    listed: Optional[Collection[str]] = None,
    visited: Optional[Set[str]] = None,
) -> List[StreamingLevelRef]:
    """The streaming levels a level import loads, in World order.

    Leaves out the root itself, repeats, and the levels with nothing to see: localisation
    (`_LOC_`) and sound levels (BioS_*; the first game's *_SND). `only` (lower-case package
    names) keeps just the ticked levels; without it, design levels (BioD_*; the first game's
    *_DSG, *_PLC, *_CIN) follow `include_design_levels`. With `listed` (the names the checklist
    shows), `only` decides only for those: a level it doesn't show (one a hub streams, see
    hub_streaming_levels) follows `include_design_levels`. `max_levels` caps the list before
    filtering (0 = all). `game` says how the game names its levels. `visited` (lower-case names)
    carries the levels already seen across calls; every level of `refs` is added to it, picked or not.
    """
    if max_levels > 0:
        refs = refs[:max_levels]
    if visited is None:
        visited = set()
    visited.add(root_name.lower())
    out: List[StreamingLevelRef] = []
    for sref in refs:
        low = sref.package_name.lower()
        if low in visited or game.is_skipped_level(low):
            continue
        visited.add(low)
        if only is not None and (listed is None or low in listed):
            if low not in only:
                continue
        elif not include_design_levels and game.is_design_level(low):
            continue
        out.append(sref)
    return out


def hub_streaming_levels(
    hub: StreamingLevelRef,
    hub_refs: Sequence[StreamingLevelRef],
    game: GameProfile = ME3,
) -> List[StreamingLevelRef]:
    """The levels a streamed sub-level streams itself, offset by the hub's own offset.

    Many maps stream their areas through hub levels: BioP_CerJcb streams BioA_CerJcb and
    BioD_CerJcb, whose own StreamingLevels hold the facility's 22 art and 39 design levels (the
    hub itself holds only two lights). Only a hub that is a sub-level of a map is followed, and
    only to levels: BioP_Global streams the henchmen's BioH_* packages, the party the game
    spawns, which are not part of the map. Empty for any other `hub`."""
    if not game.is_sub_level(hub.package_name.lower()):
        return []
    ox, oy, oz = hub.offset
    out: List[StreamingLevelRef] = []
    for r in hub_refs:
        low = r.package_name.lower()
        if not game.is_sub_level(low) or game.is_skipped_level(low):
            continue
        x, y, z = r.offset
        out.append(StreamingLevelRef(package_name=r.package_name, offset=(ox + x, oy + y, oz + z)))
    return out


def expand_streaming_levels(
    refs: Sequence[StreamingLevelRef],
    root_name: str,
    hub_refs: Callable[[str], Optional[Sequence[StreamingLevelRef]]],
    game: GameProfile = ME3,
    max_depth: int = 4,
) -> List[Tuple[StreamingLevelRef, str]]:
    """Every level a persistent level streams, with the hub each came through ('' for its own
    list), depth first: each hub's levels follow it. `hub_refs(name)` gives a level's own
    StreamingLevels (None or empty for none, or when it is not worth reading). Levels with
    nothing to see are left out (select_streaming_levels); nothing is listed twice."""
    seen: Set[str] = set()
    out: List[Tuple[StreamingLevelRef, str]] = []

    def walk(level_refs: Sequence[StreamingLevelRef], name: str, via: str, depth: int) -> None:
        for r in select_streaming_levels(level_refs, name, game=game, visited=seen):
            out.append((r, via))
            if depth < max_depth:
                kids = hub_refs(r.package_name)
                if kids:
                    walk(hub_streaming_levels(r, kids, game), r.package_name, r.package_name, depth + 1)

    walk(refs, root_name, "", 1)
    return out


def _is_character_mesh(
    mesh_pkg: ME3Package,
    mesh_exp: ExportEntry,
    cache: Dict[str, bool],
) -> bool:
    key = mesh_pkg.canonical_object_key(mesh_exp.uindex)
    hit = cache.get(key)
    if hit is None:
        try:
            hit = is_character_skeleton(parse_skeletal_mesh_bone_names(mesh_pkg, mesh_exp))
        except Exception:
            hit = False
        cache[key] = hit
    return hit


def _is_character_actor(
    actor_cls: str,
    skel_meshes: List[Tuple[ME3Package, ExportEntry]],
    cache: Dict[str, bool],
) -> bool:
    """A pawn, or an actor (stunt actor, SkeletalMeshActor, ...) whose rig is a character rig."""
    if "pawn" in actor_cls.lower():
        return True
    return any(_is_character_mesh(mp, me, cache) for mp, me in skel_meshes)


def parse_level(
    pkg: ME3Package,
    resolver: Optional[AssetResolver] = None,
    include_hidden: bool = False,
    ignore_characters: bool = False,
    character_cache: Optional[Dict[str, bool]] = None,
    actors: Optional[Sequence[ExportEntry]] = None,
) -> LevelData:
    """Parse World streaming levels, StaticMesh/Light CollectionActors, Actors, and Lights from a PCC.

    ignore_characters leaves out every mesh of character actors (pawns, and stunt/skeletal
    actors with a character rig), including attached heads, hair and held props.
    character_cache (canonical mesh key -> is character) can be shared across calls.
    actors: parse these actors instead of the level's (a prefab's templates, prefab_actors); no
    streaming levels are read then.
    """
    level_data = LevelData(package_name=pkg.name)
    if character_cache is None:
        character_cache = {}

    # 1. StreamingLevels from BioWorldInfo / WorldInfo
    if actors is None:
        level_data.streaming_levels = parse_streaming_levels(pkg)

    # 2. Collect actor exports (prefer Level.Actors binary list if present, plus any CollectionActors)
    actor_exps: List[ExportEntry] = list(actors) if actors is not None else []
    seen_uids: set[int] = {e.uindex for e in actor_exps}
    for lvl_exp in (pkg.find_exports_by_class("Level") if actors is None else ()):
        try:
            _lprops, lr = parse_export_properties(pkg, lvl_exp)
            if lr.remaining() >= 8:
                _self_uid = lr.read_i32()
                cnt = lr.read_i32()
                if 0 < cnt <= lr.remaining() // 4:
                    for _ in range(cnt):
                        uid = lr.read_i32()
                        if uid > 0 and uid not in seen_uids:
                            exp = pkg.get_export(uid)
                            if exp is not None:
                                seen_uids.add(uid)
                                actor_exps.append(exp)
        except Exception as ex:
            # The class scan below still finds collection, mesh and light actors
            note_issue(resolver, "level actor list", f"{pkg.name}.{lvl_exp.object_name}", ex)

    # Also ensure any CollectionActors or Mesh/Light actors in exports are included if Level list
    # missed them; only those placed in a level, not a Prefab's or a package's templates (in_level)
    for cls_name in () if actors is not None else (
        "StaticMeshCollectionActor",
        "StaticLightCollectionActor",
        "StaticMeshActor",
        "InterpActor",
        "SkeletalMeshActor",
        "SkeletalMeshActorMAT",
        "Terrain",
        "FoliageFactory",
        "DecalActor",
    ):
        for exp in pkg.find_exports_by_class(cls_name):
            if exp.uindex not in seen_uids and in_level(pkg, exp):
                seen_uids.add(exp.uindex)
                actor_exps.append(exp)

    # Pre-index child mesh components by outer_index for actors that don't expose StaticMeshComponent directly
    mesh_comps_by_outer: Dict[int, List[ExportEntry]] = {}
    for comp_cls in ("StaticMeshComponent", "SkeletalMeshComponent"):
        for c_exp in pkg.find_exports_by_class(comp_cls):
            if c_exp.outer_index > 0 and not c_exp.object_name.startswith("Default__"):
                mesh_comps_by_outer.setdefault(c_exp.outer_index, []).append(c_exp)

    # 3. Process every actor
    for a_exp in actor_exps:
        cls = a_exp.class_name
        if cls in ("BioWorldInfo", "WorldInfo", "BlockingVolume", "TriggerVolume", "WwiseEnvironmentVolume", "CameraActor", "PrefabInstance"):
            continue

        try:
            aprops, ar = parse_export_properties(pkg, a_exp)
        except Exception as ex:
            note_issue(resolver, "actor", f"{pkg.name}.{a_exp.object_name}", ex)
            continue

        # Hidden actors are mostly shown by Kismet during scenes. With include_hidden they
        # are kept, and their meshes are flagged hidden.
        # Transform keys and bHidden the actor leaves to its archetype (a prefab's copy)
        inherited = archetype_actor_props(pkg, a_exp, aprops, resolver)
        actor_hidden = (
            bool(_actor_prop(aprops, inherited, "bHidden", default=False))
            or bool(aprops.get("bHiddenEd", False))
            or bool(aprops.get("bOnlyOwnerSee", False))
        )
        if actor_hidden and not include_hidden:
            continue

        if cls == "Terrain":
            level_data.terrains.append(TerrainActor(
                name=pkg.resolve_object_name(a_exp.uindex), pkg=pkg, export=a_exp,
                local_to_world=_actor_matrix(aprops, TERRAIN_DEFAULT_SCALE3D, inherited), hidden=actor_hidden,
                lighting_channels=primitive_lighting_channels(aprops.get("LightingChannels"), movable=False)))
            continue

        if cls == "FoliageFactory":
            seen_comps: Set[int] = set()
            for fm in aprops.get("Meshes", []) or []:
                c_uid = fm.get("Component", 0) if isinstance(fm, PropertyCollection) else 0
                c_exp = pkg.get_export(c_uid) if isinstance(c_uid, int) and c_uid > 0 and c_uid not in seen_comps else None
                if c_exp is None:
                    continue
                seen_comps.add(c_uid)
                try:
                    cprops, _ = parse_export_properties(pkg, c_exp)
                except Exception as ex:
                    note_issue(resolver, "component", f"{pkg.name}.{c_exp.object_name}", ex)
                    continue
                hidden = actor_hidden or bool(cprops.get("HiddenGame", False))
                if hidden and not include_hidden:
                    continue
                level_data.foliage.append(FoliageComponentRef(
                    name=pkg.resolve_object_name(a_exp.uindex), pkg=pkg, export=c_exp, hidden=hidden,
                    lighting_channels=primitive_lighting_channels(cprops.get("LightingChannels"), movable=False)))
            continue

        if cls.startswith("DecalActor"):
            decal = _parse_decal_actor(pkg, a_exp, aprops, actor_hidden, resolver)
            if decal is not None:
                level_data.decals.append(decal)
            continue

        # A. StaticMeshCollectionActor
        if cls == "StaticMeshCollectionActor":
            comps = aprops.get("StaticMeshComponents", [])
            if not isinstance(comps, list) or not comps:
                continue
            rem = ar.remaining()
            if rem == len(comps) * 64:
                matrices = [ar.read_matrix() for _ in range(len(comps))]
                pairs = list(zip(comps, matrices))
            else:
                nz_comps = [c for c in comps if isinstance(c, int) and c > 0]
                if rem == len(nz_comps) * 64:
                    matrices = [ar.read_matrix() for _ in range(len(nz_comps))]
                    pairs = list(zip(nz_comps, matrices))
                else:
                    continue

            for c_uid, l2w in pairs:
                if not isinstance(c_uid, int) or c_uid <= 0:
                    continue
                c_exp = pkg.get_export(c_uid)
                if c_exp is None:
                    continue
                try:
                    cprops, c_rem = parse_export_properties(pkg, c_exp)
                except Exception as ex:
                    note_issue(resolver, "component", f"{pkg.name}.{c_exp.object_name}", ex)
                    continue
                hidden = actor_hidden or bool(cprops.get("HiddenGame", False))
                if hidden and not include_hidden:
                    continue
                sm_uid = cprops.get("StaticMesh", 0)
                if not isinstance(sm_uid, int) or sm_uid == 0:
                    continue
                m_res = resolver.resolve_object(pkg, sm_uid) if resolver else ((pkg, pkg.get_export(sm_uid)) if sm_uid > 0 else None)
                if m_res is None or m_res[1] is None or m_res[1].class_name != "StaticMesh":
                    continue
                comp_local = _component_local_matrix(cprops)
                inst_l2w = mul_ue3_row_matrices(comp_local, l2w) if comp_local is not None else l2w
                overrides = _resolve_material_overrides(pkg, cprops.get("Materials", []), resolver)
                lod = _lod_data(c_rem, resolver, f"{pkg.name}.{c_exp.object_name}")
                level_data.static_instances.append(
                    StaticMeshInstance(
                        name=f"{c_exp.object_name}_{c_exp.uindex}",
                        mesh_pkg=m_res[0],
                        mesh_export=m_res[1],
                        local_to_world=inst_l2w,
                        material_overrides=overrides,
                        hidden=hidden,
                        override_vertex_colors=lod.override_vertex_colors,
                        light_map=lod.light_map,
                        light_map_pkg=pkg,
                        lighting_channels=primitive_lighting_channels(cprops.get("LightingChannels"), movable=False),
                        component_uid=c_uid,
                    )
                )
            continue

        # B. StaticLightCollectionActor
        if cls == "StaticLightCollectionActor":
            comps = aprops.get("LightComponents", [])
            if not isinstance(comps, list) or not comps:
                continue
            rem = ar.remaining()
            if rem == len(comps) * 64:
                matrices = [ar.read_matrix() for _ in range(len(comps))]
                pairs = list(zip(comps, matrices))
            else:
                nz_comps = [c for c in comps if isinstance(c, int) and c > 0]
                if rem == len(nz_comps) * 64:
                    matrices = [ar.read_matrix() for _ in range(len(nz_comps))]
                    pairs = list(zip(nz_comps, matrices))
                else:
                    continue

            for c_uid, l2w in pairs:
                if not isinstance(c_uid, int) or c_uid <= 0:
                    continue
                c_exp = pkg.get_export(c_uid)
                if c_exp is None:
                    continue
                try:
                    cprops, _ = parse_export_properties(pkg, c_exp)
                except Exception as ex:
                    note_issue(resolver, "component", f"{pkg.name}.{c_exp.object_name}", ex)
                    continue
                comp_local = _component_local_matrix(cprops)
                inst_l2w = mul_ue3_row_matrices(comp_local, l2w) if comp_local is not None else l2w
                light = _extract_light_from_component(
                    f"{c_exp.object_name}_{c_exp.uindex}", pkg, c_exp, cprops, inst_l2w, resolver
                )
                if light is not None:
                    level_data.lights.append(light)
            continue

        # C. Individual Actors with StaticMeshComponent, SkeletalMeshComponent, or LightComponent
        actor_mat = _actor_matrix(aprops, inherited=inherited)

        cand_comp_uids: List[int] = []
        seen_comp_uids: Set[int] = set()
        for prop_key in ("StaticMeshComponent", "SkeletalMeshComponent"):
            uid = aprops.get(prop_key, 0)
            if isinstance(uid, int) and uid > 0 and uid not in seen_comp_uids:
                seen_comp_uids.add(uid)
                cand_comp_uids.append(uid)
        for uid in aprops.get("Components", []):
            if isinstance(uid, int) and uid > 0 and uid not in seen_comp_uids:
                seen_comp_uids.add(uid)
                cand_comp_uids.append(uid)
        for child_exp in mesh_comps_by_outer.get(a_exp.uindex, ()):
            if child_exp.uindex not in seen_comp_uids:
                seen_comp_uids.add(child_exp.uindex)
                cand_comp_uids.append(child_exp.uindex)

        comp_exps = [e for e in (pkg.get_export(u) for u in cand_comp_uids) if e is not None]
        # Components the game shows only on a damaged or shielded actor: hidden ones here
        damage_uids = {it.value for it in aprops.items if isinstance(it.value, int) and is_damage_property(it.name)}
        resolved_comps: Dict[int, tuple] = {}

        def _comp_props(c_exp: ExportEntry):
            hit = resolved_comps.get(c_exp.uindex)
            if hit is None:
                hit = _resolve_component_props_with_archetype(pkg, c_exp, resolver)
                resolved_comps[c_exp.uindex] = hit
            return hit

        def _skeletal_mesh_of(merged) -> Optional[Tuple[ME3Package, ExportEntry]]:
            sk_entry = merged.get("SkeletalMesh")
            if sk_entry is None:
                return None
            sk_src_pkg, sk_uid = sk_entry
            if not isinstance(sk_uid, int) or sk_uid == 0:
                return None
            m_res = resolver.resolve_object(sk_src_pkg, sk_uid) if resolver else ((sk_src_pkg, sk_src_pkg.get_export(sk_uid)) if sk_uid > 0 else None)
            if m_res is None or m_res[1] is None or m_res[1].class_name != "SkeletalMesh":
                return None
            return m_res

        if ignore_characters and comp_exps:
            skel_meshes = []
            for c_exp in comp_exps:
                if c_exp.class_name != "SkeletalMeshComponent":
                    continue
                try:
                    m_res = _skeletal_mesh_of(_comp_props(c_exp)[2])
                except Exception:
                    m_res = None
                if m_res is not None:
                    skel_meshes.append(m_res)
            if _is_character_actor(cls, skel_meshes, character_cache):
                level_data.skipped_characters += 1
                comp_exps = []

        # The actor's morph head, and the base head and hair it names (by lower-case full path)
        morph_ref = morph_base = morph_hair = None
        if any(c.class_name == "SkeletalMeshComponent" for c in comp_exps):
            try:
                morph_ref = actor_morph_head(pkg, a_exp, aprops, resolver)
                if morph_ref is not None:
                    morph_base, morph_hair = morph_meshes(morph_ref[0], morph_ref[1], resolver)
            except Exception as ex:
                note_issue(resolver, "morph head", f"{pkg.name}.{a_exp.object_name}", ex)
                morph_ref = None
        n_skel_before = len(level_data.skeletal_instances)

        for c_exp in comp_exps:
            if c_exp.class_name == "StaticMeshComponent":
                try:
                    _cprops, c_rem, merged = _comp_props(c_exp)
                    hidden_entry = merged.get("HiddenGame")
                    hidden = actor_hidden or (bool(hidden_entry[1]) if hidden_entry else False) or c_exp.uindex in damage_uids
                    if not include_hidden and hidden:
                        continue
                    sm_entry = merged.get("StaticMesh")
                    if sm_entry is None:
                        continue
                    sm_src_pkg, sm_uid = sm_entry
                    if not isinstance(sm_uid, int) or sm_uid == 0:
                        continue
                    m_res = resolver.resolve_object(sm_src_pkg, sm_uid) if resolver else ((sm_src_pkg, sm_src_pkg.get_export(sm_uid)) if sm_uid > 0 else None)
                    if m_res is None or m_res[1] is None or m_res[1].class_name != "StaticMesh":
                        continue
                    local_dict = {k: merged[k][1] for k in ("Translation", "Rotation", "Scale", "Scale3D") if k in merged}
                    comp_local = _component_local_matrix(local_dict)
                    l2w = mul_ue3_row_matrices(comp_local, actor_mat) if comp_local is not None else actor_mat
                    mat_entry = merged.get("Materials")
                    overrides = (
                        _resolve_material_overrides(mat_entry[0], mat_entry[1], resolver)
                        if mat_entry is not None
                        else []
                    )
                    lod = _lod_data(c_rem, resolver, f"{pkg.name}.{c_exp.object_name}")
                    level_data.static_instances.append(
                        StaticMeshInstance(
                            name=f"{a_exp.object_name}_{a_exp.uindex}",
                            mesh_pkg=m_res[0],
                            mesh_export=m_res[1],
                            local_to_world=l2w,
                            material_overrides=overrides,
                            hidden=hidden,
                            override_vertex_colors=lod.override_vertex_colors,
                            light_map=lod.light_map,
                            light_map_pkg=pkg,
                            lighting_channels=primitive_lighting_channels(
                                merged["LightingChannels"][1] if "LightingChannels" in merged else None,
                                movable=is_movable_actor_class(cls),
                            ),
                            actor_uid=a_exp.uindex,
                            actor_class=cls,
                            component_local=comp_local,
                            component_uid=c_exp.uindex,
                        )
                    )
                except Exception as ex:
                    note_issue(resolver, "static mesh actor", f"{pkg.name}.{a_exp.object_name}", ex)
            elif c_exp.class_name == "SkeletalMeshComponent":
                try:
                    _cprops, _c_rem, merged = _comp_props(c_exp)
                    hidden_entry = merged.get("HiddenGame")
                    hidden = actor_hidden or (bool(hidden_entry[1]) if hidden_entry else False) or c_exp.uindex in damage_uids
                    if not include_hidden and hidden:
                        continue
                    m_res = _skeletal_mesh_of(merged)
                    if m_res is None:
                        continue
                    local_dict = {k: merged[k][1] for k in ("Translation", "Rotation", "Scale", "Scale3D") if k in merged}
                    comp_local = _component_local_matrix(local_dict)
                    l2w = mul_ue3_row_matrices(comp_local, actor_mat) if comp_local is not None else actor_mat
                    mat_entry = merged.get("Materials")
                    overrides = (
                        _resolve_material_overrides(mat_entry[0], mat_entry[1], resolver)
                        if mat_entry is not None
                        else []
                    )
                    pac_raw = _cprops.get("ParentAnimComponent", 0)
                    pac_uid = pac_raw if isinstance(pac_raw, int) and pac_raw > 0 else 0
                    inst_name = f"{a_exp.object_name}_{a_exp.uindex}_{c_exp.object_name}" if pac_uid > 0 else f"{a_exp.object_name}_{a_exp.uindex}"
                    is_morph_head = morph_base is not None and _ref_path(m_res) == morph_base
                    level_data.skeletal_instances.append(
                        SkeletalMeshInstance(
                            name=inst_name,
                            mesh_pkg=m_res[0],
                            mesh_export=m_res[1],
                            local_to_world=l2w,
                            material_overrides=overrides,
                            hidden=hidden,
                            component_uid=c_exp.uindex,
                            parent_component_uid=pac_uid,
                            actor_class=cls,
                            stage=is_cinematic_stage(a_exp.object_name, cls),
                            actor_uid=a_exp.uindex,
                            component_local=comp_local,
                            lighting_channels=primitive_lighting_channels(
                                merged["LightingChannels"][1] if "LightingChannels" in merged else None,
                                movable=True,
                                light_environment=True,
                            ),
                            morph_head=morph_ref if is_morph_head else None,
                        )
                    )
                except Exception as ex:
                    note_issue(resolver, "skeletal mesh actor", f"{pkg.name}.{a_exp.object_name}", ex)

        if morph_hair is not None:
            _add_morph_hair(level_data.skeletal_instances, n_skel_before, morph_hair, f"{a_exp.object_name}_{a_exp.uindex}_MorphHair")
        if len(level_data.skeletal_instances) > n_skel_before:
            try:
                pieces = actor_pieces(pkg, a_exp, aprops, resolver)
            except Exception as ex:
                note_issue(resolver, "armour pieces", f"{pkg.name}.{a_exp.object_name}", ex)
                pieces = []
            if pieces:
                body_uid = next((u for u in (aprops.get("Mesh"), aprops.get("BodyMesh")) if isinstance(u, int) and u > 0), 0)
                _add_pieces(level_data.skeletal_instances, n_skel_before, pieces, body_uid)

        lc_uid = aprops.get("LightComponent", 0)
        if isinstance(lc_uid, int) and lc_uid > 0:
            c_exp = pkg.get_export(lc_uid)
            if c_exp is not None:
                try:
                    cprops, _ = parse_export_properties(pkg, c_exp)
                    comp_local = _component_local_matrix(cprops)
                    l2w = mul_ue3_row_matrices(comp_local, actor_mat) if comp_local is not None else actor_mat
                    light = _extract_light_from_component(
                        f"{a_exp.object_name}_{a_exp.uindex}", pkg, c_exp, cprops, l2w, resolver
                    )
                    if light is not None:
                        level_data.lights.append(light)
                except Exception as ex:
                    note_issue(resolver, "light", f"{pkg.name}.{a_exp.object_name}", ex)

    _attach_decal_receivers(level_data)
    return level_data
