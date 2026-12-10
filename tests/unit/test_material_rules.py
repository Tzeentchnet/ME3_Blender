"""Name-based material rules: slot classification, tint choice and character families."""

from types import SimpleNamespace

import pytest

from me3_io.material import (
    MaterialData,
    _classify_texture_slot,
    character_family,
    emissive_texture_use,
    fallback_colour_texture,
    flat_material_kind,
    is_cheap_water,
    is_frame_window,
    is_ld_hardsurfaces,
    is_placeholder_texture,
    is_smoke_card,
    is_water,
    opacity_mask_source,
    pick_generic_tint,
    volumetric_kind,
)


@pytest.mark.parametrize(
    "param, tex, slot",
    [
        ("Diffuse_Map", "HMF_ARM_ASHa_Diff", "diffuse"),
        ("Normal_Map", "HMF_ARM_ASHa_Norm", "normal"),
        ("Specular_Map", "HMF_ARM_ASHa_Spec", "specular"),
        ("Spec_Stack_Map", "ADP_ASA_Spec", "specular"),
        ("Tint_Map", "ADP_ASA_Tint", "mask"),
        ("Mask_emissive", "HMM_ARM_SANa_Spec", "emissive"),
        ("NormDiffuse", "Rock_Diff", "diffuse"),  # "Norm" inside a word is not a normal map
    ],
)
def test_classify_texture_slot(param, tex, slot):
    assert _classify_texture_slot(param, tex) == slot


def test_placeholders():
    assert is_placeholder_texture("GBL_ARM_ALL_White")
    assert is_placeholder_texture("gbl_arm_all_normhq")
    assert not is_placeholder_texture("HMF_ARM_ASHa_Diff")


def test_generic_tint_skips_non_diffuse_vectors():
    # Skin transmission and emissive colours are never a diffuse tint
    assert pick_generic_tint({"TMIS_COLOR": (0.6, 0.03, 0.02, 1.0)}, has_diffuse_texture=True) is None
    assert pick_generic_tint({"HED_TClr_Vector": (0.6, 0.03, 0.02, 1.0)}, True) is None
    assert pick_generic_tint({"Emis_Color": (0.0, 0.0, 0.0, 0.0)}, True) is None
    assert pick_generic_tint({"Diff_tint": (0.5, 0.5, 0.5, 1.0), "Color": (1, 0, 0, 1)}, True) == (0.5, 0.5, 0.5, 1.0)
    # A black tint over a texture would only blacken it; without a texture it is the colour
    assert pick_generic_tint({"Diffuse_Tint": (0.0, 0.0, 0.0, 1.0)}, True) is None
    assert pick_generic_tint({"Diffuse_Tint": (0.0, 0.0, 0.0, 1.0)}, False) == (0.0, 0.0, 0.0, 1.0)


def test_generic_tint_respects_its_static_switch():
    # Opaque_MM's Diffuse_Tint defaults to pure red and is gated by Diffuse_Tint_Switch
    red = {"Diffuse_Tint": (1.0, 0.0, 0.0, 1.0), "SSS_Color": (0.29, 0.0, 0.0, 1.0)}
    assert pick_generic_tint(red, True, {"Diffuse_Tint_Switch": False}) is None
    assert pick_generic_tint(red, True, {"diffuse_tint_switch": True}) == (1.0, 0.0, 0.0, 1.0)
    assert pick_generic_tint(red, True, {}) == (1.0, 0.0, 0.0, 1.0)


def _mat(root="", textures=(), vectors=()):
    m = MaterialData(name="m", full_path="m", root_material=root)
    m.all_textures = {t: None for t in textures}
    m.vectors = {v: (1.0, 1.0, 1.0, 1.0) for v in vectors}
    return m


@pytest.mark.parametrize(
    "mat, family",
    [
        (_mat("HMN_HED_PRO_MASTER_HAIR_MAT", ["HAIR_Diff"]), "hair"),
        (_mat("Human_Hair_MASTER", ["Hair_Stack"]), "hair"),
        (_mat("Some_Master", ["Hair_Stack"]), "hair"),
        (_mat("HMN_HED_LASH_Unlit_MASTER_MAT", ["HED_Lash_Diff"]), "lash"),
        (_mat("HMM_EYE_MASTER_MAT", ["EYE_Mask", "EYE_Diff"], ["EYE_Iris_Colour_Vector"]), "eye"),
        (_mat("TUR_HED_EYE_MASTER_MAT", ["EYE_Diff"], ["EYE_Tint"]), None),  # no iris mask: generic
        (_mat("HMF_VSR_MASTER_MAT", ["HMM_VSR_Norm"], ["VSR_Colour_01", "VSR_Colour_02"]), "visor"),
        (_mat("Kaiden_Master", ["Diffuse", "NORM", "Specular"], ["Phong_Spec_Color"]), None),
    ],
)
def test_character_family(mat, family):
    assert character_family(mat) == family


