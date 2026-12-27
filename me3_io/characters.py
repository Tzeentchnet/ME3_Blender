"""Whole characters: the templates the games spawn and place their characters from.

A character's body, head, hair, helmet, material instances and armour are put together by a
template saved in a package folder, not by any one mesh:

    third game        an actor archetype: `Char_Enemies.Archetypes.Cerberus.Atlas` (SFXPawn_Atlas),
                      `BioChar_CitHub.Archetypes.cithub_kasumi_Con` (SFXStuntActor), with its mesh
                      components and armour module (attachments.py) inside it
    first and second  a pawn type: `BIOG_Geth_C.Geth.MIN_GethTrooper`, `BioHench_tali.hench_tali`
                      (BioPawnChallengeScaledType, BioPawnType), whose appearance names its body,
                      head and hair (appearance.py)

template_exports finds them from a package's tables. character_label and character_group turn a
template's path into what the sidebar lists: `Char_Enemies.Archetypes.Cerberus.Atlas` is "Atlas" in
"Cerberus", `BIOA_STA_C.HMM.sta60_harkin` is "Harkin" in "NPCs: Citadel".
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence, Tuple

from .appearance import is_pawn_type
from .level_names import level_name
from .package import ExportEntry, ME3Package

_RF_CLASS_DEFAULT = 0x0000001000000000

# Actor classes whose archetypes are characters
_ACTOR_CLASS = re.compile(r"^(?:sfxpawn|biopawn$|sfxstuntactor$|biostuntactor$|sfxskeletalmeshactor)", re.I)
# Bases the templates derive from (BIOG_CRB_Appr_L.Atlas.Atlas_ARC_MTR), editor previews, targets
_APPEARANCE_ROOT = re.compile(r"_app(?:r|r_l|_l)?$", re.I)
_NOT_CHARACTERS = re.compile(r"dummy|_preview|_trash|_target$|prefab|(?:^|\.)(?:demo$|tmp_)", re.I)
# Drawn with particle effects alone: their meshes have no vertices
_EFFECTS_ONLY = re.compile(
    r"\.(?:seeker(?:plague)?|disruptiondrone|bos_reactorcore|boss_viconnection|bos_reaperweakpoint|"
    r"min_(?:enemytech|tech|info)drone(?:_\w+)?|combatdrone_minigame)$",
    re.I,
)
# The player's templates name no body: the game takes it from the save
_PLAYER_ROOT = re.compile(r"^biochar_player$", re.I)

_WORDS = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")

# The first two games rank their enemies in the name: MIN_GethTrooper, ELT_..., SUB_..., BOS_...
_RANKS: Dict[str, str] = {"min": "", "elt": "Elite", "sub": "Sub-Boss", "bos": "Boss", "boss": "Boss"}
_NOISE = frozenset(("npc", "npca", "npch", "skel", "inst", "arc", "arch", "mtr", "archetype", "global", "exp2", "dlc"))
# Race codes, spelled out in a name (cithub_csec_officer_hmm)
_RACE_WORDS: Dict[str, str] = {
    "hmm": "Human Male", "hmf": "Human Female", "asa": "Asari", "tur": "Turian", "kro": "Krogan", "sal": "Salarian",
    "bat": "Batarian", "vor": "Vorcha", "drl": "Drell", "qua": "Quarian", "qrn": "Quarian", "vol": "Volus",
    "elc": "Elcor", "col": "Collector", "han": "Hanar",
}
# What a copy of a character is for: its last word
_USES: Dict[str, str] = {
    "combat": "Combat", "comb": "Combat", "con": "Conversation", "conv": "Conversation",
    "conversation": "Conversation", "ambient": "Ambient", "amb": "Ambient", "dec": "Decoration",
    "deco": "Decoration", "decorator": "Decoration", "decoration": "Decoration", "d": "Decoration",
    "tutorial": "Tutorial",
}
# Squad mates by their working titles (hench_vixen)
_SQUAD: Dict[str, Dict[str, str]] = {
    "LE1": {
        "asari": "Liara", "humanfemale": "Ashley", "humanmale": "Kaidan", "krogan": "Wrex", "quarian": "Tali",
        "turian": "Garrus", "pilot": "Joker", "jenkins": "Jenkins",
    },
    "LE2": {
        "pilot": "Joker",
        "vampire": "Morinth", "mystic": "Samara", "professor": "Mordin", "convict": "Jack", "vixen": "Miranda",
        "leading": "Jacob", "assassin": "Thane", "thief": "Kasumi", "veteran": "Zaeed", "geth": "Legion",
        "grunt": "Grunt", "tali": "Tali", "garrus": "Garrus", "liara": "Liara",
    },
}

# Words of a template's path that say whose side it is on; the first group with one wins
_FACTIONS: Tuple[Tuple[str, frozenset], ...] = (
    ("Cerberus", frozenset(("cerberus", "crb", "atlas", "phantom", "nemesis", "centurion", "dragoon", "rampart"))),
    ("Reapers", frozenset((
        "reaper", "reapers", "husk", "husks", "zombie", "cannibal", "marauder", "brute", "banshee", "ravager",
        "harvester", "scion", "praetorian", "abomination", "swarmer", "rpr", "adjutant",
    ))),
    ("Collectors", frozenset(("collector", "collectors"))),
    ("Geth", frozenset(("geth",))),
    ("Mercenaries", frozenset((
        "mercenary", "merc", "mercs", "bluesuns", "bloodpack", "eclipse", "pirate", "pirates", "talon", "talons", "slaver",
    ))),
    ("Mechs & Drones", frozenset(("mech", "mechs", "drone", "drones", "turret", "turrets", "gunship", "loki", "ymir"))),
    ("Creatures", frozenset((
        "varren", "spider", "klixen", "monkey", "pyjak", "crab", "beetle", "maw", "rachni", "thorian", "creeper",
        "animal", "animals", "creature", "creatures", "cow", "shifty", "vermin",
    ))),
)
# Package names run their words together: BioChar_MercsBloodPack, biochar_mercsbluesuns
_RUN_TOGETHER = ("bluesuns", "bloodpack", "eclipse", "collector", "cerberus", "reaper", "geth", "zombie", "merc")


def is_template_class(class_name: str) -> bool:
    """A class whose instances saved in a package folder are characters."""
    return is_pawn_type(class_name) or _ACTOR_CLASS.match(class_name) is not None


def is_character_package(name: str) -> bool:
    """A package that isn't a level's: templates in it are what it is for (SFXPawn_Atlas), and it
    holds every mesh and animation set they use, where a level may leave some to another."""
    return not name.lower().startswith(("bioa_", "biod_", "biop_"))


def template_exports(pkg: ME3Package) -> List[ExportEntry]:
    """The character templates a package holds, from its tables: pawn types, and actor archetypes
    with a skeletal mesh component, saved in package folders (not placed in a level)."""
    found = [
        e for e in pkg.exports
        if is_template_class(e.class_name) and not (e.object_flags & _RF_CLASS_DEFAULT) and not e.object_name.startswith("Default__")
    ]
    if not found:
        return []
    with_mesh = {c.outer_index for c in pkg.find_exports_by_class("SkeletalMeshComponent")}
    out = []
    for e in found:
        if not is_pawn_type(e.class_name) and e.uindex not in with_mesh:
            continue
        if not _in_folder(pkg, e):
            continue
        path = pkg.get_full_object_path(e.uindex)
        root = path.split(".", 1)[0] if "." in path else pkg.name
        if _APPEARANCE_ROOT.search(root) or _PLAYER_ROOT.match(root):
            continue
        if _NOT_CHARACTERS.search(path) or _EFFECTS_ONLY.search(path):
            continue
        out.append(e)
    return out


def _in_folder(pkg: ME3Package, exp: ExportEntry) -> bool:
    """Whether everything the export is in is a Package (a folder)."""
    outer = exp.outer_index
    for _ in range(32):
        if outer == 0:
            return True
        o = pkg.get_export(outer) if outer > 0 else None
        if o is None or o.class_name != "Package":
            return False
        outer = o.outer_index
    return False


def _words(text: str) -> List[str]:
    return [w for part in text.split("_") for w in _WORDS.findall(part)]


def _map_code(word: str) -> bool:
    """A word of a name that is a map's code (sta60, unc10, prc2), not a race with a number (hmm10)."""
    m = re.fullmatch(r"([a-z]{3})\d{2,3}[a-z]?|prc\d|uncpk\d", word, re.I)
    return m is not None and (m.group(1) or "").lower() not in _RACE_WORDS


