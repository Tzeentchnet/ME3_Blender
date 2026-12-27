"""An index of a game install's assets: every mesh and AnimSet its packages hold, by category.

A package's tables say what it holds without its data: each export's class and object path. The
path names the package an asset was made in, and the games name those by what they hold, so a
mesh's category comes from its path (see categorize):

    BIOG_HMM_ARM_HVY_R.HVYa.HMM_ARM_HVYa_MDL   a character part: BIOG_<race>_<part>
    BIOG_WPN_ASL_R.ASLi.WPN_ASLi_MDL           a weapon: BIOG_WPN_<type>, WPN_<type><letter>
    BioApl_Veh_AlliDropShip.AlliDropShip_MDL   a vehicle: BioApl_Veh_*, BIOG_VEH_*
    BioApl_Cra_Crate02_M.Crate02_M             a prop: BioApl_<family>_*, BIOG_APL_*
    BioS_Citadel_Int.CeilingBrace_1x4          architecture: BioS_<set>, a level's own art
    BioVFX_B_Warp.Meshes.GoodSphereStretch     an effect: BioVFX_*, VFX_*, BIOG_V_*

The games cook a copy of a shared asset into every package that uses it, so each asset is listed
once, with the smallest package that holds it to load it from.

Whole characters are the templates the games spawn them from (me3_io.characters: the Atlas, a Geth
Trooper, a squad mate's outfit), by faction or place, under names for people; their meshes are the
"Character Parts". A character package with no template in it (a few of a BioH_*, an SFXPawn_*) is
listed whole instead. A part or armour piece only a few characters wear is labelled with their name:
CRB_ATA_NKDa_MDL is the Atlas's.

Reading a package's tables decodes only the blocks that hold them (ME3Package tables_only), so an
install indexes in under two minutes, and the index is cached (AssetIndex.save / load_cached).

Animations are listed by set: AnimSets, and the third game's loose sets (AnimSequences cooked
without their AnimSet, under the BioAnimSetData that has their bone names; see
me3_io.animation), each from the package that holds the most of its sequences. A second pass
reads each set's bone names from that package (the index's rigs), so a character's armature finds
the sets made for its skeleton (animsets_for_rig).
A third pass reads the components of the packages holding two character parts or more: a head,
hair or headgear is put on a body by its SkeletalMeshComponent's ParentAnimComponent (the body's
component), and the meshes one body component carries are an outfit (AssetIndex.outfits), so a
body brings in its head and a head its body (outfit_for). Names don't tell: Aria's body
ASA_ARM_ARA_MDL wears ARIA_HED_MDL.
The index also keeps, for each level package, how many cutscenes and conversations it holds and
whether it streams levels itself, which the sidebar lists by map. No Blender here: me3_io only.

Prefabs are listed too (category PREFAB): a Prefab is a group of template actors saved together
(BioDpl_Sta.Crates.Crate01_S_Prefab, GUI_SF_WeaponBench.Prefab.WeaponBench), which a level places
as copies. Its tables name its actors (exports inside it) and their components, so only prefabs
with a mesh or light to build are listed (effect-only and gameplay-only ones would import nothing).
Every package's copy of a prefab is the same, so it is loaded from the smallest.

The Legendary Edition's three games are the same files in every install, so the add-on ships
their indexes (SHIPPED_DIR, tools/build_asset_indexes.py): one fits an install whose packages
have the same names and sizes (content_signature), wherever it lies; a mod changes that.
"""

from __future__ import annotations

import hashlib
import json
import lzma
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .ambient import RIG_FIT_MIN
from .animation import list_anim_sets
from .attachments import actor_pieces
from .characters import (
    character_group,
    character_label,
    is_character_package,
    shared_label,
    tell_apart,
    template_exports,
)
from .package import ME3Package

# Bump when the categories or groups change: a cache of another version is read again, and the
# shipped indexes must be built again (tools/build_asset_indexes.py)
INDEX_VERSION = 7

# The indexes shipped with the add-on: <game key>.assets.xz
SHIPPED_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "asset_indexes")

# (id, label, description, Blender icon)
CATEGORIES: Tuple[Tuple[str, str, str, str], ...] = (
    ("CHARACTER", "Characters", "Squad mates, enemies and NPCs, whole: body, head, hair, helmet and armour as the "
     "game puts them together", "OUTLINER_OB_ARMATURE"),
    ("WEAPON", "Weapons", "Guns, heavy weapons, melee weapons and shields", "MOD_PHYSICS"),
    ("VEHICLE", "Vehicles", "Ships, shuttles, fighters, trucks, the Mako and Hammerhead", "AUTO"),
    ("PROP", "Props", "Furniture, crates, terminals, doors, debris and other placeable objects", "MESH_CUBE"),
    ("ARCHITECTURE", "Architecture", "Level art: walls, floors, buildings, rocks, skies", "HOME"),
    ("EFFECT", "Effects", "Meshes of visual effects: power shells, holograms, light shafts, debris bursts", "SHADERFX"),
    ("ANIMATION", "Animations", "AnimSets: combat, ambient and gesture animations of characters and props", "ACTION"),
    ("OTHER", "Other", "Meshes no naming rule places: cinematic stages, cutscene objects, test assets", "QUESTION"),
    # New ones go last: the sidebar's Browse enum numbers its items in this order, and a saved scene keeps
    # the number
    ("PREFAB", "Prefabs", "Groups of actors the levels place together: furniture sets, terminals with their "
     "holograms, ladders, the weapon bench, whole level pieces", "OUTLINER_COLLECTION"),
    ("PART", "Character Parts", "The single meshes characters are made of: bodies, heads, hair, headgear, armour "
     "pieces", "ARMATURE_DATA"),
)
CATEGORY_IDS = tuple(c[0] for c in CATEGORIES)

# The kind of an entry: what an import builds from it
KIND_STATIC = "STATIC"
KIND_SKELETAL = "SKELETAL"
KIND_ANIMSET = "ANIMSET"
KIND_PACKAGE = "PACKAGE"  # a whole character package
KIND_PREFAB = "PREFAB"  # a Prefab's template actors, built together
KIND_PAWN = "PAWN"  # a character's template (characters.template_exports), built whole
_KIND_OF_CLASS = {"StaticMesh": KIND_STATIC, "SkeletalMesh": KIND_SKELETAL, "AnimSet": KIND_ANIMSET}
_DATA_SUFFIX = "_bioanimsetdata"  # a loose set's BioAnimSetData: <set>_BioAnimSetData, or BioAnimSetData_<n>

