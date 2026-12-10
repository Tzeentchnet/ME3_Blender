"""Morph heads: BioMorphFace objects, actors' MorphHead, a save's morph head, parameter overrides."""

import struct

import numpy as np
import pytest

from me3_io.material import parse_material
from me3_io.morph_face import (
    ParameterOverrides,
    actor_morph_head,
    bone_offsets,
    bone_world_positions,
    skinned_offsets,
    morph_face_from_save,
    parse_lod_vertices,
    parse_morph_face,
    read_save_morph_head,
)
from me3_io.package import ME3Package
from me3_io.properties import parse_export_properties
from me3_io.skeletal_mesh import RefBone
from synth import PccBuilder, Props, fstring, fstring_utf16

NET = struct.pack("<i", 0)


def _lod_blob(*lods) -> bytes:
    out = struct.pack("<i", len(lods))
    for v in lods:
        v = np.asarray(v, np.float32).reshape(-1, 3)
        out += struct.pack("<ii", 12, len(v)) + v.tobytes()
    return out


def test_lod_vertices():
    a = np.arange(12, dtype=np.float32).reshape(4, 3)
    lods = parse_lod_vertices(_lod_blob(a, a[:2]))
    assert [len(v) for v in lods] == [4, 2]
    np.testing.assert_array_equal(lods[0], a)
    assert parse_lod_vertices(b"") == []
    with pytest.raises(ValueError):
        parse_lod_vertices(struct.pack("<iii", 1, 16, 4) + bytes(64))  # not FVectors


