"""The first game's character appearances: a pawn type's body, head and hair, as the game builds them.

The first game's placed pawns are cooked with their meshes and material instances on their own
components. Its squad mates are not placed in any level: the game spawns them at runtime from a
pawn type (`BioPawnChallengeScaledType` `hench_asari` in `BIOG_Asari_Hench_C`, one package per
squad mate), and builds their meshes from the type's appearance. The objects involved (all
cooked into the squad mate's package; read with the 2026-12-11 Legendary Edition):

    pawn type           m_oAppearance (Bio_Appr_Character), m_oAppearanceSettings
                        (Bio_Appr_Character_Settings), m_oMorphFace (BioMorphFace, optional)
    Bio_Appr_Character  Body (Bio_Appr_Character_Body), Head (array of Bio_Appr_Character_Head)
    ..._Body            AppearancePrefix ("HMF_ARM"); Armor: one entry per armour type, in the
                        order NONE, CLOTHING, LIGHT, MEDIUM, HEAVY, each with ArmorType,
                        m_meshPackageName, m_materialPackageName and Variations (one per model:
                        NumVariations material configs of MaterialsPerVariation materials)
    ..._Settings        m_oBodySettings (m_eArmorType, m_nModelVariant, m_nMaterialConfig, all
                        defaulting to the first), m_oHeadSettings (m_nHairAppearance)
    ..._Head            m_oModelMesh, m_aMaterialConfig (per config, the head's materials by
                        slot; empty: the mesh's own), m_aHairAppearance
    ..._Hair            m_oModelMesh, m_aMaterials

The body's mesh and materials are named, not referenced: armour type T (NKD, CTH, LGT, MED,
HVY), model letter v (model variant 0 -> a) and material config c (0-based) give

    <m_meshPackageName>.<T><v>.<Prefix>_<T><v>_MDL
    <m_materialPackageName>.<T><v>.<Prefix>_<T><v>_MAT_<c + 1><a, b, ... per material>

(`biog_hmf_arm_cth_r.CTHh.HMF_ARM_CTHh_MDL` with `HMF_ARM_CTHh_MAT_5a` for Liara). Every
name the eight squad types give resolves this way, and the placed pawns' cooked components
use the same names (`BIOG_HMM_ARM_CTH_R.CTHb.HMM_ARM_CTHb_MDL`).

A type with a morph face takes its head from it: the base head with the morph's vertices and
material parameters, and its hair mesh. The head appearance whose model is that base head
supplies the materials (Wrex's `KRO_HED_PROWrex_MAT_1a` on the base krogan head) and the
hair's. Without a morph face, the head appearance's model is the head (Ashley's own head mesh;
Garrus's turian base head with his materials and his visor as hair). Tali's body mesh is her
whole suit and mask, with no head.

Headgear (`m_oHeadGearAppearance`, helmets and breathers) is left out: the game shows it only
where the level asks for it (hostile atmospheres), and a turian's or krogan's medium or heavy
headgear replaces the head.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

from .asset_resolver import AssetResolver
from .level import SkeletalMeshInstance, compose_ue3_matrix
from .package import ExportEntry, ME3Package
from .properties import PropertyCollection, parse_export_properties

Ref = Tuple[ME3Package, ExportEntry]

# EBioArmorType's names -> the code in the mesh and material names
ARMOR_CODES = {
    "ARMOR_TYPE_NONE": "NKD",
    "ARMOR_TYPE_CLOTHING": "CTH",
    "ARMOR_TYPE_LIGHT": "LGT",
    "ARMOR_TYPE_MEDIUM": "MED",
    "ARMOR_TYPE_HEAVY": "HVY",
}

# The first game's squad mates: hench_<name> is the pawn type in BIOG_<name>_Hench_C
SQUAD_TYPE_PREFIX = "hench_"
# How a missing name ends when another model of the appearance stands in for it (PawnAppearance.missing)
WORN_INSTEAD = " is worn instead)"


@dataclass
class AppearancePart:
    """One skeletal mesh of the character, with its material instance per slot (None: the mesh's
    own) and whether it carries the morph face (the head and the hair the morph adds)."""

    role: str  # "body", "head", "hair"
    mesh: Ref
    materials: List[Optional[Ref]] = field(default_factory=list)
    morph: bool = False


@dataclass
class PawnAppearance:
    name: str  # the pawn type's path
    parts: List[AppearancePart] = field(default_factory=list)  # the body first
    morph_face: Optional[Ref] = None  # the type's BioMorphFace
    armor: str = ""  # "CTHh", "MEDa", ...
    material_config: int = 0
    missing: List[str] = field(default_factory=list)  # names that did not resolve


def is_pawn_type(class_name: str) -> bool:
    """BioPawnType and its subclasses (BioPawnChallengeScaledType)."""
    low = class_name.lower()
    return low.startswith("biopawn") and low.endswith("type")


def _props(ref: Optional[Ref]) -> Optional[PropertyCollection]:
    if ref is None:
        return None
    return parse_export_properties(ref[0], ref[1])[0]


def _ref(resolver: Optional[AssetResolver], pkg: ME3Package, uid: object) -> Optional[Ref]:
    if not isinstance(uid, int) or uid == 0:
        return None
    if uid > 0:
        exp = pkg.get_export(uid)
        return (pkg, exp) if exp is not None else None
    if resolver is None:
        return None
    res = resolver.resolve_object(pkg, uid)
    return res if res is not None and res[1] is not None else None


def _int(props: Optional[PropertyCollection], name: str) -> int:
    v = props.get(name, 0) if props is not None else 0
    return v if isinstance(v, int) and v >= 0 else 0


def _sub(resolver, pkg: ME3Package, props: Optional[PropertyCollection], name: str) -> Optional[PropertyCollection]:
    return _props(_ref(resolver, pkg, props.get(name, 0))) if props is not None else None


def _armor_entry(body: PropertyCollection, armor: str) -> Optional[PropertyCollection]:
    for entry in body.get("Armor") or []:
        if isinstance(entry, PropertyCollection) and str(entry.get("ArmorType", "")).upper() == armor:
            return entry
    return None


def _has_mesh(entry: PropertyCollection) -> bool:
    return str(entry.get("m_meshPackageName", "") or "None").lower() != "none"


def _dresses(body: Optional[PropertyCollection], armor: str, variant: int, config: int) -> List[Tuple[str, PropertyCollection, int, int]]:
    """The bodies to try, as (armour type, its entry, model variant, material config): the one the
    settings ask for; then, as some settings ask for a mesh the game doesn't have (a model variant
    past the type's last, a type the appearance leaves empty), the type's first model, and the first
    model of the appearance's other types."""
    if body is None:
        return []
    asked = _armor_entry(body, armor)
    out = []
    if asked is not None and armor in ARMOR_CODES:
        out.append((armor, asked, variant, config))
        if variant:
            out.append((armor, asked, 0, 0))
    for entry in body.get("Armor") or []:
        kind = str(entry.get("ArmorType", "")).upper() if isinstance(entry, PropertyCollection) else ""
        if kind != armor and kind in ARMOR_CODES and _has_mesh(entry):
            out.append((kind, entry, 0, 0))
    return out


