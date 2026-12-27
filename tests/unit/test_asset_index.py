"""The asset index: tables-only package reads, category rules, merging copies, the cache."""

import os

import pytest

from me3_io import asset_index as ai
from me3_io.game import LE1, ME3
from me3_io.package import ME3Package
from synth import PccBuilder

FORCED = 1  # EF_ForcedExport: a cooked copy's source package


def _package(compressed: bool = True, big: bool = False, extra: int = 0) -> bytes:
    """A level package with cooked copies (under forced-export source packages) of a weapon, a
    crate, a character part and an AnimSet, a cutscene's own AnimSet, its own architecture mesh,
    a cutscene, a conversation start and a streaming level."""
    b = PccBuilder()
    c_pkg = b.add_import("Core", "Class", "Package")
    c_sm = b.add_import("Engine", "Class", "StaticMesh")
    c_sk = b.add_import("Engine", "Class", "SkeletalMesh")
    c_as = b.add_import("Engine", "Class", "AnimSet")

    def source(name: str) -> int:
        return b.add_export(c_pkg, name, export_flags=FORCED)

    grp = b.add_export(c_pkg, "ASLi", outer=source("BIOG_WPN_ASL_R"))
    b.add_export(c_sk, "WPN_ASLi_MDL", data=b"\0" * 4, outer=grp)
    b.add_export(c_sm, "Crate02_M", data=(b"\x5a" * 300_000) if big else b"\0" * 4, outer=source("BioApl_Cra_Crate02_M"))
    hvy = b.add_export(c_pkg, "HVYa", outer=source("BIOG_HMM_ARM_HVY_R"))
    b.add_export(c_sk, "HMM_ARM_HVYa_MDL", data=b"\0" * 4, outer=hvy)
    b.add_export(c_as, "HMF_Shep", data=b"\0" * 4, outer=source("norrom_liara_part01_A"))
    b.add_export(c_as, "HMF_CB_PistolCover", data=b"\0" * 4, outer=source("BIOG_HMF_CB_A"))
    b.add_export(c_sm, "Wall_8x8", data=b"\0" * 4)  # made in this package: its own art
    for cls in ("InterpData", "InterpGroupDirector", "SFXSeqAct_StartConversation", "LevelStreamingKismet"):
        b.add_export(b.add_import("Engine", "Class", cls), cls, data=b"\0" * 4)
    for i in range(extra):
        b.add_export(c_sm, f"Filler{i}", data=b"\0" * 4)
    return b.build(compressed=compressed)


