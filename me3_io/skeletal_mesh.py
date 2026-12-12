"""Mass Effect 3 USkeletalMesh (ver 684/194) parser."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

from .asset_resolver import AssetResolver
from .binary_reader import BULKDATA_STORE_IN_SEPARATE_FILE, BULKDATA_UNUSED
from .package import ExportEntry, ME3Package
from .properties import parse_export_properties
from .static_mesh import MeshSection, _unpack_packed_normals_vec


@dataclass(slots=True)
class RefBone:
    name: str
    parent_index: int
    position: Tuple[float, float, float]
    orientation: Tuple[float, float, float, float]  # (x, y, z, w)


@dataclass(slots=True)
class SkelChunk:
    base_vertex_index: int
    bone_map: List[int]
    num_rigid_verts: int
    num_soft_verts: int
    max_bone_influences: int


@dataclass(slots=True)
class SkeletalMeshData:
    name: str
    full_path: str
    materials: List[int]
    bones: List[RefBone]
    positions: np.ndarray        # float32 (N, 3)
    normals: np.ndarray          # float32 (N, 3)
    tangents: np.ndarray         # float32 (N, 3)
    uvs: List[np.ndarray]        # list of float32 (N, 2)
    bone_indices: np.ndarray     # int32 (N, 4) mapped to RefSkeleton bone index
    bone_weights: np.ndarray     # float32 (N, 4) normalized in [0, 1]
    indices: np.ndarray          # uint32 (M,)
    sections: List[MeshSection]


def _read_header_and_bones(pkg: ME3Package, exp: ExportEntry):
    """Read the binary up to and including the RefSkeleton. Returns (reader, materials, bones)."""
    _props, r = parse_export_properties(pkg, exp)

    _bounds = r.read_box_sphere_bounds()
    mat_cnt = r.read_i32()
    materials = [r.read_i32() for _ in range(mat_cnt)]

    _origin = r.read_vector()
    _rot_origin = r.read_rotator()

    bone_cnt = r.read_i32()
    bones: List[RefBone] = []
    for _ in range(bone_cnt):
        bname = str(pkg.read_fname(r))
        _bflags = r.read_u32()
        bori = r.read_quat()
        bpos = r.read_vector()
        _nchild = r.read_i32()
        parent_idx = r.read_i32()
        _bcolor = r.read_u32()
        bones.append(RefBone(name=bname, parent_index=parent_idx, position=bpos, orientation=bori))
    return r, materials, bones


@dataclass(slots=True)
class MeshSocket:
    """A SkeletalMeshSocket: a named attachment point relative to a bone (UE3 units)."""

    name: str
    bone_name: str
    location: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation: Tuple[int, int, int] = (0, 0, 0)  # FRotator (pitch, yaw, roll), 65536 = 360 degrees
    scale: Tuple[float, float, float] = (1.0, 1.0, 1.0)


def _vec3(v, default):
    return tuple(v) if isinstance(v, tuple) and len(v) == 3 else default


def parse_skeletal_mesh_sockets(pkg: ME3Package, exp: ExportEntry) -> List[MeshSocket]:
    """The mesh's Sockets (local SkeletalMeshSocket exports), in property order.

    Sockets without a socket or bone name are skipped, and so are repeats of a name.
    """
    props, _ = parse_export_properties(pkg, exp)
    out: List[MeshSocket] = []
    seen: set = set()
    for uid in props.get("Sockets", None) or ():
        s_exp = pkg.get_export(uid) if isinstance(uid, int) and uid > 0 else None
        if s_exp is None:
            continue
        sprops, _ = parse_export_properties(pkg, s_exp)
        name, bone = str(sprops.get("SocketName", "") or ""), str(sprops.get("BoneName", "") or "")
        if not name or name == "None" or not bone or bone == "None" or name.lower() in seen:
            continue
        seen.add(name.lower())
        out.append(
            MeshSocket(
                name=name,
                bone_name=bone,
                location=_vec3(sprops.get("RelativeLocation"), (0.0, 0.0, 0.0)),
                rotation=_vec3(sprops.get("RelativeRotation"), (0, 0, 0)),
                scale=_vec3(sprops.get("RelativeScale"), (1.0, 1.0, 1.0)),
            )
        )
    return out


def parse_skeletal_mesh_bone_names(pkg: ME3Package, exp: ExportEntry) -> List[str]:
    """Read only the RefSkeleton bone names (cheap: stops before the vertex data)."""
    return [b.name for b in _read_header_and_bones(pkg, exp)[2]]


# Every humanoid/creature character rig in ME3 (human, asari, turian, krogan, salarian,
# quarian, geth, ...) has both of these bones. Props, doors, vehicles, cloth and
# cinematic helpers rigged as SkeletalMeshes do not.
_CHARACTER_BONES = ("head", "pelvis")


def is_character_skeleton(bone_names: List[str]) -> bool:
    low = {n.lower() for n in bone_names}
    return all(b in low for b in _CHARACTER_BONES)


def parse_skeletal_mesh(pkg: ME3Package, exp: ExportEntry) -> SkeletalMeshData:
    """Parse RefSkeleton, LOD0 skinning, UVs, normals, indices, and material sections."""
    r, materials, bones = _read_header_and_bones(pkg, exp)

    _skel_depth = r.read_i32()
    lod_cnt = r.read_i32()
    if lod_cnt <= 0:
        raise ValueError(f"SkeletalMesh {exp.object_name} has no LODs")

    # LOD0 Sections
    sec_cnt = r.read_i32()
    raw_sections: List[Tuple[int, int, int, int]] = []
    for _ in range(sec_cnt):
        mat_idx, chunk_idx, base_idx, num_tris = r.unpack("<HHii")
        raw_sections.append((mat_idx, chunk_idx, base_idx, num_tris))

    # MultiSizeIndexContainer: ElemSize(4), Count(4)
    idx_es, idx_cnt = r.unpack("<ii")
    idx_bytes = r.read_bytes(idx_es * idx_cnt)
    idx_dt = np.uint32 if idx_es == 4 else np.uint16
    indices = np.frombuffer(idx_bytes, dtype=idx_dt).astype(np.uint32).copy()

    # LegacyShadowIndices (uint16 array)
    shadow_cnt = r.read_i32()
    if shadow_cnt > 0:
        r.skip(shadow_cnt * 2)

    # ActiveBoneIndices (uint16 array)
    active_cnt = r.read_i32()
    if active_cnt > 0:
        r.skip(active_cnt * 2)

    # Extra unused count (0 in cooked ME3)
    _unk0 = r.read_i32()

    # Chunks
    chunk_cnt = r.read_i32()
    chunks: List[SkelChunk] = []
    for _ in range(chunk_cnt):
        base_v, rcnt, scnt = r.unpack("<iii")
        if rcnt > 0:
            r.skip(rcnt * 48)
        if scnt > 0:
            r.skip(scnt * 64)
        bm_cnt = r.read_i32()
        bone_map = list(r.unpack(f"<{bm_cnt}H")) if bm_cnt > 0 else []
        num_rigid, num_soft, max_inf = r.unpack("<iii")
        chunks.append(
            SkelChunk(
                base_vertex_index=base_v,
                bone_map=bone_map,
                num_rigid_verts=num_rigid,
                num_soft_verts=num_soft,
                max_bone_influences=max_inf,
            )
        )

    _size_bytes, num_verts, _unk2, req_cnt = r.unpack("<4i")
    if req_cnt > 0:
        r.skip(req_cnt)  # RequiredBones uint8 array

    # RawPointIndices bulk data
    rp_flags, _rp_cnt, rp_sz, _rp_off = r.unpack("<4i")
    if not (rp_flags & BULKDATA_UNUSED) and not (rp_flags & BULKDATA_STORE_IN_SEPARATE_FILE) and rp_sz > 0:
        r.skip(rp_sz)

    # VertexBufferGPUSkin
    full_uv, packed_pos = r.unpack("<ii")
    ext = np.array(r.read_vector(), dtype=np.float32)
    orig = np.array(r.read_vector(), dtype=np.float32)
    stride, vcnt = r.unpack("<ii")

    v_bytes = r.read_bytes(stride * vcnt)
    v_arr = np.frombuffer(v_bytes, dtype=np.uint8).reshape(vcnt, stride)

    # Layout per vertex in ME3:
    # 0..3: TangentX (FPackedNormal)
    # 4..7: TangentZ (FPackedNormal -> Normal)
    # 8..11: InfluenceBones (4x uint8)
    # 12..15: InfluenceWeights (4x uint8)
    # 16..: Position (8 bytes packed int16*4 or 12 bytes float32*3)
    # after Pos: UVs (4 bytes float16*2 or 8 bytes float32*2 per UV channel)
    tan_x_u32 = np.frombuffer(np.ascontiguousarray(v_arr[:, 0:4]).tobytes(), dtype=np.uint32)
    tan_z_u32 = np.frombuffer(np.ascontiguousarray(v_arr[:, 4:8]).tobytes(), dtype=np.uint32)
    tangents = _unpack_packed_normals_vec(tan_x_u32)
    normals = _unpack_packed_normals_vec(tan_z_u32)

    local_bones = v_arr[:, 8:12].astype(np.int32).copy()
    raw_weights = v_arr[:, 12:16].astype(np.float32) / 255.0

    pos_off = 16
    if packed_pos:
        p16 = np.frombuffer(np.ascontiguousarray(v_arr[:, pos_off:pos_off + 8]).tobytes(), dtype=np.int16).reshape(vcnt, 4)
        positions = (p16[:, :3].astype(np.float32) / 32767.0) * ext[None, :] + orig[None, :]
        uv_off = pos_off + 8
    else:
        positions = np.frombuffer(np.ascontiguousarray(v_arr[:, pos_off:pos_off + 12]).tobytes(), dtype=np.float32).reshape(vcnt, 3).copy()
        uv_off = pos_off + 12

    uv_step = 8 if full_uv else 4
    uv_dt = np.float32 if full_uv else np.float16
    num_uv = max(0, (stride - uv_off) // uv_step)
    uvs: List[np.ndarray] = []
    for u_idx in range(num_uv):
        st = uv_off + u_idx * uv_step
        uv_raw = np.frombuffer(np.ascontiguousarray(v_arr[:, st:st + uv_step]).tobytes(), dtype=uv_dt)
        uvs.append(uv_raw.reshape(vcnt, 2).astype(np.float32))

    # Map chunk-local InfluenceBones through each chunk's BoneMap -> RefSkeleton index
    global_bones = np.zeros_like(local_bones)
    for c_idx, ch in enumerate(chunks):
        v_start = ch.base_vertex_index
        if c_idx + 1 < len(chunks):
            v_end = chunks[c_idx + 1].base_vertex_index
        else:
            v_end = vcnt
        v_end = min(v_end, vcnt)
        if v_start >= v_end or not ch.bone_map:
            continue
        bmap = np.array(ch.bone_map, dtype=np.int32)
        slice_b = np.clip(local_bones[v_start:v_end], 0, len(bmap) - 1)
        global_bones[v_start:v_end] = bmap[slice_b]

    sections = [
        MeshSection(
            material_uid=materials[mat_idx] if mat_idx < len(materials) else 0,
            first_index=base_idx,
            num_triangles=num_tris,
            material_index=mat_idx,
        )
        for mat_idx, _chunk_idx, base_idx, num_tris in raw_sections
    ]

    return SkeletalMeshData(
        name=exp.object_name,
        full_path=pkg.get_full_object_path(exp.uindex),
        materials=materials,
        bones=bones,
        positions=positions,
        normals=normals,
        tangents=tangents,
        uvs=uvs,
        bone_indices=global_bones,
        bone_weights=raw_weights,
        indices=indices,
        sections=sections,
    )


@dataclass(slots=True)
class MeshPart:
    """The triangles of a skinned mesh that one bone carries most (split_by_dominant_bone)."""

    bone_index: int
    vertices: np.ndarray         # int64 (V,) the mesh's vertices the part uses, ascending
    indices: np.ndarray          # uint32 (3T,) the part's triangles, as positions in `vertices`
    sections: List[MeshSection]  # the part's runs of triangles, in the mesh's order


def split_by_dominant_bone(
    indices: np.ndarray,
    bone_indices: np.ndarray,
    bone_weights: np.ndarray,
    sections: List[MeshSection],
) -> List[MeshPart]:
    """Split a skinned mesh into one part per bone: each triangle goes to the bone with the
    most weight summed over its three corners (a tie goes to the lower bone index). A rigid
    piece weighted to one bone (a mech's arm, a gun's magazine) becomes its own part; skin
    blended between bones is cut where the dominant bone changes.

    Triangles keep their order, so each section becomes one run of the part's triangles. When
    the sections cover every triangle, a part's material slots are renumbered to the slots it
    uses, in order; otherwise the slots are kept as they are (an uncovered triangle uses slot 0).
    Parts are ordered by bone index. A part's vertices keep their skin weights, so posing the
    parts deforms them as it did the whole mesh.
    """
    n_tris = len(indices) // 3
    if n_tris == 0 or len(bone_indices) == 0:
        return []
    tri = np.asarray(indices[: n_tris * 3], dtype=np.int64).reshape(n_tris, 3)
    corner_bones = np.asarray(bone_indices, dtype=np.int64)[tri].reshape(n_tris, -1)
    corner_weights = np.asarray(bone_weights, dtype=np.float64)[tri].reshape(n_tris, -1)
    corner_weights = np.where(corner_bones >= 0, corner_weights, 0.0)
    corner_bones = np.maximum(corner_bones, 0)
    n_bones = int(corner_bones.max()) + 1
    keys = np.arange(n_tris, dtype=np.int64)[:, None] * n_bones + corner_bones
    uniq, inverse = np.unique(keys.ravel(), return_inverse=True)
    sums = np.bincount(inverse, weights=corner_weights.ravel())
    uniq_tri = uniq // n_bones
    # Each triangle's heaviest bone: sort by triangle, then weight (heaviest first), then bone.
    order = np.lexsort((uniq % n_bones, -sums, uniq_tri))
    firsts = order[np.r_[True, uniq_tri[order][1:] != uniq_tri[order][:-1]]]
    tri_bone = (uniq[firsts] % n_bones).astype(np.int64)

    spans = []
    covered = np.zeros(n_tris, dtype=bool)
    for sec in sections:
        start = min(n_tris, max(0, sec.first_index // 3))
        end = min(n_tris, start + max(0, sec.num_triangles))
        spans.append((sec, start, end))
        covered[start:end] = True
    compact = bool(covered.all())

    parts: List[MeshPart] = []
    for bone in np.unique(tri_bone).tolist():
        mask = tri_bone == bone
        before = np.concatenate(([0], np.cumsum(mask)))
        part_tris = tri[mask]
        verts = np.unique(part_tris)
        part_sections: List[MeshSection] = []
        for sec, start, end in spans:
            count = int(before[end] - before[start])
            if count:
                part_sections.append(MeshSection(sec.material_uid, int(before[start]) * 3, count, sec.material_index))
        if compact:
            slots = {s: i for i, s in enumerate(sorted({s.material_index for s in part_sections}))}
            for s in part_sections:
                s.material_index = slots[s.material_index]
        parts.append(MeshPart(
            bone_index=int(bone),
            vertices=verts,
            indices=np.searchsorted(verts, part_tris).astype(np.uint32).ravel(),
            sections=part_sections,
        ))
    return parts


def resolve_skeletal_mesh_parents(
    pkg: ME3Package,
    resolver: Optional[AssetResolver] = None,
) -> Dict[int, int]:
    """Map child SkeletalMesh uindex -> parent SkeletalMesh uindex via ParentAnimComponent."""
    local_sk_uids = {e.uindex for e in pkg.find_exports_by_class("SkeletalMesh")}
    if len(local_sk_uids) < 2:
        return {}

    def _resolve_uindex(src_pkg: ME3Package, uid: int) -> Optional[Tuple[ME3Package, ExportEntry]]:
        if resolver is not None:
            res = resolver.resolve_object(src_pkg, uid)
            return res if res is not None and res[1] is not None else None
        if uid > 0:
            exp = src_pkg.get_export(uid)
            return (src_pkg, exp) if exp is not None else None
        return None

    def _resolve_smc_skeletal_mesh(c_exp: ExportEntry) -> Optional[int]:
        cur_pkg, cur_exp = pkg, c_exp
        for _ in range(5):
            try:
                props, _ = parse_export_properties(cur_pkg, cur_exp)
            except Exception:
                return None
            if "SkeletalMesh" in props:
                sk_uid = props.get("SkeletalMesh", 0)
                if not isinstance(sk_uid, int) or sk_uid == 0:
                    return None
                res = _resolve_uindex(cur_pkg, sk_uid)
                if (
                    res is not None
                    and res[0].name.lower() == pkg.name.lower()
                    and res[1].class_name == "SkeletalMesh"
                    and res[1].uindex in local_sk_uids
                ):
                    return res[1].uindex
                return None
            arch_uid = cur_exp.archetype_index
            if arch_uid == 0:
                return None
            ares = _resolve_uindex(cur_pkg, arch_uid)
            if ares is None:
                return None
            cur_pkg, cur_exp = ares
        return None

    smc_pac: Dict[int, int] = {}
    smc_sk: Dict[int, int] = {}
    for c_exp in pkg.find_exports_by_class("SkeletalMeshComponent"):
        try:
            cprops, _ = parse_export_properties(pkg, c_exp)
        except Exception:
            continue
        pac_uid = cprops.get("ParentAnimComponent", 0)
        if isinstance(pac_uid, int) and pac_uid > 0:
            smc_pac[c_exp.uindex] = pac_uid
        sk_uid = _resolve_smc_skeletal_mesh(c_exp)
        if sk_uid is not None:
            smc_sk[c_exp.uindex] = sk_uid

    child_to_parent: Dict[int, int] = {}
    for c_uid, pac_uid in smc_pac.items():
        c_sk = smc_sk.get(c_uid)
        if c_sk is None:
            continue
        best_parent_sk: Optional[int] = None
        cur: Optional[int] = pac_uid
        visited: set[int] = {c_uid}
        while cur is not None and cur not in visited:
            visited.add(cur)
            if cur in smc_sk:
                best_parent_sk = smc_sk[cur]
            cur = smc_pac.get(cur)
        if best_parent_sk is not None and best_parent_sk != c_sk:
            child_to_parent.setdefault(c_sk, best_parent_sk)

    # Guard against cycles in child_to_parent
    safe_parents: Dict[int, int] = {}
    for child, parent in child_to_parent.items():
        seen = {child}
        cur_p: Optional[int] = parent
        cyclic = False
        while cur_p is not None:
            if cur_p in seen:
                cyclic = True
                break
            seen.add(cur_p)
            cur_p = safe_parents.get(cur_p)
        if not cyclic:
            safe_parents[child] = parent

    return safe_parents
