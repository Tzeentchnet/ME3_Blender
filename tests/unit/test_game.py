"""Game profiles: package versions, level naming and install detection, with made-up folders."""

import struct

import pytest

from me3_io.asset_resolver import AssetResolver
from me3_io.game import (
    LE1,
    LE2,
    LE3,
    ME3,
    PCC_MAGIC,
    UnsupportedGameError,
    find_installs,
    install_containing,
    pick_install,
    profile,
    profile_for_versions,
    read_header_versions,
)
from me3_io.level import StreamingLevelRef, select_streaming_levels


def _header(version, licensee):
    return struct.pack("<IHH", PCC_MAGIC, version, licensee) + b"\0" * 24


def _game(folder, version, licensee, packages=(), biogame="BioGame"):
    cooked = folder / biogame / "CookedPCConsole"
    cooked.mkdir(parents=True)
    for name in ("Core", *packages):
        (cooked / f"{name}.pcc").write_bytes(_header(version, licensee))
    return cooked


def _legendary(root, le1=(), le2=(), le3=()):
    _game(root / "Game" / "ME1", 684, 171, le1)
    _game(root / "Game" / "ME2", 684, 168, le2)
    _game(root / "Game" / "ME3", 685, 205, le3)


def test_profiles_by_version():
    assert profile_for_versions(684, 194) is ME3
    assert profile_for_versions(684, 171) is LE1
    assert profile_for_versions(684, 168) is LE2
    assert profile_for_versions(685, 205) is LE3
    assert [p.number for p in (ME3, LE1, LE2, LE3)] == [3, 1, 2, 3]
    assert [p.legendary for p in (ME3, LE1, LE2, LE3)] == [False, True, True, True]
    # Only the third game's header has a PackageTypeId
    assert [p.package_type_id for p in (ME3, LE1, LE2, LE3)] == [True, False, False, True]
    with pytest.raises(UnsupportedGameError, match="Mass Effect 1 \\(2007\\).*Legendary Edition"):
        profile_for_versions(491, 1008, "BIOA_STA00.SFM")
    with pytest.raises(UnsupportedGameError, match="512/130"):
        profile_for_versions(512, 130)
    with pytest.raises(UnsupportedGameError, match="Unknown package version 868/9"):
        profile_for_versions(868, 9)


def test_profile_keys():
    assert profile("le1") is LE1 and profile("ME1") is LE1 and profile("ME2") is LE2
    assert profile("ME3") is ME3 and profile("LE3") is LE3
    with pytest.raises(KeyError):
        profile("ME4")


def test_level_names_third_and_second_game():
    for game in (ME3, LE2, LE3):
        assert game.is_persistent_level("BioP_Nor") and not game.is_persistent_level("BioA_Nor_100")
        assert game.is_sub_level("BioA_Nor_100") and game.is_sub_level("biod_nor_100cabin")
        assert not game.is_sub_level("BioP_Nor") and not game.is_sub_level("BioH_Liara_00")
        assert not game.is_sub_level("BioD_Nor_100Cabin_LOC_INT")
        assert game.is_design_level("BioD_Nor_100Cabin") and not game.is_design_level("BioA_Nor_100")
        assert game.is_skipped_level("BioS_Nor") and game.is_skipped_level("BioSnd_Nor")
        assert game.is_skipped_level("BioD_Nor_100Cabin_LOC_INT") and not game.is_skipped_level("BioD_Nor_100Cabin")
        assert [game.level_kind(n) for n in ("BioP_Nor", "BioA_Nor_100", "BioD_Nor", "BioSnd_Nor")] == [
            "BioP", "BioA", "BioD", "BioSnd"]
        assert game.map_name("BioD_ProEar_440Escape") == "proear" and game.map_name("SFXGame") == ""


