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