# Character codes: BIOG_<code>_<part>_* packages and <code>_<part>_* mesh names
RACES: Dict[str, str] = {
    "hmm": "Human Male", "hmf": "Human Female", "hmc": "Human Child", "asa": "Asari", "tur": "Turian",
    "tuf": "Turian Female", "kro": "Krogan", "sal": "Salarian", "qrn": "Quarian", "drl": "Drell",
    "bat": "Batarian", "vor": "Vorcha", "elc": "Elcor", "han": "Hanar", "vol": "Volus", "gth": "Geth",
    "prn": "Prothean", "pro": "Prothean", "yah": "Yahg", "yahg": "Yahg", "rpr": "Reaper Forces",
    "col": "Collectors", "colmp4": "Collectors", "zmb": "Husks", "cbt": "Creatures", "amb": "Creatures",
    "rch": "Rachni", "rbt": "Mechs & Drones", "mch": "Mechs & Drones", "nca": "Non-Combat Aliens",
    "aln": "Aliens", "mrc": "Mercenaries", "sci": "Scions", "lc": "Squad Outfits", "mp": "Multiplayer",
    "crb": "Cerberus", "ata": "Mechs & Drones",
}
# Character mesh parts (the token after the race in a mesh name)
PARTS = frozenset((
    "arm", "hed", "hgr", "hir", "hat", "nkd", "brt", "vsr", "fac", "gore", "bos", "eye", "msk", "glv",
    "mtr", "hsk", "hrv", "ban", "brt", "can", "mar", "pra", "rav", "scr", "agn", "trn",
))
# BIOG_WPN_<code> / WPN_<code><letter>
WEAPON_CODES: Dict[str, str] = {
    "asl": "Assault Rifles", "pst": "Pistols & SMGs", "bls": "Shotguns", "snp": "Sniper Rifles",
    "hvy": "Heavy Weapons", "hpt": "Heavy Weapons", "bzk": "Heavy Weapons", "mle": "Melee", "shd": "Shields",
    "trt": "Turrets", "gth": "Geth Weapons", "gre": "Grenades", "col": "Collector Weapons",
}
# What a weapon's own packages say it is: SFXGUI_W_<type>_<name>, SFXWeapon_<type>_<name>
_WEAPON_PACKAGE_TYPES: Dict[str, str] = {
    "a": "Assault Rifles", "assaultrifle": "Assault Rifles", "p": "Pistols", "pistol": "Pistols",
    "smg": "SMGs", "sg": "Shotguns", "shotgun": "Shotguns", "s": "Sniper Rifles", "sniperrifle": "Sniper Rifles",
    "h": "Heavy Weapons", "heavy": "Heavy Weapons", "m": "Melee", "melee": "Melee",
}
_WEAPON_PACKAGE_RE = re.compile(r"^(?:sfxgui_w|sfxweapon)_([a-z]+)_(.+)$")
# BioApl_<family>_* (the second and third games), BIOG_APL_<family>_* and BIOA_APL_<family>_* (the first)
PROP_FAMILIES: Dict[str, str] = {
    "cra": "Crates", "con": "Containers", "dec": "Decoration", "fur": "Furniture", "ind": "Industrial",
    "dor": "Doors", "door": "Doors", "uti": "Utility", "lvl": "Plants & Foliage", "cor": "Corpses",
    "crpsple1": "Corpses", "cbt": "Cover & Barriers", "gui": "Terminals & Screens", "int": "Interactive",
    "std": "Standard", "phy": "Physics", "debris": "Debris", "dyn": "Debris", "vfx": "Effect Props",
    "key": "Keys & Pickups", "unc": "Uncharted Worlds", "cine": "Cinematic Props", "cin": "Cinematic Props",
    "mov": "Moving Props", "plc": "Placeables", "bnk": "Bunkers", "plt": "Markers", "eqp": "Equipment",
}
EFFECT_FAMILIES: Dict[str, str] = {
    "env": "Environment", "b": "Biotic Powers", "c": "Combat", "t": "Tech Powers", "z": "Shared Shapes",
    "crt": "Creatures", "dlc": "DLC", "exp1": "DLC", "exp2": "DLC", "exp3": "DLC", "cin": "Cinematic",
    "cine": "Cinematic", "zz": "Shared Shapes", "p": "Props", "plc": "Props", "veh": "Vehicles", "gui": "Interface",
    "hch": "Squad", "mp": "Multiplayer", "mp1": "Multiplayer", "mp2": "Multiplayer", "mp3": "Multiplayer",
    "mp4": "Multiplayer", "mp5": "Multiplayer",
}

# Character packages listed whole: name pattern, group
_CHARACTER_PACKAGES: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"^bioh_(?!selectgui$).+"), "Squad & Henchmen"),
    (re.compile(r"^biog_.+_hench_c$"), "Squad & Henchmen"),
    (re.compile(r"^biog_(male|female)_player_c$"), "Shepard"),
    (re.compile(r"^sfxpawn_.+"), "Enemies & NPCs"),
    (re.compile(r"^[a-z]+_[a-z0-9]+_mp$"), "Multiplayer"),
)

# Packages not worth reading: a GUID table, and the first game's sound sets
_SKIP_PACKAGES = re.compile(r"^(guidcache.*|snd_.*)$")
# A package's other languages: the second game's Startup_DEU, Startup_FRA (English is Startup_INT),
# the first game's Garrus_SS_DE, Garrus_SS_RA (English: Garrus_SS). An install may hold only some,
# and they add no assets, so the index leaves them out
_LANGUAGE_SUFFIX = re.compile(r"^(.+)_(deu|esn|fra|ita|jpn|pol|rus|cze|hun|de|fr|it|es|pl|plpc|ra|ru)$")

# Export classes a package's summary counts
_LEVEL_CLASSES = {
    "InterpData": "cutscenes",
    "InterpGroupDirector": "directors",
    "SFXSeqAct_StartConversation": "conversations",
    "BioSeqAct_StartConversation": "conversations",
    "LevelStreamingKismet": "streams",
    "LevelStreamingAlwaysLoaded": "streams",
    "LevelStreamingPersistent": "streams",
    "LevelStreamingDistance": "streams",
}


@dataclass(slots=True)
class AssetEntry:
    name: str  # the object's name (HMM_ARM_HVYa_MDL); a character package's name
    path: str  # its object path in the package it is loaded from; a character package's name
    kind: str  # KIND_*
    category: str
    group: str
    package: str  # the package to load it from, as its file is spelled
    copies: int = 1  # how many packages hold a copy
    label: str = ""  # a friendlier name where there is one (a weapon's: Argus; a character's: Atlas)
    sequences: int = 0  # an animation set's sequences in its package
    rig: int = -1  # an animation set's bone names: AssetIndex.rigs[rig] (-1: not read)

    @property
    def display(self) -> str:
        if self.kind == KIND_PAWN:  # its own name (sta60_harkin) says less than its label
            return self.label or self.name
        return f"{self.name} ({self.label})" if self.label else self.name

    @property
    def search_text(self) -> str:
        """What a search looks in: its names, path and group; a whole character's package too
        (SFXPawn_Atlas), which says who is in it, where a mesh's only says where a copy is."""
        parts = (self.display, self.name, self.path, self.group, self.package if self.kind == KIND_PAWN else "")
        return "\n".join(p for p in parts if p).lower()


def search_words(text: str) -> Tuple[str, ...]:
    """The words of a search: all must be found, in any order ("cerberus atlas")."""
    return tuple(text.lower().split())


@dataclass(slots=True)
class PackageInfo:
    """What a level package holds that the sidebar lists by map (only packages with any)."""

    cutscenes: int = 0  # InterpData
    directors: int = 0  # InterpGroupDirector: cutscenes with camera cuts
    conversations: int = 0  # start-conversation actions
    streams: int = 0  # LevelStreaming objects: a level that streams levels itself


