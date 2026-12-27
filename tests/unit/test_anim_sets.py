"""Animation sets: the third game's loose sets (AnimSequences cooked without their AnimSet),
listed and loaded beside AnimSets, indexed with their bone names, and matched to a rig."""

import struct

from me3_io import asset_index as ai
from me3_io.animation import anim_set_keys, list_anim_sets, load_anim_set, loose_set_name
from me3_io.package import ME3Package
from synth import PccBuilder, Props

FORCED = 1
NET = struct.pack("<i", 0)
HUMAN = ["God", "Root", "Pelvis", "Spine", "Neck", "Head", "LeftArm", "RightArm", "LeftLeg", "RightLeg"]
BRUTE = ["God", "Root", "Brute_Pelvis", "Brute_Spine", "Brute_Neck", "Brute_Head", "Brute_Claw", "Brute_Arm", "Brute_Leg"]


def _names(b, names):
    return b"".join(b.fname(n) for n in names)


def _pawn_package(brute_sequences=("CB_BoostDown_Enter", "CB_BoostDown_Land"), extra: int = 0) -> bytes:
    """A pawn package: an AnimSet with its sequence, a named loose set (<set>_BioAnimSetData)
    with one sequence, an unnamed one (BioAnimSetData_0) with the brute's sequences, and an
    unnamed BioAnimSetData that an AnimSet uses for its bones (not a loose set)."""
    b = PccBuilder()
    c_pkg = b.add_import("Core", "Class", "Package")
    c_set = b.add_import("Engine", "Class", "AnimSet")
    c_seq = b.add_import("Engine", "Class", "AnimSequence")
    c_data = b.add_import("SFXGame", "Class", "BioAnimSetData")

    def data(bones):
        return NET + Props(b).array("TrackBoneNames", len(bones), _names(b, bones)).end()

    def seq(name, data_uid):
        p = Props(b).name("SequenceName", name).int("NumFrames", 31).float("SequenceLength", 1.0)
        if name.startswith("ADD_"):
            p = p.bool("bIsAdditive", True)
        return NET + p.object("m_pBioAnimSetData", data_uid).end()

    hmm = b.add_export(c_pkg, "BIOG_HMM_CB_A", export_flags=FORCED)
    cbt = b.add_export(c_pkg, "RPR", outer=b.add_export(c_pkg, "BIOG_CBT_A", export_flags=FORCED))
    # An AnimSet and its sequence (uids fixed: the set points at the sequence after it)
    set_uid = len(b.exports) + 1
    b.add_export(c_set, "HMM_CB_PistolMelee", data=NET + Props(b).array("Sequences", 1, struct.pack("<i", set_uid + 1))
                 .array("TrackBoneNames", len(HUMAN), _names(b, HUMAN)).end(), outer=hmm)
    b.add_export(c_seq, "HMM_CB_PistolMelee_CB_Melee1", data=NET + Props(b).name("SequenceName", "CB_Melee1").end(), outer=hmm)
    # A named loose set
    draw = b.add_export(c_data, "HMM_CB_PistolDraw_BioAnimSetData", data=data(HUMAN), outer=hmm)
    b.add_export(c_seq, "HMM_CB_PistolDraw_CB_Draw", data=seq("CB_Draw", draw), outer=hmm)
    # An unnamed loose set: its name comes from its sequences
    brute = b.add_export(c_data, "BioAnimSetData", data=data(BRUTE), outer=cbt, number=1)
    for n in brute_sequences:
        b.add_export(c_seq, f"RPR_BRT_CB_Brute_{n}", data=seq(n, brute), outer=cbt)
    # An AnimSet's bone data, unnamed: no sequence points at it
    crowd = b.add_export(c_pkg, "BioChar_Crowds", export_flags=FORCED)
    b.add_export(c_data, "BioAnimSetData", data=data(HUMAN), outer=crowd, number=2)
    for i in range(extra):
        b.add_export(c_pkg, f"Filler{i}")
    return b.build(compressed=True)


def test_loose_set_name():
    assert loose_set_name("HMM_CB_PistolDraw_BioAnimSetData", []) == "HMM_CB_PistolDraw"
    seqs = [("RPR_BRT_CB_Brute_CB_BoostDown_Enter", "CB_BoostDown_Enter"), ("RPR_BRT_CB_Brute_CB_Land", "CB_Land"),
            ("Odd", "Other")]
    assert loose_set_name("BioAnimSetData_0", seqs) == "RPR_BRT_CB_Brute"
    assert loose_set_name("BioAnimSetData_3", [("Odd", "Other")]) == "BioAnimSetData_3"


