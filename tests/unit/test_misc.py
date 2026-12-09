"""Manifest, diagnostics and binary reader basics."""

import os
import re
import struct
import tomllib

from me3_io.binary_reader import BinaryReader, decompress_ue3_blocks
from me3_io.diagnostics import IssueLog, note_issue

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_manifest():
    with open(os.path.join(ROOT, "blender_manifest.toml"), "rb") as f:
        m = tomllib.load(f)
    for key in ("schema_version", "id", "version", "name", "tagline", "maintainer", "type", "blender_version_min", "license"):
        assert m.get(key), key
    assert m["id"] == "io_scene_me3" and m["type"] == "add-on"
    assert re.fullmatch(r"\d+\.\d+\.\d+", m["version"])
    assert len(m["tagline"]) <= 64 and not m["tagline"].endswith(".")
    assert m["permissions"]["files"]
    assert "/tests/" in m["build"]["paths_exclude_pattern"]


def test_issue_log():
    log = IssueLog()
    log.add("texture", "Pkg.Tex", ValueError("bad"))
    log.add("texture", "Pkg.Tex2", ValueError("bad"))
    log.add("static mesh", "Pkg.Mesh", KeyError("x"))
    assert len(log) == 3 and log.summary() == "2 texture, 1 static mesh"

    class Owner:
        issues = IssueLog()

    note_issue(Owner, "material", "Pkg.Mat", RuntimeError("boom"))
    assert Owner.issues.entries == [("material", "Pkg.Mat", "RuntimeError: boom")]


def test_binary_reader_strings_and_bounds():
    data = struct.pack("<i", 4) + b"abc\0" + struct.pack("<i", -3) + "hé".encode("utf-16le") + b"\0\0"
    r = BinaryReader(data)
    assert r.read_fstring() == "abc" and r.read_fstring() == "hé"
    assert r.remaining() == 0


def test_ue3_compressed_blocks():
    import zlib

    payload = os.urandom(1000) + b"\0" * 300_000
    blk = 0x20000
    parts = [payload[i:i + blk] for i in range(0, len(payload), blk)]
    comp = [zlib.compress(p) for p in parts]
    raw = struct.pack("<IIII", 0x9E2A83C1, blk, sum(map(len, comp)), len(payload))
    raw += b"".join(struct.pack("<II", len(c), len(p)) for c, p in zip(comp, parts)) + b"".join(comp)
    assert decompress_ue3_blocks(raw) == payload
    assert decompress_ue3_blocks(zlib.compress(b"plain")) == b"plain"
