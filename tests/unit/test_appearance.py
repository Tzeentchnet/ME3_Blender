"""The first game's appearances: a pawn type's body, head and hair (me3_io.appearance)."""

import struct

import pytest

from me3_io.appearance import (
    BODY_OFFSET,
    appearance_instances,
    body_names,
    find_squad_type,
    is_pawn_type,
    pawn_appearance,
    squad_type_candidates,
)
from me3_io.package import ME3Package
from synth import PccBuilder, Props

NET = struct.pack("<i", 0)


def test_body_names():
    mesh, mats = body_names("HMF_ARM", "CTH", 7, 4, "biog_hmf_arm_cth_r", "biog_hmf_arm_cth_r", 1)
    assert mesh == "biog_hmf_arm_cth_r.CTHh.HMF_ARM_CTHh_MDL"
    assert mats == ["biog_hmf_arm_cth_r.CTHh.HMF_ARM_CTHh_MAT_5a"]
    _, mats = body_names("QRN_FAC_ARM", "LGT", 0, 0, "P", "P", 2)
    assert mats == ["P.LGTa.QRN_FAC_ARM_LGTa_MAT_1a", "P.LGTa.QRN_FAC_ARM_LGTa_MAT_1b"]


def test_squad_type_candidates():
    assert squad_type_candidates("hench_turian") == [("BIOG_turian_Hench_C", "hench_turian")]
    # A place after the name: the Normandy's conversations and cutscenes
    assert squad_type_candidates("Hench_Asari_Storage") == [
        ("BIOG_asari_storage_Hench_C", "hench_asari_storage"),
        ("BIOG_asari_Hench_C", "hench_asari"),
    ]
    assert squad_type_candidates("hench_") == [] and squad_type_candidates("nor10_jenkins") == []
    assert is_pawn_type("BioPawnChallengeScaledType") and is_pawn_type("BioPawnType")
    assert not is_pawn_type("BioPawn") and not is_pawn_type("BioPawnBehavior")


class _Resolver:
    """Every object in one package: paths as the export paths, imports unused."""

    def __init__(self, pkg):
        self.pkg = pkg

    def resolve_object(self, pkg, uid):
        return (pkg, pkg.get_export(uid)) if uid > 0 else None

    def resolve_path(self, path, class_name):
        exp = self.pkg.find_export_by_path(path)
        return (self.pkg, exp) if exp is not None else None

    def get_package(self, name):
        return self.pkg if name.lower() == "biog_asari_hench_c" else None


def _squad_package(armor_type="ARMOR_TYPE_CLOTHING", variant=1):
    """hench_asari: clothing model 1 (CTHb), material config 2, one material per config; a head
    appearance whose model is the morph's base head, with its own material config; a hair
    appearance with materials only (the mesh is the morph's)."""
    b = PccBuilder()
    cls = {n: b.add_import("Core", "Class", n) for n in (
        "Package", "SkeletalMesh", "MaterialInstanceConstant", "BioPawnChallengeScaledType", "Bio_Appr_Character",
        "Bio_Appr_Character_Body", "Bio_Appr_Character_Head", "Bio_Appr_Character_Hair",
        "Bio_Appr_Character_Settings", "Bio_Appr_Character_Body_Settings", "BioMorphFace")}
    ids = {}

    def export(c, name, data=b"", outer=0):
        # The settings objects are components: a TemplateOwnerClass int before the NetIndex
        head = struct.pack("<i", 0) if c.endswith("_Settings") else b""
        return b.add_export(cls[c], name, data=head + NET + (data or Props(b).end()), outer=outer)

    # The body package's models and materials, named as the game names them
    body_pkg = export("Package", "biog_hmf_arm_cth_r")
    for model in ("CTHa", "CTHb"):
        grp = export("Package", model, outer=body_pkg)
        ids[model] = export("SkeletalMesh", f"HMF_ARM_{model}_MDL", outer=grp)
        for c in (1, 2, 3):
            ids[f"{model}{c}"] = export("MaterialInstanceConstant", f"HMF_ARM_{model}_MAT_{c}a", outer=grp)
    head = export("SkeletalMesh", "ASA_HED_PROBASE_MDL")
    hair = export("SkeletalMesh", "ASA_HIR_MDL")
    head_mat = export("MaterialInstanceConstant", "ASA_HED_PROLiara_Mat_1a")
    hair_mat = export("MaterialInstanceConstant", "ASA_HIR_Mat_1a")
    ids.update(head=head, hair=hair, head_mat=head_mat, hair_mat=hair_mat)

    def variation(n):
        return Props(b).int("NumVariations", n).int("MaterialsPerVariation", 1).end()

    def armor(kind, pkg_name, models):
        payload = b"".join(variation(n) for n in models)
        return (Props(b).array("Variations", len(models), payload).name("m_meshPackageName", pkg_name)
                .name("m_materialPackageName", pkg_name).enum("ArmorType", "EBioArmorType", kind).end())

    armors = armor("ARMOR_TYPE_NONE", "None", []) + armor("ARMOR_TYPE_CLOTHING", "biog_hmf_arm_cth_r", [2, 3])
    body = export("Bio_Appr_Character_Body", "PTY_Asari_Body_Appr",
                  Props(b).array("Armor", 2, armors).str("AppearancePrefix", "HMF_ARM").end())
    hair_appr = export("Bio_Appr_Character_Hair", "PTY_Asari_Hair_Appr",
                       Props(b).array("m_aMaterials", 1, struct.pack("<i", hair_mat)).end())
    config = Props(b).array("m_aMaterials", 1, struct.pack("<i", head_mat)).end()
    head_appr = export("Bio_Appr_Character_Head", "PTY_Asari_Head_Appr", Props(b).object("m_oModelMesh", head)
                       .array("m_aMaterialConfig", 1, config).array("m_aHairAppearance", 1, struct.pack("<i", hair_appr)).end())
    appr = export("Bio_Appr_Character", "PTY_Asari_Character_Appr", Props(b).object("Body", body)
                  .array("Head", 1, struct.pack("<i", head_appr)).end())
    body_set = export("Bio_Appr_Character_Body_Settings", "Body_Settings", Props(b)
                      .enum("m_eArmorType", "EBioArmorType", armor_type).int("m_nModelVariant", variant)
                      .int("m_nMaterialConfig", 2).end())
    settings = export("Bio_Appr_Character_Settings", "Settings", Props(b).object("m_oBodySettings", body_set).end())
    face = export("BioMorphFace", "hench_asari_face", Props(b).object("m_oBaseHead", head).object("m_oHairMesh", hair).end())
    ids["face"] = face
    ids["type"] = export("BioPawnChallengeScaledType", "hench_asari", Props(b).object("m_oAppearance", appr)
                         .object("m_oAppearanceSettings", settings).object("m_oMorphFace", face).end())
    return ME3Package("BIOG_Asari_Hench_C.pcc", raw_bytes=b.build()), ids