def test_level_names_first_game():
    assert LE1.is_persistent_level("BIOA_NOR00") and LE1.is_persistent_level("bioa_unc10")
    assert not LE1.is_persistent_level("BIOA_NOR10_01_DSG") and not LE1.is_persistent_level("BIOG_HMM_ARM_MED_R")
    assert not LE1.is_persistent_level("BIOA_NOR00_LOC_INT")
    for name in ("BIOA_NOR10_01_ART", "BIOA_NOR10_03_GM_LAY", "BIOA_NOR10_01_DSG", "BIOA_GLO00_A_Opening_Flyby_CIN"):
        assert LE1.is_sub_level(name), name
    assert not LE1.is_sub_level("BIOA_NOR10_01_SND") and not LE1.is_sub_level("BIOA_NOR10_01_DSG_LOC_INT")
    assert not LE1.is_sub_level("BIOA_NOR00") and not LE1.is_sub_level("BIOG_Asari_Hench_C")
    design = [n for n in ("BIOA_NOR10_01_ART", "BIOA_NOR10_01_LAY", "BIOA_NOR10_01_DSG", "BIOA_NOR10_00_DS1",
                          "BIOA_NOR10_01_PLC", "BIOA_UNC10_CIN") if LE1.is_design_level(n)]
    assert design == ["BIOA_NOR10_01_DSG", "BIOA_NOR10_00_DS1", "BIOA_NOR10_01_PLC", "BIOA_UNC10_CIN"]
    assert LE1.is_skipped_level("BIOA_NOR10_01_SND") and LE1.is_skipped_level("BIOA_STA60_QAP")
    assert not LE1.is_skipped_level("BIOA_NOR10_01_ART")
    assert [LE1.level_kind(n) for n in ("BIOA_NOR00", "BIOA_NOR10_01_ART", "BIOA_NOR10_04A_DSG")] == ["Map", "ART", "DSG"]
    # The map is the letters: BIOA_NOR00 streams the BIOA_NOR10_* levels
    assert LE1.map_name("BIOA_NOR00") == "nor" and LE1.map_name("BIOA_NOR10_01_DSG") == "nor"
    assert LE1.map_name("BIOG_Asari_Hench_C") == ""


def test_streaming_selection_first_game():
    names = ("BIOA_NOR00", "BIOA_NOR10_01_ART", "BIOA_NOR10_01_DSG", "BIOA_NOR10_01_LAY", "BIOA_NOR10_01_SND",
             "BIOA_NOR10_01_DSG_LOC_INT", "BIOA_NOR10_01_PLC")
    refs = [StreamingLevelRef(package_name=n, offset=(0.0, 0.0, 0.0)) for n in names]
    picked = [r.package_name for r in select_streaming_levels(refs, "BIOA_NOR00", game=LE1)]
    assert picked == ["BIOA_NOR10_01_ART", "BIOA_NOR10_01_DSG", "BIOA_NOR10_01_LAY", "BIOA_NOR10_01_PLC"]
    art = [r.package_name for r in select_streaming_levels(refs, "BIOA_NOR00", include_design_levels=False, game=LE1)]
    assert art == ["BIOA_NOR10_01_ART", "BIOA_NOR10_01_LAY"]


def test_header_versions(tmp_path):
    good = tmp_path / "a.pcc"
    good.write_bytes(_header(685, 205))
    assert read_header_versions(str(good)) == (685, 205)
    bad = tmp_path / "b.pcc"
    bad.write_bytes(b"not a package")
    assert read_header_versions(str(bad)) is None
    assert read_header_versions(str(tmp_path / "missing.pcc")) is None


def test_single_game_install(tmp_path):
    cooked = _game(tmp_path / "Mass Effect 3", 684, 194, biogame="BIOGame")
    root = tmp_path / "Mass Effect 3"
    for where in (root, root / "BIOGame"):
        found = find_installs(str(where))
        assert [i.profile for i in found] == [ME3]
        assert found[0].cooked == str(cooked) and found[0].game_dir == str(root)
    assert pick_install(str(root)).profile is ME3
    assert pick_install(str(root), "ME3").profile is ME3
    assert pick_install(str(root), "ME1") is None and pick_install(str(root), "LE3") is None
    assert find_installs(str(tmp_path / "nowhere")) == [] and find_installs("") == []


