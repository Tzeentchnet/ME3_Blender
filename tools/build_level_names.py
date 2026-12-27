"""Build the table of the levels' in-game names the add-on ships (me3_io/level_names.json).

    python tools/build_level_names.py <Mass Effect Legendary Edition folder> [out file]

Every name comes from the games' own English data (read 2026-12-27):

    first game   Engine.pcc's 2DA tables: GalaxyMap_Map and GalaxyMap_Planet (the galaxy map's
                 landing sites) and AreaMap_AreaMap (the areas a saved game is listed under), with
                 the strings of Startup_INT's BioTlkFile
    second game  Coalesced_INT.bin, [SFXGame.SFXSFHandler_Save] AreaData (the areas a saved game is
                 listed under), with the strings of the .tlk files; its DLC maps from the third
                 game's table, which lists them too
    third game   Coalesced.bin and the DLC's Default_DLC_*.bin, the same AreaData table; the
                 multiplayer maps from [SFXOnlineFoundation.SFXOnlineGameSettings] MasterMapList

MISSIONS adds the journal's name for the mission a map belongs to, and NAMES the few maps no table
names (or names badly). Each of these titles must be one of that game's own strings: the tool stops
at one that is not.
"""

import glob
import json
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from me3_io.asset_resolver import AssetResolver  # noqa: E402
from me3_io.level_names import TABLE_PATH, map_key  # noqa: E402
from me3_io.properties import parse_export_properties  # noqa: E402

NAMES = {
    "LE1": {
        "sta00": "Citadel", "pro00": "Eden Prime", "los00": "Ilos", "nor00": "Normandy", "end00": "Citadel Tower",
        "unc52": "Asteroid X57", "crd00": "Credits",
        # Areas whose save-game names differ by section
        "ice20": "Noveria: Port Hanshan", "ice50": "Noveria: Peak 15", "sta60": "Citadel: Upper Wards", "los10": "Ilos: Upper Ruins", "war20": "Feros: Zhu's Hope",
        "war40": "Feros: Prothean Skyway", "war50": "Feros: ExoGeni", "end20": "Citadel: Presidium",
    },
    "LE2": {},
    "LE3": {"citsim": "Armax Arsenal Arena", "citcas": "Silver Coast Casino"},
}

MISSIONS = {
    "LE1": {"unc52": "Bring Down the Sky", "end00": "Race Against Time"},
    "LE2": {
        "omgpra": "Dossier: The Professor", "omggra": "Dossier: Archangel", "prscva": "Dossier: The Convict",
        "jnkkga": "Dossier: The Warlord", "suntla": "Dossier: Tali", "twrasa": "Dossier: The Assassin",
        "twrmwa": "Dossier: The Justicar", "zyavtl": "Zaeed: The Price of Revenge", "ptymtl": "Kasumi: Stealing Memory",
        "citgrl": "Garrus: Eye for an Eye", "citasl": "Thane: Sins of the Father", "krokgl": "Grunt: Rite of Passage",
        "kroprl": "Mordin: Old Blood", "juncvl": "Jack: Subject Zero", "bchlml": "Jacob: The Gift of Greatness",
        "blbgtl": "Legion: A House Divided", "twrvxl": "Miranda: The Prodigal", "quatll": "Tali: Treason",
        "rprgta": "Reaper IFF", "endgm1": "Stop the Collectors", "endgm2": "Suicide Mission", "endgm3": "Suicide Mission",
        "exp1lvl1": "Lair of the Shadow Broker", "exp1lvl2": "Lair of the Shadow Broker", "exp1lvl3": "Lair of the Shadow Broker",
        "exp1lvl4": "Lair of the Shadow Broker", "exp1lvl5": "Lair of the Shadow Broker",
        "arvlvl1": "Arrival", "arvlvl2": "Arrival", "arvlvl3": "Arrival", "arvlvl4": "Arrival", "arvlvl5": "Arrival",
        "unc1base1": "Project Overlord", "unc1base2": "Project Overlord", "unc1base3": "Project Overlord",
        "unc1base4": "Project Overlord", "unc1explore": "Project Overlord",
    },
    "LE3": {
        "promar": "Priority: Mars", "procit": "Priority: The Citadel", "krogar": "Priority: Palaven",
        "kro001": "Priority: Sur'Kesh", "kro002": "Priority: Tuchanka", "cat001": "Priority: Eden Prime",
        "cat002": "Priority: Thessia", "cat003": "Priority: The Citadel", "cat004": "Priority: Cerberus Headquarters",
        "gth001": "Priority: Geth Dreadnought", "gth002": "Priority: Rannoch", "gthn7a": "Rannoch: Admiral Koris",
        "gthleg": "Rannoch: Geth Fighter Squadrons", "cermir": "Priority: Horizon", "cerjcb": "Arrae: Ex-Cerberus Scientists",
        "omgjck": "Grissom Academy: Emergency Evacuation", "krogru": "Attican Traverse: The Rachni",
        "citsam": "Kallini: Ardat-Yakshi Monastery", "kron7a": "Tuchanka: Turian Platoon", "kron7b": "Tuchanka: Bomb",
        "end001": "Priority: Earth", "end002": "Priority: Earth", "end003": "Priority: Earth",
        "spdish": "N7: Communication Hub", "spslum": "N7: Cerberus Abductions", "sptowr": "N7: Cerberus Attack",
        "spcer": "N7: Cerberus Lab", "sprctr": "N7: Fuel Reactors", "spnov": "N7: Cerberus Fighter Base",
    },
}