def _map_key(root: str) -> str:
    """The map a template package belongs to: BioChar_CitHub -> cithub, BIOA_STA_AMB_C -> sta."""
    m = re.match(r"^bio(?:p|a|d)?char_([a-z0-9]+)", root, re.I) or re.match(r"^bioa_([a-z0-9]+)(?:_amb)?_c$", root, re.I)
    return m.group(1).lower() if m else ""


def _place(game: str, key: str) -> str:
    """The in-game name of a map's place, without the part of it: "Citadel - Zakera Ward" -> "Citadel"."""
    if not key:
        return ""
    stem = f"BIOA_{key}00" if game == "LE1" else f"BioP_{key}"
    name = level_name(game, stem).name
    return re.split(r": | - ", name, maxsplit=1)[0]


def character_label(path: str, game: str) -> str:
    """A template's name for people (see the module docstring). A name that says nothing in words
    (HMF_ARM_CTHb_d: named after its mesh) is returned as it is."""
    parts = path.split(".")
    root, name = parts[0], parts[-1]
    tokens = [t for t in name.split("_") if t]
    squad = _SQUAD.get(game, {})
    if len(tokens) > 1 and tokens[0].lower() == "hench":
        who = squad.get(tokens[1].lower(), " ".join(_words(tokens[1])).title())
        extra = [t for t in tokens[2:] if t]
        if not extra:  # BioHench_tali_02.hench_tali: the package numbers the outfit
            m = re.search(r"_(\d+)$", root)
            extra = [m.group(1)] if m else []
        return " ".join([who, *(t.lstrip("0").title() or t for t in extra)])
    if re.match(r"(?i)^[a-z]{3}_(arm|hed|nkd|fac)_", name):
        return name
    use = ""
    while len(tokens) > 1 and tokens[-1].lower() in ("inst", "exp2", "dlc", "mtr", "arc", *_USES):
        use = use or _USES.get(tokens[-1].lower(), "")
        tokens.pop()
    # A map's own prefix (cithub_, sta60_, Cat002_; the Citadel's districts, citprs_), a rank
    # (MIN_), or npca_; both may lead
    rank = ""
    key = _map_key(root)
    while len(tokens) > 1:
        first = tokens[0].lower()
        if first in _RANKS:
            rank = _RANKS[first] or rank
        elif not (
            (key and first.rstrip("0123456789") == key.rstrip("0123456789"))
            or (key and len(first) in (3, 6) and first[:3] == key[:3] and first not in _RACE_WORDS)
            or _map_code(first)
            or first in _NOISE
        ):
            break
        tokens.pop(0)
    words = [w for w in _words("_".join(tokens)) if w.lower() not in ("arc", "arch", "mtr", "archetype")]
    if [w.lower() for w in words[-2:]] == ["stunt", "actor"] and len(words) > 2:
        words = words[:-2]
    label = " ".join(
        _RACE_WORDS.get(w.lower()) or (w if w.isupper() or w.isdigit() else w[:1].upper() + w[1:]) for w in words
    )
    if not label:
        return name
    return " - ".join(t for t in (label, use or rank) if t)


