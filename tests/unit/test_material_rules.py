"""Name-based material rules: slot classification, tint choice and character families."""

import pytest

from me3_io.material import (
    MaterialData,
    _classify_texture_slot,
    character_family,
    is_placeholder_texture,
    pick_generic_tint,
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
