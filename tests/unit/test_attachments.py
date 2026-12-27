"""An actor's armour pieces (me3_io.attachments)."""

import struct

from me3_io.attachments import actor_pieces, is_damage_property
from me3_io.package import ME3Package
from me3_io.properties import parse_export_properties
from synth import PccBuilder, Props

NET = struct.pack("<i", 0)


class _Resolver:
    def resolve_object(self, pkg, uid):
        return (pkg, pkg.get_export(uid)) if uid > 0 else None


def _refs(*uids):
    return struct.pack(f"<{len(uids)}i", *uids)


def test_pieces_worn_at_the_start():
    b = PccBuilder()
    c = {n: b.add_import("Core", "Class", n) for n in (
        "SFXPawn_Atlas", "SFXModule_Armour", "SFXModule_Audio", "SFXArmourPiece", "StaticMesh", "SkeletalMesh")}

    def export(cls, name, props=None, archetype=0):
        return b.add_export(c[cls], name, NET + (props or Props(b)).end(), archetype=archetype)

    canopy, broken, plate = export("StaticMesh", "Canopy_MDL"), export("StaticMesh", "Broken_MDL"), export("SkeletalMesh", "Plate_MDL")
    p_canopy = export("SFXArmourPiece", "Piece0", Props(b).object("Mesh", canopy).object("DestroyedMesh", broken)
                      .name("AttachSocket", "Canopy_Socket").name("ArmourName", "Canopy"))
    p_plate = export("SFXArmourPiece", "Piece1", Props(b).object("Mesh", plate))
    p_off = export("SFXArmourPiece", "Piece2", Props(b).object("Mesh", canopy).bool("bStartsDetached", True))
    p_unseen = export("SFXArmourPiece", "Piece3", Props(b).object("Mesh", canopy).bool("bMeshStartsHidden", True))
    p_empty = export("SFXArmourPiece", "Piece4")
    armour = export("SFXModule_Armour", "Armour0",
                    Props(b).array("ActiveArmour", 5, _refs(p_canopy, p_plate, p_off, p_unseen, p_empty)))
    audio = export("SFXModule_Audio", "Audio0")
    base = export("SFXPawn_Atlas", "Atlas", Props(b).array("Modules", 2, _refs(audio, armour)))
    copy = export("SFXPawn_Atlas", "Atlas_Placed", archetype=base)
    pkg = ME3Package("SFXPawn_Atlas.pcc", raw_bytes=b.build())
    for uid in (base, copy):  # a copy leaves its modules to its archetype
        exp = pkg.get_export(uid)
        props, _ = parse_export_properties(pkg, exp)
        pieces = actor_pieces(pkg, exp, props, _Resolver())
        assert [(p.name, p.mesh_export.object_name, p.socket, p.skinned) for p in pieces] == [
            ("Canopy", "Canopy_MDL", "Canopy_Socket", False), ("Plate_MDL", "Plate_MDL", "", True)]
        assert pieces[1].scale == (1.0, 1.0, 1.0)


def test_damage_components():
    assert is_damage_property("PSC_BrokenCockpit") and is_damage_property("InvisShieldMesh")
    assert not is_damage_property("Mesh") and not is_damage_property("HeadMesh")
