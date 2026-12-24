"""Game profiles: what differs between the Mass Effect games the importer reads.

    ME3   Mass Effect 3 (2012 PC release)        package version 684, licensee 194, zlib
    LE1   Mass Effect 1, Legendary Edition       684 / 171, Oodle
    LE2   Mass Effect 2, Legendary Edition       684 / 168, Oodle
    LE3   Mass Effect 3, Legendary Edition       685 / 205, Oodle

A package's game is read from its header (`profile_for_versions`); an install folder's from its
layout and one package header (`find_installs`). Parsers ask the package's profile for the
serialization details that differ, and the level code asks it how levels are named.
"""

from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

PCC_MAGIC = 0x9E2A83C1

OODLE_DLL = "oo2core_8_win64.dll"

# LE1 level packages: BIOA_<MAP><nn> is a persistent level, BIOA_<MAP><nn>_<part>..._<KIND> a
# streaming level of kind ART / LAY (geometry), DSG / DS1 / DS2 / PLC / CIN (design: props,
# characters, cinematics) or SND / QAP (sound and test levels, nothing to see).
_LE1_PERSISTENT_RE = re.compile(r"^bioa_[a-z]+\d+$")
_LE1_DESIGN_KINDS = ("dsg", "ds1", "ds2", "plc", "cin")
_LE1_SKIPPED_KINDS = ("snd", "qap")


@dataclass(frozen=True)
class GameProfile:
    key: str  # "ME3", "LE1", "LE2", "LE3"
    title: str
    number: int  # which game of the trilogy: 1, 2 or 3
    legendary: bool
    version: int
    licensee: int
    # The package header has a PackageTypeId after its flags (the third game's cooked packages)
    package_type_id: bool
    # Packages every map can import from, searched after the import's own package and the hints
    shared_packages: Tuple[str, ...]
    # Folder of the game inside a Legendary Edition install ("" for a stand-alone game)
    le_folder: str = ""

    # -- level naming ---------------------------------------------------------------------

    @property
    def bioa_levels(self) -> bool:
        """The first game names every level package BIOA_*; the others use BioP / BioA / BioD."""
        return self.number == 1

    def _le1_kind(self, stem: str) -> str:
        return stem.rsplit("_", 1)[-1] if "_" in stem else ""

    def is_localization(self, stem: str) -> bool:
        return "_loc_" in stem.lower()

    def is_persistent_level(self, stem: str) -> bool:
        low = stem.lower()
        if self.is_localization(low):
            return False
        if self.bioa_levels:
            return _LE1_PERSISTENT_RE.match(low) is not None
        return low.startswith("biop_")

    def is_sub_level(self, stem: str) -> bool:
        low = stem.lower()
        if self.is_localization(low):
            return False
        if self.bioa_levels:
            return low.startswith("bioa_") and not self.is_persistent_level(low) and not self.is_skipped_level(low)
        return low.startswith(("bioa_", "biod_"))

    def is_design_level(self, stem: str) -> bool:
        """Gameplay levels (props, characters, set dressing), as opposed to the art levels."""
        low = stem.lower()
        if self.bioa_levels:
            return self._le1_kind(low) in _LE1_DESIGN_KINDS
        return low.startswith("biod_")

    def is_skipped_level(self, stem: str) -> bool:
        """Streaming levels with nothing to import: localisation and sound levels."""
        low = stem.lower()
        if self.is_localization(low):
            return True
        if self.bioa_levels:
            return self._le1_kind(low) in _LE1_SKIPPED_KINDS
        return low.startswith(("bios_", "biosnd_"))

    def level_kind(self, stem: str) -> str:
        """Short label for level lists: BioP / BioA / BioD, or the first game's ART, LAY, DSG..."""
        low = stem.lower()
        if self.bioa_levels:
            if self.is_persistent_level(low):
                return "Map"
            return self._le1_kind(low).upper()
        for prefix, label in (("biop_", "BioP"), ("bioa_", "BioA"), ("biod_", "BioD"), ("bios_", "BioS"), ("biosnd_", "BioSnd")):
            if low.startswith(prefix):
                return label
        return stem.split("_", 1)[0] if "_" in stem else ""

    def map_name(self, stem: str) -> str:
        """The map a level package belongs to: BioD_ProEar_440Escape -> proear, BIOA_NOR10_01_DSG -> nor."""
        parts = stem.lower().split("_")
        if len(parts) < 2 or parts[0] not in ("bioa", "biod", "biop", "bios"):
            return ""
        return parts[1].rstrip("0123456789") if self.bioa_levels else parts[1]