# -- strings ------------------------------------------------------------------------------------


def read_tlk(path):
    """A .tlk talk table (second and third game) -> {id: text}."""
    with open(path, "rb") as f:
        d = f.read()
    male, female, n_nodes, n_bytes = struct.unpack_from("<4i", d, 12)
    off = 28
    entries = [struct.unpack_from("<2i", d, off + 8 * i) for i in range(male + female)]
    off += 8 * (male + female)
    tree = [struct.unpack_from("<2i", d, off + 8 * i) for i in range(n_nodes)]
    off += 8 * n_nodes
    bits = d[off:off + n_bytes]
    out = {}
    for sid, bit in entries:
        if bit >= 0 and sid not in out:
            out[sid] = _huffman(tree, 0, bits, bit)
    return out


def _huffman(tree, root, bits, bit):
    """NUL-terminated text at a bit offset; a negative node is the leaf of character -1 - node."""
    chars = []
    while bit < len(bits) * 8:
        node = root
        while node >= 0:
            node = tree[node][(bits[bit >> 3] >> (bit & 7)) & 1]
            bit += 1
        if node == -1:
            break
        chars.append(chr(-1 - node))
    return "".join(chars)


def read_tlk_export(pkg, exp):
    """The first game's BioTlkFile: entries, a node list (leaf flag; a character or two children,
    the second one first) and one bit string per text."""
    props, _ = parse_export_properties(pkg, exp)
    d = bytes(pkg.get_export_bytes(exp))[props.binary_offset:]
    n = struct.unpack_from("<i", d, 0)[0]
    refs = [struct.unpack_from("<3i", d, 4 + 12 * i) for i in range(n)]
    off = 4 + 12 * n
    n_nodes = struct.unpack_from("<i", d, off)[0]
    off += 4
    nodes = []
    for _ in range(n_nodes):
        if d[off]:
            nodes.append(chr(struct.unpack_from("<H", d, off + 1)[0]))
            off += 3
        else:
            nodes.append(struct.unpack_from("<2H", d, off + 1))
            off += 5
    count = struct.unpack_from("<i", d, off)[0]
    off += 4
    texts = []
    for _ in range(count):
        length, size = struct.unpack_from("<2i", d, off)
        bits = d[off + 8:off + 8 + size]
        off += 8 + size
        chars, node, bit = [], 0, 0
        while len(chars) < length and bit < size * 8:
            node = nodes[node][1 - ((bits[bit >> 3] >> (bit & 7)) & 1)]
            bit += 1
            if isinstance(nodes[node], str):
                chars.append(nodes[node])
                node = 0
        texts.append("".join(chars).rstrip("\0"))
    return {sid: texts[i] for sid, flags, i in refs if flags and i < len(texts)}


def cooked_files(biogame, pattern):
    return sorted(glob.glob(os.path.join(biogame, "CookedPCConsole", pattern))) + sorted(
        glob.glob(os.path.join(biogame, "DLC", "*", "CookedPCConsole", pattern))
    )


def tlk_strings(biogame):
    out = {}
    for path in cooked_files(biogame, "*_INT.tlk"):
        for sid, text in read_tlk(path).items():
            out.setdefault(sid, text)
    return out


# -- configs and tables ---------------------------------------------------------------------------