def tell_apart(label: str, templates: Sequence[Tuple[str, int]], game: str) -> Dict[str, str]:
    """Labels for templates of one group that share `label`, given as (path, copies): the most used
    one of no particular place keeps it, the others get what is theirs, the place or the map's code
    or the package folder: "Ashley", "Ashley (Normandy)", "Crime Boss (UNC13)"."""
    def place(path: str) -> str:
        return _place(game, _map_key(path.split(".", 1)[0]))

    ranked = sorted(templates, key=lambda t: (bool(place(t[0])), -t[1], t[0].lower()))
    out = {ranked[0][0]: label}
    used = {label}
    for path, _copies in ranked[1:]:
        root, name = path.split(".", 1)[0], path.rsplit(".", 1)[-1]
        code = name.split("_", 1)[0]
        folder = " ".join(w[:1].upper() + w[1:] for w in _words(re.sub(r"^(?:bio)?char_|^bio[a-z]?_", "", root, flags=re.I)))
        for where in (place(path), code.upper() if _map_code(code) else "", folder, name, path):
            text = f"{label} ({where})"
            if where and text not in used:
                break
        used.add(text)
        out[path] = text
    return out


def character_group(path: str, class_name: str, game: str) -> str:
    """Whose character a template is: Squad, Shepard, a faction, or the NPCs of a place."""
    parts = path.split(".")
    root = parts[0].lower()
    name = parts[-1].lower()
    if root.startswith(("biochar_player", "human")) or re.match(r"^biog_(?:fe)?male_player", root):
        return "Shepard"
    if "hench" in root or name.startswith("hench_") or root.startswith(("char_partypeople", "biochar_hen_")):
        return "Squad"
    # Its own name first (a varren of the Blood Pack's is a creature), then its folders
    joined = root.replace("_", "")
    folders = {w.lower() for p in (*parts[:-1], class_name) for w in _words(p)}
    folders.update(w for w in _RUN_TOGETHER if w in joined)
    for words in ({w.lower() for w in _words(parts[-1])}, folders):
        for faction, marks in _FACTIONS:
            if words & marks:
                return faction
    place = _place(game, _map_key(parts[0]))
    if place:
        return f"NPCs: {place}"
    if "enemies" in root or "enemies" in name:
        return "Enemies"
    return "NPCs"


def shared_label(labels: Sequence[str], most: int = 4) -> str:
    """What to call a mesh worn by the characters with these labels: the shortest name when only a
    few wear it ("Atlas", "Atlas Unmanned" -> "Atlas"), else nothing."""
    names = {re.sub(r" - .*$", "", t) for t in labels if t}
    if not names or len(names) > most:
        return ""
    return min(names, key=lambda n: (len(n), n))


def template_ref(pkg: ME3Package, path: str) -> Optional[ExportEntry]:
    """The export of a listed template: its path, with or without the package it is made in."""
    exp = pkg.find_export_by_path(path)
    if exp is None and path.lower().startswith(pkg.name.lower() + "."):
        exp = pkg.find_export_by_path(path[len(pkg.name) + 1:])
    return exp