# ---------------------------------------------------------------------------
# Tables-only reads
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("compressed,big", [(False, False), (True, False), (True, True)])
def test_tables_only_matches_full_read(tmp_path, compressed, big):
    raw = _package(compressed, big, extra=3000 if big else 0)
    path = tmp_path / "BioA_Test.pcc"
    path.write_bytes(raw)
    full = ME3Package(str(path))
    tab = ME3Package(str(path), tables_only=True)
    raw_tab = ME3Package("BioA_Test.pcc", raw_bytes=raw, tables_only=True)
    for t in (tab, raw_tab):
        assert t.names == full.names
        assert [(e.object_name, e.class_name, e.outer_index, e.serial_offset) for e in t.exports] == [
            (e.object_name, e.class_name, e.outer_index, e.serial_offset) for e in full.exports
        ]
        assert [i.object_name for i in t.imports] == [i.object_name for i in full.imports]
        assert t.get_full_object_path(3) == full.get_full_object_path(3)
        with pytest.raises(ValueError):
            t.get_export_bytes(t.exports[2])


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cls,source,name,want",
    [
        ("SkeletalMesh", "BIOG_HMM_ARM_HVY_R", "HMM_ARM_HVYa_MDL", ("PART", "Human Male")),
        ("SkeletalMesh", "BIOG_ASA_HED_PROLiara_R", "ASA_HED_PROBASE_MDL", ("PART", "Asari")),
        ("SkeletalMesh", "Review", "HMF_ARM_CTHa_MDL_Old", ("PART", "Human Female")),
        ("SkeletalMesh", "biog_rpr_hsk_nkd_r", "RPR_HSK_NKDa_MDL", ("PART", "Reaper Forces")),
        ("SkeletalMesh", "BioChar_Crowds_Omega", "CRD_Talking_DISP", ("PART", "Crowds")),
        ("SkeletalMesh", "BIOG_WPN_ASL_R", "WPN_ASLi_MDL", ("WEAPON", "Assault Rifles")),
        ("SkeletalMesh", "BIOG_WPN_BLS_R", "WPN_BLSa_MDL", ("WEAPON", "Shotguns")),
        ("StaticMesh", "BIOG_WPN_PST_R", "WPN_PST_BARa_MDL", ("WEAPON", "Weapon Mods")),
        ("SkeletalMesh", "BioApl_Veh_TurFighterB", "TurFighterB_MDL", ("VEHICLE", "Fighters")),
        ("StaticMesh", "BioApl_Veh_HoverCar01", "HoverCar01", ("VEHICLE", "Cars & Skycars")),
        ("StaticMesh", "BioApl_Veh_Kro001Elevator", "Elevator", ("VEHICLE", "Other Vehicles")),
        ("SkeletalMesh", "bioapl_veh_makoa", "MakoA_Low", ("VEHICLE", "Ground Vehicles")),
        ("StaticMesh", "bioapl_veh_sovereign_lod02", "SovereignA_Body_LOD02", ("VEHICLE", "Starships")),
        ("SkeletalMesh", "BioApl_Veh_NR2_CargoDoor", "RM_Plate", ("VEHICLE", "Starships")),
        ("StaticMesh", "biovfx_cine_movietextures", "Screen_Mesh", ("EFFECT", "Cinematic")),
        ("StaticMesh", "biovfx_int_bird", "Bird_Mesh", ("EFFECT", "Int Bird")),
        ("StaticMesh", "BIOG_V_P_Generator_Explosion_Z", "Shell", ("EFFECT", "Props")),
        ("StaticMesh", "BIOG_V_AsteroidBelt_Z", "Rock", ("EFFECT", "AsteroidBelt")),
        ("SkeletalMesh", "BioApl_Veh_AlliDropShip", "AlliDropShip_MDL_Cine", ("VEHICLE", "Shuttles & Pods")),
        ("SkeletalMesh", "BIOG_VEH_ROV_A", "BIOG_VEH_ROV_MDL", ("VEHICLE", "Ground Vehicles")),
        ("StaticMesh", "bioapl_veh_forklift01", "Forklift01", ("VEHICLE", "Ground Vehicles")),
        ("StaticMesh", "BioApl_Cra_Crate02_M", "Crate02_M", ("PROP", "Crates")),
        ("StaticMesh", "BioApl_Fur_Desk01", "Desk01_Straight", ("PROP", "Furniture")),
        ("StaticMesh", "biog_apl_std_geth_bomb_l", "GethBomb01", ("PROP", "Standard")),
        ("SkeletalMesh", "BIOA_STA60_APL_DOR_Door01_L", "STA60_Door01_MDL", ("PROP", "Doors")),
        ("StaticMesh", "BioS_Citadel_Int", "CeilingBrace_1x4", ("ARCHITECTURE", "Citadel Int")),
        ("StaticMesh", "BioG_Glass", "Glass_pile_01", ("ARCHITECTURE", "Glass")),
        ("StaticMesh", "BioA_CerJcb_500Landing", "Rock01", ("ARCHITECTURE", "CERJCB")),
        ("StaticMesh", "BioVFX_B_Warp", "GoodSphereStretch", ("EFFECT", "Biotic Powers")),
        ("StaticMesh", "BIOG_V_Cin_MassRelay", "MassRelay_WarpSpeed", ("EFFECT", "Cinematic")),
        ("SkeletalMesh", "BioStage_Common", "ST_4P_300_mesh", ("OTHER", "Cinematic Stages")),
        ("SkeletalMesh", "End01_ShotDown_Intro_A", "Camera_World_MDL", ("OTHER", "Cutscene Cameras")),
        ("AnimSet", "BIOG_HMF_CB_A", "HMF_CB_PistolCover", ("ANIMATION", "Human Female")),
        ("AnimSet", "BioApl_Dor_Neon_Door01", "Neon_Door01_Animset", ("ANIMATION", "Doors")),
    ],
)
def test_categorize(cls, source, name, want):
    assert ai.categorize(cls, source, name, ME3.map_name) == want


