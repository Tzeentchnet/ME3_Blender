"""Name-based material rules: slot classification, tint choice and character families."""

import struct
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
    master_parameter_names,
    material_display_name,
    mean_strand_highlight,
    opacity_mask_connected,
    opacity_mask_source,
    parse_material,
    generic_tint_param,
    pick_generic_tint,
    tint_master_kind,
    volumetric_kind,
)
from me3_io.package import ME3Package
from synth import PccBuilder, Props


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
        ("HED_Frek", "HMM_HED_PROBase_Face_Frk1", "mask"),  # a freckle mask, despite "Base"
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


def test_generic_tint_param_names_the_parameter():
    # The stored name, for the parameter node a cutscene keys
    assert generic_tint_param({"diff_TINT": (0.5, 0.5, 0.5, 1.0)}, True) == ("diff_TINT", (0.5, 0.5, 0.5, 1.0))
    assert generic_tint_param({"Emis_Color": (0.0, 0.0, 0.0, 0.0)}, True) is None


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
        (_mat("HMN_HED_PRO_MASTER_ADDN_HAIR_MAT", ["HAIR_ADDN_Diff"]), "hair"),
        (_mat("Addn_Master", ["HAIR_ADDN_Diff"]), "hair"),
        # Morph heads: grey diffuse maps tinted by SkinTone
        (_mat("HMM_HED_PRO_MASTER_SCALP_MAT", ["HED_Scalp_Diff", "HED_Scalp_Spec", "HED_Teeth_Diff"],
              ["SkinTone", "HED_Hair_Colour_Vector"]), "scalp"),
        (_mat("HMN_HED_NPC_Scalp_Mat_1a", ["HED_Scalp_Diff"], ["SkinTone"]), "scalp"),
        (_mat("HMM_HED_PRONPC_MASTER_FACE_MAT", ["HED_Frek", "HED_Diff", "HED_Mask"], ["SkinTone"]), "face"),
        (_mat("HMN_HED_NPC_Face_Mat_1a", ["HED_Face_Diff"], ["SkinTone"]), "face"),
        (_mat("BIOG_HMM_HED_Anderson_MASTER", ["HED_Face_Diff", "Nm", "Spec"]), None),  # unique head: no SkinTone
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


@pytest.mark.parametrize(
    "mat, kind",
    [
        # BIOG_Humanoid_MASTER_MTR_R's TNT_MASTER_MAT: clothes
        (_mat("TNT_MASTER_MAT", ["TNT_Norm_Stack", "TNT_Diff_Stack", "TNT_Stripe", "TNT_Tint_Stack", "GBL_ARM_ALL_Norm"]), "clothes"),
        (_mat("TNT_ARM_MASTER_MAT", ["Normal_Map", "Tint_Map", "Diffuse_Stack_Map", "Stripe_Map", "GBL_ARM_ALL_NormHQ"]), "armour"),
        # The Citadel's own TNT_MASTER_MAT (hover cars): no stripe
        (_mat("TNT_MASTER_MAT", ["Normal_Map", "Tint_Map", "Diffuse_Stack_Map", "GBL_ARM_ALL_Black"]), "vehicle"),
        # The multiplayer master has its own builder; other masters and a bare TNT master are not tint masters
        (_mat("MP_TNT_MASTER_MAT", ["Tint_Map", "Diffuse_Stack_Map"]), None),
        (_mat("MultiPlayer_MASTER_MAT", ["Tint_Map", "Diffuse_Stack_Map", "Stripe_Map"]), None),
        (_mat("TNT_MASTER_MAT", ["GBL_ARM_ALL_Norm", "GBL_ARM_ALL_White"]), None),
    ],
)
def test_tint_master_kind(mat, kind):
    assert tint_master_kind(mat) == kind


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


