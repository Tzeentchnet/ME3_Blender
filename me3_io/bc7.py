"""BC7 (BPTC) texture blocks: a NumPy decoder and an in-place green-channel inversion.

The Legendary Edition stores many colour textures and most normal maps as PF_BC7. Blender
reads BC7 DDS files itself, so the importer only decodes them when it needs pixels (cube
maps, tools). Normal maps need their green channel inverted (DirectX -> OpenGL); that is
done on the compressed blocks (`flip_green_blocks`), so they stay BC7.

Block layout per mode (bit 0 first): the mode number in unary, the partition, rotation
and index-selection bits, the endpoints channel by channel (all reds, all greens, all
blues, all alphas), the p-bits, then the indices. Partition and anchor tables are the
BC7 specification's.
"""

from __future__ import annotations

from typing import Dict, Tuple

import numpy as np

# mode: (subsets, partition bits, rotation bits, index selection bits, colour bits, alpha bits,
#        p-bits per endpoint, p-bits per subset, index bits, second index bits)
_MODES: Dict[int, Tuple[int, ...]] = {
    0: (3, 4, 0, 0, 4, 0, 1, 0, 3, 0),
    1: (2, 6, 0, 0, 6, 0, 0, 1, 3, 0),
    2: (3, 6, 0, 0, 5, 0, 0, 0, 2, 0),
    3: (2, 6, 0, 0, 7, 0, 1, 0, 2, 0),
    4: (1, 0, 2, 1, 5, 6, 0, 0, 2, 3),
    5: (1, 0, 2, 0, 7, 8, 0, 0, 2, 2),
    6: (1, 0, 0, 0, 7, 7, 1, 0, 4, 0),
    7: (2, 6, 0, 0, 5, 5, 1, 0, 2, 0),
}

_WEIGHTS = {
    2: np.array((0, 21, 43, 64), dtype=np.int32),
    3: np.array((0, 9, 18, 27, 37, 46, 55, 64), dtype=np.int32),
    4: np.array((0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64), dtype=np.int32),
}


def _table(*rows: str) -> np.ndarray:
    """64 partitions x 16 pixels: the subset of each pixel."""
    return np.array([int(c) for c in "".join(rows)], dtype=np.intp).reshape(64, 16)


_P2 = _table(
    "0011001100110011000100010001000101110111011101110001001100110111"
    "0000000100010011001101110111111100010011011111110000000100110111"
    "0000000000010011001101111111111100000001011111110000000000010111"
    "0001011111111111000000001111111100001111111111110000000000001111"
    "0000100011101111011100010000000000000000100011100111001100010000"
    "0011000100000000000010001100111000000000100011000111001100110001"
    "0011000100010000000010001000110001100110011001100011011001101100"
    "0001011111101000000011111111000001110001100011100011100110011100"
    "0101010101010101000011110000111101011010010110100011001111001100"
    "0011110000111100010101011010101001101001011010010101101010100101"
    "0111001111001110000100111100100000110010010011000011101111011100"
    "0110100110010110001111001100001101100110100110010000011001100000"
    "0100111001000000001001110010000000000010011100100000010011100100"
    "0110110010010011001101101100100101100011100111000011100111000110"
    "0110110011001001011000110011100101111110100000010001100011100111"
    "0000111100110011001100111111000000100010111011100100010001110111"
)
_P3 = _table(
    "0011001102212222000100112211222100002001221122110222002200110111"
    "0000000011221122001100110022002200220022111111110011001122112211"
    "0000000011112222000011111111222200001111222222220012001200120012"
    "0112011201120112012201220122012200110112112212220011200122002220"
    "0001001101121122011100112001220000001122112211220022002200221111"
    "0111011102220222000100012221222100000011012201220000110022102210"
    "0122012200110000001200121122222201101221122101100000011012211221"
    "0022110211020022011001102002222200110122012200110000200022112221"
    "0000000211221222022200220012001100110012002202220120012001200120"
    "0000111122220000012012012012012001202012120101200011220011220011"
    "0011112222000011010101012222222200000000212121210022112200221122"
    "0022001100220011022012210220122101012222222201010000212121212121"
    "0101010101012222022201110222011100021112000211120000211221122112"
    "0222011101110222000211121112000201100110011022220000000021122112"
    "0110011022222222002200110011002200221122112200220000000000002112"
    "0002000100020001022212220222122201012222222222220111201122012220"
)
_ANCHOR_2 = np.array((
    15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15,
    15,  2,  8,  2,  2,  8,  8, 15,  2,  8,  2,  2,  8,  8,  2,  2,
    15, 15,  6,  8,  2,  8, 15, 15,  2,  8,  2,  2,  2, 15, 15,  6,
     6,  2,  6,  8, 15, 15,  2,  2, 15, 15, 15, 15, 15,  2,  2, 15,
), dtype=np.intp)
_ANCHOR_3A = np.array((
     3,  3, 15, 15,  8,  3, 15, 15,  8,  8,  6,  6,  6,  5,  3,  3,
     3,  3,  8, 15,  3,  3,  6, 10,  5,  8,  8,  6,  8,  5, 15, 15,
     8, 15,  3,  5,  6, 10,  8, 15, 15,  3, 15,  5, 15, 15, 15, 15,
     3, 15,  5,  5,  5,  8,  5, 10,  5, 10,  8, 13, 15, 12,  3,  3,
), dtype=np.intp)
_ANCHOR_3B = np.array((
    15,  8,  8,  3, 15, 15,  3,  8, 15, 15, 15, 15, 15, 15, 15,  8,
    15,  8, 15,  3, 15,  8, 15,  8,  3, 15,  6, 10, 15, 15, 10,  8,
    15,  3, 15, 10, 10,  8,  9, 10,  6, 15,  8, 15,  3,  6,  6,  8,
    15,  3, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15,  3, 15, 15,  8,
), dtype=np.intp)


