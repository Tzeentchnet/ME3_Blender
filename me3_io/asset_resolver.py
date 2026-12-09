"""Asset and package index + cross-package Import resolver for Mass Effect 3."""

from __future__ import annotations

import os
from collections import OrderedDict
from typing import Dict, List, Optional, Tuple

from .package import ExportEntry, ME3Package
from .sfar import SfarArchive


class AssetResolver:
    """Indexes ME3 CookedPCConsole + DLC packages/TFCs and resolves cross-package Imports."""

    def __init__(self, me3_root: str, max_cached_packages: int = 48) -> None:
        self.me3_root = os.path.normpath(me3_root)
        self.max_cached_packages = max_cached_packages

        # lowercase stem (no ext) -> ("disk", full_path) | ("sfar", (SfarArchive, internal_path))
        self.pcc_index: Dict[str, Tuple[str, object]] = {}
        self.tfc_index: Dict[str, Tuple[str, object]] = {}
        self._sfars: List[SfarArchive] = []

        self._pkg_cache: OrderedDict[str, ME3Package] = OrderedDict()
        self._resolve_cache: Dict[Tuple[str, int], Optional[Tuple[ME3Package, ExportEntry]]] = {}

        if os.path.isdir(self.me3_root):
            self._scan_installation()

    def _scan_installation(self) -> None:
        biogame = os.path.join(self.me3_root, "BIOGame")
        if not os.path.isdir(biogame):
            # Also support user pointing directly at BIOGame
            if os.path.isdir(os.path.join(self.me3_root, "CookedPCConsole")):
                biogame = self.me3_root
            else:
                return

        cooked = os.path.join(biogame, "CookedPCConsole")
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
                        elif low.endswith(".tfc"):
                            stem = low[:-4]
                            self.tfc_index[stem] = ("disk", full)
                        elif low.endswith(".sfar"):
                            try:
                                sfar = SfarArchive(full)
                                self._sfars.append(sfar)
                                for p in sfar.list_files(".pcc"):
                                    base = os.path.splitext(os.path.basename(p))[0].lower()
                                    self.pcc_index.setdefault(base, ("sfar", (sfar, p)))
                                for p in sfar.list_files(".tfc"):
                                    base = os.path.splitext(os.path.basename(p))[0].lower()
                                    self.tfc_index.setdefault(base, ("sfar", (sfar, p)))
                            except Exception:
                                pass

    def _scan_dir(self, directory: str) -> None:
        for fn in os.listdir(directory):
            low = fn.lower()
            full = os.path.join(directory, fn)
            if low.endswith(".pcc"):
                self.pcc_index[low[:-4]] = ("disk", full)
            elif low.endswith(".tfc"):
                self.tfc_index[low[:-4]] = ("disk", full)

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

    def _put_cache(self, key: str, pkg: ME3Package) -> None:
        self._pkg_cache[key] = pkg
        self._pkg_cache.move_to_end(key)
        while len(self._pkg_cache) > self.max_cached_packages:
            self._pkg_cache.popitem(last=False)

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
        raw = sfar.read_file(internal_path)
        if raw is None:
            return None
        return raw[offset:offset + size]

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

        cache_key = (pkg.name.lower(), uindex)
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

        candidates: List[str] = []
        if root_pkg_name:
            candidates.append(root_pkg_name)
        if hint_packages:
            for h in hint_packages:
                if h not in candidates:
                    candidates.append(h)
        # Common shared ME3 packages
        for shared in ("Startup_INT", "Startup", "SFXGame", "Engine", "BioP_Global"):
            if shared not in candidates:
                candidates.append(shared)

        result: Optional[Tuple[ME3Package, ExportEntry]] = None
        for cand_name in candidates:
            if cand_name.lower() == pkg.name.lower():
                continue
            cand_pkg = self.get_package(cand_name)
            if cand_pkg is None:
                continue

            # Try exact full path, then subpath (without root Package name), then name+class match
            exp = cand_pkg.find_export_by_path(full_path)
            if exp is None and sub_path:
                exp = cand_pkg.find_export_by_path(sub_path)
            if exp is None:
                for e in cand_pkg.find_exports_by_class(target_cls):
                    ename = e.object_name if e.object_number == 0 else f"{e.object_name}_{e.object_number - 1}"
                    if ename.lower() == obj_name.lower():
                        exp = e
                        break
            if exp is not None:
                result = (cand_pkg, exp)
                break

        self._resolve_cache[cache_key] = result
        return result

    def list_level_packages(self) -> Tuple[List[str], List[str]]:
        """Return (persistent_biop_names, sublevel_bioa_biod_names)."""
        biop: List[str] = []
        subs: List[str] = []
        for stem in sorted(self.pcc_index.keys()):
            if "_loc_" in stem:
                continue
            if stem.startswith("biop_"):
                biop.append(stem)
            elif stem.startswith(("bioa_", "biod_")):
                subs.append(stem)
        return biop, subs
