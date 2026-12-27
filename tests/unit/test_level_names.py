"""The levels' in-game names (me3_io.level_names, tools/build_level_names.py's table)."""

import json

from me3_io.level_names import TABLE_PATH, level_name, map_key


def test_names_of_maps_and_their_sub_levels():
    assert level_name("LE3", "BioP_CerMir") == ("Horizon: Sanctuary", "Priority: Horizon")
    assert level_name("LE3", "BioD_CerMir_300Lab") == level_name("LE3", "BioP_CerMir")
    assert level_name("ME3", "BioP_CerMir") == level_name("LE3", "BioP_CerMir")  # the 2012 game's maps
    assert level_name("LE3", "BioP_CerMir").text == "Horizon: Sanctuary - Priority: Horizon"


def test_unknown_names_are_empty():
    for stem in ("SFXPawn_Atlas", "BioP_Zzzzzz", "Startup", ""):
        assert not level_name("LE3", stem).name, stem
    assert level_name("LE3", "BioP_Zzzzzz").text == ""


def test_first_game_areas_take_their_planets_name():
    assert map_key("LE1", "BIOA_ICE50_01_ART") == "ice50"
    names = json.load(open(TABLE_PATH, encoding="utf-8"))["LE1"]
    planet = next(k for k in names if k.endswith("00") and k[:3] + "99" not in names)
    assert level_name("LE1", f"BIOA_{planet[:3].upper()}99").name == names[planet][0]


def test_table_is_clean():
    table = json.load(open(TABLE_PATH, encoding="utf-8"))
    assert set(table) == {"LE1", "LE2", "LE3"}
    for game, names in table.items():
        assert len(names) > 20, game
        for key, (name, mission) in names.items():
            assert key == key.lower() and name.strip() == name and name, (game, key)
            assert mission.strip() == mission and mission != name, (game, key)
