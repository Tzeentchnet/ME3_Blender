"""Repack LegendaryExplorer's material graph archives for the add-on.

    python tools/convert_graph_archives.py <folder with LE{1,2,3}MaterialGraphArchive.zip> [out folder]

The archives are in LegendaryExplorer's repository (Beta branch), under
LegendaryExplorer/LegendaryExplorerCore/Embedded/. They are Brotli-compressed, which Blender's Python
can't read; this writes `LE1.graphs.xz`, `LE2.graphs.xz` and `LE3.graphs.xz` (LZMA) into the out
folder, by default the add-on's `material_graphs` folder. Needs `pip install brotli`.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import brotli  # noqa: E402

from me3_io import material_graph  # noqa: E402


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    src = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "material_graphs")
    os.makedirs(out, exist_ok=True)
    for game in ("LE1", "LE2", "LE3"):
        zip_path = os.path.join(src, f"{game}MaterialGraphArchive.zip")
        if not os.path.isfile(zip_path):
            print(f"{game}: {zip_path} not found, skipped")
            continue
        dest = os.path.join(out, f"{game}.graphs.xz")
        count = material_graph.convert_lex_archive(zip_path, game, dest, brotli.decompress)
        print(f"{game}: {count} materials -> {dest} ({os.path.getsize(dest) / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
