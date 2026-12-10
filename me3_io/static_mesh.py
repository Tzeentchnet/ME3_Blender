"""Mass Effect 3 UStaticMesh (ver 684/194) parser."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np

from .binary_reader import BULKDATA_STORE_IN_SEPARATE_FILE, BULKDATA_UNUSED, BinaryReader
from .package import ExportEntry, ME3Package
from .properties import parse_export_properties


@dataclass(slots=True)
class MeshSection:
    material_uid: int
    first_index: int
    num_triangles: int
    material_index: int


@dataclass(slots=True)
class StaticMeshData:
    name: str
    full_path: str
    positions: np.ndarray        # float32 (N, 3)
    normals: np.ndarray          # float32 (N, 3)
    tangents: np.ndarray         # float32 (N, 3)
    uvs: List[np.ndarray]        # list of float32 (N, 2)
    colors: Optional[np.ndarray] # float32 (N, 4) or None
    indices: np.ndarray          # uint32 (M,)
    sections: List[MeshSection]
    lightmap_uv_index: int = 0   # LightMapCoordinateIndex: the UV channel baked light-maps use


def _unpack_packed_normals_vec(raw_u32: np.ndarray) -> np.ndarray:
    """Vectorized UE3 FPackedNormal (uint32) -> unit float32 (N, 3)."""
    bx = (raw_u32 & 0xFF).astype(np.float32) / 127.5 - 1.0
    by = ((raw_u32 >> 8) & 0xFF).astype(np.float32) / 127.5 - 1.0
    bz = ((raw_u32 >> 16) & 0xFF).astype(np.float32) / 127.5 - 1.0
    vec = np.stack((bx, by, bz), axis=1)
    norms = np.linalg.norm(vec, axis=1, keepdims=True)
    safe = np.where(norms > 1e-6, norms, 1.0)
    out = vec / safe
    # Fallback for zero normals
    zero_mask = norms[:, 0] <= 1e-6
    if np.any(zero_mask):
        out[zero_mask] = (0.0, 0.0, 1.0)
    return out


def _skip_bulk_data(r: BinaryReader) -> None:
    flags, _cnt, size_on_disk, _off = r.unpack("<iiii")
    if not (flags & BULKDATA_UNUSED) and not (flags & BULKDATA_STORE_IN_SEPARATE_FILE) and size_on_disk > 0:
        r.skip(size_on_disk)


def parse_static_mesh(pkg: ME3Package, exp: ExportEntry) -> StaticMeshData:
    """Parse LOD0 geometry, UVs, normals, vertex colors, and material sections from a StaticMesh export."""
    props, r = parse_export_properties(pkg, exp)
    lm_index = props.get("LightMapCoordinateIndex")

    # FBoxSphereBounds (28) + BodySetup (4)
    _bounds = r.read_box_sphere_bounds()
    _body_setup = r.read_i32()

    # kDOPTree: RootBound (6 floats = 24 bytes) + Nodes bulk + Triangles bulk
    r.skip(24)
    n_es, n_cnt = r.unpack("<ii")
    r.skip(n_es * n_cnt)
    t_es, t_cnt = r.unpack("<ii")
    r.skip(t_es * t_cnt)

    _internal_ver = r.read_i32()
    lod_count = r.read_i32()
    if lod_count <= 0:
        raise ValueError(f"StaticMesh {exp.object_name} has no LODs")

    # LOD0: RawTriangles bulk data
    _skip_bulk_data(r)

    # Elements
    elem_cnt = r.read_i32()
    sections: List[MeshSection] = []
    for _ in range(elem_cnt):
        mat_uid, _ec, _oec, _sh, first_idx, num_tris, _minv, _maxv, mat_idx, frag_cnt = r.unpack("<10i")
        if frag_cnt > 0:
            r.skip(frag_cnt * 8)
        _byte_flag = r.read_u8()
        sections.append(
            MeshSection(
                material_uid=mat_uid,
                first_index=first_idx,
                num_triangles=num_tris,
                material_index=mat_idx,
            )
        )

    # PositionVertexBuffer: Stride, NumVertices, unk(1), ElemSize, Count, data
    _p_stride, p_num, _p_unk, p_es, p_cnt = r.unpack("<5i")
    pos_bytes = r.read_bytes(p_es * p_cnt)
    positions = np.frombuffer(pos_bytes, dtype=np.float32).reshape(p_cnt, p_es // 4)[:, :3].copy()

    # VertexBuffer: NumTexCoords, Stride, NumVertices, bUseFullPrecisionUVs, unk, ElemSize, Count, data
    num_uv, v_stride, v_num, full_uv, _v_unk, v_es, v_cnt = r.unpack("<7i")
    v_bytes = r.read_bytes(v_es * v_cnt)
    v_arr = np.frombuffer(v_bytes, dtype=np.uint8).reshape(v_cnt, v_es)

    tan_x_u32 = np.frombuffer(np.ascontiguousarray(v_arr[:, 0:4]).tobytes(), dtype=np.uint32)
    tan_z_u32 = np.frombuffer(np.ascontiguousarray(v_arr[:, 4:8]).tobytes(), dtype=np.uint32)
    tangents = _unpack_packed_normals_vec(tan_x_u32)
    normals = _unpack_packed_normals_vec(tan_z_u32)

    uvs: List[np.ndarray] = []
    uv_off = 8
    uv_dt = np.float32 if full_uv else np.float16
    uv_step = 8 if full_uv else 4
    for u_idx in range(num_uv):
        start = uv_off + u_idx * uv_step
        if start + uv_step > v_es:
            break
        uv_raw = np.frombuffer(np.ascontiguousarray(v_arr[:, start:start + uv_step]).tobytes(), dtype=uv_dt)
        uvs.append(uv_raw.reshape(v_cnt, 2).astype(np.float32))

    # ColorVertexBuffer: Stride, NumVertices; if NumVertices > 0, also ElemSize, Count, data
    c_stride, c_num = r.unpack("<2i")
    colors: Optional[np.ndarray] = None
    if c_num > 0:
        c_es, c_cnt = r.unpack("<2i")
        if c_cnt > 0 and c_es >= 4:
            c_bytes = r.read_bytes(c_es * c_cnt)
            bgra = np.frombuffer(c_bytes, dtype=np.uint8).reshape(c_cnt, c_es)[:, :4].astype(np.float32) / 255.0
            colors = np.ascontiguousarray(bgra[:, [2, 1, 0, 3]])
        elif c_cnt > 0 and c_es > 0:
            r.skip(c_es * c_cnt)

    # Second (shadow/legacy) buffer: Stride, NumVertices (+ ElemSize, Count if NumVertices > 0, or always 4 ints when 4,0,4,0)
    s_stride, s_num, s_es, s_cnt = r.unpack("<4i")
    if s_cnt > 0 and s_es > 0:
        r.skip(s_es * s_cnt)

    _num_vertices_lod = r.read_i32()

    # IndexBuffer: ElemSize (2 or 4), Count
    idx_es, idx_cnt = r.unpack("<ii")
    idx_bytes = r.read_bytes(idx_es * idx_cnt)
    idx_dt = np.uint32 if idx_es == 4 else np.uint16
    indices = np.frombuffer(idx_bytes, dtype=idx_dt).astype(np.uint32).copy()

    return StaticMeshData(
        name=exp.object_name,
        full_path=pkg.get_full_object_path(exp.uindex),
        positions=positions,
        normals=normals,
        tangents=tangents,
        uvs=uvs,
        colors=colors,
        indices=indices,
        sections=sections,
        lightmap_uv_index=lm_index if isinstance(lm_index, int) and lm_index >= 0 else 0,
    )