def test_first_game_level_art_groups_by_map():
    assert ai.categorize("StaticMesh", "BIOA_JUG20_S", "JUG20_WaterTower01", LE1.map_name) == ("ARCHITECTURE", "JUG")


def test_names_from_packages():
    assert ai.weapon_label("SFXGUI_W_A_Argus") == ("Assault Rifles", "Argus")
    assert ai.weapon_label("SFXWeapon_SniperRifle_BlackWidow") == ("Sniper Rifles", "BlackWidow")
    assert ai.weapon_label("SFXGUI_W_SMG_Hurricane") == ("SMGs", "Hurricane")
    assert ai.weapon_label("BioD_Nor_100") == ("", "")
    assert ai.character_package_group("BioH_Liara_00") == "Squad & Henchmen"
    assert ai.character_package_group("BioH_SelectGUI") is None
    assert ai.character_package_group("SFXPawn_Banshee") == "Enemies & NPCs"
    assert ai.character_package_group("HumanMale_Adept_MP") == "Multiplayer"
    assert ai.character_package_group("BIOG_Asari_Hench_C") == "Squad & Henchmen"
    assert ai.character_package_group("BioH_Liara_00_LOC_INT") is None
    assert ai.is_cutscene_source("norrom_liara_part01_A") and not ai.is_cutscene_source("BIOG_HMF_CB_A")


# ---------------------------------------------------------------------------
# Building an index
# ---------------------------------------------------------------------------


class _Resolver:
    """What the index reads of an AssetResolver: its package files, names and game."""

    def __init__(self, folder: str, files: dict, game=ME3):
        self.me3_root = folder
        self.game = game
        self.pcc_index = {}
        self._names = {}
        self._sfars = []
        for name, raw in files.items():
            p = os.path.join(folder, name + ".pcc")
            with open(p, "wb") as f:
                f.write(raw)
            self.pcc_index[name.lower()] = ("disk", p)
            self._names[name.lower()] = name

    def display_name(self, stem):
        return self._names.get(stem.lower(), stem)


def test_index_lists_each_asset_once_from_the_smallest_package(tmp_path):
    files = {
        "BioA_Big_100": _package(extra=400),
        "BioD_Small_100": _package(),
        "SFXGUI_W_A_Argus": _package(),
        "BioH_Liara_00": _package(),
    }
    res = _Resolver(str(tmp_path), files)
    index = ai.build_index(res, workers=2)
    assert not index.errors
    by_name = {e.name: e for e in index.entries}
    wpn = by_name["WPN_ASLi_MDL"]
    assert (wpn.category, wpn.group, wpn.label, wpn.copies) == ("WEAPON", "Assault Rifles", "Argus", 4)
    assert wpn.path == "BIOG_WPN_ASL_R.ASLi.WPN_ASLi_MDL" and wpn.kind == ai.KIND_SKELETAL
    assert by_name["Crate02_M"].category == "PROP" and by_name["Crate02_M"].package != "BioA_Big_100"
    assert by_name["HMM_ARM_HVYa_MDL"].group == "Human Male"
    assert by_name["HMF_CB_PistolCover"].category == "ANIMATION"
    assert "HMF_Shep" not in by_name  # a cutscene's own AnimSet
    # Each package's own art stays its own: four Wall_8x8, one per package
    walls = [e for e in index.entries if e.name == "Wall_8x8"]
    assert len(walls) == 4 and {w.path for w in walls} == {f"{n}.Wall_8x8" for n in files}
    whole = [e for e in index.entries if e.kind == ai.KIND_PACKAGE]
    assert [(e.name, e.group) for e in whole] == [("BioH_Liara_00", "Squad & Henchmen")]
    info = index.info("BioD_Small_100")
    assert (info.cutscenes, info.directors, info.conversations, info.streams) == (1, 1, 1, 1)
    cats = [e.category for e in index.entries]
    assert cats == sorted(cats, key=ai.CATEGORY_IDS.index)