@dataclass
class AssetIndex:
    game: str = ""  # the game profile's key
    signature: str = ""  # install_signature when built
    content: str = ""  # content_signature when built: what a shipped index is matched by
    entries: List[AssetEntry] = field(default_factory=list)
    packages: Dict[str, PackageInfo] = field(default_factory=dict)  # lower-case package name ->
    errors: List[Tuple[str, str]] = field(default_factory=list)  # (package, error)
    rigs: List[List[str]] = field(default_factory=list)  # the bone names animation sets key, each list once
    # [body path, [the paths of the parts on it], how many actors wear it] (read_outfits)
    outfits: List[list] = field(default_factory=list)
    _lookups: Optional[dict] = field(default=None, init=False, repr=False, compare=False)

    def category(self, category: str) -> List[AssetEntry]:
        return [e for e in self.entries if e.category == category]

    def counts(self) -> Dict[str, int]:
        out = {c: 0 for c in CATEGORY_IDS}
        for e in self.entries:
            out[e.category] = out.get(e.category, 0) + 1
        return out

    def groups(self, category: str) -> List[str]:
        return sorted({e.group for e in self.entries if e.category == category}, key=str.lower)

    def info(self, package: str) -> Optional[PackageInfo]:
        return self.packages.get(package.lower())

    def _lookup(self) -> dict:
        if self._lookups is None:
            by_path: Dict[str, AssetEntry] = {}
            by_name: Dict[str, AssetEntry] = {}
            for e in self.entries:
                if e.kind in (KIND_SKELETAL, KIND_STATIC):
                    by_path.setdefault(e.path.lower(), e)
                    if e.kind == KIND_SKELETAL:
                        by_name.setdefault(e.name.lower(), e)
            outfit_of: Dict[str, list] = {}
            for o in self.outfits:
                for p in [o[0], *o[1]]:
                    cur = outfit_of.get(p.lower())
                    # The most worn; then the one it is the body of; then the fuller one
                    if cur is None or (o[2], o[0].lower() == p.lower(), len(o[1])) > (cur[2], cur[0].lower() == p.lower(), len(cur[1])):
                        outfit_of[p.lower()] = o
            self._lookups = {"path": by_path, "name": by_name, "outfit": outfit_of}
        return self._lookups

    def entry(self, path: str) -> Optional[AssetEntry]:
        """The mesh entry with this object path, or None."""
        return self._lookup()["path"].get(path.lower())

    def find_mesh(self, path: str) -> Optional[Tuple[str, str]]:
        """Where to load a mesh from, as (package, path): the entry listed for its path, else a
        skeletal mesh of its name (an appearance may name no source package:
        None.HVYa.COL_ARM_HVYa_MDL); None when nothing is listed."""
        look = self._lookup()
        e = look["path"].get(path.lower()) or look["name"].get(path.rsplit(".", 1)[-1].lower())
        return (e.package, e.path) if e is not None else None

    def search(self, text: str) -> List[AssetEntry]:
        """Every asset of any category with all words of `text`: those called exactly that first, then
        those with the words in their name, then in name and group, then the rest, each in the order
        of the categories (whole characters first)."""
        words = search_words(text)
        if not words:
            return []
        look = self._lookup()
        last = look.get("search")
        if last is not None and last[0] == words:
            return last[1]
        texts = look.get("texts")
        if texts is None:
            texts = look["texts"] = [e.search_text for e in self.entries]
        order = {c: i for i, c in enumerate(CATEGORY_IDS)}
        exact = " ".join(words)

        def rank(e: AssetEntry) -> tuple:
            name = e.display.lower()
            named = f"{name} {e.group.lower()}"
            called = 0 if exact in (name, e.name.lower()) else 1 if all(w in name for w in words) \
                else 2 if all(w in named for w in words) else 3
            return called, order.get(e.category, 99), name, -e.copies, e.path.lower()

        found = sorted((e for e, s in zip(self.entries, texts) if all(w in s for w in words)), key=rank)
        look["search"] = (words, found)
        return found

    def outfit_for(self, path: str) -> List[AssetEntry]:
        """The outfit a character part is worn in most (read_outfits): its body's entry first,
        then the parts on it; [] when no actor wears it with other parts."""
        o = self._lookup()["outfit"].get(path.lower())
        if o is None:
            return []
        parts = [self.entry(p) for p in [o[0], *o[1]]]
        return [e for e in parts if e is not None] if parts[0] is not None else []

    # -- cache ------------------------------------------------------------------------------

    def to_json(self) -> dict:
        return {
            "version": INDEX_VERSION,
            "game": self.game,
            "signature": self.signature,
            "content": self.content,
            "entries": [
                [e.name, e.path, e.kind, e.category, e.group, e.package, e.copies, e.label, e.sequences, e.rig]
                for e in self.entries
            ],
            "packages": {k: asdict(v) for k, v in self.packages.items()},
            "errors": self.errors,
            "rigs": self.rigs,
            "outfits": self.outfits,
        }

    @classmethod
    def from_json(cls, d: dict) -> "AssetIndex":
        if d.get("version") != INDEX_VERSION:
            raise ValueError(f"asset index version {d.get('version')} (this add-on writes {INDEX_VERSION})")
        return cls(
            game=d["game"],
            signature=d["signature"],
            content=d.get("content", ""),
            entries=[AssetEntry(*row) for row in d["entries"]],
            packages={k: PackageInfo(**v) for k, v in d["packages"].items()},
            errors=[tuple(e) for e in d.get("errors", [])],
            rigs=d.get("rigs", []),
            outfits=d.get("outfits", []),
        )

    def save(self, path: str) -> None:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.to_json(), f, separators=(",", ":"))
        os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


def _pretty(s: str) -> str:
    """A package name as a group label: underscores to spaces, words spelled all lower case
    capitalised (cine_movietextures -> Cine Movietextures; AlliDropShip kept)."""
    words = s.replace("_", " ").split()
    return " ".join(w.capitalize() if w.islower() else w for w in words)


def _strip_prefix(source: str, n: int) -> str:
    """`source` without its first n tokens (BioS_Citadel_Int -> Citadel_Int), kept as spelled."""
    parts = source.split("_")
    rest = "_".join(p for p in parts[n:] if p)
    return rest or source


def _character_group(tokens: Sequence[str]) -> Optional[str]:
    """The race of a mesh name's or package's tokens (HMM_ARM_HVYa_MDL, biog_hmm_arm_hvy_r)."""
    if len(tokens) >= 2 and tokens[0] in RACES and tokens[1] in PARTS:
        return RACES[tokens[0]]
    return None