def test_volumetric_kind():
    shell = _mat("Volumetric_1SIDE_MM", vectors=("Color", "Texture Multiply Mixer (R G B)"))
    assert volumetric_kind(shell) == "shell"
    # Recognised by layout even under an unusual master name
    club = _mat("Club_Volumetric_1SIDEFlash_MM")
    club.static_switches = {"Falloff Mask Switch": False}
    assert volumetric_kind(club) == "shell"
    assert volumetric_kind(_mat("Fogsheet_MM")) == "sheet"
    assert volumetric_kind(_mat("LAG_MM_Volumetric", vectors=("Color (A is luminosity)",))) == "sheet"
    assert volumetric_kind(_mat("Transporter_Pad_LightShaft")) == "other"
    assert volumetric_kind(_mat("FogVolumeMaterial")) == "other"
    # Glows and stickers on Volumetric_Plane01 meshes are not volumetric
    assert volumetric_kind(_mat("Dot_Glow")) is None
    assert volumetric_kind(_mat("Sticker_MM", vectors=("Color (A is luminosity)",))) is None


def _ref(tex_name):
    return SimpleNamespace(param_name=tex_name, export=SimpleNamespace(object_name=tex_name))


def test_ld_hardsurfaces_family():
    assert is_ld_hardsurfaces(_mat("LD_Hardsurfaces_MM"))
    assert is_ld_hardsurfaces(_mat("LD_HardsurfacesShuttle_MM"))
    # An instance whose parent did not resolve: recognised by tint names and the sheet
    orphan = _mat("", vectors=("Mat_Tint_White", "Mat_Tint_Black"))
    orphan.referenced_textures = [_ref("LD_Hardsurfaces_Sheet01")]
    assert is_ld_hardsurfaces(orphan)
    assert not is_ld_hardsurfaces(_mat("", vectors=("Mat_Tint_White",)))
    assert not is_ld_hardsurfaces(_mat("ME3_OPAQUE_MM"))


def test_frame_window():
    assert is_frame_window(_mat("FrameWindow_Mat"))
    assert is_frame_window(_mat("Other_Facade", vectors=("lightson", "ReflectionColor")))
    assert not is_frame_window(_mat("Window_Glass_MM", vectors=("ReflectionColor",)))


def test_flat_material_kind():
    light = _mat("Shuttle_Interior_Light")
    light.material_inputs = ["EmissiveColor"]
    assert flat_material_kind(light) == "emissive"
    screens = _mat("Shuttle_Interior_Screens")
    screens.material_inputs = ["DiffuseColor", "SpecularColor", "SpecularPower"]
    screens.cube_params = ["CubeMap"]
    assert flat_material_kind(screens) == "glossy"
    # Lens-flare halos are emissive-only but additive: left to the blend-mode handling
    flare = _mat("Flare_Halo_Math_Offset")
    flare.material_inputs = ["EmissiveColor", "Opacity"]
    flare.blend_mode = "BLEND_Additive"
    assert flat_material_kind(flare) is None
    # Anything with textures or parameters has a real graph to build
    textured = _mat("Shuttle_Interior_Light", textures=("Diffuse",))
    textured.material_inputs = ["EmissiveColor"]
    assert flat_material_kind(textured) is None
    assert flat_material_kind(_mat("Plain")) is None


def _pref(name, uindex):
    return SimpleNamespace(param_name=name, pkg=SimpleNamespace(name="Pkg"), export=SimpleNamespace(object_name=name, uindex=uindex))


def test_opacity_mask_source():
    m = _mat("Branch_MM")
    diff, norm, mask = _pref("Pres_Branch_01_Diff", 1), _pref("Pres_Branch_01_Norm", 2), _pref("Pres_Branch_01_Mask", 3)
    m.referenced_textures = [norm, diff, mask]
    # No channel recorded on OpacityMask: a computed value, nothing to guess
    assert opacity_mask_source(m, exclude=(diff, norm)) is None
    m.input_channels = {"OpacityMask": "R"}
    assert opacity_mask_source(m, exclude=(diff, norm)) == (mask, "R")
    m.input_channels = {"OpacityMask": "G"}
    assert opacity_mask_source(m, exclude=(diff, norm)) == (mask, "G")
    # An explicit opacity texture wins; no mask-named texture means nothing to guess
    m.opacity_tex = mask
    assert opacity_mask_source(m) is None
    plain = _mat("Plain")
    plain.input_channels = {"OpacityMask": "R"}
    plain.referenced_textures = [diff, norm]
    assert opacity_mask_source(plain, exclude=(diff,)) is None


def test_is_water():
    water = _mat("Water_LitTrans_Optomized")
    water.blend_mode = "BLEND_Translucent"
    assert is_water(water)
    assert not is_water(_mat("Water_Opaque_Floor"))  # opaque: an ordinary surface
    assert not is_water(_mat("Glass_MM"))


