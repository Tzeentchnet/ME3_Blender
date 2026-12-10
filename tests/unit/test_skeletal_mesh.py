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
