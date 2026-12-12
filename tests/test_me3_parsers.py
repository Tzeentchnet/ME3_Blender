"""Standalone verification tests for the ME3 parsers against a real game install.

Set ME3_ROOT to the Mass Effect 3 folder (the one containing BIOGame); the tests are
skipped when it is unset.
"""

import math
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from me3_io.animation import list_anim_sets, parse_anim_set
from me3_io.asset_resolver import AssetResolver
from me3_io.level import parse_level
from me3_io.material import parse_material
from me3_io.morph_face import bone_offsets, bone_world_positions, find_morph_face, parse_morph_face, skinned_offsets
from me3_io.package import ME3Package
from me3_io.properties import parse_export_properties
from me3_io.sfar import SfarArchive
from me3_io.skeletal_mesh import parse_skeletal_mesh, resolve_skeletal_mesh_parents
from me3_io.static_mesh import parse_static_mesh
from me3_io.texture import parse_texture2d

ME3_ROOT = os.environ.get("ME3_ROOT", "")


def run_all() -> None:
    assert os.path.isdir(ME3_ROOT), f"ME3 install not found at {ME3_ROOT}"
    resolver = AssetResolver(ME3_ROOT)

    biop, subs = resolver.list_level_packages()
    print(f"[PASS] AssetResolver: {len(resolver.pcc_index)} PCCs, {len(resolver.tfc_index)} TFCs, {len(biop)} BioP, {len(subs)} BioA/D")
    assert len(biop) > 0 and len(subs) > 0

    # SFAR DLC archive check
    sfar_path = os.path.join(ME3_ROOT, "BIOGame", "DLC", "DLC_OnlinePassHidCE", "CookedPCConsole", "Default.sfar")
    sfar = SfarArchive(sfar_path)
    pccs = sfar.list_files(".pcc")
    assert len(pccs) > 0
    raw = sfar.read_file(pccs[0])
    assert raw is not None and len(raw) > 100
    dpkg = ME3Package(pccs[0], raw_bytes=raw)
    assert len(dpkg.exports) > 0
    print(f"[PASS] SFAR: {len(pccs)} PCCs, loaded {dpkg.name} ({len(dpkg.exports)} exports)")

    # Property parsing across BioA_Cat002_050Shuttle, BioP_CitHub, Asari_Adept_MP
    for pname in ("BioA_Cat002_050Shuttle", "BioP_CitHub", "Asari_Adept_MP"):
        pkg = resolver.get_package(pname)
        assert pkg is not None
        ok = 0
        for exp in pkg.exports:
            if exp.class_name in ("Package", "Class", "Function", "State", "Const", "Enum", "Struct"):
                continue
            parse_export_properties(pkg, exp)
            ok += 1
        print(f"[PASS] Properties {pname}: {ok} exports parsed with 0 errors")

    # Textures & Materials
    shuttle = resolver.get_package("BioA_Cat002_050Shuttle")
    tex_ok = 0
    for texp in shuttle.find_exports_by_class("Texture2D")[:10]:
        td = parse_texture2d(shuttle, texp, resolver=resolver, max_size=512, decode=True)
        assert td.rgba is not None and td.rgba.ndim == 3 and td.rgba.shape[2] == 4
        assert np.isfinite(td.rgba).all()
        tex_ok += 1
    print(f"[PASS] Texture2D + TFC: {tex_ok}/10 decoded cleanly")

    asari = resolver.get_package("Asari_Adept_MP")
    mics = asari.find_exports_by_class("MaterialInstanceConstant")
    assert len(mics) > 0
    md = parse_material(asari, mics[0], resolver=resolver)
    assert md.diffuse_tex is not None and md.normal_tex is not None
    print(f"[PASS] MaterialInstanceConstant: {md.name} -> diff={md.diffuse_tex.export.object_name}, norm={md.normal_tex.export.object_name}")

    # StaticMeshes
    sms = shuttle.find_exports_by_class("StaticMesh")
    for exp in sms:
        sm = parse_static_mesh(shuttle, exp)
        assert len(sm.positions) > 0 and np.isfinite(sm.positions).all()
        assert len(sm.indices) > 0 and sm.indices.max() < len(sm.positions)
    print(f"[PASS] StaticMesh: {len(sms)}/{len(sms)} parsed")

    # SkeletalMeshes
    sks = asari.find_exports_by_class("SkeletalMesh")
    for exp in sks:
        sk = parse_skeletal_mesh(asari, exp)
        assert len(sk.bones) > 0 and len(sk.positions) > 0
        assert sk.indices.max() < len(sk.positions)
        assert sk.bone_indices.max() < len(sk.bones)
    print(f"[PASS] SkeletalMesh: {len(sks)}/{len(sks)} parsed")

    # AnimSets & AnimSequences
    asets = asari.find_exports_by_class("AnimSet")
    seq_count = 0
    for exp in asets:
        aset = parse_anim_set(asari, exp, resolver=resolver)
        for seq in aset.sequences:
            seq_count += 1
            for tr in seq.tracks:
                for _f, q in tr.rot_keys:
                    n = math.sqrt(sum(c * c for c in q))
                    assert 0.95 <= n <= 1.05
    print(f"[PASS] AnimSet/AnimSequence: {len(asets)} sets, {seq_count} sequences decoded")

    # Listing reads the same headers without decoding, and `only` decodes just the named sequences
    infos = list_anim_sets(asari, resolver=resolver)
    assert sum(len(i.sequences) for i in infos) == seq_count
    first = infos[0]
    pick = {first.sequences[0].sequence_name}
    sub = parse_anim_set(asari, asari.get_export(first.uindex), resolver=resolver, only=pick)
    assert [s.sequence_name for s in sub.sequences] == list(pick) and sub.sequences[0].tracks
    assert sub.sequences[0].num_frames == first.sequences[0].num_frames
    print(f"[PASS] list_anim_sets: {len(infos)} sets, {seq_count} sequence headers; filtered parse OK")

    # Levels
    biop_cat = resolver.get_package("BioP_Cat002")
    lvl_p = parse_level(biop_cat, resolver=resolver)
    assert len(lvl_p.streaming_levels) > 10
    lvl_a = parse_level(shuttle, resolver=resolver)
    assert len(lvl_a.static_instances) > 0 and len(lvl_a.lights) > 0
    print(f"[PASS] Level: BioP_Cat002 streaming={len(lvl_p.streaming_levels)}, BioA_Cat002_050Shuttle static={len(lvl_a.static_instances)} lights={len(lvl_a.lights)}")

    # Lights placed from a template inherit its settings; unset keys use Engine class defaults
    light_keys = {(li.light_type, round(li.radius, 1), li.falloff_exponent) for li in lvl_a.lights}
    assert ("POINT", 425.7, 6.0) in light_keys, light_keys  # BioA_Cat002_050Shuttle.PointLightComponent0
    assert ("SPOT", 240.0, 4.0) in light_keys, light_keys  # BioA_Cat002_050Shuttle.SpotLightComponent0
    assert all(0.0 <= c <= 1.0 for li in lvl_a.lights for c in li.color)
    assert any(li.brightness == 0.0 for li in lvl_a.lights), "Brightness 0.0 must not fall back to 1.0"
    print("[PASS] Light archetype inheritance and class defaults")

    # Regression checks: outward Blender winding (Y-flipped without index swap)
    def _mean_bl_normal_dot(positions: np.ndarray, normals: np.ndarray, indices: np.ndarray) -> float:
        tris = indices.reshape(-1, 3)
        pos_bl = positions * np.array([0.01, -0.01, 0.01], dtype=np.float32)
        norms_bl = normals * np.array([1.0, -1.0, 1.0], dtype=np.float32)
        fn = np.cross(pos_bl[tris[:, 1]] - pos_bl[tris[:, 0]], pos_bl[tris[:, 2]] - pos_bl[tris[:, 0]])
        fl = np.linalg.norm(fn, axis=1, keepdims=True)
        valid = fl[:, 0] > 1e-9
        fn = fn[valid] / fl[valid]
        vn = (norms_bl[tris[valid, 0]] + norms_bl[tris[valid, 1]] + norms_bl[tris[valid, 2]]) / 3.0
        return float(np.mean(np.sum(fn * vn, axis=1)))

    asari_mdl = next(e for e in sks if e.object_name == "MP_ADP_ASA_MDL")
    sk_asari = parse_skeletal_mesh(asari, asari_mdl)
    dot_asari = _mean_bl_normal_dot(sk_asari.positions, sk_asari.normals, sk_asari.indices)
    assert dot_asari > 0.8, f"Expected outward winding on MP_ADP_ASA_MDL, got {dot_asari}"
    sm_shuttle = parse_static_mesh(shuttle, sms[0])
    dot_shuttle = _mean_bl_normal_dot(sm_shuttle.positions, sm_shuttle.normals, sm_shuttle.indices)
    assert dot_shuttle > 0.8, f"Expected outward winding on {sms[0].object_name}, got {dot_shuttle}"
    print(f"[PASS] Winding alignment: Asari={dot_asari:.3f}, ShuttleSM={dot_shuttle:.3f}")

    # Regression checks: BioA_MPNov_100Exterior Scale3D composition, negative det mirroring, and OverrideVertexColors
    nov_ext = resolver.get_package("BioA_MPNov_100Exterior")
    lvl_nov_ext = parse_level(nov_ext, resolver=resolver)
    non_unit_scale = 0
    neg_det = 0
    vcol_cnt = 0
    for inst in lvl_nov_ext.static_instances:
        m = inst.local_to_world
        m3 = np.array([[m[0], m[1], m[2]], [m[4], m[5], m[6]], [m[8], m[9], m[10]]], dtype=np.float32)
        scales = [float(np.linalg.norm(m3[k])) for k in range(3)]
        if any(abs(s - 1.0) > 1e-3 for s in scales):
            non_unit_scale += 1
        if float(np.linalg.det(m3)) < 0.0:
            neg_det += 1
        if inst.override_vertex_colors is not None:
            vcol_cnt += 1
    assert non_unit_scale > 500, f"Expected >500 non-unit-scale SMCA instances, got {non_unit_scale}"
    assert neg_det > 10, f"Expected >10 negative-det mirrored SMCA instances, got {neg_det}"
    assert vcol_cnt > 100, f"Expected >100 OverrideVertexColors instances, got {vcol_cnt}"
    print(f"[PASS] BioA_MPNov_100Exterior transforms: non_unit_scale={non_unit_scale}, neg_det={neg_det}, vcol={vcol_cnt}")

    # Regression checks: BioD_MPNov archetype-inherited props (SFXAmmoContainer / SFXGrenadeContainer)
    nov_d = resolver.get_package("BioD_MPNov")
    lvl_nov_d = parse_level(nov_d, resolver=resolver)
    ammo_insts = [i for i in lvl_nov_d.static_instances if "Ammo" in i.name or "Grenade" in i.name]
    assert len(ammo_insts) >= 19, f"Expected >=19 ammo/grenade instances via archetypes (14 ammo + 5 grenade), got {len(ammo_insts)}"
    print(f"[PASS] BioD_MPNov archetype props: {len(ammo_insts)} ammo/grenade instances")

    # Prefabs: a prefab's own actors are templates the game never spawns, and the level's copies
    # save only what differs from them. BioA_Nor_210CIC's Normandy hologram (two actors) is 0.035
    # scale on the template alone; BioD_Nor_500's armour station is hidden by its template's bHidden.
    cic = resolver.get_package("BioA_Nor_210CIC")
    lvl_cic = parse_level(cic, resolver=resolver)
    holo = [i for i in lvl_cic.skeletal_instances if i.mesh_export.object_name == "NR2_InGame_MDL"]
    assert sorted(i.name for i in holo) == ["SkeletalMeshActor_1880", "SkeletalMeshActor_1881"], [i.name for i in holo]
    for i in holo:
        sx = sum(v * v for v in i.local_to_world[0:3]) ** 0.5
        assert abs(sx - 0.035) < 1e-5 and abs(i.local_to_world[14] - 88.0) < 1e-3, (i.name, sx, i.local_to_world[12:15])
    assert not [i.name for i in lvl_cic.static_instances + lvl_cic.skeletal_instances if "Prefab_Arc" in i.name]
    nor500 = resolver.get_package("BioD_Nor_500")
    station = nor500.find_export_by_path("TheWorld.PersistentLevel.SkeletalMeshActor_2")
    assert station is not None
    assert not [i for i in parse_level(nor500, resolver=resolver).skeletal_instances if i.actor_uid == station.uindex]
    shown = [i for i in parse_level(nor500, resolver=resolver, include_hidden=True).skeletal_instances if i.actor_uid == station.uindex]
    assert shown and all(i.hidden for i in shown)
    print("[PASS] Prefab copies: templates left out, hologram at 0.035 scale, armour station hidden by its template")

    # Regression checks: Material FMaterialResource, StaticSwitchParameters, and slot classification
    nov_bg = resolver.get_package("BioA_MPNov_000_BG")
    for mname in ("Floor_Grate_01", "CerFighterA_Mat"):
        mexp = next(e for e in nov_bg.find_exports_by_class("Material") if e.object_name == mname)
        mdata = parse_material(nov_bg, mexp, resolver=resolver)
        assert mdata.diffuse_tex is not None, f"Expected diffuse_tex on {mname}"

    nov_wh = resolver.get_package("BioA_MPNov_White")
    fglass = next(e for e in nov_wh.find_exports_by_class("Material") if e.object_name == "Frosted_Glass")
    mdata_fg = parse_material(nov_wh, fglass, resolver=resolver)
    assert len(mdata_fg.referenced_textures) >= 2, f"Expected >=2 FMaterialResource textures on Frosted_Glass"

    ladders = next(e for e in nov_ext.find_exports_by_class("MaterialInstanceConstant") if e.object_name == "Ladders_INST")
    md_lad = parse_material(nov_ext, ladders, resolver=resolver)
    assert md_lad.static_switches.get("Emis_Switch") is False
    assert md_lad.static_switches.get("Diff_Tint_Switch") is True

    wall_cov = next(e for e in nov_ext.find_exports_by_class("MaterialInstanceConstant") if e.object_name == "Wall_Cover01_MatInst")
    md_wc = parse_material(nov_ext, wall_cov, resolver=resolver)
    assert md_wc.emissive_tex is None, f"MSK3 must not be classified as emissive: {md_wc.emissive_tex}"

    ammo_mat = next(e for e in nov_d.find_exports_by_class("MaterialInstanceConstant") if e.object_name == "AmmoBox01_MAT")
    md_am = parse_material(nov_d, ammo_mat, resolver=resolver)
    assert md_am.emissive_tex is None, f"MSK3 must not be classified as emissive: {md_am.emissive_tex}"

    icy_trim = next(e for e in nov_ext.find_exports_by_class("MaterialInstanceConstant") if e.object_name == "Icy_Exterior_Trim_03_INST")
    md_icy = parse_material(nov_ext, icy_trim, resolver=resolver)
    assert md_icy.diffuse_tex is not None and md_icy.diffuse_tex.export.object_name == "Exterior_Trim_01_Diff", (
        f"Expected Surface_Diff Exterior_Trim_01_Diff, got {md_icy.diffuse_tex}"
    )

    asari_mat = next(e for e in asari.find_exports_by_class("MaterialInstanceConstant") if e.object_name == "MP_ADP_ASA_MAT_1a")
    md_asari = parse_material(asari, asari_mat, resolver=resolver)
    assert md_asari.root_material == "MultiPlayer_MASTER_MAT"
    assert "Tint_Map" in md_asari.all_textures
    assert all(k in md_asari.vectors for k in ("SkinTone", "Tint_Color01", "Tint_Color02"))
    print("[PASS] Material regressions: FMaterialResource, StaticSwitches, Placeable_MM, VertexBlend_Surface2Ice_MM, MultiPlayer_MASTER_MAT")

    # Regression checks: ParentAnimComponent skeletal mesh parent resolution
    garrus_pkg = resolver.get_package("BioH_Garrus_00")
    garrus_sk = {e.object_name: e.uindex for e in garrus_pkg.find_exports_by_class("SkeletalMesh")}
    garrus_parents = resolve_skeletal_mesh_parents(garrus_pkg, resolver=resolver)
    assert garrus_parents.get(garrus_sk["TUR_HED_PROGarrus_MDL"]) == garrus_sk["TUR_ARM_GARa_MDL"]
    assert garrus_parents.get(garrus_sk["TUR_ARM_HGRa_MDL"]) == garrus_sk["TUR_ARM_GARa_MDL"]

    kaidan_pkg = resolver.get_package("BioH_Kaidan_00")
    kaidan_sk = {e.object_name: e.uindex for e in kaidan_pkg.find_exports_by_class("SkeletalMesh")}
    kaidan_parents = resolve_skeletal_mesh_parents(kaidan_pkg, resolver=resolver)
    assert kaidan_parents.get(kaidan_sk["HMM_HGRa_KAI_MDL"]) == kaidan_sk["HMM_ARM_KAIa_MDL"]
    assert kaidan_parents.get(kaidan_sk["HMM_HED_PROKaiden_MDL"]) == kaidan_sk["HMM_ARM_KAIa_MDL"]

    edi_pkg = resolver.get_package("BioH_EDI_00")
    edi_sk = {e.object_name: e.uindex for e in edi_pkg.find_exports_by_class("SkeletalMesh")}
    edi_parents = resolve_skeletal_mesh_parents(edi_pkg, resolver=resolver)
    assert edi_parents.get(edi_sk["HMF_HED_PROEdi_MDL"]) == edi_sk["HMF_ARM_EDIa_MDL"]
    assert edi_sk["CBT_DRN_NKDa_MDL"] not in edi_parents

    nor_garrus_pkg = resolver.get_package("BioD_Nor_134RomGarrus")
    lvl_garrus = parse_level(nor_garrus_pkg, resolver=resolver)
    garrus_body_inst = next(s for s in lvl_garrus.skeletal_instances if s.mesh_export.object_name == "TUR_ARM_CTHc_MDL")
    garrus_head_inst = next(s for s in lvl_garrus.skeletal_instances if s.mesh_export.object_name == "TUR_HED_PROGarrus_MDL")
    assert garrus_body_inst.component_uid > 0
    assert garrus_head_inst.parent_component_uid == garrus_body_inst.component_uid
    print("[PASS] Character attachment links: Garrus, Kaidan, EDI, BioD_Nor_134RomGarrus")

    # Morph heads. The character creator's base faces are the base heads unchanged
    for name, head in (("Player_Base_Male", "HMM_HED_PROCustom_MDL"), ("Player_Base_Female", "HMF_HED_PROCustom_MDL")):
        ref = find_morph_face(resolver, "BIOG_MORPH_FACE", name)
        face = parse_morph_face(*ref, resolver)
        assert face.base_head[1].object_name == head and len(face.lod_vertices) == 3
        sk = parse_skeletal_mesh(*face.base_head)
        assert np.array_equal(face.vertices_for(len(sk.positions)), sk.positions)
        assert len(face.bone_positions) == 33 and not np.any(bone_offsets(sk.bones, face.bone_positions))
    # NPC stunt actors name theirs as MorphHead (on the archetype): the head component holds the base head
    inv_pkg = resolver.get_package("BioD_ProEar_140Invasion")
    lvl_inv = parse_level(inv_pkg, resolver=resolver, include_hidden=True, ignore_characters=False)
    morphed = {s.morph_head[1].object_name: s.mesh_export.object_name for s in lvl_inv.skeletal_instances if s.morph_head is not None}
    assert morphed == {"proear_Council01_F": "HMM_HED_PROAverage_MDL", "proear_Council02_F": "HMM_HED_PROAverage_MDL",
                       "proear_Council03_F": "HMF_HED_PROBase_MDL", "ProEar_FemaleMedic_F": "HMF_HED_PROBase_MDL"}, morphed
    medic = parse_morph_face(inv_pkg, inv_pkg.find_export_by_path("bioChar_ProEar.Faces.ProEar_FemaleMedic_F"), resolver)
    sk = parse_skeletal_mesh(*medic.base_head)
    names = [b.name for b in sk.bones]
    # The bone chain puts each eye bone at its eyeball's centre (checks the rotation convention)
    world = bone_world_positions(sk.bones)
    for eye in ("Eye_Left", "Eye_Right"):
        i = names.index(eye)
        rigid = (sk.bone_indices[:, 0] == i) & (sk.bone_weights[:, 0] > 0.99)
        assert np.linalg.norm(sk.positions[rigid].mean(0) - world[i]) < 0.1
    # The face bones move (lips, lids, eyes, by up to ~0.7 cm) on top of the morphed positions
    moved = skinned_offsets(sk.bone_indices, sk.bone_weights, bone_offsets(sk.bones, medic.bone_positions))
    assert 0.3 < np.linalg.norm(moved, axis=1).max() < 2.0
    print(f"[PASS] Morph heads: creator base faces, {len(morphed)} NPC MorphHeads on their base heads, face bones on top")


if __name__ == "__main__":
    if not ME3_ROOT or not os.path.isdir(ME3_ROOT):
        print("[SKIP] Set ME3_ROOT to a Mass Effect 3 install (the folder containing BIOGame) to run these tests.")
    else:
        run_all()