def test_index_cache_round_trip(tmp_path):
    res = _Resolver(str(tmp_path), {"BioD_Small_100": _package()})
    index = ai.build_index(res, workers=1)
    path = ai.cache_file(str(tmp_path), res)
    index.save(path)
    again = ai.load_cached(path, res)
    assert again is not None and [e.name for e in again.entries] == [e.name for e in index.entries]
    assert again.info("biod_small_100").conversations == 1
    # A changed install makes the cache stale
    with open(res.pcc_index["biod_small_100"][1], "ab") as f:
        f.write(b"\0" * 10)
    os.utime(res.pcc_index["biod_small_100"][1], (1, 1))
    assert ai.load_cached(path, res) is None


def test_other_languages_are_left_out():
    stems = ["startup_int", "startup_deu", "startup_fra", "garrus_ss", "garrus_ss_de", "garrus_ss_ra",
             "biod_cit_es", "sfxgame_pol"]  # one name ending like a language is kept
    assert ai.language_variants(stems) == {"startup_deu", "startup_fra", "garrus_ss_de", "garrus_ss_ra"}

    class R:
        game = ME3
        pcc_index = {s: ("disk", s) for s in stems + ["biod_nor_loc_int"]}

    assert ai.indexed_packages(R()) == ["biod_cit_es", "garrus_ss", "sfxgame_pol", "startup_int"]


def test_content_signature_ignores_folder_and_times(tmp_path):
    files = {"BioD_Small_100": _package(), "BioH_Liara_00": _package()}
    os.makedirs(tmp_path / "a")
    os.makedirs(tmp_path / "b")
    a = _Resolver(str(tmp_path / "a"), files)
    b = _Resolver(str(tmp_path / "b"), files)
    os.utime(b.pcc_index["biod_small_100"][1], (1, 1))
    assert ai.install_signature(a) != ai.install_signature(b)
    assert ai.content_signature(a) == ai.content_signature(b)
    with open(b.pcc_index["biod_small_100"][1], "ab") as f:  # a modded package
        f.write(b"\0" * 10)
    assert ai.content_signature(a) != ai.content_signature(b)
    assert ai.content_signature(a) != ai.content_signature(_Resolver(str(tmp_path / "a"), files, game=LE1))


def test_shipped_index_fits_installs_with_the_same_packages(tmp_path):
    files = {"BioD_Small_100": _package(), "SFXGUI_W_A_Argus": _package()}
    for d in ("built", "user", "ship"):
        os.makedirs(tmp_path / d)
    built = _Resolver(str(tmp_path / "built"), files)
    index = ai.build_index(built, workers=1)
    assert index.content == ai.content_signature(built)
    path = ai.save_shipped(index, str(tmp_path / "ship"))
    assert path.endswith("ME3.assets.xz")

    user = _Resolver(str(tmp_path / "user"), files)  # another folder, other file times
    shipped = ai.load_shipped(user, str(tmp_path / "ship"))
    assert shipped is not None and shipped.signature == ""  # the builder's folder is not kept
    assert [(e.name, e.package) for e in shipped.entries] == [(e.name, e.package) for e in index.entries]
    assert shipped.info("biod_small_100").cutscenes == 1
    # Cached for the user's install, it loads as their own index
    shipped.signature = ai.install_signature(user)
    shipped.save(ai.cache_file(str(tmp_path), user))
    assert ai.load_cached(ai.cache_file(str(tmp_path), user), user) is not None

    with open(user.pcc_index["biod_small_100"][1], "ab") as f:  # a mod
        f.write(b"\0" * 10)
    assert ai.load_shipped(user, str(tmp_path / "ship")) is None
    assert ai.load_shipped(_Resolver(str(tmp_path / "built"), files, game=LE1), str(tmp_path / "ship")) is None


