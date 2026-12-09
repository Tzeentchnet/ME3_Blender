"""Mass Effect 3 Material and MaterialInstanceConstant parser."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .asset_resolver import AssetResolver
from .binary_reader import BinaryReader
from .package import ExportEntry, ME3Package
from .diagnostics import note_issue
from .properties import PropertyCollection, parse_export_properties
from .texture import name_suggests_normal_map, name_tokens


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


_SELECTOR_VEC_KEYWORDS = ("chooser", "mixer", "picker")
# Vector parameters that are never a diffuse tint, even though their names contain "color".
_NON_DIFFUSE_VEC_KEYWORDS = (
    "emis", "emmis", "spec", "phong", "fresnel", "rim", "fog", "glow", "refl", "cube", "env",
    "tmission", "transmission", "subsurface", "sss", "tmis", "tclr", "highlight", "aniso",
)
_GENERIC_TINT_NAMES = ("Diff_tint", "Diffuse_Tint", "Base_Color", "Color1", "Color/Bright", "Color")


def is_near_black(col: Tuple[float, ...]) -> bool:
    return max(float(col[0]), float(col[1]), float(col[2])) < 0.02


def pick_generic_tint(
    vectors: Dict[str, Tuple[float, float, float, float]],
    has_diffuse_texture: bool,
) -> Optional[Tuple[float, float, float, float]]:
    """Choose a diffuse tint for the generic material path, or None.

    Explicit tint names win. Otherwise the first vector whose name suggests a diffuse
    colour, skipping emissive/specular/rim/etc. colours and selector masks. When there
    is a diffuse texture a (near) black tint is ignored: multiplying by it would only
    blacken the texture (e.g. Emis_Color = 0 on character heads).
    """
    low_map = {k.lower(): v for k, v in vectors.items()}

    def usable(name: str, val) -> bool:
        if any(tok in name for tok in _SELECTOR_VEC_KEYWORDS + _NON_DIFFUSE_VEC_KEYWORDS):
            return False
        return not (has_diffuse_texture and is_near_black(val))

    for name in _GENERIC_TINT_NAMES:
        val = low_map.get(name.lower())
        if val is not None and usable(name.lower(), val):
            return val
    for name, val in low_map.items():
        if any(k in name for k in ("diff", "color", "tint", "albedo")) and usable(name, val):
            return val
    return None


def character_family(mdata: MaterialData) -> Optional[str]:
    """Classify character masters that need their own graph: 'hair', 'lash', 'eye' or 'visor'.

    Cooked ME3 masters keep only their parameter nodes, so families are recognised from the
    master's name and its parameter names.
    """
    root = mdata.root_material.lower()
    tex = {k.lower() for k in mdata.all_textures}
    vec = {k.lower() for k in mdata.vectors}
    if "hair" in root or tex & {"hair_diff", "hair_stack"}:
        return "hair"
    if "lash" in root or "hed_lash_diff" in tex:
        return "lash"
    if "eye_mask" in tex and "eye_iris_colour_vector" in vec:
        return "eye"
    if "vsr_colour_01" in vec:
        return "visor"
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


def _assign_slot(mat: MaterialData, slot: str, ref: TextureRef) -> None:
    if is_placeholder_texture(ref.export.object_name):
        return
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
            if lookup_cnt < 0 or lookup_cnt > 256 or r.remaining() < lookup_cnt * 16 + 4:
                return tex_uids, switches
            r.skip(lookup_cnt * 16 + 4)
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


def _resolve_tex2d(
    pkg: ME3Package,
    tex_uid: int,
    resolver: Optional[AssetResolver],
) -> Optional[Tuple[ME3Package, ExportEntry]]:
    if not isinstance(tex_uid, int) or tex_uid == 0:
        return None
    t_res = resolver.resolve_object(pkg, tex_uid) if resolver else ((pkg, pkg.get_export(tex_uid)) if tex_uid > 0 else None)
    if t_res is None or t_res[1] is None or t_res[1].class_name != "Texture2D":
        return None
    return t_res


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


def _gather_material_recursive(
    pkg: ME3Package,
    exp: ExportEntry,
    resolver: Optional[AssetResolver],
    mat: MaterialData,
    visited: set,
) -> None:
    key = (pkg.name.lower(), exp.uindex)
    if key in visited:
        return
    visited.add(key)

    props, rem = parse_export_properties(pkg, exp)

    if exp.class_name in ("MaterialInstanceConstant", "MaterialInstanceTimeVarying"):
        # Child overrides parent, so apply child params first (first-write wins in _assign_slot)
        for tp in props.get("TextureParameterValues", []):
            if not isinstance(tp, PropertyCollection):
                continue
            pname = str(tp.get("ParameterName", ""))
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
            pval = vp.get("ParameterValue")
            if isinstance(pval, tuple) and len(pval) == 4:
                mat.vectors.setdefault(pname, pval)

        for sp in props.get("ScalarParameterValues", []):
            if not isinstance(sp, PropertyCollection):
                continue
            pname = str(sp.get("ParameterName", ""))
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
                _gather_material_recursive(p_res[0], p_res[1], resolver, mat, visited)
    elif exp.class_name == "RvrEffectsMaterialUser":
        base_uid = props.get("m_pBaseMaterial", 0)
        if isinstance(base_uid, int) and base_uid != 0:
            b_res = resolver.resolve_object(pkg, base_uid) if resolver else ((pkg, pkg.get_export(base_uid)) if base_uid > 0 else None)
            if b_res is not None and b_res[1] is not None:
                _gather_material_recursive(b_res[0], b_res[1], resolver, mat, visited)
    elif exp.class_name in ("Material", "DecalMaterial"):
        if not mat.root_material:
            mat.root_material = exp.object_name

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
            elif "TextureSample" in eexp.class_name and "Cube" not in eexp.class_name:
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
            if _classify_texture_slot(only_ref.export.object_name, only_ref.export.object_name) not in ("normal", "specular", "emissive", "opacity"):
                mat.diffuse_tex = only_ref


def parse_material(
    pkg: ME3Package,
    exp: ExportEntry,
    resolver: Optional[AssetResolver] = None,
) -> MaterialData:
    """Parse a Material or MaterialInstanceConstant (following Parent chain)."""
    mat = MaterialData(name=exp.object_name, full_path=pkg.get_full_object_path(exp.uindex))
    _gather_material_recursive(pkg, exp, resolver, mat, set())
    return mat
