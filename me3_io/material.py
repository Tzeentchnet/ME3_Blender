"""Material and MaterialInstanceConstant parser (Mass Effect 3 and the Legendary Edition)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .asset_resolver import AssetResolver
from .binary_reader import BinaryReader
from .package import ExportEntry, ME3Package
from .diagnostics import note_issue
from .properties import PropertyCollection, parse_export_properties
from .texture import is_normal_map_format, name_suggests_distortion, name_suggests_normal_map, name_tokens


# Material instances: a Parent plus parameter overrides. BioMaterialInstanceConstant is the first
# two games' subclass, with the same properties and binary.
_INSTANCE_CLASSES = ("MaterialInstanceConstant", "MaterialInstanceTimeVarying", "BioMaterialInstanceConstant")


@dataclass(slots=True)
class TextureRef:
    param_name: str
    pkg: ME3Package
    export: ExportEntry


@dataclass(slots=True)
class MaterialData:
    name: str
    full_path: str
    blend_mode: str = "BLEND_Opaque"
    two_sided: bool = False
    unlit: bool = False
    root_material: str = ""
    opacity_mask_clip: float = 0.333
    diffuse_tex: Optional[TextureRef] = None
    normal_tex: Optional[TextureRef] = None
    specular_tex: Optional[TextureRef] = None
    emissive_tex: Optional[TextureRef] = None
    opacity_tex: Optional[TextureRef] = None
    all_textures: Dict[str, TextureRef] = field(default_factory=dict)
    vectors: Dict[str, Tuple[float, float, float, float]] = field(default_factory=dict)
    scalars: Dict[str, float] = field(default_factory=dict)
    static_switches: Dict[str, bool] = field(default_factory=dict)
    referenced_textures: List[TextureRef] = field(default_factory=list)
    # Cube-map sample parameters (names) on the root material; cubes never fill a 2D slot.
    cube_params: List[str] = field(default_factory=list)
    # TextureCube objects the compiled material samples, by object name (from
    # FMaterialResource.UniformExpressionTextures); 2D slots never take them.
    cube_textures: Dict[str, TextureRef] = field(default_factory=dict)
    # TextureFlipBook objects (frame atlases) the compiled material samples, by object name,
    # from the same list. Kept apart so that 2D slots and the generic graph never take an atlas.
    flipbook_textures: Dict[str, TextureRef] = field(default_factory=dict)
    # Root material inputs that have something connected (DiffuseColor, EmissiveColor, ...).
    # Cooking strips the expressions behind them, but the inputs stay listed.
    material_inputs: List[str] = field(default_factory=list)
    # Channels an input reads from its (stripped) source, e.g. {"OpacityMask": "R"}.
    input_channels: Dict[str, str] = field(default_factory=dict)
    # The root Material's full object path (`BioT_LevelMaster.Materials.Opaque_MM`), its package, and
    # the lower-case names of the parameter expressions its cooked copy keeps: the key and the check
    # for its authored graph (me3_io.material_graph).
    root_path: str = ""
    root_pkg: Optional[ME3Package] = None
    root_params: Set[str] = field(default_factory=set)
    # Texture parameter values set along the instance chain (and by run-time overrides), of any
    # texture class (Texture2D, TextureCube, TextureFlipBook, ...), by parameter name; the first set
    # wins. all_textures keeps the Texture2D ones only, mixed with the slot heuristics' entries.
    texture_params: Dict[str, TextureRef] = field(default_factory=dict)


_SELECTOR_VEC_KEYWORDS = ("chooser", "mixer", "picker")
# Vector parameters that are never a diffuse tint, even though their names contain "color".
_NON_DIFFUSE_VEC_KEYWORDS = (
    "emis", "emmis", "spec", "phong", "fresnel", "rim", "fog", "glow", "refl", "cube", "env",
    "tmission", "transmission", "subsurface", "sss", "tmis", "tclr", "highlight", "aniso",
)
_GENERIC_TINT_NAMES = ("Diff_tint", "Diffuse_Tint", "Base_Color", "Color1", "Color/Bright", "Color")
# Material properties for its inputs (FExpressionInput structs).
_MATERIAL_INPUTS = (
    "DiffuseColor", "SpecularColor", "SpecularPower", "Normal", "EmissiveColor",
    "Opacity", "OpacityMask", "CustomLighting",
)


def is_near_black(col: Tuple[float, ...]) -> bool:
    return max(float(col[0]), float(col[1]), float(col[2])) < 0.02


def vector_switched_off(vec_name: str, switches: Optional[Dict[str, bool]]) -> bool:
    """True when a static switch named '<vec_name>_Switch' exists and is off.

    Masters gate optional inputs this way (Diffuse_Tint / Diffuse_Tint_Switch on Opaque_MM):
    with the switch off the vector is unused in-game, and its default is often a debug colour
    such as pure red.
    """
    if not switches:
        return False
    want = vec_name.lower() + "_switch"
    for name, val in switches.items():
        if name.lower() == want:
            return not val
    return False


def generic_tint_param(
    vectors: Dict[str, Tuple[float, float, float, float]],
    has_diffuse_texture: bool,
    switches: Optional[Dict[str, bool]] = None,
) -> Optional[Tuple[str, Tuple[float, float, float, float]]]:
    """Choose a diffuse tint for the generic material path: (parameter name, value), or None.

    Explicit tint names win. Otherwise the first vector whose name suggests a diffuse
    colour, skipping emissive/specular/rim/etc. colours and selector masks. When there
    is a diffuse texture a (near) black tint is ignored: multiplying by it would only
    blacken the texture (e.g. Emis_Color = 0 on character heads). A vector whose
    '<name>_Switch' static switch is off is ignored too.
    """
    names = {k.lower(): k for k in vectors}

    def usable(name: str, val) -> bool:
        if any(tok in name for tok in _SELECTOR_VEC_KEYWORDS + _NON_DIFFUSE_VEC_KEYWORDS):
            return False
        if vector_switched_off(name, switches):
            return False
        return not (has_diffuse_texture and is_near_black(val))

    for name in _GENERIC_TINT_NAMES:
        key = names.get(name.lower())
        if key is not None and usable(key.lower(), vectors[key]):
            return key, vectors[key]
    for low, key in names.items():
        if any(k in low for k in ("diff", "color", "tint", "albedo")) and usable(low, vectors[key]):
            return key, vectors[key]
    return None


def pick_generic_tint(
    vectors: Dict[str, Tuple[float, float, float, float]],
    has_diffuse_texture: bool,
    switches: Optional[Dict[str, bool]] = None,
) -> Optional[Tuple[float, float, float, float]]:
    """The value generic_tint_param picks, or None."""
    hit = generic_tint_param(vectors, has_diffuse_texture, switches)
    return hit[1] if hit is not None else None


def character_family(mdata: MaterialData) -> Optional[str]:
    """Classify character masters that need their own graph: 'scalp', 'face', 'hair', 'lash',
    'eye' or 'visor'.

    Cooked ME3 masters keep only their parameter nodes, so families are recognised from the
    master's name and its parameter names. 'scalp' and 'face' are the morph-head masters
    (HMM_HED_PRO_MASTER_SCALP_MAT, HM?_HED_PRO*_MASTER_FACE_MAT, HMN_HED_NPC_*_Mat_1a), whose
    diffuse is a grey map tinted by SkinTone; unique heads (Anderson, Kaidan) have no SkinTone.
    """
    root = mdata.root_material.lower()
    tex = {k.lower() for k in mdata.all_textures}
    vec = {k.lower() for k in mdata.vectors}
    if "skintone" in vec and "hed_scalp_diff" in tex:
        return "scalp"
    if "skintone" in vec and tex & {"hed_diff", "hed_face_diff"}:
        return "face"
    if "hair" in root or tex & {"hair_diff", "hair_stack", "hair_addn_diff"}:
        return "hair"
    if "lash" in root or "hed_lash_diff" in tex:
        return "lash"
    if "eye_mask" in tex and "eye_iris_colour_vector" in vec:
        return "eye"
    if "vsr_colour_01" in vec:
        return "visor"
    return None


def tint_master_kind(mdata: MaterialData) -> Optional[str]:
    """Which tint master graph a material uses: 'clothes', 'armour' or 'vehicle', else None.

    The armour tint masters are told apart by their texture parameters, since two different
    graphs are cooked as TNT_MASTER_MAT: BIOG_Humanoid_MASTER_MTR_R's (clothes: TNT_Tint_Stack,
    TNT_Diff_Stack, TNT_Stripe, TNT_Norm_Stack) and the one in the Citadel's levels (hover cars:
    Tint_Map, Diffuse_Stack_Map and a cube map, no stripe). TNT_ARM_MASTER_MAT has Tint_Map,
    Diffuse_Stack_Map and Stripe_Map. MP_TNT_MASTER_MAT is the multiplayer master, built apart.
    """
    root = mdata.root_material.lower()
    if not root.startswith("tnt_"):
        return None
    tex = {k.lower() for k in mdata.all_textures}
    if {"tnt_tint_stack", "tnt_diff_stack"} <= tex:
        return "clothes"
    if {"tint_map", "diffuse_stack_map"} <= tex:
        return "armour" if "stripe_map" in tex else "vehicle"
    return None


def mean_strand_highlight(exponent: float) -> float:
    """View-averaged weight of a hair highlight pow(sin t, exponent): the mean of sin(t)**e over
    all directions, 1 for e = 0 and about sqrt(pi / (2 e)) for large e. The hair masters add
    their two strand highlights into the lit colour, so their average joins the base colour."""
    e = max(float(exponent), 1e-4)  # the shaders clamp the exponent the same way
    return 0.5 * math.sqrt(math.pi) * math.exp(math.lgamma(0.5 * e + 1.0) - math.lgamma(0.5 * e + 1.5))


def opacity_mask_connected(mdata: MaterialData) -> bool:
    """A Masked master clips only when its OpacityMask input is wired: unwired, the mask is a
    constant 1 (HMM_HED_PRO_MASTER_SCALP_MAT is Masked with no mask). Unknown inputs: assume wired.

    The first game's alien head masters (ASA_HED_MASTER_FACE_MAT_1a, TUR_HED_PRO_MASTER_MAT) wire
    the mask to a computed value: the input records no texture channel, and the diffuse alpha
    holds something else, so clipping by it would remove the face. They count as unwired."""
    if mdata.material_inputs and "OpacityMask" not in mdata.material_inputs:
        return False
    if not mdata.input_channels.get("OpacityMask") and "hed" in name_tokens(mdata.root_material):
        return False
    return True


# Masters of light shafts, glow shells and fog: Volumetric_MM / _1SIDE_MM / _MM1sided and
# their Afterlife variants, LAG_MM_Volumetric, Fogsheet_MM, VolumeLight_Mat,
# FlashLight_Volumetric, Transporter_Pad_LightShaft, Engine FogVolumeMaterial, and the
# LAG_MM_FalloffSphere glow spheres (the second game's Normandy is full of them).
_VOLUMETRIC_ROOT_TOKENS = ("volumetric", "fogsheet", "lightshaft", "volumelight", "fogvolume", "falloffsphere")


def volumetric_kind(mdata: MaterialData) -> Optional[str]:
    """Classify volumetric (light shaft / glow / fog) materials, or None.

    'shell': the Volumetric_MM parameter layout (Color, Falloff, Density, Falloff Mask and
    Multiply Texture behind static switches), and LAG_MM_FalloffSphere and its variants
    (Color, Opacity, FalloffExponent). 'sheet': the Fogsheet_MM layout (FalloffTexture,
    MultiplyTexture1, 'Color (A is luminosity)'), also used by LAG_MM_Volumetric. 'other':
    the remaining volumetric masters, recognised by name only.
    """
    sw = {k.lower() for k in mdata.static_switches}
    vec = {k.lower() for k in mdata.vectors}
    if "falloff mask switch" in sw or "texture multiply mixer (r g b)" in vec:
        return "shell"
    root = mdata.root_material.lower()
    if not any(tok in root for tok in _VOLUMETRIC_ROOT_TOKENS):
        return None
    if "falloffsphere" in root:
        return "shell"
    if root == "fogsheet_mm" or "color (a is luminosity)" in vec:
        return "sheet"
    return "other"


def is_ld_hardsurfaces(mdata: MaterialData) -> bool:
    """The LD_Hardsurfaces_MM family (and variants such as LD_HardsurfacesShuttle_MM).

    They share one colour-coded mask sheet (LD_Hardsurfaces_Sheet01) tinted by
    Mat_Tint_White / _Black / Mat_Accent_Tint; see MaterialBuilder._build_ld_hardsurfaces.
    """
    if mdata.root_material.lower().startswith("ld_hardsurfaces"):
        return True
    vec = {k.lower() for k in mdata.vectors}
    return "mat_tint_white" in vec and any(
        ref.export.object_name.lower().startswith("ld_hardsurfaces_sheet") for ref in mdata.referenced_textures
    )


_OPACITY_MASK_TOKENS = ("mask", "msk", "opac", "alpha")


def _ref_key(ref: TextureRef) -> Tuple[str, int]:
    return (ref.pkg.name.lower(), ref.export.uindex)


def opacity_mask_source(mdata: MaterialData, exclude=()) -> Optional[Tuple[TextureRef, str]]:
    """(texture, channel) that a masked material's stripped OpacityMask most likely read.

    Cooked masters keep which channel the input took (OpacityMask.MaskR -> 'R') but not the
    texture. When the diffuse has no alpha, the cut-out lives in a separate mask texture
    (Pres_Branch_01_Mask, ShuttleDecals_02_Mask: R is the silhouette). Returns the first
    referenced texture whose name says mask/opacity, with that channel. Only when the
    input records a channel: without one the source was a computed value, and guessing a
    mask texture then picks spec packs and head masks (Msk3, HED_PRO_MASK1).
    """
    chans = mdata.input_channels.get("OpacityMask")
    if mdata.opacity_tex is not None or not chans:
        return None
    skip = {_ref_key(r) for r in exclude if r is not None}
    for ref in mdata.referenced_textures:
        if _ref_key(ref) in skip:
            continue
        name = ref.export.object_name.lower()
        if is_placeholder_texture(name) or name_suggests_normal_map(ref.export.object_name):
            continue
        if any(tok in name for tok in _OPACITY_MASK_TOKENS):
            return ref, chans[0]
    return None


def is_water(mdata: MaterialData) -> bool:
    """Translucent water surfaces (Water_LitTrans_Optomized and similar masters)."""
    return "water" in mdata.root_material.lower() and mdata.blend_mode in ("BLEND_Translucent", "BLEND_AlphaComposite")


_SMOKE_CARD_ROOTS = ("smoke_card_static", "smoke_card_new")


def is_smoke_card(mdata: MaterialData) -> bool:
    """Smoke_Card_static / Smoke_Card_new: unlit, translucent smoke plumes on bent static cards.

    Both masters compile to the same pixel shader (Thessia's burning skyline, Earth, Citadel,
    Tuchanka), rebuilt node for node by MaterialBuilder._build_smoke_card.
    """
    return mdata.root_material.lower() in _SMOKE_CARD_ROOTS


def is_cheap_water(mdata: MaterialData) -> bool:
    """Thessia's opaque Water_Cheap: reflection-only water (Water_Norm, Water_Mask, a cube map).

    Its colour comes entirely from the stripped graph (MaterialBuilder._build_cheap_water has the
    compiled shader's maths). Other levels' Water_Cheap is a different pool master with a
    PoolBottom_Diff texture, so the texture set is checked as well as the name.
    """
    names = {k.lower() for k in mdata.all_textures} | {r.export.object_name.lower() for r in mdata.referenced_textures}
    return (
        mdata.root_material.lower() == "water_cheap"
        and mdata.blend_mode == "BLEND_Opaque"
        and {"water_norm", "water_mask"} <= names
        and not any("diff" in n for n in names)
    )


def is_frame_window(mdata: MaterialData) -> bool:
    """FrameWindow_Mat (Thessia facades): a packed facade sheet with lit windows ('lightson')."""
    return mdata.root_material.lower() == "framewindow_mat" or "lightson" in {k.lower() for k in mdata.vectors}


def flat_material_kind(mdata: MaterialData) -> Optional[str]:
    """Materials with no 2D textures and no parameters: their whole look was a stripped graph.

    'emissive': only EmissiveColor is connected (light panels such as Shuttle_Interior_Light).
    'glossy': a cube-map reflection over a stripped diffuse (screens and glass such as
    Shuttle_Interior_Screens). None: anything else, including translucent and additive
    materials (lens-flare halos are emissive-only too).
    """
    if mdata.referenced_textures or mdata.all_textures or mdata.vectors:
        return None
    if mdata.blend_mode not in ("BLEND_Opaque", "BLEND_Masked"):
        return None
    inputs = set(mdata.material_inputs)
    if "EmissiveColor" in inputs and "DiffuseColor" not in inputs:
        return "emissive"
    if mdata.cube_params:
        return "glossy"
    return None


def emissive_texture_use(mdata: MaterialData) -> Optional[str]:
    """How the generic graph should use mdata.emissive_tex.

    'mask': a packed mask, lit only where its alpha (or red) is high: a parameter named
    as a mask (Mask_emissive -> HMM_ARM_SANa_Spec on James's armour), or the specular
    texture reused under another name (PoolBottom_Mat's Emissive -> PoolBottom_Diff).
    'skip': a texture named as a spec map, reused for emission under a name that does not
    say mask (Emissive_Dup_Map -> CBT_AGS_Spec on the Cerberus gunship). The master took
    the emission from it through stripped expressions (its alpha marks large hull areas
    for an effect), so neither its colour nor its alpha is a light. 'color': anything else,
    the texture's colour is the emission. None: no emissive texture.
    """
    ref = mdata.emissive_tex
    if ref is None:
        return None
    if "mask" in ref.param_name.lower():
        return "mask"
    spec = mdata.specular_tex
    if spec is None or _ref_key(ref) != _ref_key(spec):
        return "color"
    name = ref.export.object_name
    return "skip" if _classify_texture_slot(name, name) == "specular" else "mask"


def fallback_colour_texture(mdata: MaterialData) -> Optional[TextureRef]:
    """The texture the generic graph uses as colour when no diffuse slot was found.

    The first referenced texture that fills no other slot and whose name does not say
    normal map or distortion. Cooking strips the expressions, so a material like
    Temple_ForceSheild (distort_06, water_caustic_01) lists its UV-warp texture first:
    taking that one showed the force shield as a normal map.
    """
    used = {_ref_key(r) for r in (mdata.normal_tex, mdata.specular_tex, mdata.emissive_tex, mdata.opacity_tex) if r is not None}
    for ref in mdata.referenced_textures:
        name = ref.export.object_name
        if _ref_key(ref) in used or name_suggests_normal_map(name) or name_suggests_distortion(name):
            continue
        if _texture_is_normal_map(ref):
            continue
        return ref
    return None


def _classify_texture_slot(param_name: str, tex_name: str) -> str:
    p = param_name.lower()
    t = tex_name.lower()
    # Multi-channel / packed / utility masks must be caught before generic keyword checks
    for key in (p, t):
        if any(tok in key for tok in ("msk3", "spec_stack", "detail_spec", "detail_msk", "spec_rgb", "spec_img")):
            return "specular"
        if any(
            tok in key
            for tok in (
                "tint_map",
                "_tint",
                "stripe_map",
                "_strp",
                "ice_mask",
                "sparkles_mask",
                "intensity_mask",
                "falloff",
                "cubemap",
                "gradient_msk",
                "scratch_set",
                "blood_texture",
                "frek",  # HED_Frek freckle masks (HMM_HED_PROBase_Face_Frk1 is not a diffuse)
            )
        ):
            return "mask"
    for raw, key in ((param_name, p), (tex_name, t)):
        if (name_suggests_normal_map(raw) or "bump" in name_tokens(raw)) and "detail_spec" not in key:
            return "normal"
        if any(tok in key for tok in ("emis", "glow", "illum", "selfillum")):
            return "emissive"
        if any(tok in key for tok in ("opac", "alpha")):
            return "opacity"
        if any(tok in key for tok in ("spec", "rough", "_spc", "_rm", "msk", "mask")):
            return "specular"
        if any(tok in key for tok in ("diff", "albedo", "color", "base", "_dif", "sheet", "texture_name")):
            return "diffuse"
    return "unknown"


# Global stand-in textures (flat white/black/normal) that masters use as parameter defaults.
# They carry no surface detail, so they never fill a diffuse/normal/specular/emissive slot.
_PLACEHOLDER_PREFIXES = ("gbl_arm_all_",)


def is_placeholder_texture(tex_name: str) -> bool:
    return tex_name.lower().startswith(_PLACEHOLDER_PREFIXES)


def _is_secondary_param(param_name: str) -> bool:
    p = param_name.lower()
    return p.startswith(("ice_", "detail_", "det_", "overlay_", "snow_"))


def _texture_is_normal_map(ref: TextureRef) -> bool:
    """The texture's own Format / CompressionSettings say normal map (see is_normal_map_format)."""
    try:
        props, _ = parse_export_properties(ref.pkg, ref.export)
    except Exception:
        return False
    return is_normal_map_format(str(props.get("Format", "")), str(props.get("CompressionSettings", "")))


def _assign_slot(mat: MaterialData, slot: str, ref: TextureRef) -> None:
    if is_placeholder_texture(ref.export.object_name):
        return
    if slot in ("diffuse", "specular", "emissive", "opacity") and _texture_is_normal_map(ref):
        slot = "normal"  # the format outranks the name (DreamTree01_NormDreamTree01_Diff)
    if slot == "diffuse":
        if mat.diffuse_tex is None or (_is_secondary_param(mat.diffuse_tex.param_name) and not _is_secondary_param(ref.param_name)):
            mat.diffuse_tex = ref
    elif slot == "normal":
        if mat.normal_tex is None or (_is_secondary_param(mat.normal_tex.param_name) and not _is_secondary_param(ref.param_name)):
            mat.normal_tex = ref
    elif slot == "specular" and mat.specular_tex is None:
        mat.specular_tex = ref
    elif slot == "emissive" and mat.emissive_tex is None:
        mat.emissive_tex = ref
    elif slot == "opacity" and mat.opacity_tex is None:
        mat.opacity_tex = ref


def _parse_fmaterial_binary(
    pkg: ME3Package,
    r: BinaryReader,
    is_mic: bool,
    owner: object = None,
    what: str = "",
) -> Tuple[List[int], Dict[str, Tuple[bool, bool]]]:
    """Parse FMaterialResource.UniformExpressionTextures and (for MICs) FStaticParameterSet switches.

    Implausible counts end the parse quietly (the tail varies between material kinds); data
    that runs past the export is reported to owner's issue log.
    """
    tex_uids: List[int] = []
    switches: Dict[str, Tuple[bool, bool]] = {}
    try:
        if r.remaining() < 36:
            return tex_uids, switches
        err_cnt = r.read_i32()
        if err_cnt < 0 or err_cnt > 1000:
            return tex_uids, switches
        for _ in range(err_cnt):
            r.read_fstring()
        dep_cnt = r.read_i32()
        if dep_cnt < 0 or dep_cnt > 10000:
            return tex_uids, switches
        r.skip(dep_cnt * 8)
        _max_dep = r.read_i32()
        _guid = r.read_guid()
        _num_uv = r.read_i32()
        tex_cnt = r.read_i32()
        if tex_cnt < 0 or tex_cnt > 256 or r.remaining() < tex_cnt * 4:
            return tex_uids, switches
        tex_uids = [r.read_i32() for _ in range(tex_cnt)]

        if is_mic and r.remaining() >= 36:
            r.skip(28)
            lookup_cnt = r.read_i32()
            # FTextureLookup: TexCoordIndex, TextureIndex, UScale, VScale; the Legendary
            # Edition adds a MaterialPropertyMask
            lookup_size = 20 if pkg.game.legendary else 16
            if lookup_cnt < 0 or lookup_cnt > 256 or r.remaining() < lookup_cnt * lookup_size + 4:
                return tex_uids, switches
            r.skip(lookup_cnt * lookup_size + 4)
            if r.remaining() >= 20:
                _base_guid = r.read_guid()
                sw_cnt = r.read_i32()
                if 0 <= sw_cnt <= 256 and r.remaining() >= sw_cnt * 32:
                    for _ in range(sw_cnt):
                        fname = pkg.read_fname(r)
                        bval = r.read_i32() != 0
                        bover = r.read_i32() != 0
                        _eguid = r.read_guid()
                        switches[str(fname)] = (bval, bover)
    except Exception as ex:
        note_issue(owner, "material resource", what, ex)
    return tex_uids, switches


def _resolve_texture(
    pkg: ME3Package,
    tex_uid: int,
    resolver: Optional[AssetResolver],
    class_name: str,
) -> Optional[Tuple[ME3Package, ExportEntry]]:
    if not isinstance(tex_uid, int) or tex_uid == 0:
        return None
    t_res = resolver.resolve_object(pkg, tex_uid) if resolver else ((pkg, pkg.get_export(tex_uid)) if tex_uid > 0 else None)
    if t_res is None or t_res[1] is None or t_res[1].class_name != class_name:
        return None
    return t_res


def _resolve_tex2d(
    pkg: ME3Package,
    tex_uid: int,
    resolver: Optional[AssetResolver],
) -> Optional[Tuple[ME3Package, ExportEntry]]:
    return _resolve_texture(pkg, tex_uid, resolver, "Texture2D")


def _append_referenced_texture(mat: MaterialData, ref: TextureRef) -> None:
    key = (ref.pkg.name.lower(), ref.export.uindex)
    for existing in mat.referenced_textures:
        if (existing.pkg.name.lower(), existing.export.uindex) == key:
            return
    mat.referenced_textures.append(ref)


def _extract_expr_input_tex(
    pkg: ME3Package,
    props: PropertyCollection,
    prop_name: str,
    resolver: Optional[AssetResolver],
) -> Optional[TextureRef]:
    val = props.get(prop_name)
    if not isinstance(val, PropertyCollection):
        return None
    expr_uid = val.get("Expression", 0)
    if not isinstance(expr_uid, int) or expr_uid == 0:
        return None
    resolved = resolver.resolve_object(pkg, expr_uid) if resolver else ((pkg, pkg.get_export(expr_uid)) if expr_uid > 0 else None)
    if resolved is None or resolved[1] is None:
        return None
    epkg, eexp = resolved
    if "TextureSample" not in eexp.class_name or "Cube" in eexp.class_name:
        return None
    eprops, _ = parse_export_properties(epkg, eexp)
    t_res = _resolve_tex2d(epkg, eprops.get("Texture", 0), resolver)
    if t_res is None:
        return None
    pname = str(eprops.get("ParameterName", prop_name))
    return TextureRef(param_name=pname, pkg=t_res[0], export=t_res[1])


def _resolve_ref(pkg: ME3Package, uid: int, resolver: Optional[AssetResolver]) -> Optional[Tuple[ME3Package, ExportEntry]]:
    if not isinstance(uid, int) or uid == 0:
        return None
    res = resolver.resolve_object(pkg, uid) if resolver else ((pkg, pkg.get_export(uid)) if uid > 0 else None)
    return res if res is not None and res[1] is not None else None


def master_parameter_names(
    pkg: ME3Package,
    exp: ExportEntry,
    resolver: Optional[AssetResolver] = None,
) -> Optional[Set[str]]:
    """Lower-case names of the parameters the root Material of `exp` declares, or None when they
    can't be read (no Material at the root, or one without parameter nodes).

    The game ignores an instance's parameter values that its master has no parameter for. Per-actor
    appearance instances (the Materials overrides of SFXStuntActor / BioPawn components) carry the
    whole head set (HED_Diff, HAIR_Diff, SkinTone, ...) on every part, body and eyes included, and
    only the master's own parameters take effect.
    """
    visited: Set[Tuple[str, int]] = set()
    cur: Optional[Tuple[ME3Package, ExportEntry]] = (pkg, exp)
    while cur is not None:
        c_pkg, c_exp = cur
        key = (c_pkg.name.lower(), c_exp.uindex)
        if key in visited:
            return None
        visited.add(key)
        props, _ = parse_export_properties(c_pkg, c_exp)
        if c_exp.class_name in _INSTANCE_CLASSES:
            cur = _resolve_ref(c_pkg, props.get("Parent", 0), resolver)
        elif c_exp.class_name == "RvrEffectsMaterialUser":
            cur = _resolve_ref(c_pkg, props.get("m_pBaseMaterial", 0), resolver)
        elif c_exp.class_name in ("Material", "DecalMaterial"):
            names: Set[str] = set()
            for expr_uid in props.get("Expressions", []):
                e_res = _resolve_ref(c_pkg, expr_uid, resolver)
                if e_res is None or "Parameter" not in e_res[1].class_name:
                    continue
                try:
                    eprops, _ = parse_export_properties(e_res[0], e_res[1])
                except Exception:
                    continue
                pname = str(eprops.get("ParameterName", ""))
                if pname and pname != "None":
                    names.add(pname.lower())
            return names or None
        else:
            return None
    return None


def _gather_material_recursive(
    pkg: ME3Package,
    exp: ExportEntry,
    resolver: Optional[AssetResolver],
    mat: MaterialData,
    visited: set,
    declared: Optional[Set[str]] = None,
) -> None:
    """`declared`: the master's parameter names (see master_parameter_names); instance values for
    any other name are skipped. None applies them all."""
    key = (pkg.name.lower(), exp.uindex)
    if key in visited:
        return
    visited.add(key)

    props, rem = parse_export_properties(pkg, exp)

    if exp.class_name in _INSTANCE_CLASSES:
        # Child overrides parent, so apply child params first (first-write wins in _assign_slot)
        for tp in props.get("TextureParameterValues", []):
            if not isinstance(tp, PropertyCollection):
                continue
            pname = str(tp.get("ParameterName", ""))
            if declared is not None and pname.lower() not in declared:
                continue
            any_res = _resolve_ref(pkg, tp.get("ParameterValue", 0), resolver)
            if any_res is not None and any_res[1].class_name.startswith("Texture"):
                mat.texture_params.setdefault(pname, TextureRef(param_name=pname, pkg=any_res[0], export=any_res[1]))
            t_res = _resolve_tex2d(pkg, tp.get("ParameterValue", 0), resolver)
            if t_res is None:
                continue
            tpkg, texp = t_res
            ref = TextureRef(param_name=pname, pkg=tpkg, export=texp)
            mat.all_textures.setdefault(pname, ref)
            _append_referenced_texture(mat, ref)
            slot = _classify_texture_slot(pname, texp.object_name)
            _assign_slot(mat, slot, ref)

        for vp in props.get("VectorParameterValues", []):
            if not isinstance(vp, PropertyCollection):
                continue
            pname = str(vp.get("ParameterName", ""))
            if declared is not None and pname.lower() not in declared:
                continue
            pval = vp.get("ParameterValue")
            if isinstance(pval, tuple) and len(pval) == 4:
                mat.vectors.setdefault(pname, pval)

        for sp in props.get("ScalarParameterValues", []):
            if not isinstance(sp, PropertyCollection):
                continue
            pname = str(sp.get("ParameterName", ""))
            if declared is not None and pname.lower() not in declared:
                continue
            pval = sp.get("ParameterValue")
            if isinstance(pval, (int, float)):
                mat.scalars.setdefault(pname, float(pval))

        tex_uids, switches = _parse_fmaterial_binary(pkg, rem, True, resolver, f"{pkg.name}.{exp.object_name}")
        for sw_name, (bval, bover) in switches.items():
            if bover:
                mat.static_switches.setdefault(sw_name, bval)
        for tex_uid in tex_uids:
            t_res = _resolve_tex2d(pkg, tex_uid, resolver)
            if t_res is not None:
                _append_referenced_texture(mat, TextureRef(param_name=t_res[1].object_name, pkg=t_res[0], export=t_res[1]))

        parent_uid = props.get("Parent", 0)
        if isinstance(parent_uid, int) and parent_uid != 0:
            p_res = resolver.resolve_object(pkg, parent_uid) if resolver else ((pkg, pkg.get_export(parent_uid)) if parent_uid > 0 else None)
            if p_res is not None and p_res[1] is not None:
                _gather_material_recursive(p_res[0], p_res[1], resolver, mat, visited, declared)
    elif exp.class_name == "RvrEffectsMaterialUser":
        base_uid = props.get("m_pBaseMaterial", 0)
        if isinstance(base_uid, int) and base_uid != 0:
            b_res = resolver.resolve_object(pkg, base_uid) if resolver else ((pkg, pkg.get_export(base_uid)) if base_uid > 0 else None)
            if b_res is not None and b_res[1] is not None:
                _gather_material_recursive(b_res[0], b_res[1], resolver, mat, visited, declared)
    elif exp.class_name in ("Material", "DecalMaterial"):
        if not mat.root_material:
            mat.root_material = exp.object_name
            mat.root_path = pkg.get_full_object_path(exp.uindex)
            mat.root_pkg = pkg
            # Cooking zeroes Expression on connected inputs; unconnected ones lack the key.
            for name in _MATERIAL_INPUTS:
                inp = props.get(name)
                if not isinstance(inp, PropertyCollection) or "Expression" not in inp:
                    continue
                mat.material_inputs.append(name)
                chans = "".join(c for c in "RGBA" if inp.get(f"Mask{c}"))
                if inp.get("Mask") and chans:
                    mat.input_channels[name] = chans

        bm = props.get("BlendMode")
        if bm is not None:
            mat.blend_mode = str(bm)
        if "TwoSided" in props:
            mat.two_sided = bool(props.get("TwoSided"))
        lm = str(props.get("LightingModel", ""))
        if "Unlit" in lm:
            mat.unlit = True
        clip_val = props.get("OpacityMaskClipValue")
        if isinstance(clip_val, (int, float)):
            mat.opacity_mask_clip = float(clip_val)

        # Check direct Material expression inputs first
        for prop_name, slot in (
            ("DiffuseColor", "diffuse"),
            ("Normal", "normal"),
            ("SpecularColor", "specular"),
            ("EmissiveColor", "emissive"),
            ("Opacity", "opacity"),
            ("OpacityMask", "opacity"),
        ):
            ref = _extract_expr_input_tex(pkg, props, prop_name, resolver)
            if ref is not None:
                mat.all_textures.setdefault(ref.param_name, ref)
                _append_referenced_texture(mat, ref)
                _assign_slot(mat, slot, ref)

        # Scan Material.Expressions for parameter defaults and TextureSample nodes
        for expr_uid in props.get("Expressions", []):
            if not isinstance(expr_uid, int) or expr_uid == 0:
                continue
            e_res = resolver.resolve_object(pkg, expr_uid) if resolver else ((pkg, pkg.get_export(expr_uid)) if expr_uid > 0 else None)
            if e_res is None or e_res[1] is None:
                continue
            epkg, eexp = e_res
            try:
                eprops, _ = parse_export_properties(epkg, eexp)
            except Exception as ex:
                note_issue(resolver, "material expression", f"{pkg.name}.{eexp.object_name}", ex)
                continue
            if "Parameter" in eexp.class_name and pkg is mat.root_pkg:
                pname = str(eprops.get("ParameterName", ""))
                if pname and pname != "None":
                    mat.root_params.add(pname.lower())

            if eexp.class_name == "MaterialExpressionScalarParameter":
                pname = str(eprops.get("ParameterName", ""))
                dv = eprops.get("DefaultValue")
                if pname and isinstance(dv, (int, float)):
                    mat.scalars.setdefault(pname, float(dv))
            elif eexp.class_name == "MaterialExpressionVectorParameter":
                pname = str(eprops.get("ParameterName", ""))
                dv = eprops.get("DefaultValue")
                if pname and isinstance(dv, tuple) and len(dv) == 4:
                    mat.vectors.setdefault(pname, dv)
            elif eexp.class_name == "MaterialExpressionStaticSwitchParameter":
                pname = str(eprops.get("ParameterName", ""))
                if pname:
                    mat.static_switches.setdefault(pname, bool(eprops.get("DefaultValue", False)))
            elif "TextureSample" in eexp.class_name and "Cube" in eexp.class_name:
                pname = str(eprops.get("ParameterName", eexp.object_name))
                if pname not in mat.cube_params:
                    mat.cube_params.append(pname)
            elif "TextureSample" in eexp.class_name:
                t_res = _resolve_tex2d(epkg, eprops.get("Texture", 0), resolver)
                if t_res is None:
                    continue
                tpkg, texp = t_res
                pname = str(eprops.get("ParameterName", texp.object_name))
                ref = TextureRef(param_name=pname, pkg=tpkg, export=texp)
                mat.all_textures.setdefault(pname, ref)
                _append_referenced_texture(mat, ref)
                slot = _classify_texture_slot(pname, texp.object_name)
                if slot == "unknown" and "Normal" in eexp.class_name:
                    slot = "normal"
                _assign_slot(mat, slot, ref)

        # Parse FMaterialResource.UniformExpressionTextures to recover textures on cooked Materials
        tex_uids, _ = _parse_fmaterial_binary(pkg, rem, False, resolver, f"{pkg.name}.{exp.object_name}")
        resolved_bin_refs: List[TextureRef] = []
        for tex_uid in tex_uids:
            t_res = _resolve_tex2d(pkg, tex_uid, resolver)
            if t_res is None:
                c_res = _resolve_texture(pkg, tex_uid, resolver, "TextureCube")
                if c_res is not None:
                    mat.cube_textures.setdefault(c_res[1].object_name, TextureRef(c_res[1].object_name, c_res[0], c_res[1]))
                f_res = _resolve_texture(pkg, tex_uid, resolver, "TextureFlipBook")
                if f_res is not None:
                    mat.flipbook_textures.setdefault(f_res[1].object_name, TextureRef(f_res[1].object_name, f_res[0], f_res[1]))
                continue
            tpkg, texp = t_res
            ref = TextureRef(param_name=texp.object_name, pkg=tpkg, export=texp)
            resolved_bin_refs.append(ref)
            mat.all_textures.setdefault(texp.object_name, ref)
            _append_referenced_texture(mat, ref)
            slot = _classify_texture_slot(texp.object_name, texp.object_name)
            _assign_slot(mat, slot, ref)

        if mat.diffuse_tex is None and len(resolved_bin_refs) == 1:
            only_ref = resolved_bin_refs[0]
            only_name = only_ref.export.object_name
            if _classify_texture_slot(only_name, only_name) not in ("normal", "specular", "emissive", "opacity") and not name_suggests_distortion(only_name):
                mat.diffuse_tex = only_ref


def _apply_parameter_overrides(mat: MaterialData, overrides, declared: Optional[Set[str]]) -> None:
    """Run-time parameter values (a morph head's BioMaterialOverride, see morph_face.py) set ahead
    of the instance chain, so they win. Names the master doesn't declare are ignored, as in game."""

    def wanted(name: str) -> bool:
        return bool(name) and name != "None" and (declared is None or name.lower() in declared)

    for pname, (tpkg, texp) in overrides.textures.items():
        if not wanted(pname):
            continue
        ref = TextureRef(param_name=pname, pkg=tpkg, export=texp)
        mat.all_textures.setdefault(pname, ref)
        mat.texture_params.setdefault(pname, ref)
        _append_referenced_texture(mat, ref)
        _assign_slot(mat, _classify_texture_slot(pname, texp.object_name), ref)
    for pname, val in overrides.vectors.items():
        if wanted(pname):
            mat.vectors.setdefault(pname, tuple(val))
    for pname, val in overrides.scalars.items():
        if wanted(pname):
            mat.scalars.setdefault(pname, float(val))


def _is_generic_name(exp: ExportEntry) -> bool:
    """An object named after its class (`BioMaterialInstanceConstant_12`): the first two games give
    the material instances they create on an actor no name of their own."""
    return exp.object_name.lower() == exp.class_name.lower()


def material_display_name(pkg: ME3Package, exp: ExportEntry) -> str:
    """The name to show for a material. Normally its object name; a generically named instance
    (every BioMaterialInstanceConstant of the first two games, which sit on a pawn, door or other
    actor) takes its Parent's name and the actor it belongs to, as in `HMM_ARM_MEDa_MAT_1a.BioPawn_1`.
    The Parent's name comes from the reference itself, so it reads even when the Parent's package
    is one the game loads at run time."""
    if not _is_generic_name(exp):
        return exp.object_name
    parent = ""
    try:
        props, _ = parse_export_properties(pkg, exp)
        uid = props.get("Parent", 0)
        if isinstance(uid, int) and uid != 0:
            entry = pkg.get_export(uid) if uid > 0 else pkg.get_import(uid)
            parent = entry.object_name if entry is not None else ""
    except Exception:
        parent = ""
    owner = ""
    cur = exp.outer_index
    guard = 0
    while cur > 0 and guard < 16:
        o = pkg.get_export(cur)
        if o is None:
            break
        if not o.class_name.endswith("Component"):
            owner = pkg.resolve_object_name(cur)
            break
        cur = o.outer_index
        guard += 1
    return ".".join(x for x in (parent or exp.object_name, owner) if x)


def parse_material(
    pkg: ME3Package,
    exp: ExportEntry,
    resolver: Optional[AssetResolver] = None,
    overrides=None,
) -> MaterialData:
    """Parse a Material or MaterialInstanceConstant (following Parent chain).

    `overrides`: a morph_face.ParameterOverrides whose values win over the instance chain's."""
    mat = MaterialData(name=exp.object_name, full_path=pkg.get_full_object_path(exp.uindex))
    declared = None
    if exp.class_name in (*_INSTANCE_CLASSES, "RvrEffectsMaterialUser"):
        try:
            declared = master_parameter_names(pkg, exp, resolver)
        except Exception as ex:
            note_issue(resolver, "material parameters", f"{pkg.name}.{exp.object_name}", ex)
    if overrides:
        _apply_parameter_overrides(mat, overrides, declared)
    _gather_material_recursive(pkg, exp, resolver, mat, set(), declared)
    return mat
