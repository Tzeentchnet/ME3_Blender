"""Standalone checks of the parsers against a Mass Effect Legendary Edition install.

Set LE_ROOT to the Legendary Edition folder (the one containing Game/ME1, Game/ME2 and
Game/ME3); the tests are skipped when it is unset. Needs no Blender:

    python tests/test_legendary_parsers.py
"""

import math
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from me3_io import oodle
from me3_io.animation import parse_anim_set
from me3_io.asset_resolver import AssetResolver
from me3_io.decal import _clip_values, decal_geometry, parse_static_receivers
from me3_io.game import LE1, LE2, LE3, find_installs
from me3_io.level import parse_level, parse_streaming_levels, select_streaming_levels
from me3_io.material import parse_material
from me3_io.matinee import list_cutscenes, parse_cutscene
from me3_io.properties import parse_export_properties
from me3_io.skeletal_mesh import parse_skeletal_mesh
from me3_io.static_mesh import parse_static_mesh
from me3_io.texture import parse_texture2d

LE_ROOT = os.environ.get("LE_ROOT", "")

_SKIP_CLASSES = ("Package", "Class", "Function", "State", "Const", "Enum", "Struct", "ScriptStruct")

# Per game: a persistent level and the fewest sub-levels it must list, an art level with meshes,
# lights and light-maps, a character package with skeletal meshes and AnimSets, and a cutscene.
CASES = {
    "ME1": dict(profile=LE1, persistent="BIOA_NOR00", min_streaming=40, art="BIOA_NOR10_01_LAY",
                character="BIOG_HMM_ARM_MED_R", anims="BIOG_Asari_Hench_C", cutscene="BIOA_ICE20_03_CIN",
                design="BIOA_NOR10_01_DSG", flipbook=("BIOA_UNC13_02_DSG", "HMM_HED_PROVI_Eye_Mat_1a"),
                decals=("BIOA_WAR50_13_LAY", 20, 3)),
    "ME2": dict(profile=LE2, persistent="BioP_Nor", min_streaming=80, art="BioA_Nor_110",
                character="BioH_Garrus_00", anims="BioH_Garrus_00", cutscene="BioD_ProCer_100RezRoom",
                design="BioD_Nor_104Comm", decals=("BioA_N7Mmnt5", 4, 4)),
    "ME3": dict(profile=LE3, persistent="BioP_Cat002", min_streaming=40, art="BioA_Cat002_100Intro",
                character="BioH_Liara_00", anims="BioH_Liara_00", cutscene="BioD_ProEar_140Invasion",
                design="BioD_Cat002", decals=("BioA_CitHub_Persidium", 26, 26)),
}