def test_legendary_install(tmp_path):
    root = tmp_path / "Mass Effect Legendary Edition"
    _legendary(root)
    for where in (root, root / "Game"):
        assert [i.profile for i in find_installs(str(where))] == [LE1, LE2, LE3]
    # One game's own folder is that game alone
    assert [i.profile for i in find_installs(str(root / "Game" / "ME2"))] == [LE2]
    assert pick_install(str(root)).profile is LE3  # the third game unless told otherwise
    assert pick_install(str(root), "ME1").profile is LE1 and pick_install(str(root), "LE2").profile is LE2
    inst = pick_install(str(root), "ME1")
    assert inst.game_dir == str(root / "Game" / "ME1")
    assert inst.oodle_path == str(root / "Game" / "ME1" / "Binaries" / "Win64" / "oo2core_8_win64.dll")


def test_install_containing(tmp_path):
    root = tmp_path / "LE"
    _legendary(root)
    dlc = root / "Game" / "ME3" / "BioGame" / "DLC" / "DLC_CON_APP01" / "CookedPCConsole"
    dlc.mkdir(parents=True)
    (dlc / "BioH_Liara_02.pcc").write_bytes(_header(685, 205))
    assert install_containing(str(dlc / "BioH_Liara_02.pcc")).profile is LE3
    base = root / "Game" / "ME1" / "BioGame" / "CookedPCConsole" / "Core.pcc"
    assert install_containing(str(base)).profile is LE1
    loose = tmp_path / "mods" / "Thing.pcc"
    loose.parent.mkdir()
    loose.write_bytes(_header(684, 171))
    assert install_containing(str(loose)) is None


def test_resolver_picks_game_and_levels(tmp_path):
    root = tmp_path / "LE"
    _legendary(
        root,
        le1=("BIOA_NOR00", "BIOA_NOR10_01_ART", "BIOA_NOR10_01_DSG", "BIOA_NOR10_01_SND", "BIOA_NOR10_01_DSG_LOC_INT",
             "BIOA_UNC10", "BIOA_UNC11", "BIOA_UNC10_00_ART", "BIOA_UNC11_00_LAY", "BIOG_Asari_Hench_C"),
        le2=("BioP_Nor", "BioP_NorExt", "BioA_Nor_100", "BioD_Nor_100Cabin", "BioSnd_Nor"),
    )
    res = AssetResolver(str(root), game="ME1")
    assert res.game is LE1
    assert res.list_level_packages() == (
        ["bioa_nor00", "bioa_unc10", "bioa_unc11"],
        ["bioa_nor10_01_art", "bioa_nor10_01_dsg", "bioa_unc10_00_art", "bioa_unc11_00_lay"],
    )
    assert res.persistent_parent("BIOA_NOR10_01_DSG") == "BIOA_NOR00"
    assert res.persistent_parent("BIOA_UNC11_00_LAY") == "BIOA_UNC11"  # the level whose name starts it
    assert res.persistent_parent("BIOA_NOR00") == "" and res.persistent_parent("BIOG_Asari_Hench_C") == ""
    assert res.map_packages("BIOA_NOR10_01_ART") == ["BIOA_NOR10_01_DSG"]

    res2 = AssetResolver(str(root), game="ME2")
    assert res2.game is LE2
    assert res2.list_level_packages() == (["biop_nor", "biop_norext"], ["bioa_nor_100", "biod_nor_100cabin"])
    assert res2.persistent_parent("BioD_Nor_100Cabin") == "BioP_Nor"
    # The map's name run into the rest: the longest persistent name that starts it, for levels only
    assert res2.persistent_parent("BioA_Nor100_Deck") == "BioP_Nor"
    assert res2.persistent_parent("BioA_NorExt200_Hull") == "BioP_NorExt"
    assert res2.persistent_parent("BioS_Normandy_Int") == "" and res2.persistent_parent("BioA_Omg_100") == ""

    assert AssetResolver(str(root)).game is LE3
    assert AssetResolver("").game is ME3 and AssetResolver("", game="LE2").game is LE2