def categorize(cls: str, source: str, name: str, map_name: Callable[[str], str] = lambda s: "") -> Tuple[str, str]:
    """(category, group) of an export of class `cls` named `name`, made in package `source`.

    `map_name` says which map a level package belongs to (GameProfile.map_name), for a level's
    own art."""
    s = source.lower()
    n = name.lower()
    t = s.split("_")
    nt = n.split("_")
    if cls == "AnimSet":
        return _animation_group(s, t, source)

    # Effects
    if t[0] in ("biovfx", "vfx") or s.startswith("biog_v_"):
        first = 2 if s.startswith("biog_v_") else 1
        fam = t[first] if len(t) > first else ""
        if fam in EFFECT_FAMILIES:
            return "EFFECT", EFFECT_FAMILIES[fam]
        rest = [p for p in source.split("_")[first:] if p]
        while len(rest) > 1 and len(rest[-1]) == 1:  # BIOG_V_AsteroidBelt_Z
            rest.pop()
        return "EFFECT", _pretty("_".join(rest)) or "Effects"
    # Cinematic stages (the rigs conversations and cutscenes play on)
    if t[0] == "biostage" or s.startswith("biog_st_") or nt[0] == "st":
        return "OTHER", "Cinematic Stages"
    if n.startswith("camera_world"):
        return "OTHER", "Cutscene Cameras"
    if t[0] in ("nodebuddies", "metr") or s.startswith(("metr_", "engine", "editor")):
        return "OTHER", "Editor Helpers"
    # Weapons
    if s.startswith("biog_wpn") or nt[0] == "wpn":
        if nt[0] == "wpn" and len(nt) > 3 and len(nt[1]) == 3:
            return "WEAPON", "Weapon Mods"  # WPN_PST_BARa_MDL: a barrel, scope or laser of the type
        code = (nt[1][:3] if nt[0] == "wpn" and len(nt) > 1 else (t[2][:3] if len(t) > 2 else ""))
        return "WEAPON", WEAPON_CODES.get(code, "Other Weapons")
    # Vehicles
    if "veh" in t[:3] or nt[0] == "veh" or s.startswith(("biog_placeables_dockingarm",)):
        return "VEHICLE", _vehicle_group(source, t)
    # Characters: BIOG_<race>_*, a <race>_<part>_ mesh name, crowds
    if t[0] == "biog" and len(t) > 1 and t[1] in RACES:
        if cls == "SkeletalMesh" or _character_group(nt) is not None:
            return "PART", RACES[t[1]]
    g = _character_group(nt)
    if g is not None and cls == "SkeletalMesh":
        return "PART", g
    if t[0] == "biochar":
        return "PART", "Crowds"
    # Props
    if t[0] == "bioapl":
        fam = t[1] if len(t) > 1 else ""
        return "PROP", PROP_FAMILIES.get(fam, "Other Props")
    if s.startswith(("biog_apl", "bioa_apl")):
        fam = t[2] if len(t) > 2 else ""
        return "PROP", PROP_FAMILIES.get(fam, "Other Props")
    if s.startswith(("biog_gui", "biog_plc", "biog_placeables", "biog_eqp", "biog_cine", "biog_armorpieces")):
        return "PROP", PROP_FAMILIES.get(t[1], "Other Props")
    if t[0] in ("bioa", "biod") and "apl" in t[2:5]:  # the first game's BIOA_<map>_APL_DOR_*
        fam = t[t.index("apl", 2) + 1] if t.index("apl", 2) + 1 < len(t) else ""
        return "PROP", PROP_FAMILIES.get(fam, "Other Props")
    # Architecture
    if t[0] == "bios":
        return "ARCHITECTURE", _pretty(_strip_prefix(source, 1))
    if s.startswith("biog_leveldetails"):
        return "ARCHITECTURE", "Level Details"
    if s.startswith("biog__skies__") or s.startswith("biog_skies"):
        return "ARCHITECTURE", "Skies"
    if t[0] == "biog" and cls == "StaticMesh" and len(t) > 1 and t[1] not in RACES:
        return "ARCHITECTURE", _pretty(_strip_prefix(source, 1))  # BioG_Glass, BioG_Ladders
    if t[0] in ("bioa", "biod", "biop"):
        if s.endswith("_a") and cls != "StaticMesh":
            return "OTHER", "Cutscene Objects"
        m = map_name(s)
        return "ARCHITECTURE", (m.upper() if m else _pretty(_strip_prefix(source, 1)))
    if s.endswith("_a"):
        return "OTHER", "Cutscene Objects"
    return "OTHER", "Other"


# BIOG_VEH_<code>_*: the first two games' vehicle codes, and package names of the same vehicle
VEHICLE_CODES: Dict[str, str] = {
    "rov": "Mako", "makoa": "Mako", "mako": "Mako", "drp": "Dropship", "trk": "Truck",
    "nr2": "Normandy SR-2", "normandy2": "Normandy SR-2", "nor": "Normandy",
}

# A vehicle's type, by words in its name (the first match wins)
VEHICLE_TYPES: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("fighter",), "Fighters"),
    (("dropship", "shuttle", "pod", "colship"), "Shuttles & Pods"),
    (("normandy", "nor2", "norspr", "cruiser", "dread", "frigate", "freighter", "sovereign", "harbinger", "reaper",
      "oculon", "destiny", "transport", "collector", "migrantfleet", "relay", "missile", "missle"), "Starships"),
    (("hovercar", "taxi", "car", "ambient"), "Cars & Skycars"),
    (("mako", "rov", "truck", "tank", "van", "forklift", "wheelchair", "railcart", "mining", "hover"),
     "Ground Vehicles"),
)


def vehicle_name(source: str, t: Sequence[str]) -> str:
    """BioApl_Veh_AlliDropShip -> AlliDropShip, BIOG_VEH_ROV_A -> Mako: the name after VEH,
    without BioWare's one-letter resource suffixes (_R, _L, _A) and LOD tags."""
    parts = source.split("_")
    start = t.index("veh") + 1 if "veh" in t[:3] else 1
    rest = [p for p in parts[start:] if p and not re.fullmatch(r"lod\d*", p, re.I)]
    while len(rest) > 1 and len(rest[-1]) == 1:
        rest.pop()
    if rest and rest[0].lower() in VEHICLE_CODES:
        return VEHICLE_CODES[rest[0].lower()]
    return _pretty("_".join(rest)) or "Vehicle"


def _vehicle_group(source: str, t: Sequence[str]) -> str:
    """The vehicle's type (Starships, Fighters, ...) from its name."""
    key = vehicle_name(source, t).lower().replace(" ", "")
    for words, kind in VEHICLE_TYPES:
        if any(w in key for w in words):
            return kind
    return "Other Vehicles"


def _animation_group(s: str, t: Sequence[str], source: str) -> Tuple[str, str]:
    if len(t) > 1 and t[0] == "biog" and t[1] in RACES:
        return "ANIMATION", RACES[t[1]]
    if s.startswith("biog_wpn"):
        return "ANIMATION", "Weapons"
    if "dor" in t[:4] or "door" in s:
        return "ANIMATION", "Doors"
    if "veh" in t[:3]:
        return "ANIMATION", "Vehicles"
    if t[0] in ("bioapl", "biog") or s.startswith(("biog_apl", "bioa_apl")):
        return "ANIMATION", "Props"
    return "ANIMATION", _pretty(source)


def is_cutscene_source(source: str) -> bool:
    """A cutscene's own package (norrom_liara_part01_A, BIOA_JUG_70_O_Mexecution_A): its AnimSets
    are the cutscene's tracks, imported with the cutscene."""
    s = source.lower()
    return s.endswith("_a") and not s.startswith("biog_")


# A prefab's folder names that say nothing of what it holds
_PREFAB_GENERIC_FOLDERS = frozenset(("prefab", "prefabs", "prefeb", "temp", "delete", "vfx"))


def prefab_group(source: str, path: str, map_name: Callable[[str], str] = lambda s: "") -> str:
    """The group of a prefab at `path` (its package first), made in `source`: its folder in the
    package (BioDpl_Sta.Crates.Crate01_S_Prefab: Crates), else the package's name (a level's map,
    BioPrefab_ExpMov: ExpMov). An effect's or a prop's own package (BioVFX_*, BIOG_V_*, BioApl_*,
    BIOG_APL_*: one or two prefabs each) groups as Effects, Props or Vehicles."""
    low = source.lower()
    if low.startswith(("biovfx_", "vfx_", "biog_v_")):
        return "Effects"
    if low.startswith(("bioapl_", "biog_apl_", "bioa_apl_")):
        return "Vehicles" if "veh" in low.split("_")[:3] else "Props"
    for folder in path.split(".")[1:-1]:
        if folder.lower() not in _PREFAB_GENERIC_FOLDERS:
            # TREASURE -> Treasure, industrial -> Industrial, GUI and AlliDropShip kept
            return _pretty(folder.lower() if folder.isupper() and len(folder) > 3 else folder)
    s = source.lower()
    t = s.split("_")
    if t[0] in ("bioa", "biod", "biop"):
        m = map_name(s)
        if m:
            return m.upper()
    rest = [p for p in source.split("_")[1:] if p]
    while len(rest) > 1 and len(rest[-1]) == 1:  # BIOG_ActionStations_Q
        rest.pop()
    return _pretty("_".join(rest)) or source