def _block_modes(blocks: np.ndarray) -> np.ndarray:
    """Mode of each block (the index of the lowest set bit of byte 0); 8 for the invalid byte 0."""
    b0 = blocks[:, 0].astype(np.int32)
    low = b0 & -b0
    mode = np.full(len(blocks), 8, dtype=np.int32)
    for m in range(8):
        mode[low == (1 << m)] = m
    return mode


def _decode_mode(bits: np.ndarray, mode: int) -> np.ndarray:
    """Decode the blocks of one mode. bits: (n, 128) uint8, bit 0 first. Returns (n, 16, 4) int32 RGBA."""
    ns, pb, rb, isb, cb, ab, epb, spb, ib, ib2 = _MODES[mode]
    n = len(bits)
    rows = np.arange(n)[:, None]
    pos = mode + 1

    def field(count: int) -> np.ndarray:
        nonlocal pos
        if count == 0:
            return np.zeros(n, dtype=np.int32)
        v = bits[:, pos:pos + count].astype(np.int32) @ (1 << np.arange(count, dtype=np.int32))
        pos += count
        return v

    part = field(pb)
    rot = field(rb)
    isel = field(isb)

    ne = 2 * ns
    ep = np.empty((n, ne, 4), dtype=np.int32)
    for c in range(3):
        for e in range(ne):
            ep[:, e, c] = field(cb)
    if ab:
        for e in range(ne):
            ep[:, e, 3] = field(ab)

    cprec, aprec = cb, ab
    if epb:
        for e in range(ne):
            p = field(1)
            ep[:, e, :3] = (ep[:, e, :3] << 1) | p[:, None]
            if ab:
                ep[:, e, 3] = (ep[:, e, 3] << 1) | p
        cprec += 1
        aprec += 1 if ab else 0
    elif spb:
        for s in range(ns):
            p = field(1)
            for e in (2 * s, 2 * s + 1):
                ep[:, e, :3] = (ep[:, e, :3] << 1) | p[:, None]
        cprec += 1
    # Expand to 8 bits by repeating the high bits
    ep[:, :, :3] = (ep[:, :, :3] << (8 - cprec)) | (ep[:, :, :3] >> (2 * cprec - 8))
    if ab:
        ep[:, :, 3] = (ep[:, :, 3] << (8 - aprec)) | (ep[:, :, 3] >> (2 * aprec - 8))
    else:
        ep[:, :, 3] = 255

    # Each subset's first pixel (its anchor) stores one index bit less
    anchor = np.zeros((n, 16), dtype=bool)
    anchor[:, 0] = True
    if ns == 1:
        subset = np.zeros((n, 16), dtype=np.intp)
    elif ns == 2:
        subset = _P2[part]
        anchor[rows[:, 0], _ANCHOR_2[part]] = True
    else:
        subset = _P3[part]
        anchor[rows[:, 0], _ANCHOR_3A[part]] = True
        anchor[rows[:, 0], _ANCHOR_3B[part]] = True

    def indices(nbits: int, anchors: np.ndarray) -> np.ndarray:
        nonlocal pos
        width = nbits - anchors.astype(np.int32)
        start = pos + np.cumsum(width, axis=1) - width
        idx = np.zeros((n, 16), dtype=np.int32)
        for k in range(nbits):
            bit = bits[rows, np.minimum(start + k, 127)].astype(np.int32)
            idx |= np.where(k < width, bit, 0) << k
        pos += 16 * nbits - int(anchors[0].sum())
        return idx

    idx1 = indices(ib, anchor)
    w1 = _WEIGHTS[ib][idx1]
    if ib2:
        first_only = np.zeros((n, 16), dtype=bool)
        first_only[:, 0] = True
        w2 = _WEIGHTS[ib2][indices(ib2, first_only)]
        if isb:
            swap = (isel == 1)[:, None]
            wc, wa = np.where(swap, w2, w1), np.where(swap, w1, w2)
        else:
            wc, wa = w1, w2
    else:
        wc = wa = w1

    e0 = ep[rows, subset * 2]
    e1 = ep[rows, subset * 2 + 1]
    px = np.empty((n, 16, 4), dtype=np.int32)
    px[:, :, :3] = ((64 - wc)[:, :, None] * e0[:, :, :3] + wc[:, :, None] * e1[:, :, :3] + 32) >> 6
    px[:, :, 3] = ((64 - wa) * e0[:, :, 3] + wa * e1[:, :, 3] + 32) >> 6

    if rb:  # rotation: alpha swapped with red, green or blue
        for r, ch in ((1, 0), (2, 1), (3, 2)):
            m = rot == r
            if np.any(m):
                a = px[m, :, 3].copy()
                px[m, :, 3] = px[m, :, ch]
                px[m, :, ch] = a
    return px


