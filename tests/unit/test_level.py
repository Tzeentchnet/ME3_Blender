"""Streaming sub-level selection and package name lookup."""

from me3_io.asset_resolver import AssetResolver
from me3_io.level import StreamingLevelRef, select_streaming_levels


def _refs(*names):
    return [StreamingLevelRef(package_name=n, offset=(float(i), 0.0, 0.0)) for i, n in enumerate(names)]


REFS = _refs("BioP_Nor", "BioA_Nor_100", "BioD_Nor_100", "BioA_Nor_100_LOC_INT", "BioS_Nor", "bioa_nor_100", "BioH_Nor_Liara")


def _names(refs):
    return [r.package_name for r in refs]


def test_default_selection_drops_root_repeats_loc_and_bios():
    assert _names(select_streaming_levels(REFS, "BioP_Nor")) == ["BioA_Nor_100", "BioD_Nor_100", "BioH_Nor_Liara"]


def test_design_levels_switch():
    assert _names(select_streaming_levels(REFS, "biop_nor", include_design_levels=False)) == ["BioA_Nor_100", "BioH_Nor_Liara"]


def test_checklist_overrides_design_switch():
    only = frozenset({"biod_nor_100", "bios_nor"})
    # BioS_* stays out even when ticked; the BioD tick wins over include_design_levels.
    assert _names(select_streaming_levels(REFS, "BioP_Nor", include_design_levels=False, only=only)) == ["BioD_Nor_100"]
    assert select_streaming_levels(REFS, "BioP_Nor", only=frozenset()) == []


def test_offsets_kept_and_cap():
    sel = select_streaming_levels(REFS, "BioP_Nor", max_levels=3)
    assert _names(sel) == ["BioA_Nor_100", "BioD_Nor_100"]
    assert sel[0].offset == (1.0, 0.0, 0.0)


def test_display_name_keeps_file_spelling(tmp_path):
    cooked = tmp_path / "BIOGame" / "CookedPCConsole"
    cooked.mkdir(parents=True)
    (cooked / "BioP_Nor.pcc").write_bytes(b"")
    res = AssetResolver(str(tmp_path))
    assert res.list_level_packages() == (["biop_nor"], [])
    assert res.display_name("biop_nor") == "BioP_Nor"
    assert res.display_name("BIOP_NOR") == "BioP_Nor"
    assert res.display_name("unknown_pkg") == "unknown_pkg"


def test_map_packages(tmp_path):
    cooked = tmp_path / "BIOGame" / "CookedPCConsole"
    cooked.mkdir(parents=True)
    for n in ("BioP_ProEar", "BioA_ProEar_400", "BioD_ProEar_400", "BioD_ProEar_440Escape", "BioD_ProEar_440Escape_LOC_INT",
              "BioD_ProEar_500", "BioD_ProEarth_100", "BioD_Nor_100", "BioD_ProEar"):
        (cooked / f"{n}.pcc").write_bytes(b"")
    res = AssetResolver(str(tmp_path))
    # The same map's design levels by how much of the name they share, then its art levels
    assert res.map_packages("BioD_ProEar_440Escape") == ["BioD_ProEar_400", "BioD_ProEar_500", "BioD_ProEar", "BioA_ProEar_400"]
    assert res.map_packages("BioP_Nor") == ["BioD_Nor_100"] and res.map_packages("SFXGame") == []


def test_cinematic_stages():
    from types import SimpleNamespace
    from me3_io.level import is_cinematic_stage, stage_component_uids

    assert is_cinematic_stage("BioStage_104", "BioStage")
    assert is_cinematic_stage("BioStage_Convo_3", "SkeletalMeshActorMAT")
    assert not is_cinematic_stage("SkeletalMeshActor_12", "SkeletalMeshActor")
    assert not is_cinematic_stage("SFXStuntActor_1864", "SFXStuntActor")

    def inst(uid, parent=0, stage=False):
        return SimpleNamespace(component_uid=uid, parent_component_uid=parent, stage=stage)

    # 1 is a stage, 2 hangs off it, 3 hangs off 2; 4 is a door with an attachment 5
    insts = [inst(3, parent=2), inst(2, parent=1), inst(1, stage=True), inst(4), inst(5, parent=4), inst(6, parent=99)]
    assert stage_component_uids(insts) == {1, 2, 3}
    assert stage_component_uids([inst(7, parent=8), inst(8, parent=7)]) == set()  # a cycle ends


def _channels(**flags):
    from me3_io.properties import PropertyCollection, PropertyItem

    items = []
    for key, on in flags.items():
        name, _, num = key.rpartition("_") if key[-1].isdigit() else (key, "", "")
        items.append(PropertyItem(name=name, prop_type="BoolProperty", value=on, name_number=int(num) + 1 if num else 0))
    return PropertyCollection(items, 0)


def test_lighting_channels():
    from me3_io.level import light_lighting_channels, lighting_channel_flags, primitive_lighting_channels

    # FName numbers keep Cinematic_1 and Cinematic_2 apart
    assert lighting_channel_flags(_channels(Cinematic_1=True, Cinematic_2=False)) == {"Cinematic_1": True, "Cinematic_2": False}
    # A light stores only what differs from its template; the rest comes from the archetype, then the class
    assert light_lighting_channels([None]) == {"BSP", "Static", "Dynamic", "CompositeDynamic"}
    light = _channels(BSP=False, Static=False, CompositeDynamic=True)
    template = _channels(Dynamic=False, CompositeDynamic=False)
    assert light_lighting_channels([light, template]) == {"CompositeDynamic"}  # a character light
    assert light_lighting_channels([_channels(Unnamed_1=True)]) == {"BSP", "Static", "Dynamic", "CompositeDynamic", "Unnamed_1"}
    # Meshes: uninitialized ones join Static (fixed) or Dynamic (movable), keeping what is ticked
    assert primitive_lighting_channels(None, movable=False) == {"Static"}
    assert primitive_lighting_channels(_channels(Unnamed_1=True), movable=False) == {"Static", "Unnamed_1"}
    assert primitive_lighting_channels(_channels(bInitialized=True, Unnamed_1=True), movable=False) == {"Unnamed_1"}
    assert primitive_lighting_channels(None, movable=True, light_environment=True) == {"Dynamic", "CompositeDynamic"}