def character_package_group(stem: str) -> Optional[str]:
    """The group of a package listed whole as a character, by its name, or None."""
    low = stem.lower()
    if "_loc_" in low:
        return None
    for rx, group in _CHARACTER_PACKAGES:
        if rx.match(low):
            return group
    return None


def weapon_label(package: str) -> Tuple[str, str]:
    """(weapon type, name) a weapon's own package gives (SFXGUI_W_A_Argus -> Assault Rifles,
    Argus), or ('', '')."""
    m = _WEAPON_PACKAGE_RE.match(package.lower())
    if not m:
        return "", ""
    kind = _WEAPON_PACKAGE_TYPES.get(m.group(1), "")
    if not kind:
        return "", ""
    # The name as the file spells it: the tokens after the type
    parts = package.split("_")
    name = "_".join(parts[3:]) if package.lower().startswith("sfxgui_w_") else "_".join(parts[2:])
    return kind, _pretty(name)


# ---------------------------------------------------------------------------
# Reading packages
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _Row:
    kind: str
    key: str
    path: str
    name: str
    source: str
    weight: int = 0  # a loose set's sequences in the package: the package holding most is listed
    cls: str = ""  # a character template's class


@dataclass(slots=True)
class _PackageScan:
    stem: str
    size: int
    rows: List[_Row]
    info: PackageInfo
    skeletal: int


def _source_and_path(pkg: ME3Package, uindex: int) -> Tuple[str, str]:
    """(the package an export was made in, its object path from there). A cooked copy sits under
    a forced-export Package named after its source (BIOG_WPN_ASL_R.ASLi.WPN_ASLi_MDL); an object
    made in this package itself sits under its own groups (HVYa.HMM_ARM_HVYa_MDL)."""
    path = pkg.get_full_object_path(uindex)
    root = pkg.get_export(uindex)
    guard = 0
    while root is not None and root.outer_index > 0 and guard < 64:
        root = pkg.get_export(root.outer_index)
        guard += 1
    if root is not None and root.uindex != uindex and root.class_name == "Package" and root.export_flags & 1:
        return root.object_name, path
    return pkg.name, f"{pkg.name}.{path}"


def scan_package(pkg: ME3Package, size: int) -> _PackageScan:
    """The assets and level contents of a package read for its tables."""
    rows: List[_Row] = []
    for cls, kind in _KIND_OF_CLASS.items():
        for exp in pkg.find_exports_by_class(cls):
            if exp.object_flags & 0x0000001000000000 or exp.object_name.startswith("Default__"):  # a class default
                continue
            source, path = _source_and_path(pkg, exp.uindex)
            if kind == KIND_ANIMSET and is_cutscene_source(source):
                continue
            name = f"{exp.object_name}_{exp.object_number - 1}" if exp.object_number > 0 else exp.object_name
            rows.append(_Row(kind, f"{path}|{cls}".lower(), path, name, source))
    rows.extend(_loose_set_rows(pkg))
    rows.extend(_prefab_rows(pkg))
    rows.extend(_template_rows(pkg))
    info = PackageInfo()
    for cls, attr in _LEVEL_CLASSES.items():
        n = len(pkg.find_exports_by_class(cls))
        if n:
            setattr(info, attr, getattr(info, attr) + n)
    return _PackageScan(pkg.name, size, rows, info, len(pkg.find_exports_by_class("SkeletalMesh")))


def _loose_set_rows(pkg: ME3Package) -> List[_Row]:
    """The package's loose animation sets, from its tables: each BioAnimSetData with no AnimSet
    beside it (<set>_BioAnimSetData next to <set>). Its sequences are the AnimSequences beside it
    named <set>_*; those of a BioAnimSetData_<n>, the ones no named set beside it claims."""
    sets = {(e.outer_index, e.object_name.lower()) for e in pkg.find_exports_by_class("AnimSet")}
    datas = []
    for e in pkg.find_exports_by_class("BioAnimSetData"):
        if e.object_flags & 0x0000001000000000:
            continue
        low = e.object_name.lower()
        base = e.object_name[: -len(_DATA_SUFFIX)] if low.endswith(_DATA_SUFFIX) and len(low) > len(_DATA_SUFFIX) else ""
        if base and (e.outer_index, base.lower()) in sets:
            continue
        datas.append((e, base))
    if not datas:
        return []
    seqs: Dict[int, List[str]] = {}
    for e in pkg.find_exports_by_class("AnimSequence"):
        seqs.setdefault(e.outer_index, []).append(e.object_name.lower())
    rows = []
    for e, base in datas:
        source, path = _source_and_path(pkg, e.uindex)
        if is_cutscene_source(source):
            continue
        beside = seqs.get(e.outer_index, [])
        if base:
            weight = sum(1 for n in beside if n.startswith(base.lower() + "_"))
        else:
            named = [b.lower() + "_" for d, b in datas if b and d.outer_index == e.outer_index]
            weight = sum(1 for n in beside if not any(n.startswith(p) for p in named))
        name = base or (f"{e.object_name}_{e.object_number - 1}" if e.object_number > 0 else e.object_name)
        rows.append(_Row(KIND_ANIMSET, f"{path}|bioanimsetdata".lower(), path, name, source, weight))
    return rows


# A squad mate's outfit, at the end of its package's and template's names (BioH_END_Mystic_01)
_OUTFIT_NUMBER = re.compile(r"_(\d\d)$")


def _template_rows(pkg: ME3Package) -> List[_Row]:
    """The package's character templates (characters.template_exports), from its tables. A copy in a
    character's own package (SFXPawn_Atlas) is listed before a level's: it holds every mesh and
    animation set the character uses, where a level may leave some to another level; and one beside
    meshes before one that imports them (BioH_Nyreen_00_NC). A squad mate's outfit is listed in the
    package of its number: BioH_END_Mystic_01 has hench_mystic too, but only hench_mystic_01's meshes."""
    weight = 2 * is_character_package(pkg.name) + 4 * bool(pkg.find_exports_by_class("SkeletalMesh"))
    outfit = _OUTFIT_NUMBER.search(pkg.name)
    rows = []
    for e in template_exports(pkg):
        source, path = _source_and_path(pkg, e.uindex)
        own = _OUTFIT_NUMBER.search(e.object_name)
        same = outfit is not None and int(outfit.group(1)) == (int(own.group(1)) if own is not None else 0)
        rows.append(_Row(KIND_PAWN, f"{path}|pawn".lower(), path, e.object_name, source, weight + same, e.class_name))
    return rows


# Components a prefab import builds something from (light components: every *LightComponent)
_BUILT_COMPONENTS = ("StaticMeshComponent", "SkeletalMeshComponent")


def _prefab_rows(pkg: ME3Package) -> List[_Row]:
    """The package's Prefabs with something to build, from its tables: an actor inside the prefab
    (its template, <prefab>_Arc<n>) with a mesh or light component."""
    prefabs = [e for e in pkg.find_exports_by_class("Prefab")
               if not (e.object_flags & 0x0000001000000000 or e.object_name.startswith("Default__"))]
    if not prefabs:
        return []
    children: Dict[int, List] = {}
    for e in pkg.exports:
        if e.outer_index > 0:
            children.setdefault(e.outer_index, []).append(e)
    rows = []
    for p in prefabs:
        built = any(
            c.class_name in _BUILT_COMPONENTS or c.class_name.endswith("LightComponent")
            for actor in children.get(p.uindex, ())
            for c in children.get(actor.uindex, ())
            if not c.object_name.startswith("Default__")
        )
        if not built:
            continue
        source, path = _source_and_path(pkg, p.uindex)
        name = f"{p.object_name}_{p.object_number - 1}" if p.object_number > 0 else p.object_name
        rows.append(_Row(KIND_PREFAB, f"{path}|prefab".lower(), path, name, source))
    return rows