def test_shipped_indexes_are_current():
    """The indexes shipped in asset_indexes/ were built by this INDEX_VERSION (after a bump, run
    tools/build_asset_indexes.py)."""
    import json
    import lzma

    found = [f for f in os.listdir(ai.SHIPPED_DIR) if f.endswith(".assets.xz")] if os.path.isdir(ai.SHIPPED_DIR) else []
    for name in found:
        with lzma.open(os.path.join(ai.SHIPPED_DIR, name), "rt", encoding="utf-8") as f:
            d = json.load(f)
        assert d["version"] == ai.INDEX_VERSION, f"{name} is version {d['version']}: rebuild it"
        assert d["game"] == name.split(".")[0] and d["content"] and not d["signature"]
        assert len(d["entries"]) > 1000


def test_build_reports_unreadable_packages_and_cancels(tmp_path):
    import threading

    res = _Resolver(str(tmp_path), {"BioD_Small_100": _package(), "BioD_Broken": b"not a package"})
    index = ai.build_index(res, workers=1)
    assert [e[0] for e in index.errors] == ["biod_broken"]
    stop = threading.Event()
    stop.set()
    with pytest.raises(ai.IndexCancelled):
        ai.build_index(res, cancel=stop)


def test_group_spellings_merge():
    """Packages spell one name in several cases; the index lists one group for it."""
    E = ai.AssetEntry
    entries = [
        E("A", "BioApl_Veh_AlliCruiserA.A", "STATIC", "VEHICLE", "AlliCruiserA", "p1"),
        E("B", "BioApl_Veh_AlliCruiserA.B", "STATIC", "VEHICLE", "AlliCruiserA", "p1"),
        E("C", "bioapl_veh_allicruisera.C", "STATIC", "VEHICLE", "Allicruisera", "p2"),
        E("D", "x.D", "STATIC", "PROP", "Allicruisera", "p3"),  # another category keeps its own
    ]
    ai._merge_group_spellings(entries)
    assert [e.group for e in entries] == ["AlliCruiserA", "AlliCruiserA", "AlliCruiserA", "Allicruisera"]


def _outfit_package(heads=("ARIA_HED_MDL",), extra: int = 0) -> bytes:
    """A character package: Aria's body, and one actor per head in `heads` wearing the body with
    that head (its component's ParentAnimComponent: the body's) and hair on the head."""
    import struct

    from synth import Props

    b = PccBuilder()
    c_pkg = b.add_import("Core", "Class", "Package")
    c_sk = b.add_import("Engine", "Class", "SkeletalMesh")
    c_smc = b.add_import("Engine", "Class", "SkeletalMeshComponent")
    ara = b.add_export(c_pkg, "BIOG_ASA_ARM_ARA_R", export_flags=FORCED)
    body = b.add_export(c_sk, "ASA_ARM_ARA_MDL", data=b"\0" * 4, outer=ara)
    hair = b.add_export(c_sk, "ASA_HIR_ARA_MDL", data=b"\0" * 4, outer=ara)
    meshes = b.add_export(c_pkg, "SkelMeshes", outer=ara)
    head_uids = {h: b.add_export(c_sk, h, data=b"\0" * 4, outer=meshes) for h in dict.fromkeys(heads)}
    lone = b.add_export(c_sk, "ASA_ARM_LONE_MDL", data=b"\0" * 4, outer=ara)

    def comp(mesh, parent=0):
        p = Props(b).object("SkeletalMesh", mesh)
        if parent:
            p = p.object("ParentAnimComponent", parent)
        return b.add_export(c_smc, "SkeletalMeshComponent", data=struct.pack("<ii", 0, 0) + p.end())

    for h in heads:
        body_c = comp(body)
        head_c = comp(head_uids[h], body_c)
        comp(hair, head_c)  # on the head: still the body's outfit
    comp(lone)  # worn alone
    for i in range(extra):
        b.add_export(c_pkg, f"Filler{i}")
    return b.build(compressed=True)