def decode_bc7(raw: bytes, width: int, height: int) -> np.ndarray:
    """Decode BC7 blocks to uint8 (height, width, 4) RGBA, top row first."""
    bw = max(1, (width + 3) // 4)
    bh = max(1, (height + 3) // 4)
    nblk = bw * bh
    blocks = np.frombuffer(raw, dtype=np.uint8)[: nblk * 16].reshape(nblk, 16)
    mode = _block_modes(blocks)
    out = np.zeros((nblk, 16, 4), dtype=np.uint8)
    for m in _MODES:
        sel = np.nonzero(mode == m)[0]
        if len(sel):
            bits = np.unpackbits(blocks[sel], axis=1, bitorder="little")
            out[sel] = _decode_mode(bits, m).astype(np.uint8)
    img = out.reshape(bh, bw, 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(bh * 4, bw * 4, 4)
    return np.ascontiguousarray(img[:height, :width])


# Where each mode keeps its green endpoints: (first bit, bit count). Modes 4 and 5 can rotate
# green into the alpha endpoints (rotation 2), stored at _ALPHA_FIELDS; their rotation bits
# start at _ROTATION_BIT.
_GREEN_FIELDS = {0: (29, 24), 1: (32, 24), 2: (39, 30), 3: (38, 28), 4: (18, 10), 5: (22, 14), 6: (21, 14), 7: (34, 20)}
_ALPHA_FIELDS = {4: (38, 12), 5: (50, 16)}
_ROTATION_BIT = {4: 5, 5: 6}


def _xor_field(words: np.ndarray, sel: np.ndarray, first: int, count: int) -> None:
    mask = ((1 << count) - 1) << first
    lo, hi = mask & 0xFFFFFFFFFFFFFFFF, mask >> 64
    if lo:
        words[sel, 0] ^= np.uint64(lo)
    if hi:
        words[sel, 1] ^= np.uint64(hi)


def flip_green_blocks(blocks: np.ndarray) -> None:
    """Invert the green channel of BC7 blocks in place (DirectX -> OpenGL normal maps).

    blocks: writable uint8 (n, 16). Every texel is a linear blend of two endpoints, so
    inverting the green endpoint bits inverts green in the whole block. Modes without
    p-bits (2, 4, 5: two thirds of the blocks of the game's normal maps) come out exact.
    A p-bit is the lowest bit of all channels of an endpoint and can't be inverted for
    green alone, so the other modes are off by one step of their endpoint precision: 1/255
    in modes 3 and 6, 2/255 in mode 1, 4/255 in mode 7 and 8/255 in mode 0.
    """
    words = blocks.view("<u8")  # (n, 2): bits 0-63 and 64-127
    mode = _block_modes(blocks)
    for m, (first, count) in _GREEN_FIELDS.items():
        sel = mode == m
        if not np.any(sel):
            continue
        if m in _ALPHA_FIELDS:
            rot = (blocks[:, 0] >> _ROTATION_BIT[m]) & 3
            in_alpha = sel & (rot == 2)
            if np.any(in_alpha):
                _xor_field(words, in_alpha, *_ALPHA_FIELDS[m])
            sel = sel & (rot != 2)
            if not np.any(sel):
                continue
        _xor_field(words, sel, first, count)