ME3 = GameProfile(
    key="ME3", title="Mass Effect 3 (2012)", number=3, legendary=False, version=684, licensee=194,
    package_type_id=True,
    shared_packages=("Startup_INT", "Startup", "SFXGame", "Engine", "BioP_Global"),
)
LE1 = GameProfile(
    key="LE1", title="Mass Effect 1 (Legendary Edition)", number=1, legendary=True, version=684, licensee=171,
    package_type_id=False,
    shared_packages=("Startup_INT", "SFXGame", "Engine", "BIOC_Materials", "SFXWorldResources", "SFXVehicleResources"),
    le_folder="ME1",
)
LE2 = GameProfile(
    key="LE2", title="Mass Effect 2 (Legendary Edition)", number=2, legendary=True, version=684, licensee=168,
    package_type_id=False,
    # Startup_METR_Patch01_INT (a DLC's, always loaded) alone holds HMM_EYE_MASTER_OVRD_MAT, the
    # master of eyes in 94 packages; the other DLC startup packages hold nothing of the kind.
    shared_packages=("Startup_INT", "SFXGame", "Engine", "BioP_Global", "Startup_METR_Patch01_INT"),
    le_folder="ME2",
)
LE3 = GameProfile(
    key="LE3", title="Mass Effect 3 (Legendary Edition)", number=3, legendary=True, version=685, licensee=205,
    package_type_id=True,
    shared_packages=("Startup_INT", "Startup", "SFXGame", "Engine", "BioP_Global"),
    le_folder="ME3",
)

PROFILES: Tuple[GameProfile, ...] = (ME3, LE1, LE2, LE3)
PROFILE_BY_KEY: Dict[str, GameProfile] = {p.key: p for p in PROFILES}
_BY_VERSIONS: Dict[Tuple[int, int], GameProfile] = {(p.version, p.licensee): p for p in PROFILES}

# Other Mass Effect package versions, named in the error for a package that can't be read
_UNSUPPORTED: Dict[Tuple[int, int], str] = {
    (491, 1008): "Mass Effect 1 (2007)",
    (512, 130): "Mass Effect 2 (2010)",
}


class UnsupportedGameError(ValueError):
    """A package from a game or platform the importer has no profile for."""


def profile_for_versions(version: int, licensee: int, where: str = "") -> GameProfile:
    hit = _BY_VERSIONS.get((version, licensee))
    if hit is not None:
        return hit
    what = _UNSUPPORTED.get((version, licensee))
    at = f" in {where}" if where else ""
    if what:
        raise UnsupportedGameError(
            f"{what} packages (version {version}/{licensee}) are not supported{at}; "
            "use the Legendary Edition for the first two games"
        )
    raise UnsupportedGameError(f"Unknown package version {version}/{licensee}{at}")


def profile(key: str) -> GameProfile:
    """A profile by key; also accepts ME1 / ME2 for the Legendary Edition's first two games."""
    k = (key or "").upper()
    hit = PROFILE_BY_KEY.get(k) or PROFILE_BY_KEY.get({"ME1": "LE1", "ME2": "LE2"}.get(k, ""))
    if hit is None:
        raise KeyError(f"Unknown game {key!r}; expected one of {', '.join(PROFILE_BY_KEY)}")
    return hit