def read_coalesced3(path):
    """(section, key, value) of the third game's Coalesced.bin / Default_DLC_*.bin."""
    with open(path, "rb") as f:
        d = f.read()
    if d[:4] != b"mrmf":
        return []
    str_size, huff_size, index_size = struct.unpack_from("<3i", d, 16)
    st = d[32:32 + str_size]
    names = []
    for i in range(struct.unpack_from("<i", st, 4)[0]):
        off = 8 + struct.unpack_from("<Ii", st, 8 + 8 * i)[1]
        size = struct.unpack_from("<H", st, off)[0]
        names.append(st[off + 2:off + 2 + size].decode("utf-8", "replace"))
    pos = 32 + str_size
    tree = [struct.unpack_from("<2i", d, pos + 2 + 8 * i) for i in range(struct.unpack_from("<H", d, pos)[0])]
    pos += huff_size
    idx = d[pos:pos + index_size]
    bits = d[pos + index_size + 4:]

    def children(at):
        for i in range(struct.unpack_from("<H", idx, at)[0]):
            name, off = struct.unpack_from("<Hi", idx, at + 2 + 6 * i)
            yield names[name], at + off

    out = []
    for _file, file_at in children(0):
        for section, section_at in children(file_at):
            for key, key_at in children(section_at):
                for i in range(struct.unpack_from("<H", idx, key_at)[0]):
                    item = struct.unpack_from("<i", idx, key_at + 2 + 4 * i)[0]
                    if (item >> 29) & 7 != 1:  # 1: a key with no value
                        out.append((section, key, _huffman(tree, len(tree) - 1, bits, item & 0x1FFFFFFF)))
    return out