def _chain():
    """root -> neck (turned 90 degrees about Z) -> eye, one unit along each local X."""
    s = np.sqrt(0.5)
    return [
        RefBone("Root", 0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
        RefBone("Neck", 0, (0.0, 0.0, 10.0), (0.0, 0.0, s, s)),
        RefBone("Eye", 1, (1.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
    ]


def test_bone_world_positions_follow_parent_rotation():
    # Neck's 90 degree turn about Z takes Eye's local +X to the mesh's +Y
    np.testing.assert_allclose(bone_world_positions(_chain()), [[0, 0, 0], [0, 0, 10], [0, 1, 10]], atol=1e-6)


def test_bone_offsets():
    bones = _chain()
    # Eye's local position moves by +X 2: in mesh space that is +Y 2 (through Neck's rotation)
    np.testing.assert_allclose(bone_offsets(bones, {"eye": (3.0, 0.0, 0.0)}), [[0, 0, 0], [0, 0, 0], [0, 2, 0]], atol=1e-6)
    # Moving Neck moves Eye with it; names are matched lower-case, others are left alone
    np.testing.assert_allclose(bone_offsets(bones, {"neck": (0.0, 0.0, 12.0), "jaw": (9.0, 9.0, 9.0)}),
                               [[0, 0, 0], [0, 0, 2], [0, 0, 2]], atol=1e-6)
    off = np.array([[0, 0, 0], [0, 0, 2], [0, 4, 0]], np.float32)
    idx = np.array([[2, 1, 0, 0], [1, 0, 0, 0]])
    w = np.array([[0.5, 0.5, 0, 0], [1, 0, 0, 0]], np.float32)
    np.testing.assert_allclose(skinned_offsets(idx, w, off), [[0, 2, 1], [0, 0, 2]], atol=1e-6)


def _face_package():
    """A head mesh, a hair mesh, a texture, a BioMorphFace with its BioMaterialOverride, an
    archetype naming it as MorphHead and an actor placed from that archetype."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "SkeletalMesh", "Texture2D", "BioMorphFace", "BioMaterialOverride", "SFXStuntActor")}
    head = b.add_export(cls["SkeletalMesh"], "HMM_HED_PROAverage_MDL", data=NET + Props(b).end())
    hair = b.add_export(cls["SkeletalMesh"], "HMM_HIR_PROShort_MDL", data=NET + Props(b).end())
    tex = b.add_export(cls["Texture2D"], "HMM_HED_Joker_Diff", data=NET + Props(b).end())
    face_uid = len(b.exports) + 2  # the override is added first, inside the face
    tex_item = Props(b).name("nName", "HED_Diff").object("m_pTexture", tex).end()
    col_item = Props(b).struct("cValue", "LinearColor", struct.pack("<4f", 0.9, 0.3, 0.1, 1.0)).name("nName", "SkinTone").end()
    sca_items = Props(b).name("nName", "HED_Norm_Blend").float("sValue", 0.5).end()
    over = b.add_export(cls["BioMaterialOverride"], "BioMaterialOverride_5", outer=face_uid, data=NET + Props(b)
                        .array("m_aTextureOverrides", 1, tex_item)
                        .array("m_aColorOverrides", 1, col_item)
                        .array("m_aScalarOverrides", 1, sca_items).end())
    bones = b"".join(
        Props(b).struct("vPos", "Vector", struct.pack("<3f", *pos)).name("nName", name).end()
        for name, pos in (("headBase", (1.0, 2.0, 3.0)), ("brow_Left", (7.0, -1.5, 2.0)))
    )
    verts = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32)
    face = b.add_export(cls["BioMorphFace"], "global_joker", data=NET + Props(b)
                        .array("m_aFinalSkeleton", 2, bones)
                        .object("m_oBaseHead", head).object("m_oHairMesh", hair)
                        .int("m_nInternalMorphFaceContentVersion", 20)
                        .object("m_oMaterialOverrides", over).end() + _lod_blob(verts, verts[:1]))
    assert face == face_uid
    arch = b.add_export(cls["SFXStuntActor"], "global_joker_Con", data=NET + Props(b).object("MorphHead", face).end())
    actor = b.add_export(cls["SFXStuntActor"], "SFXStuntActor", data=NET + Props(b).end(), archetype=arch)
    return ME3Package("BioD_Test.pcc", raw_bytes=b.build()), dict(head=head, hair=hair, tex=tex, face=face, actor=actor)


def test_parse_morph_face():
    pkg, ids = _face_package()
    f = parse_morph_face(pkg, pkg.get_export(ids["face"]))
    assert f.base_head[1].object_name == "HMM_HED_PROAverage_MDL"
    assert f.hair_mesh[1].object_name == "HMM_HIR_PROShort_MDL"
    assert [len(v) for v in f.lod_vertices] == [3, 1]
    assert f.vertices_for(3) is not None and f.vertices_for(4) is None
    assert f.bone_positions == {"headbase": (1.0, 2.0, 3.0), "brow_left": (7.0, -1.5, 2.0)}
    o = f.overrides
    assert o.label == "global_joker" and o.key.startswith("morph:")
    assert o.textures["HED_Diff"][1].object_name == "HMM_HED_Joker_Diff"
    assert o.vectors["SkinTone"] == pytest.approx((0.9, 0.3, 0.1, 1.0))
    assert o.scalars == {"HED_Norm_Blend": 0.5}


def test_actor_morph_head_from_archetype():
    pkg, ids = _face_package()
    actor = pkg.get_export(ids["actor"])
    props, _ = parse_export_properties(pkg, actor)
    ref = actor_morph_head(pkg, actor, props, None)
    assert ref is not None and ref[1].uindex == ids["face"]
    head = pkg.get_export(ids["head"])
    assert actor_morph_head(pkg, head, parse_export_properties(pkg, head)[0], None) is None


def test_overrides_win_over_the_instance_chain():
    """A morph's values replace the instance's for parameters the master declares; others are ignored."""
    b = PccBuilder()
    cls = {n: b.add_import("Engine", "Class", n) for n in (
        "Material", "MaterialInstanceConstant", "MaterialExpressionTextureSampleParameter2D",
        "MaterialExpressionVectorParameter", "MaterialExpressionScalarParameter", "Texture2D")}

    def export(c, name, props):
        return b.add_export(cls[c], name, data=NET + props)

    base_tex = export("Texture2D", "HMM_HED_PROBase_Face_Diff", Props(b).end())
    morph_tex = export("Texture2D", "HMM_HED_Joker_Diff", Props(b).end())
    e_diff = export("MaterialExpressionTextureSampleParameter2D", "Diff", Props(b).name("ParameterName", "HED_Diff").object("Texture", base_tex).end())
    e_tone = export("MaterialExpressionVectorParameter", "Tone", Props(b).name("ParameterName", "SkinTone").end())
    e_blend = export("MaterialExpressionScalarParameter", "Blend", Props(b).name("ParameterName", "HED_Norm_Blend").end())
    master = export("Material", "HMM_HED_PRO_MASTER_FACE_MAT", Props(b).array("Expressions", 3, struct.pack("<3i", e_diff, e_tone, e_blend)).end())
    tone = Props(b).name("ParameterName", "SkinTone").struct("ParameterValue", "LinearColor", struct.pack("<4f", 0.9, 0.3, 0.12, 0.0)).end()
    mic = export("MaterialInstanceConstant", "HMM_HED_PRO_Mat_1a", Props(b).object("Parent", master)
                 .array("TextureParameterValues", 1, Props(b).name("ParameterName", "HED_Diff").object("ParameterValue", base_tex).end())
                 .array("VectorParameterValues", 1, tone).end())
    pkg = ME3Package("Head.pcc", raw_bytes=b.build())
    over = ParameterOverrides(
        key="morph:test", label="test",
        textures={"HED_Diff": (pkg, pkg.get_export(morph_tex))},
        vectors={"SkinTone": (0.5, 0.2, 0.1, 1.0), "HED_Hair_Colour_Vector": (1.0, 0.0, 0.0, 1.0)},
        scalars={"HED_Norm_Blend": 0.75},
    )
    plain = parse_material(pkg, pkg.get_export(mic))
    assert plain.diffuse_tex.export.object_name == "HMM_HED_PROBase_Face_Diff"
    m = parse_material(pkg, pkg.get_export(mic), overrides=over)
    assert m.diffuse_tex.export.object_name == "HMM_HED_Joker_Diff"
    assert m.all_textures["HED_Diff"].export.object_name == "HMM_HED_Joker_Diff"
    assert m.vectors["SkinTone"] == pytest.approx((0.5, 0.2, 0.1, 1.0))
    assert m.scalars["HED_Norm_Blend"] == 0.75
    assert "HED_Hair_Colour_Vector" not in m.vectors  # the face master has no such parameter
    assert not ParameterOverrides(key="empty")


# ---------------------------------------------------------------------------
# Saves
# ---------------------------------------------------------------------------


def _save_morph_head(lod0: int, utf16_hair: bool = False) -> bytes:
    def vecs(n, seed):
        return struct.pack("<i", n) + (np.random.default_rng(seed).uniform(-20, 20, (n, 3)).astype(np.float32)).tobytes()

    hair = "BIOG_HMF_HIR_PRO.Hair_Short02.HMF_HIR_Sht02_MDL"
    out = fstring_utf16(hair) if utf16_hair else fstring(hair)
    out += struct.pack("<i", 1) + fstring("BIOG_HMF_HED_ACC.Glasses_MDL")
    out += struct.pack("<i", 2) + fstring("HEAD_Mouth_Width") + struct.pack("<f", 0.25) + fstring("HEAD_Nose_Height") + struct.pack("<f", -0.5)
    out += struct.pack("<i", 1) + fstring("brow_Left") + struct.pack("<3f", 7.0, -1.5, 2.0)
    out += vecs(lod0, 1) + vecs(lod0 // 2, 2) + vecs(lod0 // 6, 3) + struct.pack("<i", 0)
    out += struct.pack("<i", 1) + fstring("HED_Norm_Blend") + struct.pack("<f", 0.4)
    out += struct.pack("<i", 1) + fstring("SkinTone") + struct.pack("<4f", 0.7, 0.35, 0.2, 1.0)
    out += struct.pack("<i", 1) + fstring("HED_Diff") + fstring("BIOG_HMF_HED_PROMorph_R.Diffuse.HMF_HED_PROBase_Face_Diff")
    return out


@pytest.mark.parametrize("utf16", [False, True])
def test_save_morph_head_is_found_among_other_data(utf16):
    rng = np.random.default_rng(7)
    head = _save_morph_head(2390, utf16)
    # Junk ahead of it, including a decoy vertex-like run that doesn't parse as a morph head
    prefix = rng.integers(0, 256, 5000, dtype=np.uint8).tobytes() + struct.pack("<i", 300) + bytes(3600)
    prefix += fstring("Shepard") + struct.pack("<i", 1)  # ..., HasMorphHead = 1
    data = prefix + head + rng.integers(0, 256, 3000, dtype=np.uint8).tobytes()
    h = read_save_morph_head(data)
    assert h is not None and h.offset == len(prefix)
    assert h.hair_mesh == "BIOG_HMF_HIR_PRO.Hair_Short02.HMF_HIR_Sht02_MDL"
    assert h.accessory_meshes == ["BIOG_HMF_HED_ACC.Glasses_MDL"]
    assert h.morph_features == [("HEAD_Mouth_Width", 0.25), ("HEAD_Nose_Height", -0.5)]
    assert h.offset_bones == [("brow_Left", (7.0, -1.5, 2.0))]
    assert [len(v) for v in h.lod_vertices] == [2390, 1195, 398, 0]
    assert h.scalars == [("HED_Norm_Blend", pytest.approx(0.4))]
    assert h.vectors[0][0] == "SkinTone" and h.textures[0][0] == "HED_Diff"


def test_save_without_morph_head():
    rng = np.random.default_rng(3)
    data = rng.integers(0, 256, 20000, dtype=np.uint8).tobytes()
    assert read_save_morph_head(data) is None
    # HasMorphHead = 0: the struct isn't there
    assert read_save_morph_head(fstring("Shepard") + struct.pack("<i", 0) + bytes(64)) is None


class _FakeResolver:
    """resolve_path's view of an install: no packages."""

    class game:
        shared_packages = ()

    def get_package(self, name):
        return None


def test_morph_face_from_save_picks_the_head_by_vertex_count():
    head = read_save_morph_head(struct.pack("<i", 1) + _save_morph_head(2390))
    male, female = ("pkg", "HMM"), ("pkg", "HMF")
    kind, face = morph_face_from_save(head, _FakeResolver(), [("HMM", male, 2392), ("HMF", female, 2390)], "Save_0001.pcsav")
    assert kind == "HMF" and face.base_head == female
    assert face.bone_positions == {"brow_left": (7.0, -1.5, 2.0)}
    assert len(face.lod_vertices) == 3  # the empty LOD 3 is dropped
    assert face.overrides.vectors["SkinTone"] == pytest.approx((0.7, 0.35, 0.2, 1.0))
    assert face.overrides.label == "Save_0001" and face.hair_mesh is None  # nothing resolvable here
    kind, _ = morph_face_from_save(head, _FakeResolver(), [("HMM", male, 2392)], "x")
    assert kind is None