def run_game(game: str, case: dict) -> None:
    resolver = AssetResolver(LE_ROOT, game=game)
    assert resolver.game is case["profile"], resolver.game
    persistent, subs = resolver.list_level_packages()
    assert len(persistent) > 30 and len(subs) > 1000, (len(persistent), len(subs))
    print(f"[PASS] {game} AssetResolver: {resolver.game.title}, {len(resolver.pcc_index)} PCCs, "
          f"{len(resolver.tfc_index)} TFCs, {len(persistent)} persistent levels, {len(subs)} sub-levels")

    # Oodle-compressed packages, their header layout and every export's tagged properties
    art = resolver.get_package(case["art"])
    assert art.game is case["profile"] and art.compression_flags == 0x400
    for pname in (case["art"], case["persistent"], case["character"]):
        pkg = resolver.get_package(pname)
        assert pkg is not None, pname
        ok = 0
        for exp in pkg.exports:
            if exp.class_name in _SKIP_CLASSES:
                continue
            parse_export_properties(pkg, exp)
            ok += 1
        print(f"[PASS] {game} Properties {pname}: {ok} exports parsed with 0 errors")

    # Streaming levels of the persistent level, named the game's way
    ppkg = resolver.get_package(case["persistent"])
    refs = select_streaming_levels(parse_streaming_levels(ppkg), ppkg.name, game=resolver.game)
    assert len(refs) >= case["min_streaming"], len(refs)
    assert all(not resolver.game.is_skipped_level(r.package_name) for r in refs)
    assert any(resolver.game.is_design_level(r.package_name) for r in refs)
    missing = [r.package_name for r in refs if r.package_name.lower() not in resolver.pcc_index]
    assert not missing, missing[:5]
    assert resolver.persistent_parent(case["art"]) == resolver.display_name(case["persistent"])
    print(f"[PASS] {game} Streaming levels: {case['persistent']} lists {len(refs)}, all in the install")

    # Textures: DXT, BC5 and BC7 with their mips in the package or a texture cache
    formats = {}
    decoded = 0
    for src in (art, resolver.get_package(case["character"])):
        for texp in src.find_exports_by_class("Texture2D")[:40]:
            td = parse_texture2d(src, texp, resolver=resolver, max_size=512, decode=True)
            if td.rgba is None:
                continue  # a 1x1 placeholder with no mip
            assert td.rgba.ndim == 3 and td.rgba.shape[2] == 4 and np.isfinite(td.rgba).all(), texp.object_name
            dds = parse_texture2d(src, texp, resolver=resolver, max_size=512, as_dds=True).dds
            assert dds is not None and dds[:4] == b"DDS ", texp.object_name
            formats[td.pixel_format] = formats.get(td.pixel_format, 0) + 1
            decoded += 1
    assert decoded >= 20 and ("PF_BC7" in formats or "PF_BC5" in formats), formats
    print(f"[PASS] {game} Texture2D: {decoded} decoded and wrapped as DDS, formats {formats}")

    # Meshes
    sms = art.find_exports_by_class("StaticMesh")
    assert sms
    for exp in sms:
        sm = parse_static_mesh(art, exp)
        assert len(sm.positions) > 0 and np.isfinite(sm.positions).all()
        assert len(sm.indices) > 0 and sm.indices.max() < len(sm.positions)
    print(f"[PASS] {game} StaticMesh: {len(sms)}/{len(sms)} parsed")

    chars = resolver.get_package(case["character"])
    sks = chars.find_exports_by_class("SkeletalMesh")
    parsed = 0
    for exp in sks:
        sk = parse_skeletal_mesh(chars, exp)
        if len(sk.positions) == 0:
            continue
        assert len(sk.bones) > 0 and sk.indices.max() < len(sk.positions) and sk.bone_indices.max() < len(sk.bones)
        for uid in sk.materials:
            res = resolver.resolve_object(chars, uid) if uid else None
            if res is not None and res[1] is not None:
                parse_material(res[0], res[1], resolver=resolver)
        parsed += 1
    assert parsed > 0
    print(f"[PASS] {game} SkeletalMesh + materials: {parsed}/{len(sks)} parsed")

    # A material that samples a TextureFlipBook (frame atlas): kept apart from the 2D textures
    if "flipbook" in case:
        fpkg = resolver.get_package(case["flipbook"][0])
        md = parse_material(fpkg, next(e for e in fpkg.exports if e.object_name == case["flipbook"][1]), resolver=resolver)
        assert md.flipbook_textures, md.root_material
        fb = next(iter(md.flipbook_textures.values()))
        assert fb.export.object_name not in {r.export.object_name for r in md.referenced_textures}
        td = parse_texture2d(fb.pkg, fb.export, resolver=resolver, max_size=512, decode=True)
        assert td.rgba is not None and td.rgba.shape[:2] == (512, 512), fb.export.object_name
        print(f"[PASS] {game} TextureFlipBook {fb.export.object_name} on {md.root_material}: decoded")

    # Animations: every key a unit quaternion (the second game has 16 extra bytes before its keys)
    apkg = resolver.get_package(case["anims"])
    asets = apkg.find_exports_by_class("AnimSet")
    assert asets
    seqs = keys = 0
    for exp in asets[:6]:
        aset = parse_anim_set(apkg, exp, resolver=resolver)
        for seq in aset.sequences:
            seqs += 1
            for tr in seq.tracks:
                for _f, q in tr.rot_keys:
                    keys += 1
                    assert 0.95 <= math.sqrt(sum(c * c for c in q)) <= 1.05, (exp.object_name, seq.sequence_name)
    assert seqs > 0 and keys > 100, (seqs, keys)
    print(f"[PASS] {game} AnimSet/AnimSequence: {seqs} sequences, {keys} rotation keys decoded")

    # Level actors, lights and light-maps
    with resolver.collect_issues() as issues:
        lvl = parse_level(art, resolver=resolver)
        lvl_d = parse_level(resolver.get_package(case["design"]), resolver=resolver)
    # The first game keeps a deck's lights in its design level, the others in the art level
    lights = len(lvl.lights) + len(lvl_d.lights)
    assert len(lvl.static_instances) > 10 and lights > 0, (len(lvl.static_instances), lights)
    assert not issues, issues.summary()
    lm = sum(1 for i in lvl.static_instances if i.light_map is not None)
    assert lm > 0, "no light-mapped mesh"
    print(f"[PASS] {game} Level {case['art']}: {len(lvl.static_instances)} static ({lm} light-mapped), "
          f"{len(lvl.lights)} lights; {case['design']}: {len(lvl_d.static_instances)} static, "
          f"{len(lvl_d.skeletal_instances)} skeletal, {len(lvl_d.lights)} lights, "
          f"{lvl_d.skipped_characters} characters skipped")

    # Decals: every DecalActor's cooked receivers parse to the end of the export; with the map's
    # packages as hints each finds its mesh, and the geometry stays in the shader's clip region
    dname, n_decals, n_shown = case["decals"]
    dpkg = resolver.get_package(dname)
    parent = resolver.persistent_parent(dname)
    hints = [parent] + [r.package_name for r in parse_streaming_levels(resolver.get_package(parent))]
    receivers = 0
    for exp in dpkg.exports:
        outer = dpkg.get_export(exp.outer_index)
        if exp.class_name == "DecalComponent" and outer is not None and outer.class_name == "DecalActor":
            _props, r = parse_export_properties(dpkg, exp)
            receivers += len(parse_static_receivers(r, dpkg.game))
            assert r.remaining() == 0, exp.object_name
    with resolver.hint_scope(hints):
        decals = parse_level(dpkg, resolver=resolver).decals
    shown = 0
    for d in decals:
        assert d.material is not None and d.missing_receivers == 0, d.name
        geos = [decal_geometry(d.projection, ref.data, ref.local_to_world, bias=0.0) for ref in d.receivers]
        for g in geos:
            if g is not None:
                assert _clip_values(d.projection, g.positions.astype(np.float64)).min() > -0.01, d.name
        shown += any(g is not None for g in geos)
    assert len(decals) == n_decals and shown == n_shown, (len(decals), shown)
    print(f"[PASS] {game} Decals {dname}: {len(decals)} DecalActors, {receivers} receivers, {shown} drawn")

    # Matinee cutscenes
    cpkg = resolver.get_package(case["cutscene"])
    infos = [i for i in list_cutscenes(cpkg) if i.cameras]
    assert infos
    cs = parse_cutscene(cpkg, infos[0].interp_uindex)
    assert cs.cuts and cs.length > 1.0
    print(f"[PASS] {game} Cutscene {cs.name}: {cs.length:.1f} s, {len(cs.cuts)} cuts, {len(cs.groups)} groups")


def run_all() -> None:
    found = find_installs(LE_ROOT)
    assert [i.profile for i in found] == [LE1, LE2, LE3], f"No Legendary Edition games under {LE_ROOT}"
    assert all(os.path.isfile(i.oodle_path) for i in found), "oo2core_8_win64.dll missing from a game's Binaries/Win64"
    for game, case in CASES.items():
        run_game(game, case)
    assert oodle.loaded_from(), "no Oodle library was loaded"
    print(f"[PASS] Oodle library: {oodle.loaded_from()}")


if __name__ == "__main__":
    if not LE_ROOT or not os.path.isdir(LE_ROOT):
        print("[SKIP] Set LE_ROOT to a Mass Effect Legendary Edition install (the folder containing Game) to run these tests.")
    else:
        run_all()