def test_outfits_put_a_body_and_its_head_together(tmp_path):
    files = {
        "BioH_Aria_00_NC": _outfit_package(("ARIA_HED_MDL",), extra=50),
        # A level wears the body with Aria's head twice and another head once
        "BioD_Omg_100": _outfit_package(("ARIA_HED_MDL", "ARIA_HED_MDL", "ASA_HED_PROMorph_MDL")),
    }
    index = ai.build_index(_Resolver(str(tmp_path), files), workers=2)
    assert not index.errors
    body = "BIOG_ASA_ARM_ARA_R.ASA_ARM_ARA_MDL"
    head = "BIOG_ASA_ARM_ARA_R.SkelMeshes.ARIA_HED_MDL"
    hair = "BIOG_ASA_ARM_ARA_R.ASA_HIR_ARA_MDL"
    # Aria's head is worn by three actors, the other head by one
    assert sorted(index.outfits, key=lambda o: -o[2]) == [
        [body, [hair, head], 3], [body, [hair, "BIOG_ASA_ARM_ARA_R.SkelMeshes.ASA_HED_PROMorph_MDL"], 1]
    ]
    for part in (body, head, hair, head.lower()):
        assert [e.path for e in index.outfit_for(part)] == [body, hair, head]
    # The other head brings its own outfit; a part worn alone brings nothing
    other = index.outfit_for("BIOG_ASA_ARM_ARA_R.SkelMeshes.ASA_HED_PROMorph_MDL")
    assert [e.name for e in other] == ["ASA_ARM_ARA_MDL", "ASA_HIR_ARA_MDL", "ASA_HED_PROMorph_MDL"]
    assert index.outfit_for("BIOG_ASA_ARM_ARA_R.ASA_ARM_LONE_MDL") == []
    assert index.entry(head).package in files
    again = ai.AssetIndex.from_json(index.to_json())
    assert again.outfits == index.outfits and [e.path for e in again.outfit_for(head)] == [body, hair, head]


# ---------------------------------------------------------------------------
# Prefabs
# ---------------------------------------------------------------------------


def _prefab_package(extra: int = 0) -> bytes:
    """Cooked copies of three prefabs: a crate (an actor with a mesh component), a light, and an
    effect (an Emitter only: nothing to build)."""
    b = PccBuilder()
    c_pkg = b.add_import("Core", "Class", "Package")
    c = {n: b.add_import("Engine", "Class", n) for n in (
        "Prefab", "StaticMeshActor", "StaticMeshComponent", "PointLight", "PointLightComponent", "Emitter",
        "ParticleSystemComponent", "PrefabSequence")}
    crates = b.add_export(c_pkg, "Crates", outer=b.add_export(c_pkg, "BioDpl_Sta", export_flags=FORCED))
    crate = b.add_export(c["Prefab"], "Crate01_S_Prefab", b"\0" * 4, outer=crates)
    arc = b.add_export(c["StaticMeshActor"], "Crate01_S_Prefab_Arc0", b"\0" * 4, outer=crate)
    b.add_export(c["StaticMeshComponent"], "StaticMeshComponent0", b"\0" * 4, outer=arc)
    b.add_export(c["PrefabSequence"], "PrefabSequence_0", b"\0" * 4, outer=crate)
    lights = b.add_export(c_pkg, "Player", outer=b.add_export(c_pkg, "BioPrefab_DesignUtility", export_flags=FORCED))
    light = b.add_export(c["Prefab"], "Flashlight_Pointlight", b"\0" * 4, outer=lights)
    arc = b.add_export(c["PointLight"], "Flashlight_Pointlight_Arc0", b"\0" * 4, outer=light)
    b.add_export(c["PointLightComponent"], "PointLightComponent0", b"\0" * 4, outer=arc)
    fx = b.add_export(c["Prefab"], "Grenade_Exp_Prefab", b"\0" * 4,
                      outer=b.add_export(c_pkg, "Prefabs", outer=b.add_export(c_pkg, "BioVFX_C_Grenades", export_flags=FORCED)))
    arc = b.add_export(c["Emitter"], "Grenade_Exp_Prefab_Arc0", b"\0" * 4, outer=fx)
    b.add_export(c["ParticleSystemComponent"], "ParticleSystemComponent0", b"\0" * 4, outer=arc)
    for i in range(extra):
        b.add_export(c_pkg, f"Filler{i}", b"\0" * 4)
    return b.build()