def _read_tables(resolver, stem: str) -> Tuple[Optional[ME3Package], int]:
    kind, loc = resolver.pcc_index[stem]
    if kind == "sfar":
        arc, internal = loc
        raw = arc.read_file(internal)
        if raw is None:
            return None, 0
        return ME3Package(internal, raw, tables_only=True), len(raw)
    return ME3Package(loc, tables_only=True), os.path.getsize(loc)


def _read_whole(resolver, stem: str) -> Optional[ME3Package]:
    """The package read whole, outside the resolver's cache (the index is read in other threads)."""
    kind, loc = resolver.pcc_index[stem]
    if kind == "sfar":
        arc, internal = loc
        raw = arc.read_file(internal)
        return ME3Package(internal, raw) if raw is not None else None
    return ME3Package(loc)


def language_variants(stems: Iterable[str]) -> set:
    """The lower-case names among `stems` that are a package's other languages: <name>_<language>
    where the name has two languages or more (Startup_DEU and Startup_FRA, Garrus_SS_DE and
    Garrus_SS_RA), so a name that merely ends like one is kept."""
    bases: Dict[str, List[str]] = {}
    for s in stems:
        m = _LANGUAGE_SUFFIX.match(s.lower())
        if m:
            bases.setdefault(m.group(1), []).append(s.lower())
    return {s for found in bases.values() if len(found) > 1 for s in found}


def indexed_packages(resolver) -> List[str]:
    """The lower-case package names an index reads: all but localisation, GUID and sound packages
    and other languages' packages."""
    game = resolver.game
    stems = [s for s in resolver.pcc_index if not game.is_localization(s) and not _SKIP_PACKAGES.match(s)]
    other_languages = language_variants(stems)
    return sorted(s for s in stems if s not in other_languages)


def content_signature(resolver) -> str:
    """Changes when what the index reads does: the indexed packages' names (as their files spell
    them) and sizes; a package in a DLC archive, the archive's name and size. Unlike
    install_signature it leaves out the folder and the files' times, so one game's files give
    the same signature in every install: what a shipped index is matched by."""
    h = hashlib.sha1()
    h.update(f"{INDEX_VERSION}|{resolver.game.key}\n".encode())
    for stem in indexed_packages(resolver):
        kind, loc = resolver.pcc_index[stem]
        path = loc if kind == "disk" else getattr(loc[0], "path", "")
        try:
            size = str(os.path.getsize(path))
        except OSError:
            size = "?"
        where = "" if kind == "disk" else f"|{os.path.basename(path)}"
        h.update(f"{resolver.display_name(stem)}{where}|{size}\n".encode())
    return h.hexdigest()


def install_signature(resolver) -> str:
    """Changes when the install's packages do: their names, sizes and times."""
    h = hashlib.sha1()
    h.update(f"{INDEX_VERSION}|{resolver.game.key}|{resolver.me3_root}".encode())
    for stem in sorted(resolver.pcc_index):
        kind, loc = resolver.pcc_index[stem]
        if kind == "disk":
            try:
                st = os.stat(loc)
                h.update(f"{stem}|{st.st_size}|{int(st.st_mtime)}\n".encode())
            except OSError:
                h.update(f"{stem}|?\n".encode())
        else:
            h.update(f"{stem}|sfar|{getattr(loc[0], 'path', '')}\n".encode())
    for sfar in getattr(resolver, "_sfars", ()):
        try:
            st = os.stat(sfar.path)
            h.update(f"{sfar.path}|{st.st_size}|{int(st.st_mtime)}\n".encode())
        except (OSError, AttributeError):
            pass
    return h.hexdigest()


class IndexCancelled(Exception):
    pass


def build_index(
    resolver,
    progress: Optional[Callable[[int, int], None]] = None,
    cancel: Optional[threading.Event] = None,
    workers: int = 4,
) -> AssetIndex:
    """Read every package's tables (`workers` at a time: decompression runs outside the GIL) and
    list its assets once each. `progress(done, total)` is called from the reading threads;
    setting `cancel` stops the build (IndexCancelled)."""
    signature = install_signature(resolver)
    stems = indexed_packages(resolver)
    total = len(stems)
    done = [0]
    lock = threading.Lock()

    def one(stem: str):
        if cancel is not None and cancel.is_set():
            return stem, None, "cancelled"
        try:
            pkg, size = _read_tables(resolver, stem)
            result = (stem, scan_package(pkg, size), "") if pkg is not None else (stem, None, "not readable")
        except Exception as ex:  # an unreadable package is listed, not fatal
            result = (stem, None, f"{type(ex).__name__}: {ex}")
        with lock:
            done[0] += 1
            n = done[0]
        if progress is not None:
            progress(n, total)
        return result

    with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="me3_index") as pool:
        results = list(pool.map(one, stems))
    if cancel is not None and cancel.is_set():
        raise IndexCancelled()
    index = assemble_index(resolver, results)
    read_rigs(resolver, index, workers, cancel, (lambda d, t: progress(total + d, total + t)) if progress else None)
    read_outfits(resolver, index, outfit_packages(index, results), workers, cancel,
                 (lambda d, t: progress(2 * total + d, 2 * total + t)) if progress else None)
    index.signature = signature
    index.content = content_signature(resolver)
    return index


def read_rigs(
    resolver,
    index: AssetIndex,
    workers: int = 4,
    cancel: Optional[threading.Event] = None,
    progress: Optional[Callable[[int, int], None]] = None,
) -> None:
    """Read each animation set's bone names, and a loose set's name and sequences, from the
    package it is listed from (whole: the sets' data, a few hundred packages)."""
    by_package: Dict[str, List[AssetEntry]] = {}
    for e in index.entries:
        if e.kind == KIND_ANIMSET:
            by_package.setdefault(e.package.lower(), []).append(e)
    total = len(by_package)
    done = [0]
    lock = threading.Lock()

    def one(item):
        stem, entries = item
        found: List[Tuple[AssetEntry, str, List[str], int]] = []  # (entry, name, bones, sequences)
        if cancel is not None and cancel.is_set():
            return found
        try:
            pkg = _read_whole(resolver, stem) if stem in resolver.pcc_index else None
            if pkg is not None:
                infos = {a.uindex: a for a in list_anim_sets(pkg)}
                for e in entries:
                    exp = pkg.find_export_by_path(e.path)
                    if exp is None and e.path.lower().startswith(pkg.name.lower() + "."):
                        exp = pkg.find_export_by_path(e.path[len(pkg.name) + 1:])
                    a = infos.get(exp.uindex) if exp is not None else None
                    if a is not None:
                        found.append((e, a.name, a.track_bones, len(a.sequences)))
                    elif exp is not None and exp.class_name == "BioAnimSetData":
                        found.append((e, "", [], -1))  # an AnimSet's bone data, not a loose set: dropped
        except Exception as ex:  # a set without bones is still listed
            with lock:
                index.errors.append((resolver.display_name(stem), f"animation sets: {type(ex).__name__}: {ex}"))
        with lock:
            done[0] += 1
            n = done[0]
        if progress is not None:
            progress(n, total)
        return found

    with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="me3_index_rigs") as pool:
        results = list(pool.map(one, sorted(by_package.items())))
    if cancel is not None and cancel.is_set():
        raise IndexCancelled()
    rig_ids: Dict[Tuple[str, ...], int] = {}
    dropped = set()
    for found in results:
        for e, name, bones, n_seq in found:
            if n_seq < 0:
                dropped.add(id(e))
                continue
            e.name, e.sequences = name, n_seq
            if bones:
                key = tuple(bones)
                if key not in rig_ids:
                    rig_ids[key] = len(index.rigs)
                    index.rigs.append(list(bones))
                e.rig = rig_ids[key]
    if dropped:
        index.entries = [e for e in index.entries if id(e) not in dropped]
    _sort_entries(index)


