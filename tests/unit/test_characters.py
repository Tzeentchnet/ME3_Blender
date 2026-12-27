"""Whole characters: which exports are templates, their names and groups (me3_io.characters)."""

import pytest

from me3_io import characters as ch
from me3_io.package import ME3Package
from synth import PccBuilder

CLASS_DEFAULT = 0x0000001000000000


@pytest.mark.parametrize(
    "path,game,label",
    [
        ("Char_Enemies.Archetypes.Cerberus.Atlas", "LE3", "Atlas"),
        ("BIOG_Geth_C.Geth.MIN_GethTrooper", "LE1", "Geth Trooper"),
        ("BIOA_STA_C.HMM.sta60_harkin", "LE1", "Harkin"),
        ("BIOG_Humanfemale_Hench_C.hench_humanFemale", "LE1", "Ashley"),
        ("BioHench_tali_02.hench_tali", "LE2", "Tali 2"),
        ("BioH_END_Mystic_01.hench_mystic_01", "LE2", "Samara 1"),
        ("BioChar_LitePawns.Skel_Asaris.Skel_Asari_Dead01", "LE2", "Asari Dead 01"),
        ("biochar_uncpack01_04.Lite_Pawns.Geth.BOS_GethPrime", "LE2", "Geth Prime - Boss"),
        ("BioChar_X.HMF_ARM_CTHb_d", "LE3", "HMF_ARM_CTHb_d"),  # says nothing in words: kept
    ],
)
def test_labels(path, game, label):
    assert ch.character_label(path, game) == label


def test_groups():
    def group(path, cls="SFXPawn_X", game="LE3"):
        return ch.character_group(path, cls, game)

    assert group("Char_Enemies.Archetypes.Cerberus.Atlas") == "Cerberus"
    assert group("BioHench_tali_02.hench_tali", "BioPawnChallengeScaledType", "LE2") == "Squad"
    assert group("BIOG_Geth_C.Geth.MIN_GethTrooper", "BioPawnChallengeScaledType", "LE1") == "Geth"
    assert group("BIOA_STA_C.HMM.sta60_harkin", "BioPawnChallengeScaledType", "LE1") == "NPCs: Citadel"
    assert group("BioChar_CitHub.Archetypes.cithub_hmm_con", "SFXStuntActor") == "NPCs: Citadel"
    # Its own name says more than its folder: a varren of the Blood Pack's
    assert group("BioChar_MercsBloodPack.MIN_Varren", "BioPawnChallengeScaledType", "LE2") == "Creatures"


def test_same_labels_are_told_apart():
    paths = [("Char_Hench.Ashley", 9), ("BioChar_Nor.nor_ashley", 3), ("BioChar_CitHub.cithub_ashley", 2)]
    labels = ch.tell_apart("Ashley", paths, "LE3")
    assert labels["Char_Hench.Ashley"] == "Ashley"  # the most used one, of no place, keeps the name
    assert len({v.lower() for v in labels.values()}) == 3
    assert labels["BioChar_CitHub.cithub_ashley"] == "Ashley (Citadel)"


def test_shared_label():
    assert ch.shared_label(["Atlas", "Atlas Unmanned"]) == "Atlas"
    assert ch.shared_label(["Harkin - Conversation"]) == "Harkin"
    assert ch.shared_label(["A", "B", "C", "D", "E"]) == ""  # everybody's: not theirs


def test_character_packages():
    assert ch.is_character_package("SFXPawn_Atlas") and ch.is_character_package("BIOG_Geth_C")
    assert not ch.is_character_package("BioD_CerMir_300Lab") and not ch.is_character_package("BIOA_STA60_DSG")


def test_template_exports():
    b = PccBuilder()
    c = {n: b.add_import("Core", "Class", n) for n in (
        "Package", "Level", "SFXPawn_Atlas", "SFXStuntActor", "BioPawnType", "SkeletalMeshComponent")}

    def actor(cls, name, outer, mesh=True, flags=0):
        uid = b.add_export(c[cls], name, b"\0" * 4, outer=outer, flags=flags)
        if mesh:
            b.add_export(c["SkeletalMeshComponent"], "SkeletalMeshComponent0", b"\0" * 4, outer=uid)

    folder = b.add_export(c["Package"], "Char_Enemies")
    actor("SFXPawn_Atlas", "Atlas", folder)
    actor("SFXPawn_Atlas", "Atlas_NoMesh", folder, mesh=False)
    actor("SFXPawn_Atlas", "Default__SFXPawn_Atlas", 0, flags=CLASS_DEFAULT)
    actor("SFXPawn_Atlas", "Atlas_Dummy", folder)
    actor("SFXPawn_Atlas", "Seeker", folder)  # drawn with effects alone
    actor("BioPawnType", "hench_tali", folder, mesh=False)  # its appearance names its meshes
    actor("SFXStuntActor", "Placed", b.add_export(c["Level"], "PersistentLevel", outer=folder))
    actor("SFXPawn_Atlas", "Base", b.add_export(c["Package"], "BIOG_CRB_Appr_L"))
    actor("SFXStuntActor", "Shepard", b.add_export(c["Package"], "BioChar_Player"))
    pkg = ME3Package("BioD_Test.pcc", raw_bytes=b.build())
    assert [e.object_name for e in ch.template_exports(pkg)] == ["Atlas", "hench_tali"]
    assert ch.template_ref(pkg, "Char_Enemies.Atlas").object_name == "Atlas"
    assert ch.template_ref(pkg, "BioD_Test.Char_Enemies.Atlas").object_name == "Atlas"
    assert ch.template_ref(pkg, "Char_Enemies.Nobody") is None
