"""SkeletalMesh sockets from synthetic exports."""

import struct

from me3_io.package import ME3Package
from me3_io.skeletal_mesh import parse_skeletal_mesh_sockets
from synth import PccBuilder, Props


def _socket(b, cls, outer, name, bone, loc=None, rot=None):
    p = Props(b).name("SocketName", name).name("BoneName", bone)
    if loc is not None:
        p.struct("RelativeLocation", "Vector", struct.pack("<3f", *loc))
    if rot is not None:
        p.struct("RelativeRotation", "Rotator", struct.pack("<3i", *rot))
    return b.add_export(cls, "SkeletalMeshSocket", data=struct.pack("<i", 0) + p.end(), outer=outer)


def test_sockets_parse_with_defaults_and_skips():
    b = PccBuilder()
    cls_mesh = b.add_import("Engine", "Class", "SkeletalMesh")
    cls_sock = b.add_import("Engine", "Class", "SkeletalMeshSocket")
    mesh_uid = 1  # first export
    socks = [
        2,  # Socket_01 on Prop01, full transform
        3,  # Socket_Icon on the root, defaults for rotation
        4,  # repeat of Socket_01: skipped
        5,  # no bone name: skipped
        -1,  # an import: skipped
    ]
    mesh_props = Props(b).array("Sockets", len(socks), struct.pack(f"<{len(socks)}i", *socks)).end()
    b.add_export(cls_mesh, "Door_MDL", data=struct.pack("<i", 0) + mesh_props + b"\0" * 8)
    _socket(b, cls_sock, mesh_uid, "Socket_01", "Prop01", loc=(1.0, -2.0, 3.0), rot=(0, 16384, -8))
    _socket(b, cls_sock, mesh_uid, "Socket_Icon", "Root", loc=(22.5, 0.0, 150.0))
    _socket(b, cls_sock, mesh_uid, "socket_01", "Chest")
    _socket(b, cls_sock, mesh_uid, "Socket_NoBone", "None")
    pkg = ME3Package("Synth.pcc", raw_bytes=b.build())

    out = parse_skeletal_mesh_sockets(pkg, pkg.get_export(mesh_uid))
    assert [(s.name, s.bone_name) for s in out] == [("Socket_01", "Prop01"), ("Socket_Icon", "Root")]
    assert out[0].location == (1.0, -2.0, 3.0) and out[0].rotation == (0, 16384, -8)
    assert out[1].rotation == (0, 0, 0) and out[1].scale == (1.0, 1.0, 1.0)


def test_mesh_without_sockets():
    b = PccBuilder()
    cls_mesh = b.add_import("Engine", "Class", "SkeletalMesh")
    uid = b.add_export(cls_mesh, "Plain_MDL", data=struct.pack("<i", 0) + Props(b).end())
    pkg = ME3Package("Synth.pcc", raw_bytes=b.build())
    assert parse_skeletal_mesh_sockets(pkg, pkg.get_export(uid)) == []


def _section(first_tri, n_tris, slot, uid=0):
    from me3_io.static_mesh import MeshSection

    return MeshSection(material_uid=uid or slot + 1, first_index=first_tri * 3, num_triangles=n_tris, material_index=slot)


def test_split_by_dominant_bone_parts_and_sections():
    import numpy as np

    from me3_io.skeletal_mesh import split_by_dominant_bone

    # Six vertices: 0-2 rigid on bone 3, 3-5 blended between bones 1 and 3 (bone 1 heavier on two).
    bone_indices = np.array([[3, 0, 0, 0]] * 3 + [[1, 3, 0, 0]] * 3, dtype=np.int32)
    bone_weights = np.array(
        [[1, 0, 0, 0]] * 3 + [[0.7, 0.3, 0, 0], [0.6, 0.4, 0, 0], [0.5, 0.5, 0, 0]], dtype=np.float32
    )
    indices = np.array([
        0, 1, 2,  # bone 3, slot 1
        3, 4, 5,  # bone 1 (1.8 vs 1.2), slot 1
        0, 1, 2,  # bone 3, slot 2
        5, 5, 5,  # a tie (1.5 each): the lower bone, 1; slot 2
    ], dtype=np.uint32)
    sections = [_section(0, 2, 1), _section(2, 2, 2)]

    parts = split_by_dominant_bone(indices, bone_indices, bone_weights, sections)

    assert [p.bone_index for p in parts] == [1, 3]
    p1, p3 = parts
    assert p1.vertices.tolist() == [3, 4, 5]
    assert p1.indices.tolist() == [0, 1, 2, 2, 2, 2]
    assert p3.vertices.tolist() == [0, 1, 2]
    assert p3.indices.tolist() == [0, 1, 2, 0, 1, 2]
    # One triangle of each section per part, slots renumbered to the part's own (1, 2 -> 0, 1).
    for p in parts:
        assert [(s.first_index, s.num_triangles, s.material_index, s.material_uid) for s in p.sections] == [
            (0, 1, 0, 2), (3, 1, 1, 3),
        ]
    # The input sections are left alone.
    assert [s.material_index for s in sections] == [1, 2]


def test_split_by_dominant_bone_keeps_slots_when_sections_leave_gaps():
    import numpy as np

    from me3_io.skeletal_mesh import split_by_dominant_bone

    bone_indices = np.array([[0, 0, 0, 0]] * 3 + [[2, 0, 0, 0]] * 3, dtype=np.int32)
    bone_weights = np.array([[1, 0, 0, 0]] * 6, dtype=np.float32)
    indices = np.array([0, 1, 2, 3, 4, 5], dtype=np.uint32)
    parts = split_by_dominant_bone(indices, bone_indices, bone_weights, [_section(1, 1, 4)])

    assert [p.bone_index for p in parts] == [0, 2]
    assert parts[0].sections == []
    assert [(s.first_index, s.num_triangles, s.material_index) for s in parts[1].sections] == [(0, 1, 4)]
    assert split_by_dominant_bone(np.zeros(0, dtype=np.uint32), bone_indices, bone_weights, []) == []