def test_prefabs_with_something_to_build_are_listed(tmp_path):
    res = _Resolver(str(tmp_path), {"BioA_Big_100": _prefab_package(extra=300), "BioD_Small_100": _prefab_package()})
    index = ai.build_index(res, workers=1)
    prefabs = {e.name: e for e in index.entries if e.category == "PREFAB"}
    assert set(prefabs) == {"Crate01_S_Prefab", "Flashlight_Pointlight"}  # not the effect
    crate = prefabs["Crate01_S_Prefab"]
    assert (crate.kind, crate.path, crate.group, crate.package, crate.copies) == (
        ai.KIND_PREFAB, "BioDpl_Sta.Crates.Crate01_S_Prefab", "Crates", "BioD_Small_100", 2)
    assert prefabs["Flashlight_Pointlight"].group == "Player"
    assert index.counts()["PREFAB"] == 2
    # The sidebar numbers its Browse items in this order and a saved scene keeps the number: add at the end
    assert ai.CATEGORY_IDS[-2:] == ("PREFAB", "PART")


def test_prefab_groups():
    assert ai.prefab_group("BioDpl_Int", "BioDpl_Int.TREASURE.TR_MedKit_Prefab") == "Treasure"
    assert ai.prefab_group("biodpl_sta_trash", "biodpl_sta_trash.Industrial.Tank03_Prefab") == "Industrial"
    assert ai.prefab_group("BioPrefab_ExpMov", "BioPrefab_ExpMov.PREFAB_Ladders_3M") == "ExpMov"
    assert ai.prefab_group("BIOG_ActionStations_Q", "BIOG_ActionStations_Q.Prefabs.PF_AS_WI_Cockpit") == "ActionStations"
    assert ai.prefab_group("BIOG_V_P_Explosion_Z", "BIOG_V_P_Explosion_Z.Prefab.01_Generic.Explosion_Prefab") == "Effects"
    assert ai.prefab_group("BioApl_Lvl_RachniWeb", "BioApl_Lvl_RachniWeb.Door_RachniWeb") == "Props"
    assert ai.prefab_group("BioApl_Veh_AlliDropShip", "BioApl_Veh_AlliDropShip.Prefabs.AlliDropShip_Full") == "Vehicles"
    assert ai.prefab_group("GUI_SF_WeaponBench", "GUI_SF_WeaponBench.Prefab.WeaponBench") == "SF WeaponBench"
    assert ai.prefab_group("bioa_sci10_s", "bioa_sci10_s.Prefab.SCI10_EXT_PREFAB", LE1.map_name) == "SCI"


# ---------------------------------------------------------------------------
# Whole characters and searches
# ---------------------------------------------------------------------------


