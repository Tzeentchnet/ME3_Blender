"""The levels' in-game names: BioP_CerMir -> "Horizon: Sanctuary" (mission "Priority: Horizon").

The packages are named after the developers' working titles. The games keep their own table from
package to place name for the save-game list; `level_names.json` holds those names in English for
the three Legendary Edition games (see tools/build_level_names.py for where each comes from). The
2012 Mass Effect 3 has the same maps as the Legendary Edition's third game and uses its names.

The table is keyed by the second part of the package name in lower case: `cermir`, and in the
first game the map with its area number, `ice50`.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Dict, List, NamedTuple

TABLE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "level_names.json")

_PREFIXES = ("bioa", "biod", "biop", "bios", "biosnd")
# A longer package name of a known map (OmgHub050, End002DLC) takes the map's name; shorter map
# keys than this would match unrelated ones
_MIN_PREFIX_KEY = 5


class LevelName(NamedTuple):
    name: str = ""  # the place, as the save-game list shows it
    mission: str = ""  # the journal's mission there, where it is known and says more

    @property
    def text(self) -> str:
        """Both in one line, for tooltips and searches."""
        return " - ".join(t for t in (self.name, self.mission) if t)


def table_key(game: str) -> str:
    return "LE3" if game == "ME3" else game


def map_key(game: str, stem: str) -> str:
    """The table's key for a level package: BioD_CerMir_300Lab -> cermir, BIOA_ICE50_01_ART -> ice50."""
    parts = stem.lower().split("_")
    return parts[1] if len(parts) > 1 and parts[0] in _PREFIXES else ""


@lru_cache(maxsize=1)
def _table() -> Dict[str, Dict[str, List[str]]]:
    try:
        with open(TABLE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=8192)
def level_name(game: str, stem: str) -> LevelName:
    """The in-game name of a level package (its map's, for a sub-level); empty when none is known."""
    game = table_key(game)
    names = _table().get(game, {})
    key = map_key(game, stem)
    if not key:
        return LevelName()
    hit = names.get(key)
    if hit is None and game == "LE1":
        # An area with no name of its own takes its planet's: BIOA_JUG70 -> JUG00
        hit = names.get(key.rstrip("0123456789") + "00")
    if hit is None:
        longest = max((k for k in names if len(k) >= _MIN_PREFIX_KEY and key.startswith(k)), key=len, default="")
        hit = names.get(longest)
    return LevelName(*hit) if hit else LevelName()