def _appearance_package():
    """A uniform master (Diffuse_Map, SkinTone), its MIC, and a per-actor appearance override on top
    that carries the whole head set, the way SFXStuntActor body components do."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Material", "MaterialInstanceConstant", "MaterialExpressionTextureSampleParameter2D",
        "MaterialExpressionVectorParameter", "Texture2D")}
    net = struct.pack("<i", 0)

    def export(cls_name, name, props):
        return b.add_export(cls[cls_name], name, data=net + props)

    tex = {n: export("Texture2D", n, Props(b).end()) for n in ("CTH_Diff", "HAIR_Long_Diff", "HED_Face_Diff", "CTH_Dirty_Diff")}
    e_diff = export("MaterialExpressionTextureSampleParameter2D", "Diff",
                    Props(b).name("ParameterName", "Diffuse_Map").object("Texture", tex["CTH_Diff"]).end())
    e_tone = export("MaterialExpressionVectorParameter", "Tone", Props(b).name("ParameterName", "SkinTone").end())
    master = export("Material", "CTH_MASTER_MAT", Props(b).array("Expressions", 2, struct.pack("<2i", e_diff, e_tone)).end())

    def tex_params(*pairs):
        return b"".join(Props(b).name("ParameterName", n).object("ParameterValue", tex[t]).end() for n, t in pairs)

    def vec_param(name, rgba):
        return Props(b).name("ParameterName", name).struct("ParameterValue", "LinearColor", struct.pack("<4f", *rgba)).end()

    mic = export("MaterialInstanceConstant", "CTH_MAT_1a", Props(b).object("Parent", master)
                 .array("TextureParameterValues", 1, tex_params(("Diffuse_Map", "CTH_Diff"))).end())
    override = export("MaterialInstanceConstant", "MaterialInstanceConstant_1", Props(b).object("Parent", mic)
                      .array("TextureParameterValues", 2, tex_params(("HAIR_Diff", "HAIR_Long_Diff"), ("HED_Diff", "HED_Face_Diff")))
                      .array("VectorParameterValues", 2, vec_param("SkinTone", (0.5, 0.25, 0.1, 1.0)) + vec_param("HED_Hair_Colour_Vector", (0.1, 0.1, 0.1, 1.0)))
                      .end())
    dirty = export("MaterialInstanceConstant", "MaterialInstanceConstant_2", Props(b).object("Parent", mic)
                   .array("TextureParameterValues", 2, tex_params(("HAIR_Diff", "HAIR_Long_Diff"), ("Diffuse_Map", "CTH_Dirty_Diff"))).end())
    return ME3Package("Appearance.pcc", raw_bytes=b.build()), master, override, dirty


def test_instance_parameters_the_master_lacks_are_ignored():
    pkg, master, override, dirty = _appearance_package()
    assert master_parameter_names(pkg, pkg.get_export(override)) == {"diffuse_map", "skintone"}
    assert master_parameter_names(pkg, pkg.get_export(master)) == {"diffuse_map", "skintone"}
    # The head set on a body's override neither replaces the uniform nor makes it a hair material
    m = parse_material(pkg, pkg.get_export(override))
    assert m.diffuse_tex.export.object_name == "CTH_Diff"
    assert "HAIR_Diff" not in m.all_textures and "HED_Diff" not in m.all_textures
    assert character_family(m) is None
    assert m.vectors["SkinTone"] == pytest.approx((0.5, 0.25, 0.1, 1.0)) and "HED_Hair_Colour_Vector" not in m.vectors
    # A parameter the master does have still overrides the parent's value
    assert parse_material(pkg, pkg.get_export(dirty)).diffuse_tex.export.object_name == "CTH_Dirty_Diff"


def test_mean_strand_highlight():
    import math
    assert mean_strand_highlight(0.0) == pytest.approx(1.0, rel=1e-3)  # exponent 0: always on (Judge1's Highlight2)
    assert mean_strand_highlight(2.0) == pytest.approx(2.0 / 3.0)  # mean of 1 - u^2 over u in [0, 1]
    for e in (50.0, 250.0, 750.0):
        assert mean_strand_highlight(e) == pytest.approx(math.sqrt(math.pi / (2.0 * e)), rel=0.02)
    assert mean_strand_highlight(750.0) < mean_strand_highlight(50.0) < 1.0


def test_opacity_mask_connected():
    scalp = _mat("HMM_HED_PRO_MASTER_SCALP_MAT")
    scalp.material_inputs = ["DiffuseColor", "SpecularColor", "SpecularPower", "Normal"]
    assert not opacity_mask_connected(scalp)  # Masked, but nothing is cut out
    leaves = _mat("Foliage_MM")
    leaves.material_inputs = ["DiffuseColor", "OpacityMask"]
    assert opacity_mask_connected(leaves)
    assert opacity_mask_connected(_mat("Unknown"))  # inputs not read: keep clipping


def test_falloff_spheres_are_glow_shells():
    # LAG_MM_FalloffSphere and its variants: the second game's Normandy is full of them
    for root in ("LAG_MM_FalloffSphere", "LAG_MM_FalloffSphere_1Sided", "LAG_MM_FalloffSphere_FadeFar"):
        assert volumetric_kind(_mat(root, vectors=("Color",))) == "shell", root


def test_computed_head_mask_does_not_clip():
    # The first game's alien heads: Masked, the mask wired to a computed value (no channel recorded)
    head = _mat("ASA_HED_MASTER_FACE_MAT_1a", ["ASA_HED_Diff"])
    head.blend_mode = "BLEND_Masked"
    head.material_inputs = ["DiffuseColor", "Normal", "OpacityMask"]
    assert not opacity_mask_connected(head)
    # A head master that reads its mask from a texture channel still clips
    head.input_channels = {"OpacityMask": "A"}
    assert opacity_mask_connected(head)
    # Other masters keep clipping by the diffuse alpha when the source is unknown
    leaf = _mat("Foliage_Masked_MM", ["Diffuse"])
    leaf.material_inputs = ["DiffuseColor", "OpacityMask"]
    assert opacity_mask_connected(leaf)
    assert not opacity_mask_connected(_mat_inputs("HMM_HED_PRO_MASTER_SCALP_MAT", ["DiffuseColor"]))


def _mat_inputs(root, inputs):
    m = _mat(root)
    m.material_inputs = list(inputs)
    return m


def test_bio_material_instance_is_an_instance():
    """BioMaterialInstanceConstant (the first two games) carries parameters like any instance."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Material", "BioMaterialInstanceConstant", "MaterialExpressionTextureSampleParameter2D", "Texture2D")}
    net = struct.pack("<i", 0)
    tex = b.add_export(cls["Texture2D"], "NOR10_Console_Diff", data=net + Props(b).end())
    default = b.add_export(cls["Texture2D"], "Default_Diff", data=net + Props(b).end())
    expr = b.add_export(cls["MaterialExpressionTextureSampleParameter2D"], "Diff",
                        data=net + Props(b).name("ParameterName", "Diffuse_Map").object("Texture", default).end())
    master = b.add_export(cls["Material"], "NOR10_Console_MM",
                          data=net + Props(b).array("Expressions", 1, struct.pack("<i", expr)).end())
    param = Props(b).name("ParameterName", "Diffuse_Map").object("ParameterValue", tex).end()
    inst = b.add_export(cls["BioMaterialInstanceConstant"], "BioMaterialInstanceConstant",
                        data=net + Props(b).object("Parent", master).array("TextureParameterValues", 1, param).end(),
                        number=13)
    pkg = ME3Package("BIOA_NOR10_01_LAY.pcc", raw_bytes=b.build(version=684, licensee=171))
    m = parse_material(pkg, pkg.get_export(inst))
    assert m.root_material == "NOR10_Console_MM"
    assert m.diffuse_tex.export.object_name == "NOR10_Console_Diff"