def _character_package(name: str, meshes: bool = True) -> bytes:
    """The Atlas's archetype with its mesh component, a dummy beside it, and (unless the package only
    refers to it) the body mesh."""
    b = PccBuilder()
    c = {n: b.add_import("Core", "Class", n) for n in ("Package", "SFXPawn_Atlas", "SkeletalMeshComponent", "SkeletalMesh")}
    folder = b.add_export(c["Package"], "Cerberus", outer=b.add_export(
        c["Package"], "Archetypes", outer=b.add_export(c["Package"], "Char_Enemies", export_flags=FORCED)))
    for actor in ("Atlas", "Atlas_Dummy"):
        exp = b.add_export(c["SFXPawn_Atlas"], actor, b"\0" * 4, outer=folder)
        b.add_export(c["SkeletalMeshComponent"], "SkeletalMeshComponent0", b"\0" * 4, outer=exp)
    if meshes:
        nkd = b.add_export(c["Package"], "NKDa", outer=b.add_export(c["Package"], "BIOG_CRB_ATA_NKD_R", export_flags=FORCED))
        b.add_export(c["SkeletalMesh"], "CRB_ATA_NKDa_MDL", b"\0" * 4, outer=nkd)
    return b.build()


def _character_index(tmp_path):
    # The level's copy is in the smaller package, but only the character's own is sure to be whole
    files = {"BioD_Lvl_100": _character_package("a"), "SFXPawn_Atlas": _character_package("b") + b"\0" * 5000,
             "SFXGUI_W_A_Argus": _package()}
    return ai.build_index(_Resolver(str(tmp_path), files), workers=1)


def test_whole_characters_are_listed_by_name(tmp_path):
    index = _character_index(tmp_path)
    found = [e for e in index.entries if e.category == "CHARACTER"]
    assert [(e.display, e.group, e.kind, e.package, e.copies) for e in found] == [
        ("Atlas", "Cerberus", ai.KIND_PAWN, "SFXPawn_Atlas", 2)]  # no dummy, and no "whole package" beside it
    assert found[0].path == "Char_Enemies.Archetypes.Cerberus.Atlas"


def test_search_finds_every_word_in_any_order(tmp_path):
    index = _character_index(tmp_path)
    assert ai.search_words("  Cerberus  ATLAS ") == ("cerberus", "atlas")
    for text in ("atlas", "cerberus atlas", "Atlas Cerberus", "sfxpawn_atlas"):
        assert index.search(text)[0].display == "Atlas", text
    assert index.search("argus")[0].name == "WPN_ASLi_MDL"  # by its label, before what only its package names
    assert index.search("") == [] and index.search("atlas argus") == []
    names = [e.name for e in index.search("a")]
    assert names[0] == "Atlas" and len(names) > 3  # whole characters first


def test_find_mesh_by_path_or_name(tmp_path):
    index = _character_index(tmp_path)
    path = "BIOG_CRB_ATA_NKD_R.NKDa.CRB_ATA_NKDa_MDL"
    package, found = index.find_mesh(path.lower())
    assert found == path and package in ("BioD_Lvl_100", "SFXPawn_Atlas")
    assert index.find_mesh("None.NKDa.CRB_ATA_NKDa_MDL") == (package, path)  # an appearance without a source package
    assert index.find_mesh("None.NKDa.CRB_ATA_NKDz_MDL") is None


def test_worn_meshes_are_labelled(tmp_path):
    index = _character_index(tmp_path)
    body = "BIOG_CRB_ATA_NKD_R.NKDa.CRB_ATA_NKDa_MDL"
    ai._label_parts(index, [(body, "Atlas", ""), (body, "Atlas Unmanned", ""),
                            ("BIOG_WPN_ASL_R.ASLi.WPN_ASLi_MDL", "Trooper", "Gun")])
    assert index.entry(body).display == "CRB_ATA_NKDa_MDL (Atlas)"
    assert index.entry("BIOG_WPN_ASL_R.ASLi.WPN_ASLi_MDL").category == "WEAPON"  # stays with the weapons
