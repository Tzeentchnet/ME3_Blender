"""Oodle decompression for Legendary Edition packages and texture caches.

The Legendary Edition compresses its packages and textures with Oodle, a proprietary codec.
Each game ships the decoder as Binaries/Win64/oo2core_8_win64.dll, and that copy is what
this module loads (through ctypes; nothing is bundled). The library is found from the
OODLE_DLL environment variable, from a path registered with `register_library`, or next to
the game a package belongs to (`register_game_dir` / `find_library_near`).
"""

from __future__ import annotations

import ctypes
import os
import threading
from typing import List, Optional

from .game import OODLE_DLL

ENV_VAR = "OODLE_DLL"


class OodleUnavailableError(RuntimeError):
    """The Oodle library could not be found or loaded."""


_lock = threading.Lock()
_candidates: List[str] = []
_decompress = None
_loaded_from = ""


def register_library(path: str) -> None:
    """Add a path to try when loading the library (a later call wins over earlier ones)."""
    if path and path not in _candidates:
        _candidates.insert(0, path)


def register_game_dir(game_dir: str) -> None:
    """Register the library of a game folder (the one holding Binaries and BioGame)."""
    if game_dir:
        register_library(os.path.join(game_dir, "Binaries", "Win64", OODLE_DLL))


def find_library_near(path: str) -> str:
    """Walk up from a package path to a folder with Binaries/Win64/oo2core_8_win64.dll.

    Covers a game's own packages (<game>/BioGame/CookedPCConsole and DLC folders) and the
    other games of the same Legendary Edition install (<LE>/Game/ME<n>).
    """
    cur = os.path.dirname(os.path.abspath(path))
    for _ in range(8):
        cand = os.path.join(cur, "Binaries", "Win64", OODLE_DLL)
        if os.path.isfile(cand):
            return cand
        for sibling in ("ME1", "ME2", "ME3"):
            cand = os.path.join(cur, sibling, "Binaries", "Win64", OODLE_DLL)
            if os.path.isfile(cand):
                return cand
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return ""


def loaded_from() -> str:
    return _loaded_from


def _load():
    global _decompress, _loaded_from
    if _decompress is not None:
        return _decompress
    with _lock:
        if _decompress is not None:
            return _decompress
        tried: List[str] = []
        errors: List[str] = []
        paths = [os.environ.get(ENV_VAR, "")] + list(_candidates)
        for path in paths:
            if not path or path in tried:
                continue
            tried.append(path)
            if not os.path.isfile(path):
                continue
            try:
                lib = ctypes.CDLL(path)
                fn = lib.OodleLZ_Decompress
            except (OSError, AttributeError) as ex:
                errors.append(f"{path}: {ex}")
                continue
            fn.restype = ctypes.c_int64
            fn.argtypes = [
                ctypes.c_char_p, ctypes.c_int64,  # compressed buffer and size
                ctypes.c_char_p, ctypes.c_int64,  # output buffer and size
                ctypes.c_int, ctypes.c_int, ctypes.c_int,  # fuzz safe, check CRC, verbosity
                ctypes.c_void_p, ctypes.c_int64,  # decoder buffer base and size
                ctypes.c_void_p, ctypes.c_void_p,  # callback and its user data
                ctypes.c_void_p, ctypes.c_int64,  # decoder memory and size
                ctypes.c_int,  # thread phase
            ]
            _decompress = fn
            _loaded_from = path
            return fn
        detail = f" ({'; '.join(errors)})" if errors else ""
        raise OodleUnavailableError(
            f"Legendary Edition data is Oodle-compressed and needs the game's own {OODLE_DLL}, which was not "
            f"found{detail}. It is in <game>/Binaries/Win64 of each Legendary Edition game; set the game folder "
            f"in the add-on, or point the {ENV_VAR} environment variable at the file."
        )


def is_available() -> bool:
    try:
        _load()
    except OodleUnavailableError:
        return False
    return True


def decompress_into(data: bytes, out: bytearray, offset: int, uncompressed_size: int) -> None:
    """Decompress one Oodle block into out[offset : offset + uncompressed_size]."""
    fn = _load()
    if uncompressed_size <= 0:
        return
    target = (ctypes.c_char * uncompressed_size).from_buffer(out, offset)
    # ctypes releases the GIL around the call, so blocks decompress in parallel on threads
    got = fn(bytes(data), len(data), target, uncompressed_size, 0, 0, 0, None, 0, None, None, None, 0, 3)
    if got != uncompressed_size:
        raise ValueError(f"Oodle decompression failed: got {got} of {uncompressed_size} bytes")


def decompress(data: bytes, uncompressed_size: int) -> bytes:
    """Decompress one Oodle block to exactly `uncompressed_size` bytes."""
    out = bytearray(uncompressed_size)
    decompress_into(data, out, 0, uncompressed_size)
    return bytes(out)