def test_generic_instances_are_named_after_parent_and_actor():
    """The first two games' BioMaterialInstanceConstants have no name of their own: they show as
    their Parent's name and the actor that owns them, also when the Parent is an import that
    can't be followed, and through a component in between."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Material", "MaterialInstanceConstant", "BioMaterialInstanceConstant", "BioPawn", "SkeletalMeshComponent")}
    net = struct.pack("<i", 0)
    master = b.add_export(cls["Material"], "ARM_MASTER_MAT", data=net + Props(b).end())
    named = b.add_export(cls["MaterialInstanceConstant"], "HMM_ARM_MEDa_MAT_1a", data=net + Props(b).object("Parent", master).end())
    pawn = b.add_export(cls["BioPawn"], "BioPawn", data=net + Props(b).end(), number=2)
    comp = b.add_export(cls["SkeletalMeshComponent"], "SkeletalMeshComponent", data=net + Props(b).end(), outer=pawn, number=8)
    on_pawn = b.add_export(cls["BioMaterialInstanceConstant"], "BioMaterialInstanceConstant",
                           data=net + Props(b).object("Parent", named).end(), outer=pawn, number=5)
    visor = b.add_import("Engine", "MaterialInstanceConstant", "HMM_VSR_HVYa_MAT_1a")
    on_comp = b.add_export(cls["BioMaterialInstanceConstant"], "BioMaterialInstanceConstant",
                           data=net + Props(b).object("Parent", visor).end(), outer=comp, number=6)
    orphan = b.add_export(cls["BioMaterialInstanceConstant"], "BioMaterialInstanceConstant", data=net + Props(b).end(), number=7)
    pkg = ME3Package("Pawns.pcc", raw_bytes=b.build(version=684, licensee=168))

    def show(uid):
        return material_display_name(pkg, pkg.get_export(uid))

    assert show(named) == "HMM_ARM_MEDa_MAT_1a"
    assert show(on_pawn) == "HMM_ARM_MEDa_MAT_1a.BioPawn_1"
    assert show(on_comp) == "HMM_VSR_HVYa_MAT_1a.BioPawn_1"
    assert show(orphan) == "BioMaterialInstanceConstant"