def test_loose_sets_are_listed_and_loaded(tmp_path):
    path = tmp_path / "SFXPawn_Brute.pcc"
    path.write_bytes(_pawn_package())
    pkg = ME3Package(str(path))
    sets = list_anim_sets(pkg)
    assert [(a.name, a.loose, [s.sequence_name for s in a.sequences]) for a in sets] == [
        ("HMM_CB_PistolMelee", False, ["CB_Melee1"]),
        ("HMM_CB_PistolDraw", True, ["CB_Draw"]),
        ("RPR_BRT_CB_Brute", True, ["CB_BoostDown_Enter", "CB_BoostDown_Land"]),
    ]
    assert sets[0].track_bones == HUMAN and sets[2].track_bones == BRUTE
    assert sets[2].sequences[0].num_frames == 31
    assert anim_set_keys(pkg) == [a.uindex for a in sets]
    brute = load_anim_set(pkg, sets[2].uindex, only={"CB_BoostDown_Land"})
    assert brute.name == "RPR_BRT_CB_Brute" and brute.track_bone_names == BRUTE
    assert [s.sequence_name for s in brute.sequences] == ["CB_BoostDown_Land"]
    assert load_anim_set(pkg, sets[0].uindex).sequences[0].sequence_name == "CB_Melee1"


def test_additive_sequences_are_marked(tmp_path):
    # The game's flag, not the name, says that a sequence's keys are offsets (a flinch over the idle)
    path = tmp_path / "SFXPawn_Brute.pcc"
    path.write_bytes(_pawn_package(("CB_Idle", "ADD_DG_Light_HitReact1")))
    pkg = ME3Package(str(path))
    brute = next(a for a in list_anim_sets(pkg) if a.name == "RPR_BRT_CB_Brute")
    seqs = {s.sequence_name: s.additive for s in load_anim_set(pkg, brute.uindex).sequences}
    assert seqs == {"CB_Idle": False, "ADD_DG_Light_HitReact1": True}


class _Resolver:
    def __init__(self, folder, files):
        from me3_io.game import ME3

        self.me3_root = str(folder)
        self.game = ME3
        self.pcc_index, self._names, self._sfars = {}, {}, []
        for name, raw in files.items():
            p = folder / f"{name}.pcc"
            p.write_bytes(raw)
            self.pcc_index[name.lower()] = ("disk", str(p))
            self._names[name.lower()] = name

    def display_name(self, stem):
        return self._names.get(stem.lower(), stem)


def test_index_lists_loose_sets_with_their_bones(tmp_path):
    # The small package holds one brute sequence, the big one three: the set is listed from the big one
    files = {
        "SFXPawn_Brute": _pawn_package(("CB_A", "CB_B", "CB_C"), extra=300),
        "BioD_Small": _pawn_package(("CB_A",)),
    }
    index = ai.build_index(_Resolver(tmp_path, files), workers=2)
    assert not index.errors
    sets = {e.name: e for e in index.entries if e.kind == ai.KIND_ANIMSET}
    assert set(sets) == {"HMM_CB_PistolMelee", "HMM_CB_PistolDraw", "RPR_BRT_CB_Brute"}
    brute = sets["RPR_BRT_CB_Brute"]
    assert (brute.package, brute.sequences, brute.category) == ("SFXPawn_Brute", 3, "ANIMATION")
    assert index.rigs[brute.rig] == BRUTE
    assert sets["HMM_CB_PistolMelee"].package == "BioD_Small"  # an AnimSet: the smallest package
    assert sets["HMM_CB_PistolDraw"].rig == sets["HMM_CB_PistolMelee"].rig  # one rig, kept once
    again = ai.AssetIndex.from_json(index.to_json())
    assert again.rigs == index.rigs and [(e.name, e.rig, e.sequences) for e in again.entries] == [
        (e.name, e.rig, e.sequences) for e in index.entries
    ]
    # A rig finds the sets made for it
    assert {e.name for e, _ in ai.animsets_for_rig(index, BRUTE + ["Brute_Jaw"])} == {"RPR_BRT_CB_Brute"}
    assert {e.name for e, _ in ai.animsets_for_rig(index, HUMAN)} == {"HMM_CB_PistolMelee", "HMM_CB_PistolDraw"}


def test_set_fit():
    rig = set(HUMAN + [f"Face{i}" for i in range(40)])
    assert ai.set_fit(HUMAN, rig) == 1.0
    assert ai.set_fit(HUMAN + ["Tail1", "Tail2"], rig) == 10 / 12
    assert ai.set_fit(["Root"], rig) == 0.0  # a door's or a weapon's one bone on a character
    assert ai.set_fit(["Root", "Barrel"], {"Root", "Barrel", "Mag"}) == 1.0  # a weapon's on a weapon
    assert ai.set_fit(BRUTE, set(HUMAN)) == 0.0  # 2 of 9 tracks
    assert ai.set_fit([], rig) == 0.0