def body_names(prefix: str, code: str, variant: int, config: int, mesh_package: str, material_package: str, materials: int) -> Tuple[str, List[str]]:
    """The body mesh's path and its materials' paths (see the module docstring)."""
    model = f"{code}{chr(ord('a') + variant)}"
    stem = f"{prefix}_{model}"
    mesh = f"{mesh_package}.{model}.{stem}_MDL"
    mats = [f"{material_package}.{model}.{stem}_MAT_{config + 1}{chr(ord('a') + i)}" for i in range(max(1, materials))]
    return mesh, mats


def pawn_appearance(
    resolver: AssetResolver,
    pkg: ME3Package,
    type_exp: ExportEntry,
    find_mesh: Optional[Callable[[str], Optional[Ref]]] = None,
) -> PawnAppearance:
    """The body, head and hair the game builds for a pawn type (see the module docstring).
    `find_mesh` is asked for a body mesh that no package in reach has."""
    out = PawnAppearance(name=pkg.get_full_object_path(type_exp.uindex))
    tprops, _ = parse_export_properties(pkg, type_exp)
    appr_ref = _ref(resolver, pkg, tprops.get("m_oAppearance", 0))
    appr = _props(appr_ref)
    if appr_ref is None or appr is None:
        out.missing.append("m_oAppearance")
        return out
    a_pkg = appr_ref[0]
    settings = _sub(resolver, pkg, tprops, "m_oAppearanceSettings")
    body_set = _sub(resolver, pkg, settings, "m_oBodySettings")
    head_set = _sub(resolver, pkg, settings, "m_oHeadSettings")

    # Body
    body = _sub(resolver, a_pkg, appr, "Body")
    armor = str(body_set.get("m_eArmorType", "ARMOR_TYPE_NONE")).upper() if body_set is not None else "ARMOR_TYPE_NONE"
    variant = _int(body_set, "m_nModelVariant")
    config = _int(body_set, "m_nMaterialConfig")
    wanted = ""  # the mesh the settings ask for, when the game's packages lack it
    for armor, entry, variant, config in _dresses(body, armor, variant, config):
        variations = [v for v in entry.get("Variations") or [] if isinstance(v, PropertyCollection)]
        per = _int(variations[variant], "MaterialsPerVariation") if variant < len(variations) else 1
        mesh_path, mat_paths = body_names(
            str(body.get("AppearancePrefix", "")), ARMOR_CODES[armor], variant, config,
            str(entry.get("m_meshPackageName", "")), str(entry.get("m_materialPackageName", "")), per,
        )
        mesh = resolver.resolve_path(mesh_path, "SkeletalMesh")
        if mesh is None and find_mesh is not None:
            mesh = find_mesh(mesh_path)
        if mesh is None:
            wanted = wanted or mesh_path
            continue
        if wanted:
            out.missing.append(f"{wanted} ({mesh[1].object_name}{WORN_INSTEAD}")
        out.armor = mesh_path.split(".")[1]
        out.material_config = config
        mats: List[Optional[Ref]] = []
        for path in mat_paths:
            hit = resolver.resolve_path(path, "MaterialInstanceConstant")
            if hit is None:
                out.missing.append(path)
            mats.append(hit)
        out.parts.append(AppearancePart("body", mesh, mats))
        break
    else:
        out.missing.append(wanted or f"body ({armor})")
    if not out.parts:
        return out

    # Head and hair
    morph = _ref(resolver, pkg, tprops.get("m_oMorphFace", 0))
    mprops = _props(morph)
    base_head = _ref(resolver, morph[0], mprops.get("m_oBaseHead", 0)) if morph and mprops is not None else None
    morph_hair = _ref(resolver, morph[0], mprops.get("m_oHairMesh", 0)) if morph and mprops is not None else None
    out.morph_face = morph if base_head is not None else None
    heads = []  # (head appearance, its properties, its model)
    for uid in appr.get("Head") or []:
        h = _ref(resolver, a_pkg, uid)
        hp = _props(h)
        if h is not None and hp is not None:
            heads.append((h, hp, _ref(resolver, h[0], hp.get("m_oModelMesh", 0))))
    chosen_head = heads[0] if heads else None
    if base_head is not None:
        key = base_head[0].canonical_object_key(base_head[1].uindex)
        chosen_head = next((x for x in heads if x[2] is not None and x[2][0].canonical_object_key(x[2][1].uindex) == key), chosen_head)
    head_ref, hprops, head_model = chosen_head if chosen_head is not None else (None, None, None)
    head_mesh = base_head or head_model
    if head_mesh is not None:
        mats = []
        configs = [c for c in (hprops.get("m_aMaterialConfig") or []) if isinstance(c, PropertyCollection)] if hprops is not None else []
        h_cfg = _int(head_set, "m_nMaterialConfig")
        if configs:
            chosen = configs[h_cfg] if h_cfg < len(configs) else configs[0]
            mats = [_ref(resolver, head_ref[0], m) for m in chosen.get("m_aMaterials") or []]
        out.parts.append(AppearancePart("head", head_mesh, mats, morph=out.morph_face is not None))

    hair_mesh, hair_mats = morph_hair, []
    hairs = list(hprops.get("m_aHairAppearance") or []) if hprops is not None else []
    pick = _int(head_set, "m_nHairAppearance")
    hair_ref = _ref(resolver, head_ref[0], hairs[pick]) if head_ref is not None and pick < len(hairs) else None
    hair_appr = _props(hair_ref)
    if hair_ref is not None and hair_appr is not None:
        # Kaidan's hair appearance names only materials: the mesh is his morph's
        hair_mesh = _ref(resolver, hair_ref[0], hair_appr.get("m_oModelMesh", 0)) or hair_mesh
        hair_mats = [_ref(resolver, hair_ref[0], m) for m in hair_appr.get("m_aMaterials") or []]
    if hair_mesh is not None:
        out.parts.append(AppearancePart("hair", hair_mesh, hair_mats, morph=out.morph_face is not None))
    return out


