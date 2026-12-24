"""Asset and package index + cross-package Import resolver for one Mass Effect game install."""

from __future__ import annotations

import os
from collections import OrderedDict
from contextlib import contextmanager
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

from . import oodle
from .diagnostics import IssueLog, note_issue
from .game import ME3, GameInstall, GameProfile, pick_install, profile as game_profile
from .package import ExportEntry, ME3Package
from .sfar import SfarArchive


class AssetResolver:
    """Indexes one game's CookedPCConsole + DLC packages/TFCs and resolves cross-package Imports.

    `me3_root` is a game folder (holding BIOGame), its BIOGame folder, or a Legendary Edition
    folder; there `game` (LE1 / LE2 / LE3, or ME1 / ME2 / ME3) picks which of its games, the
    third by default. `game` is the profile of the install found (see me3_io.game).
    """

    def __init__(self, me3_root: str, max_cached_packages: int = 48, game: str = "") -> None:
        self.me3_root = os.path.normpath(me3_root) if me3_root else ""
        self.max_cached_packages = max_cached_packages
        self.install: Optional[GameInstall] = pick_install(self.me3_root, game) if self.me3_root else None
        if self.install is not None:
            self.game: GameProfile = self.install.profile
        else:
            self.game = game_profile(game) if game else ME3

        # lowercase stem (no ext) -> ("disk", full_path) | ("sfar", (SfarArchive, internal_path))
        self.pcc_index: Dict[str, Tuple[str, object]] = {}
        self.tfc_index: Dict[str, Tuple[str, object]] = {}
        self._pcc_names: Dict[str, str] = {}  # lowercase stem -> stem as spelled on disk
        self._sfars: List[SfarArchive] = []

        self._pkg_cache: OrderedDict[str, ME3Package] = OrderedDict()
        self._cache_byte_budget = 0  # 0: limit by max_cached_packages (see large_cache)
        # Data derived from a package that outlives it in the cache (kind -> lower-cased package
        # name -> data): small indexes, such as a level's actor tags (matinee.map_tagged_actor),
        # that would otherwise mean loading the package again to ask it
        self.derived: Dict[str, Dict[str, object]] = {}
        # (package, uindex, hint key) -> result; misses are cached per hint set only.
        # (package, uindex, hints) for resolve_object; ("path", path, class, near, hints) for resolve_path
        self._resolve_cache: Dict[tuple, Optional[Tuple[ME3Package, ExportEntry]]] = {}

        # Packages searched for "virtual" imports (e.g. BioT_* texture packages that only
        # exist as exports cooked into level packages). Set via hint_scope().
        self._scope_hints: Tuple[str, ...] = ()
        self._scope_tables_only = False
        # Lazy cross-package index over hint packages. A full object path names the same
        # cooked asset in every package, so the first package indexed owns it. Bare
        # (name, class) matches are weaker and only count within the current hint set.
        self._indexed_pkgs: set = set()
        self._path_owner: Dict[str, str] = {}
        self._name_cls_owners: Dict[Tuple[str, str], List[str]] = {}

        # Failures recorded by parsers/builders during an import (see collect_issues()).
        self.issues: Optional[IssueLog] = None

        if self.install is not None:
            if self.game.legendary:
                oodle.register_game_dir(self.install.game_dir)
            self._scan_installation()

    def _scan_installation(self) -> None:
        biogame = self.install.biogame
        cooked = self.install.cooked
        if os.path.isdir(cooked):
            self._scan_dir(cooked)

        dlc_root = os.path.join(biogame, "DLC")
        if os.path.isdir(dlc_root):
            for entry in sorted(os.listdir(dlc_root)):
                dlc_dir = os.path.join(dlc_root, entry)
                if not os.path.isdir(dlc_dir) or entry.startswith("__"):
                    continue
                for root, _dirs, files in os.walk(dlc_dir):
                    for fn in files:
                        low = fn.lower()
                        full = os.path.join(root, fn)
                        if low.endswith(".pcc"):
                            stem = low[:-4]
                            self.pcc_index[stem] = ("disk", full)
                            self._pcc_names[stem] = fn[:-4]
                        elif low.endswith(".tfc"):
                            stem = low[:-4]
                            self.tfc_index[stem] = ("disk", full)
                        elif low.endswith(".sfar"):
                            try:
                                sfar = SfarArchive(full)
                                self._sfars.append(sfar)
                                for p in sfar.list_files(".pcc"):
                                    stem = os.path.splitext(os.path.basename(p))[0]
                                    if self.pcc_index.setdefault(stem.lower(), ("sfar", (sfar, p)))[0] == "sfar":
                                        self._pcc_names.setdefault(stem.lower(), stem)
                                for p in sfar.list_files(".tfc"):
                                    base = os.path.splitext(os.path.basename(p))[0].lower()
                                    self.tfc_index.setdefault(base, ("sfar", (sfar, p)))
                            except Exception as ex:  # skip unreadable DLC, keep scanning
                                print(f"[ME3] Skipping unreadable DLC archive {full}: {type(ex).__name__}: {ex}")

    def _scan_dir(self, directory: str) -> None:
        for fn in os.listdir(directory):
            low = fn.lower()
            full = os.path.join(directory, fn)
            if low.endswith(".pcc"):
                self.pcc_index[low[:-4]] = ("disk", full)
                self._pcc_names[low[:-4]] = fn[:-4]
            elif low.endswith(".tfc"):
                self.tfc_index[low[:-4]] = ("disk", full)

    def display_name(self, stem: str) -> str:
        """A package name as its file is spelled (BioP_Nor), from any casing of it."""
        return self._pcc_names.get(stem.lower(), stem)

    def register_extra_dir(self, directory: str) -> None:
        """Register an additional folder (e.g. directory of user-selected .pcc)."""
        if os.path.isdir(directory):
            for fn in os.listdir(directory):
                low = fn.lower()
                if low.endswith(".pcc"):
                    self.pcc_index.setdefault(low[:-4], ("disk", os.path.join(directory, fn)))
                elif low.endswith(".tfc"):
                    self.tfc_index.setdefault(low[:-4], ("disk", os.path.join(directory, fn)))

    def get_package(self, name_or_path: str) -> Optional[ME3Package]:
        if os.path.isfile(name_or_path):
            key = os.path.splitext(os.path.basename(name_or_path))[0].lower()
            cached = self._pkg_cache.get(key)
            if cached is not None:
                self._pkg_cache.move_to_end(key)
                return cached
            self.register_extra_dir(os.path.dirname(name_or_path))
            pkg = ME3Package(name_or_path)
            self._put_cache(key, pkg)
            return pkg

        key = os.path.splitext(os.path.basename(name_or_path))[0].lower()
        cached = self._pkg_cache.get(key)
        if cached is not None:
            self._pkg_cache.move_to_end(key)
            return cached

        loc = self.pcc_index.get(key)
        if loc is None:
            return None
        kind, payload = loc
        if kind == "disk":
            pkg = ME3Package(str(payload))
        else:
            sfar, internal_path = payload  # type: ignore[misc]
            raw = sfar.read_file(internal_path)
            if raw is None:
                return None
            pkg = ME3Package(internal_path, raw_bytes=raw)
        self._put_cache(key, pkg)
        return pkg

    @contextmanager
    def collect_issues(self) -> Iterator[IssueLog]:
        """Record non-fatal failures from parsers and builders into a fresh IssueLog."""
        prev = self.issues
        log = IssueLog()
        self.issues = log
        try:
            yield log
        finally:
            self.issues = prev

    @contextmanager
    def hint_scope(self, package_names: Iterable[str], tables_only: bool = False) -> Iterator[None]:
        """Search these packages (in order) when resolving imports inside the block.

        Use it around a level import with the persistent BioP_* package and its streaming
        sub-levels, which hold the cooked copies of BioT_*/BioG_* textures and materials.

        A level import opens all of them anyway. For an import that doesn't (one mesh of a map),
        `tables_only` looks through their name and export tables and opens only the package that
        holds the object: a map searched to its end for something no package has takes a second or
        two, not the half minute that reading 100 packages whole does. The game's shared packages
        are then asked for the object's path first, so a map is only searched for what they lack.
        """
        prev = self._scope_hints
        prev_tables = self._scope_tables_only
        self._scope_tables_only = tables_only
        merged: List[str] = list(prev)
        seen = {h.lower() for h in merged}
        for name in package_names:
            low = name.lower()
            if low not in seen:
                seen.add(low)
                merged.append(name)
        self._scope_hints = tuple(merged)
        try:
            yield
        finally:
            self._scope_hints = prev
            self._scope_tables_only = prev_tables

    def extend_hints(self, package_names: Iterable[str]) -> None:
        """Add packages to the current hint_scope, until it ends: the levels a hub level streams,
        found as a level import reads it."""
        merged = list(self._scope_hints)
        seen = {h.lower() for h in merged}
        for name in package_names:
            if name.lower() not in seen:
                seen.add(name.lower())
                merged.append(name)
        self._scope_hints = tuple(merged)

    def _read_tables(self, key: str) -> Optional[ME3Package]:
        """The package read for its tables only, outside the cache; None if missing or unreadable."""
        loc = self.pcc_index.get(key)
        if loc is None:
            return None
        kind, payload = loc
        try:
            if kind == "disk":
                return ME3Package(str(payload), tables_only=True)
            sfar, internal_path = payload  # type: ignore[misc]
            raw = sfar.read_file(internal_path)
            return ME3Package(internal_path, raw_bytes=raw, tables_only=True) if raw is not None else None
        except Exception as ex:
            note_issue(self, "package tables", self.display_name(key), ex)
            return None

    def _index_package(self, key: str, pkg: ME3Package) -> None:
        if key in self._indexed_pkgs:
            return
        self._indexed_pkgs.add(key)
        for exp in pkg.exports:
            if exp.class_name == "Package":
                continue
            ename = exp.object_name if exp.object_number == 0 else f"{exp.object_name}_{exp.object_number - 1}"
            owners = self._name_cls_owners.setdefault((ename.lower(), exp.class_name), [])
            if not owners or owners[-1] != key:
                owners.append(key)
        for path in pkg.export_paths():
            self._path_owner.setdefault(path, key)

    def _find_in_hints(
        self,
        hints: List[str],
        exclude: str,
        full_path: str,
        sub_path: str,
        obj_name: str,
        target_cls: str,
    ) -> Optional[Tuple[ME3Package, ExportEntry]]:
        """Look an object up across hint packages via the lazy path index.

        Packages are loaded and indexed one at a time, stopping as soon as the object is
        found, so a hit in the first hint (usually BioP_*) costs one package load.
        """
        full_l = full_path.lower()
        sub_l = sub_path.lower()
        name_key = (obj_name.lower(), target_cls)
        hint_keys = [os.path.splitext(os.path.basename(h))[0].lower() for h in hints]
        allowed = set(hint_keys)

        def _lookup() -> Optional[Tuple[ME3Package, ExportEntry]]:
            for path in (full_l, sub_l):
                owner = self._path_owner.get(path) if path else None
                if owner is not None and owner != exclude:
                    cand = self.get_package(owner)
                    exp = cand.find_export_by_path(path) if cand is not None else None
                    if exp is not None and exp.class_name == target_cls:
                        return cand, exp
            owner = next(
                (k for k in self._name_cls_owners.get(name_key, ()) if k in allowed and k != exclude), None
            )
            if owner is not None:
                cand = self.get_package(owner)
                if cand is not None:
                    for e in cand.find_exports_by_class(target_cls):
                        ename = e.object_name if e.object_number == 0 else f"{e.object_name}_{e.object_number - 1}"
                        if ename.lower() == name_key[0]:
                            return cand, e
            return None

        hit = _lookup()
        if hit is not None:
            return hit
        for h, key in zip(hints, hint_keys):
            if key in self._indexed_pkgs or key == exclude:
                continue
            if self._scope_tables_only and key not in self._pkg_cache:
                cand = self._read_tables(key)
            else:
                cand = self.get_package(h)
            if cand is None:
                self._indexed_pkgs.add(key)
                continue
            self._index_package(key, cand)
            hit = _lookup()
            if hit is not None:
                return hit
        return None

    def _put_cache(self, key: str, pkg: ME3Package) -> None:
        self._pkg_cache[key] = pkg
        self._pkg_cache.move_to_end(key)
        self._evict()

    # Between imports the cache keeps at most this many decompressed bytes, besides the package
    # count: 48 of the first game's layout packages (BIOA_NOR10_*_LAY, ~135 MiB each) held
    # ~1 GiB in every game's resolver after a conversation import.
    STEADY_BYTE_BUDGET = 512 << 20

    def _evict(self) -> None:
        budget = self._cache_byte_budget or self.STEADY_BYTE_BUDGET
        total = sum(p.buffer_size for p in self._pkg_cache.values())
        while len(self._pkg_cache) > 1 and total > budget:
            total -= self._pkg_cache.popitem(last=False)[1].buffer_size
        if not self._cache_byte_budget:
            while len(self._pkg_cache) > self.max_cached_packages:
                self._pkg_cache.popitem(last=False)

    @contextmanager
    def large_cache(self, max_bytes: int = 1 << 30) -> Iterator[None]:
        """Inside the block, bound the package cache by decompressed size instead of count.

        A level import touches every sub-level twice (once to index it for cross-package
        lookups, once to import it). With the 48-package cap a hub like BioP_Nor
        (116 packages, ~450 MiB) parsed everything twice. Afterwards the cache is trimmed
        back to max_cached_packages and STEADY_BYTE_BUDGET so the long-lived resolver stays small.
        """
        prev = self._cache_byte_budget
        self._cache_byte_budget = max_bytes
        try:
            yield
        finally:
            self._cache_byte_budget = prev
            self._evict()

    def read_tfc_slice(self, tfc_name: str, offset: int, size: int) -> Optional[bytes]:
        key = tfc_name.lower()
        if key.endswith(".tfc"):
            key = key[:-4]
        loc = self.tfc_index.get(key)
        if loc is None:
            return None
        kind, payload = loc
        if kind == "disk":
            with open(str(payload), "rb") as f:
                f.seek(offset)
                return f.read(size)
        sfar, internal_path = payload  # type: ignore[misc]
        return sfar.read_file_range(internal_path, offset, size)

    def resolve_object(
        self,
        pkg: ME3Package,
        uindex: int,
        hint_packages: Optional[List[str]] = None,
    ) -> Optional[Tuple[ME3Package, ExportEntry]]:
        if uindex == 0:
            return None
        if uindex > 0:
            exp = pkg.get_export(uindex)
            return (pkg, exp) if exp is not None else None

        hints: List[str] = list(dict.fromkeys((*(hint_packages or ()), *self._scope_hints)))
        cache_key = (pkg.name.lower(), uindex, tuple(h.lower() for h in hints))
        if cache_key in self._resolve_cache:
            return self._resolve_cache[cache_key]

        imp = pkg.get_import(uindex)
        if imp is None:
            self._resolve_cache[cache_key] = None
            return None

        full_path = pkg.get_full_object_path(uindex)
        parts = full_path.split(".")
        root_pkg_name = parts[0] if parts else ""
        sub_path = ".".join(parts[1:]) if len(parts) > 1 else ""
        obj_name = imp.object_name if imp.object_number == 0 else f"{imp.object_name}_{imp.object_number - 1}"
        target_cls = imp.class_name

        exclude = pkg.name.lower()
        search = (full_path, sub_path, obj_name, target_cls)
        # 1. A real package named like the import's root (e.g. SFXGame.pcc).
        result = self._search_packages([root_pkg_name] if root_pkg_name else [], exclude, *search)
        # 2. Hint packages (the level's BioP_* and sub-levels), via the lazy path index.
        if result is None and hints:
            if self._scope_tables_only:
                result = self._search_packages(self.game.shared_packages, exclude, *search, by_name=False)
            if result is None:
                result = self._find_in_hints(hints, exclude, *search)
        # 3. The game's shared packages.
        if result is None:
            result = self._search_packages(self.game.shared_packages, exclude, *search)

        self._resolve_cache[cache_key] = result
        return result

    def resolve_path(
        self,
        full_path: str,
        class_name: str,
        near: Optional[ME3Package] = None,
    ) -> Optional[Tuple[ME3Package, ExportEntry]]:
        """An object named by its full path (`BioT_LevelMaster.Tex.Rock_Diff`), as an import naming it
        would resolve: in `near` (the package that refers to it, which may hold a cooked copy), the
        package named like the path's root, the hint packages, then the game's shared packages."""
        parts = full_path.split(".")
        sub_path = ".".join(parts[1:])
        search = (full_path, sub_path, parts[-1], class_name)
        if near is not None:
            for path in (full_path, sub_path):
                exp = near.find_export_by_path(path) if path else None
                if exp is not None and exp.class_name == class_name:
                    return near, exp
        exclude = near.name.lower() if near is not None else ""
        cache_key = ("path", full_path.lower(), class_name, exclude, self._scope_hints)
        if cache_key in self._resolve_cache:
            return self._resolve_cache[cache_key]
        result = self._search_packages([parts[0]], exclude, *search)
        if result is None and self._scope_hints:
            if self._scope_tables_only:
                result = self._search_packages(self.game.shared_packages, exclude, *search, by_name=False)
            if result is None:
                result = self._find_in_hints(list(self._scope_hints), exclude, *search)
        if result is None:
            result = self._search_packages(self.game.shared_packages, exclude, *search)
        self._resolve_cache[cache_key] = result
        return result

    def _search_packages(
        self,
        names: Iterable[str],
        exclude: str,
        full_path: str,
        sub_path: str,
        obj_name: str,
        target_cls: str,
        by_name: bool = True,
    ) -> Optional[Tuple[ME3Package, ExportEntry]]:
        obj_low = obj_name.lower()
        for cand_name in names:
            if cand_name.lower() == exclude:
                continue
            cand_pkg = self.get_package(cand_name)
            if cand_pkg is None:
                continue
            # Exact full path, then sub-path (without root package name), then name + class.
            exp = cand_pkg.find_export_by_path(full_path)
            if exp is None and sub_path:
                exp = cand_pkg.find_export_by_path(sub_path)
            if exp is None and by_name:
                for e in cand_pkg.find_exports_by_class(target_cls):
                    ename = e.object_name if e.object_number == 0 else f"{e.object_name}_{e.object_number - 1}"
                    if ename.lower() == obj_low:
                        exp = e
                        break
            if exp is not None:
                return cand_pkg, exp
        return None

    def map_packages(self, package_name: str) -> List[str]:
        """The other level packages of the same map as `package_name` (BioD_ProEar_440Escape ->
        every BioA_ProEar* and BioD_ProEar*), the nearest names first: design levels before art
        levels, then by how much of the name they share.

        Cutscenes find actors by Tag across the map's loaded levels, and a BioP_*'s streaming
        list does not always name them (BioP_ProEar streams BioD_ProEar, which streams the rest)."""
        game = self.game
        low = package_name.lower()
        game_map = game.map_name(low)
        if not game_map:
            return []

        def shared(stem: str) -> int:
            n = 0
            for a, b in zip(stem, low):
                if a != b:
                    break
                n += 1
            return n

        found = [
            stem for stem in self.pcc_index
            if stem != low and game.is_sub_level(stem) and game.map_name(stem) == game_map
        ]
        found.sort(key=lambda stem: (not game.is_design_level(stem), -shared(stem), stem))
        return [self.display_name(stem) for stem in found]

    def persistent_parent(self, package_name: str) -> str:
        """The persistent level a sub-level belongs to, as its file is spelled, or ''.

        BioA_Nor_200 -> BioP_Nor, and with the map's name run into the rest,
        BioA_OmgHub100_Landing -> BioP_OmgHub (the longest that starts it). The first game: BIOA_NOR10_01_DSG -> BIOA_NOR00, and
        BIOA_UNC10_00_ART -> BIOA_UNC10 (the persistent level whose name starts the
        sub-level's, else the map's first)."""
        game = self.game
        low = package_name.lower()
        game_map = game.map_name(low)
        if not game_map or game.is_persistent_level(low):
            return ""
        if not game.bioa_levels:
            cand = f"biop_{game_map}"
            if cand not in self.pcc_index and game.is_sub_level(low):
                named = (s for s in self.pcc_index if game.is_persistent_level(s) and low[5:].startswith(s[5:]))
                cand = max(named, key=len, default="")
            return self.display_name(cand) if cand in self.pcc_index else ""
        cands = sorted(s for s in self.pcc_index if game.is_persistent_level(s) and game.map_name(s) == game_map)
        if not cands:
            return ""
        best = next((c for c in cands if low.startswith(c + "_")), cands[0])
        return self.display_name(best)

    def list_level_packages(self) -> Tuple[List[str], List[str]]:
        """Return (persistent level names, sub-level names), lower-case and sorted.

        BioP_* and BioA_* / BioD_* packages; for the first game, BIOA_<map>00 and its
        BIOA_<map>nn_* art, layout and design levels."""
        game = self.game
        persistent: List[str] = []
        subs: List[str] = []
        for stem in sorted(self.pcc_index.keys()):
            if game.is_persistent_level(stem):
                persistent.append(stem)
            elif game.is_sub_level(stem):
                subs.append(stem)
        return persistent, subs