def read_2da(pkg, name):
    """The rows of one of the first game's Bio2DA tables: [(row number, {column: value})]."""
    exp = max((e for e in pkg.exports if e.object_name == name), key=lambda e: e.serial_size)
    props, _ = parse_export_properties(pkg, exp)
    d = bytes(pkg.get_export_bytes(exp))
    pos = props.binary_offset

    def i32():
        nonlocal pos
        pos += 4
        return struct.unpack_from("<i", d, pos - 4)[0]

    def fname():
        i, n = i32(), i32()
        return pkg.names[i] if n == 0 else f"{pkg.names[i]}_{n - 1}"

    def cell():
        nonlocal pos
        kind = d[pos]
        pos += 1
        if kind == 0:
            return i32()
        if kind == 1:
            return fname()
        pos += 4
        return struct.unpack_from("<f", d, pos - 4)[0]

    count = i32()
    if count > 0:  # every cell in order
        cells = {i: cell() for i in range(count)}
        columns_n = i32() or i32()
    else:  # only the filled cells, each with its number
        cells = {}
        for _ in range(i32()):
            i = i32()
            cells[i] = cell()
        columns_n = i32()
    columns = {}
    for _ in range(columns_n):
        c = fname()
        columns[i32()] = c
    rows = props.get("m_lstRowNumbers") or range(max(cells) // columns_n + 1)
    return [(row, {c: cells.get(i * columns_n + j) for j, c in columns.items()}) for i, row in enumerate(rows)]


# -- the games ------------------------------------------------------------------------------------


def common_name(names):
    """What an area's save-game names share: "Feros: Thorian Lair Level 1..5" -> "Feros: Thorian Lair"."""
    words = [n.split() for n in names]
    shared = []
    for group in zip(*words):
        if len(set(group)) > 1:
            break
        shared.append(group[0])
    text = " ".join(shared)
    return re.sub(r"( Level)?:?$", "", text) if len(set(names)) > 1 else text


def names_le1(res):
    startup = res.get_package("Startup_INT")
    texts = read_tlk_export(startup, next(e for e in startup.exports if e.class_name == "BioTlkFile"))
    engine = res.get_package("Engine")
    maps = {row: str(c["Map"]) for row, c in read_2da(engine, "GalaxyMap_Map") if c.get("Map")}
    out = {}
    areas = {}
    for _row, c in read_2da(engine, "AreaMap_AreaMap"):
        m = re.match(r"(?i)map([a-z]+\d+)(_\d+)?$", str(c.get("Label") or ""))
        text = texts.get(c.get("Title"), "")
        if m and text:
            areas.setdefault(m.group(1).lower(), []).append((m.group(2) is None, text))
    for area, names in areas.items():
        name = next((n for whole, n in names if whole), "") or common_name([n for _w, n in names])
        if name:
            out[area] = name
    for _row, c in read_2da(engine, "GalaxyMap_Planet"):
        level = maps.get(c.get("Map"))
        text = texts.get(c.get("Name"), "")
        # Map 0 is every planet with no landing site
        if level and c.get("Map") and text:
            out[map_key("LE1", level)] = text
    return out, texts


_AREA_RE = re.compile(r'(?i)AreaName\s*=\s*"?(\w+)"?.*?AreaStrref\s*=\s*"?\$?(\d+)')


def area_names(values, texts):
    out = {}
    for value in values:
        m = _AREA_RE.search(value)
        if m and texts.get(int(m.group(2))):
            out[m.group(1)] = texts[int(m.group(2))]
    return out


def names_le2(res):
    biogame = res.install.biogame
    texts = tlk_strings(biogame)
    values = []
    for path in cooked_files(biogame, "Coalesced_INT.bin") + sorted(glob.glob(os.path.join(biogame, "Config", "PC", "Cooked", "Coalesced_INT.bin"))):
        with open(path, "rb") as f:
            raw = f.read()
        # Its strings are UTF-16 with their lengths between them
        for start in (0, 1):
            text = raw[start:len(raw) - ((len(raw) - start) % 2)].decode("utf-16-le", "replace")
            values += re.findall(r"\(\s*AreaName[^()]*\)", text)
    return {map_key("LE2", k): v for k, v in area_names(values, texts).items()}, texts


def names_le3(res):
    biogame = res.install.biogame
    texts = tlk_strings(biogame)
    areas, multiplayer = [], {}
    for path in cooked_files(biogame, "Coalesced.bin") + cooked_files(biogame, "Default_DLC_*.bin"):
        for section, key, value in read_coalesced3(path):
            if section.lower() == "sfxgame.sfxsfhandler_save" and key.lower() == "areadata":
                areas.append(value)
            elif key.lower() == "mastermaplist":
                name = re.search(r"(?i)\b(biop_\w+)", value)
                text = re.search(r"(?i)PrettyName\s*=\s*\"?\$?(\d+)", value)
                if name and text and texts.get(int(text.group(1))):
                    multiplayer[map_key("LE3", name.group(1))] = texts[int(text.group(1))]
    out = {map_key("LE3", k): v for k, v in area_names(areas, texts).items()}
    out.update(multiplayer)
    return out, texts


def main():
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    table, le3_names = {}, {}
    for game, read in (("LE3", names_le3), ("LE1", names_le1), ("LE2", names_le2)):
        res = AssetResolver(args[0], game=game, max_cached_packages=2)
        if res.install is None or res.game.key != game:
            sys.exit(f"{game}: not found under {args[0]}")
        names, texts = read(res)
        if game == "LE3":
            le3_names = dict(names)
        elif game == "LE2":
            # Its DLC maps are missing from its own table; the third game's lists them ("Omega: ...",
            # where the second game writes "Omega - ...")
            for key, text in le3_names.items():
                if key not in names and key != "nor":
                    names[key] = text.replace(": ", " - ", 1)
        # Only maps this game has: the third game's table still lists the second game's
        installed = {map_key(game, stem) for stem in res.pcc_index if res.game.is_persistent_level(stem) or res.game.is_sub_level(stem)}
        known = {t.strip() for t in texts.values()}
        joined = "\n".join(known)
        for extra in (NAMES[game], MISSIONS[game]):
            for key, text in extra.items():
                if text not in known and text not in joined:
                    sys.exit(f"{game}: no string of the game reads {text!r} ({key})")
        names.update(NAMES[game])
        table[game] = {
            key: [" ".join(names.get(key, "").split()), MISSIONS[game].get(key, "")]
            for key in sorted(set(names) | set(MISSIONS[game]))
            if key in installed
        }
        maps = {map_key(game, stem) for stem in res.pcc_index if res.game.is_persistent_level(stem)}
        print(f"{game}: {len(table[game])} names; maps without one: {', '.join(sorted(maps - set(table[game]))) or 'none'}")
    table = {game: table[game] for game in sorted(table)}
    dest = args[1] if len(args) > 1 else TABLE_PATH
    with open(dest, "w", encoding="utf-8", newline="\n") as f:
        json.dump(table, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(dest)


if __name__ == "__main__":
    main()