# A pawn's body hangs half its collision cylinder below the actor, as on the placed pawns' cooked
# body components (Translation (0, 0, -88))
BODY_OFFSET = (0.0, 0.0, -88.0)


def appearance_instances(app: PawnAppearance, actor_uid: int, name: str) -> List[SkeletalMeshInstance]:
    """The appearance's parts as the skeletal components of a pawn standing at the origin: the
    body 88 units down, the head and hair attached to it."""
    body_local = compose_ue3_matrix(location=BODY_OFFSET)
    actor = compose_ue3_matrix()
    out: List[SkeletalMeshInstance] = []
    for i, part in enumerate(app.parts):
        is_body = part.role == "body"
        out.append(SkeletalMeshInstance(
            name=f"{name}_{part.role.capitalize()}",
            mesh_pkg=part.mesh[0],
            mesh_export=part.mesh[1],
            local_to_world=body_local if is_body else actor,
            material_overrides=list(part.materials),
            component_uid=i + 1,
            parent_component_uid=0 if is_body else 1,
            actor_class="BioPawn",
            morph_head=app.morph_face if part.morph else None,
            morph_materials=part.morph,
            actor_uid=actor_uid,
            component_local=body_local if is_body else None,
        ))
    return out


def squad_type_candidates(tag: str) -> List[Tuple[str, str]]:
    """(package, pawn type) pairs the first game's squad mate `tag` may name, first choice first:
    hench_asari -> BIOG_asari_Hench_C's hench_asari. A tag with a place after the name
    (hench_asari_storage, hench_pilot_cockpit: the Normandy's conversations and cutscenes) also
    tries the name without it."""
    t = tag.strip().lower()
    if not t.startswith(SQUAD_TYPE_PREFIX) or len(t) <= len(SQUAD_TYPE_PREFIX):
        return []
    words = [w for w in t[len(SQUAD_TYPE_PREFIX):].split("_") if w]
    return [
        (f"BIOG_{'_'.join(words[:n])}_Hench_C", SQUAD_TYPE_PREFIX + "_".join(words[:n]))
        for n in range(len(words), 0, -1)
    ]


def find_squad_type(resolver: AssetResolver, tag: str) -> Optional[Ref]:
    """The first game's pawn type for squad mate `tag` (hench_turian -> the BioPawnChallengeScaledType
    hench_turian in BIOG_Turian_Hench_C), or None."""
    for package, type_name in squad_type_candidates(tag):
        try:
            pkg = resolver.get_package(package)
        except Exception:
            pkg = None
        if pkg is None:
            continue
        for exp in pkg.exports:
            if exp.object_name.lower() == type_name and is_pawn_type(exp.class_name):
                return pkg, exp
    return None