def test_is_cheap_water():
    water = _mat("Water_Cheap", textures=("MaterialExpressionTextureSampleParameterNormal_20", "Water_Norm", "Water_Mask"))
    assert is_cheap_water(water)
    pool = _mat("Water_Cheap", textures=("Ground_Sand02_Norm", "Water_Mask", "PoolBottom_Diff"))
    assert not is_cheap_water(pool)  # other levels' Water_Cheap is a pool master
    water.blend_mode = "BLEND_Translucent"
    assert not is_cheap_water(water)


def test_normal_map_format_outranks_name(monkeypatch):
    import me3_io.material as material

    # DreamTree01_NormDreamTree01_Diff: named like a diffuse, stored as a V8U8 normal map
    norm = _tex("DreamTree01_NormDreamTree01_Diff", "DreamTree01_NormDreamTree01_Diff", 1578)
    diff = _tex("DreamTree01_DiffDreamTree01_Diff", "DreamTree01_DiffDreamTree01_Diff", 1577)
    monkeypatch.setattr(material, "_texture_is_normal_map", lambda ref: ref is norm)
    m = _mat("Trunk")
    for ref in (norm, diff):
        material._assign_slot(m, material._classify_texture_slot(ref.param_name, ref.export.object_name), ref)
    assert m.normal_tex is norm and m.diffuse_tex is diff
    # The colour fallback skips it too, even listed first and not in the normal slot
    m.referenced_textures = [norm, diff]
    m.diffuse_tex = m.normal_tex = None
    assert fallback_colour_texture(m) is diff


def test_is_smoke_card():
    # Both masters compile to the same shader; their instances resolve to them as root
    assert is_smoke_card(_mat("Smoke_Card_static"))
    assert is_smoke_card(_mat("Smoke_Card_new"))
    assert not is_smoke_card(_mat("Smoke_Sprite"))  # particle sprites are not cards
    assert not is_smoke_card(_mat("Wispy_Smoke"))


def _tex(param, tex, uindex, pkg="P"):
    return SimpleNamespace(param_name=param, pkg=SimpleNamespace(name=pkg), export=SimpleNamespace(object_name=tex, uindex=uindex))


def test_emissive_texture_use():
    m = _mat("HMM_ARM_SAN_Master")
    assert emissive_texture_use(m) is None
    # James's armour: a mask parameter on the spec map lights only its alpha strips
    m.specular_tex = _tex("Specular_Map", "HMM_ARM_SANa_Spec", 5)
    m.emissive_tex = _tex("Mask_emissive", "HMM_ARM_SANa_Spec", 5)
    assert emissive_texture_use(m) == "mask"
    # Cerberus gunship: the spec map duplicated for a stripped effect is not a light
    gun = _mat("CBT_AGS_NKDa_MAT_1a")
    gun.specular_tex = _tex("Specular_Map", "CBT_AGS_Spec", 7)
    gun.emissive_tex = _tex("Emissive_Dup_Map", "CBT_AGS_Spec", 7)
    assert emissive_texture_use(gun) == "skip"
    # Same name in another package is a different texture: its colour is the emission
    gun.emissive_tex = _tex("Emissive_Dup_Map", "CBT_AGS_Spec", 7, pkg="Other")
    assert emissive_texture_use(gun) == "color"
    # A non-spec texture that also fills the spec slot keeps the mask treatment
    pool = _mat("PoolBottom_Mat")
    pool.specular_tex = _tex("Specular", "PoolBottom_Diff", 3)
    pool.emissive_tex = _tex("Emissive", "PoolBottom_Diff", 3)
    assert emissive_texture_use(pool) == "mask"
    # A dedicated emissive texture is used as colour
    lit = _mat("ME3_OPAQUE_MM")
    lit.specular_tex = _tex("Spec", "Panel_Spec", 1)
    lit.emissive_tex = _tex("Emis", "Panel_Emis", 2)
    assert emissive_texture_use(lit) == "color"


def test_fallback_colour_texture():
    # Thessia temple force shield: the UV-warp texture is listed first, the caustics are the colour
    shield = _mat("Temple_ForceSheild")
    shield.referenced_textures = [_tex("distort_06", "distort_06", 1), _tex("water_caustic_01", "water_caustic_01", 2),
                                  _tex("Temple_DoorLight", "Temple_DoorLight", 3)]
    assert fallback_colour_texture(shield).export.object_name == "water_caustic_01"
    # Textures already in a slot, and normal maps, are skipped too
    m = _mat("Panel")
    m.normal_tex = _tex("Normal", "Panel_Norm", 4)
    m.emissive_tex = _tex("Emis", "Panel_Glow", 5)
    m.referenced_textures = [_tex("Emis", "Panel_Glow", 5), _tex("Normal", "Panel_Norm", 4), _tex("X", "Refract_Noise", 6),
                             _tex("Y", "Wall_N", 7)]
    assert fallback_colour_texture(m) is None
    m.referenced_textures.append(_tex("Z", "Panel_Paint", 8))
    assert fallback_colour_texture(m).export.object_name == "Panel_Paint"