def _sort_entries(index: AssetIndex) -> None:
    order = {c: i for i, c in enumerate(CATEGORY_IDS)}
    index.entries.sort(
        key=lambda e: (order.get(e.category, 99), e.group.lower(), e.kind != KIND_PACKAGE, e.display.lower(), e.path.lower())
    )


def outfit_packages(index: AssetIndex, results: Iterable[Tuple[str, Optional[_PackageScan], str]]) -> List[str]:
    """The packages whose tables hold two character meshes or more: where an actor may wear them
    together (a squad mate's package, a level's NPCs)."""
    parts = {e.path.lower() for e in index.entries if e.category == "PART" and e.kind == KIND_SKELETAL}
    out = []
    for stem, scan, _err in results:
        if scan is None:
            continue
        n = sum(1 for row in scan.rows if row.kind == KIND_SKELETAL and row.path.lower() in parts)
        if n >= 2:
            out.append(stem)
    return sorted(out)


def package_outfits(pkg: ME3Package) -> List[Tuple[str, Tuple[str, ...]]]:
    """The outfits a package's actors wear: for each SkeletalMeshComponent that is no other's
    child (ParentAnimComponent), its mesh's path (as the index lists it: _source_and_path) and the
    paths of the meshes of the components under it, at any depth. Components with only a mesh
    from another package (an import) are left out."""
    from .properties import export_properties_inherited

    mesh_of: Dict[int, str] = {}
    parent_of: Dict[int, int] = {}
    for c in pkg.find_exports_by_class("SkeletalMeshComponent"):
        if c.object_flags & 0x0000001000000000 or c.object_name.startswith("Default__"):
            continue
        try:
            props = export_properties_inherited(pkg, c)
        except Exception:
            continue
        sk = props.get("SkeletalMesh", 0)
        if isinstance(sk, int) and sk > 0:
            exp = pkg.get_export(sk)
            if exp is not None and exp.class_name == "SkeletalMesh":
                mesh_of[c.uindex] = _source_and_path(pkg, sk)[1]
        parent = props.get("ParentAnimComponent", 0)
        if isinstance(parent, int) and parent > 0 and parent != c.uindex:
            parent_of[c.uindex] = parent

    def root(uid: int) -> int:
        seen = {uid}
        while uid in parent_of and parent_of[uid] in mesh_of and parent_of[uid] not in seen:
            uid = parent_of[uid]
            seen.add(uid)
        return uid

    worn: Dict[int, set] = {}
    for uid, path in mesh_of.items():
        r = root(uid)
        if r != uid:
            worn.setdefault(r, set()).add(path)
    out = []
    for r, paths in worn.items():
        paths.discard(mesh_of[r])
        if paths:
            out.append((mesh_of[r], tuple(sorted(paths, key=str.lower))))
    return out


def template_meshes(pkg: ME3Package, game: str) -> List[Tuple[str, str, str]]:
    """(mesh path, the character's label, the armour piece's name or "") for the body mesh and armour
    pieces of each actor archetype in the package. The first two games' pawn types name their
    meshes by rule instead (appearance.py) and give none."""
    from .properties import export_properties_inherited

    out: List[Tuple[str, str, str]] = []
    for exp in template_exports(pkg):
        try:
            props = export_properties_inherited(pkg, exp)
            uid = next((u for u in (props.get("Mesh"), props.get("BodyMesh")) if isinstance(u, int) and u > 0), 0)
            comp = pkg.get_export(uid) if uid else None
            if comp is None:
                continue
            label = character_label(_source_and_path(pkg, exp.uindex)[1], game)
            mesh = export_properties_inherited(pkg, comp).get("SkeletalMesh", 0)
            if isinstance(mesh, int) and mesh > 0:
                out.append((_source_and_path(pkg, mesh)[1], label, ""))
            for piece in actor_pieces(pkg, exp, props):
                out.append((_source_and_path(pkg, piece.mesh_export.uindex)[1], label, piece.name))
        except Exception:  # a template that doesn't parse only leaves its meshes unlabelled
            continue
    return out


def _label_parts(index: AssetIndex, found: Iterable[Tuple[str, str, str]]) -> None:
    """Label the meshes only a few characters wear with their name, and list armour pieces with
    the character parts."""
    worn: Dict[str, Tuple[set, set]] = {}
    for path, label, piece in found:
        labels, pieces = worn.setdefault(path.lower(), (set(), set()))
        labels.add(label)
        if piece:
            pieces.add(piece)
    for e in index.entries:
        if e.kind not in (KIND_STATIC, KIND_SKELETAL) or e.path.lower() not in worn:
            continue
        labels, pieces = worn[e.path.lower()]
        if e.category not in ("PART", "OTHER"):
            continue  # a weapon carried as a piece (the Phantom's sword) stays with the weapons
        label = shared_label(sorted(labels))
        if pieces:
            e.category = "PART"
            if e.kind == KIND_STATIC or e.group == "Other":
                e.group = "Armour Pieces"
            if label and len(pieces) == 1:
                label = f"{label}: {next(iter(pieces))}"
        if label:
            e.label = label


def read_outfits(
    resolver,
    index: AssetIndex,
    stems: Sequence[str],
    workers: int = 4,
    cancel: Optional[threading.Event] = None,
    progress: Optional[Callable[[int, int], None]] = None,
) -> None:
    """Read the outfits of `stems` (package_outfits, whole: outfit_packages) into index.outfits:
    each body with the character parts on it, counted over the actors wearing them. The character
    templates in those packages label their meshes (_label_parts)."""
    parts = {e.path.lower(): e.path for e in index.entries if e.category == "PART" and e.kind == KIND_SKELETAL}
    worn_by: List[Tuple[str, str, str]] = []
    total = len(stems)
    done = [0]
    lock = threading.Lock()

    def one(stem: str):
        found: List[Tuple[str, Tuple[str, ...]]] = []
        if cancel is not None and cancel.is_set():
            return found
        try:
            pkg = _read_whole(resolver, stem) if stem in resolver.pcc_index else None
            if pkg is not None:
                found = package_outfits(pkg)
                meshes = template_meshes(pkg, resolver.game.key)
                with lock:
                    worn_by.extend(meshes)
        except Exception as ex:  # a package without outfits is no loss to the index
            with lock:
                index.errors.append((resolver.display_name(stem), f"outfits: {type(ex).__name__}: {ex}"))
        with lock:
            done[0] += 1
            n = done[0]
        if progress is not None:
            progress(n, total)
        return found

    with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="me3_index_outfits") as pool:
        results = list(pool.map(one, stems))
    if cancel is not None and cancel.is_set():
        raise IndexCancelled()
    counts: Dict[Tuple[str, Tuple[str, ...]], int] = {}
    for found in results:
        for body, worn in found:
            body = parts.get(body.lower())
            worn = tuple(sorted({parts[p.lower()] for p in worn if p.lower() in parts} - {body}, key=str.lower))
            if body is None or not worn:
                continue
            counts[(body, worn)] = counts.get((body, worn), 0) + 1
    index.outfits = [[b, list(w), n] for (b, w), n in sorted(counts.items(), key=lambda kv: (kv[0][0].lower(), -kv[1]))]
    _label_parts(index, worn_by)
    _sort_entries(index)
    index._lookups = None