def read_header_versions(path: str) -> Optional[Tuple[int, int]]:
    """(version, licensee) from a package file's first bytes, or None if it is not a package."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return None
    if len(head) < 8:
        return None
    magic, version, licensee = struct.unpack("<IHH", head)
    return (version, licensee) if magic == PCC_MAGIC else None


@dataclass(frozen=True)
class GameInstall:
    profile: GameProfile
    biogame: str  # the folder holding CookedPCConsole (and DLC)
    game_dir: str  # its parent: holds Binaries next to BioGame

    @property
    def cooked(self) -> str:
        return os.path.join(self.biogame, "CookedPCConsole")

    @property
    def oodle_path(self) -> str:
        return os.path.join(self.game_dir, "Binaries", "Win64", OODLE_DLL)


def _child_dir(parent: str, name: str) -> str:
    """`parent/name` matched without regard to case (BIOGame / BioGame), or ''."""
    direct = os.path.join(parent, name)
    if os.path.isdir(direct):
        return direct
    try:
        for entry in os.listdir(parent):
            if entry.lower() == name.lower() and os.path.isdir(os.path.join(parent, entry)):
                return os.path.join(parent, entry)
    except OSError:
        pass
    return ""


def _install_at(biogame: str) -> Optional[GameInstall]:
    cooked = _child_dir(biogame, "CookedPCConsole")
    if not cooked:
        return None
    versions = None
    for probe in ("Core.pcc", "Engine.pcc", "SFXGame.pcc"):
        versions = read_header_versions(os.path.join(cooked, probe))
        if versions is not None:
            break
    if versions is None:
        try:
            names = sorted(n for n in os.listdir(cooked) if n.lower().endswith(".pcc"))
        except OSError:
            names = []
        for n in names[:8]:
            versions = read_header_versions(os.path.join(cooked, n))
            if versions is not None:
                break
    # A cooked folder with no package to read a version from is taken as Mass Effect 3
    hit = ME3 if versions is None else _BY_VERSIONS.get(versions)
    if hit is None:
        return None
    return GameInstall(profile=hit, biogame=biogame, game_dir=os.path.dirname(os.path.normpath(biogame)))


def find_installs(root: str) -> List[GameInstall]:
    """The games under `root`, in trilogy order.

    `root` may be a game folder (holding BIOGame), its BIOGame folder, a Legendary Edition
    folder (holding Game/ME1, Game/ME2, Game/ME3) or that Game folder.
    """
    root = os.path.normpath(root) if root else ""
    if not root or not os.path.isdir(root):
        return []
    # A single game: <root>/BIOGame/CookedPCConsole, or <root>/CookedPCConsole
    for biogame in (_child_dir(root, "BIOGame"), root):
        if biogame:
            hit = _install_at(biogame)
            if hit is not None:
                return [hit]
    # The Legendary Edition: <root>/Game/ME<n>/BioGame, or <root>/ME<n>/BioGame
    out: List[GameInstall] = []
    for base in (_child_dir(root, "Game"), root):
        if not base:
            continue
        for folder in ("ME1", "ME2", "ME3"):
            game_dir = _child_dir(base, folder)
            biogame = _child_dir(game_dir, "BioGame") if game_dir else ""
            hit = _install_at(biogame) if biogame else None
            if hit is not None:
                out.append(hit)
        if out:
            break
    return out


def install_containing(path: str) -> Optional[GameInstall]:
    """The install a package file lies in (the game of its nearest BIOGame folder), or None."""
    cur = os.path.dirname(os.path.abspath(path))
    for _ in range(8):
        if os.path.basename(cur).lower() == "biogame":
            return _install_at(cur)
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None


def pick_install(root: str, game: str = "") -> Optional[GameInstall]:
    """The install of `game` (a profile key, or ME1 / ME2 / ME3 for 'that game, either edition')
    under `root`. Without `game`: the only one there, or the third game when there are several."""
    found = find_installs(root)
    if not found:
        return None
    want = (game or "").upper()
    if want:
        for inst in found:
            if inst.profile.key == want:
                return inst
        if want in ("ME1", "ME2", "ME3"):
            for inst in found:
                if inst.profile.number == int(want[2]):
                    return inst
        return None
    if len(found) == 1:
        return found[0]
    return next((i for i in found if i.profile.number == 3), found[0])
