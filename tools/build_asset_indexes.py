"""Build the asset indexes the add-on ships for the Legendary Edition's three games.

    python tools/build_asset_indexes.py <Mass Effect Legendary Edition folder> [out folder] [LE1 LE2 LE3]

Reads every package's tables of each game (as Scan Game Installation does the first time) and
writes `LE1.assets.xz`, `LE2.assets.xz` and `LE3.assets.xz` (LZMA JSON) into the out folder, by
default the add-on's `asset_indexes` folder. Build them from an unmodded install (no DLC_MOD_*
folders, no texture or mesh mods): a shipped index is used only by installs whose packages have
the same names and sizes (asset_index.content_signature). Run it again after changing
INDEX_VERSION, the categories, or anything else that changes what an index holds.
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from me3_io import asset_index as ai  # noqa: E402
from me3_io.asset_resolver import AssetResolver  # noqa: E402

GAMES = ("LE1", "LE2", "LE3")


def main() -> None:
    args = sys.argv[1:]
    games = [a.upper() for a in args if a.upper() in GAMES] or list(GAMES)
    paths = [a for a in args if a.upper() not in GAMES]
    if not paths:
        sys.exit(__doc__)
    root = paths[0]
    out = paths[1] if len(paths) > 1 else ai.SHIPPED_DIR
    for game in games:
        res = AssetResolver(root, game=game, max_cached_packages=1)
        if res.install is None or res.game.key != game:
            print(f"{game}: not found under {root}, skipped")
            continue
        mods = [d for d in os.listdir(os.path.join(res.install.biogame, "DLC")) if d.upper().startswith("DLC_MOD_")] \
            if os.path.isdir(os.path.join(res.install.biogame, "DLC")) else []
        if mods:
            print(f"{game}: mods installed ({', '.join(mods)}): the index would fit no unmodded install, skipped")
            continue
        t0 = time.perf_counter()
        index = ai.build_index(res, workers=4)
        dest = ai.save_shipped(index, out)
        print(
            f"{game}: {len(index.entries):,} assets, {len(index.packages)} level packages, {len(index.errors)} unreadable, "
            f"in {time.perf_counter() - t0:.0f} s -> {dest} ({os.path.getsize(dest) / 1e3:.0f} KB)"
        )
        for name, err in index.errors[:10]:
            print(f"  {name}: {err}")


if __name__ == "__main__":
    main()