def set_fit(track_bones: Sequence[str], rig_bones: "set") -> float:
    """How well an animation set fits a rig: the share of its tracks whose bone the rig has
    (me3_io.ambient's rule, RIG_FIT_MIN), or 0 when that is below it, or when it keys too few of
    the rig's bones to be the rig's (a door's or a weapon's one Root on a character: at least 8
    bones, or half the rig)."""
    if not track_bones or not rig_bones:
        return 0.0
    matched = sum(1 for b in track_bones if b in rig_bones)
    fit = matched / len(track_bones)
    if fit < RIG_FIT_MIN or (matched < 8 and matched * 2 < len(rig_bones)):
        return 0.0
    return fit


def animsets_for_rig(index: AssetIndex, bone_names: Iterable[str]) -> List[Tuple[AssetEntry, float]]:
    """The index's animation sets made for a rig with these bones, with their fit (set_fit)."""
    rig = set(bone_names)
    fits = [set_fit(bones, rig) for bones in index.rigs]
    return [(e, fits[e.rig]) for e in index.entries if e.kind == KIND_ANIMSET and 0 <= e.rig < len(fits) and fits[e.rig] > 0]


def assemble_index(resolver, results: Iterable[Tuple[str, Optional[_PackageScan], str]]) -> AssetIndex:
    """Merge the package scans: each asset once, loaded from the smallest package that holds it."""
    game = resolver.game
    index = AssetIndex(game=game.key)
    best: Dict[str, Tuple[int, str, _Row]] = {}  # key -> (size, package, row)
    copies: Dict[str, int] = {}
    holders: Dict[str, List[str]] = {}  # key -> weapon packages holding it
    for stem, scan, err in results:
        if scan is None:
            if err and err != "cancelled":
                index.errors.append((stem, err))
            continue
        if scan.info.cutscenes or scan.info.conversations or scan.info.streams:
            index.packages[stem.lower()] = scan.info
        group = character_package_group(stem)
        # A package with templates is listed by them: whole, it is every mesh in it at one spot,
        # the Atlas's pilot, pistol and shattered canopy among them
        if group is not None and scan.skeletal and not any(row.kind == KIND_PAWN for row in scan.rows):
            name = resolver.display_name(stem)
            index.entries.append(AssetEntry(name, name, KIND_PACKAGE, "CHARACTER", group, name))
        is_weapon_pkg = bool(_WEAPON_PACKAGE_RE.match(stem.lower()))
        for row in scan.rows:
            copies[row.key] = copies.get(row.key, 0) + 1
            cur = best.get(row.key)
            # The smallest package; of a loose set, the one with most of its sequences
            if cur is None or (-row.weight, scan.size, stem) < (-cur[2].weight, cur[0], cur[1]):
                best[row.key] = (scan.size, stem, row)
            if is_weapon_pkg and row.kind == KIND_SKELETAL:
                holders.setdefault(row.key, []).append(resolver.display_name(stem))
    for key, (_size, stem, row) in best.items():
        label = ""
        if row.kind == KIND_PREFAB:
            category, group = "PREFAB", prefab_group(row.source, row.path, game.map_name)
        elif row.kind == KIND_PAWN:
            category, group = "CHARACTER", character_group(row.path, row.cls, game.key)
            label = character_label(row.path, game.key)
        else:
            category, group = categorize(
                "StaticMesh" if row.kind == KIND_STATIC else "SkeletalMesh" if row.kind == KIND_SKELETAL else "AnimSet",
                row.source, row.name, game.map_name,
            )
        if category == "WEAPON":
            for holder in sorted(holders.get(key, ()), key=len):
                kind, wname = weapon_label(holder)
                if kind:
                    group, label = kind, wname
                    break
        index.entries.append(
            AssetEntry(row.name, row.path, row.kind, category, group, resolver.display_name(stem), copies[key], label)
        )
    _merge_group_spellings(index.entries)
    _tell_characters_apart(index.entries, game.key)
    _sort_entries(index)
    return index


def _tell_characters_apart(entries: List[AssetEntry], game: str) -> None:
    """Whole characters of one group with the same label get different ones (characters.tell_apart)."""
    same: Dict[Tuple[str, str], List[AssetEntry]] = {}
    for e in entries:
        if e.kind == KIND_PAWN:
            same.setdefault((e.group, e.display.lower()), []).append(e)
    for found in same.values():
        if len(found) > 1:
            labels = tell_apart(found[0].display, [(e.path, e.copies) for e in found], game)
            for e in found:
                e.label = labels[e.path]


def _merge_group_spellings(entries: List[AssetEntry]) -> None:
    """One spelling per group: packages spell one name in several cases (BioApl_Veh_AlliCruiserA,
    bioapl_veh_allicruisera); the most common spelling wins, then the one with more capitals."""
    spellings: Dict[Tuple[str, str], Dict[str, int]] = {}
    for e in entries:
        d = spellings.setdefault((e.category, e.group.lower()), {})
        d[e.group] = d.get(e.group, 0) + 1
    best = {k: max(d, key=lambda g: (d[g], sum(c.isupper() for c in g), g)) for k, d in spellings.items() if len(d) > 1}
    for e in entries:
        e.group = best.get((e.category, e.group.lower()), e.group)


def cache_file(cache_dir: str, resolver) -> str:
    """Where an install's index is kept: one file per game folder."""
    digest = hashlib.sha1(os.path.normcase(resolver.me3_root or "").encode()).hexdigest()[:12]
    return os.path.join(cache_dir, f"assets_{resolver.game.key}_{digest}.json")


def load_cached(path: str, resolver, signature: Optional[str] = None) -> Optional[AssetIndex]:
    """The cached index at `path` when it is still the install's (same signature), else None."""
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            index = AssetIndex.from_json(json.load(f))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if index.game != resolver.game.key:
        return None
    if index.signature != (signature if signature is not None else install_signature(resolver)):
        return None
    return index


# ---------------------------------------------------------------------------
# Shipped indexes
# ---------------------------------------------------------------------------


def shipped_file(game_key: str, folder: str = SHIPPED_DIR) -> str:
    return os.path.join(folder, f"{game_key}.assets.xz")


def save_shipped(index: AssetIndex, folder: str = SHIPPED_DIR) -> str:
    """Write `index` as the shipped index of its game (LZMA JSON), without its install signature,
    which names the folder it was built in. Returns the file written."""
    if not index.content:
        raise ValueError("the index has no content signature (build it with build_index)")
    d = index.to_json()
    d["signature"] = ""
    os.makedirs(folder, exist_ok=True)
    path = shipped_file(index.game, folder)
    tmp = path + ".tmp"
    with lzma.open(tmp, "wt", encoding="utf-8", preset=9 | lzma.PRESET_EXTREME) as f:
        json.dump(d, f, separators=(",", ":"))
    os.replace(tmp, path)
    return path


def load_shipped(resolver, folder: str = SHIPPED_DIR, content: Optional[str] = None) -> Optional[AssetIndex]:
    """The shipped index of the resolver's game when it fits the install (same content
    signature: the same packages, unmodded), else None."""
    path = shipped_file(resolver.game.key, folder)
    if not os.path.isfile(path):
        return None
    try:
        with lzma.open(path, "rt", encoding="utf-8") as f:
            index = AssetIndex.from_json(json.load(f))
    except (OSError, EOFError, lzma.LZMAError, ValueError, KeyError, TypeError):
        return None
    if index.game != resolver.game.key or not index.content:
        return None
    if index.content != (content if content is not None else content_signature(resolver)):
        return None
    return index