def test_pawn_appearance_body_head_and_hair():
    pkg, ids = _squad_package()
    res = _Resolver(pkg)
    hit = find_squad_type(res, "hench_asari_storage")  # the place falls away
    assert hit is not None and hit[1].uindex == ids["type"]
    app = pawn_appearance(res, *hit)
    assert app.missing == [] and app.armor == "CTHb" and app.material_config == 2
    assert app.morph_face is not None and app.morph_face[1].uindex == ids["face"]
    body, head, hair = app.parts
    assert (body.role, body.mesh[1].uindex, [m[1].uindex for m in body.materials]) == ("body", ids["CTHb"], [ids["CTHb3"]])
    assert not body.morph
    # The morph's base head, with the head appearance's material config
    assert (head.mesh[1].uindex, [m[1].uindex for m in head.materials], head.morph) == (ids["head"], [ids["head_mat"]], True)
    # The morph's hair mesh, with the hair appearance's materials
    assert (hair.mesh[1].uindex, [m[1].uindex for m in hair.materials], hair.morph) == (ids["hair"], [ids["hair_mat"]], True)


def test_appearance_instances():
    pkg, ids = _squad_package()
    res = _Resolver(pkg)
    app = pawn_appearance(res, pkg, pkg.get_export(ids["type"]))
    body, head, hair = appearance_instances(app, ids["type"], "hench_asari")
    assert body.name == "hench_asari_Body" and body.parent_component_uid == 0 and body.actor_uid == ids["type"]
    assert body.component_local[12:15] == pytest.approx(BODY_OFFSET)  # 88 units down, as placed pawns' bodies
    assert body.morph_head is None and not body.morph_materials
    assert head.parent_component_uid == hair.parent_component_uid == body.component_uid
    assert head.component_local is None and head.morph_head[1].uindex == ids["face"] and head.morph_materials
    assert hair.morph_head is not None and hair.morph_materials


def test_missing_body_is_reported():
    pkg, ids = _squad_package()
    res = _Resolver(pkg)
    res.resolve_path = lambda path, cls: None  # no armour package installed
    app = pawn_appearance(res, pkg, pkg.get_export(ids["type"]))
    assert app.parts == [] and app.missing[0].endswith("HMF_ARM_CTHb_MDL")


def test_body_mesh_from_the_index():
    """A mesh no package in reach has is asked for from the asset index."""
    pkg, ids = _squad_package()
    res = _Resolver(pkg)
    res.resolve_path = lambda path, cls: None
    asked = []

    def find_mesh(path):
        asked.append(path)
        return pkg, pkg.get_export(ids["CTHb"])

    app = pawn_appearance(res, pkg, pkg.get_export(ids["type"]), find_mesh=find_mesh)
    assert asked == ["biog_hmf_arm_cth_r.CTHb.HMF_ARM_CTHb_MDL"]
    assert app.parts[0].mesh[1].uindex == ids["CTHb"]


def test_body_the_game_lacks_is_replaced_by_another_of_the_appearance():
    """Saren on Virmire is set to an armour type his appearance has no mesh for."""
    pkg, ids = _squad_package(armor_type="ARMOR_TYPE_NONE")
    app = pawn_appearance(_Resolver(pkg), pkg, pkg.get_export(ids["type"]))
    assert app.armor == "CTHa" and app.material_config == 0
    assert app.parts[0].mesh[1].uindex == ids["CTHa"]
    assert app.missing == ["None.NKDb.HMF_ARM_NKDb_MDL (HMF_ARM_CTHa_MDL is worn instead)"]


def test_model_variant_past_the_last_takes_the_first():
    pkg, ids = _squad_package(variant=6)  # the type has models a and b
    app = pawn_appearance(_Resolver(pkg), pkg, pkg.get_export(ids["type"]))
    assert app.armor == "CTHa" and app.parts[0].mesh[1].uindex == ids["CTHa"]
    assert app.missing == ["biog_hmf_arm_cth_r.CTHg.HMF_ARM_CTHg_MDL (HMF_ARM_CTHa_MDL is worn instead)"]
