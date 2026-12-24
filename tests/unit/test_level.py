"""Streaming sub-level selection and package name lookup."""

import struct

from me3_io.asset_resolver import AssetResolver
from me3_io.level import (
    StreamingLevelRef,
    _actor_matrix,
    actor_index,
    archetype_actor_props,
    expand_streaming_levels,
    hub_streaming_levels,
    in_level,
    parse_level,
    prefab_actors,
    select_streaming_levels,
)
from me3_io.package import ME3Package
from me3_io.properties import parse_export_properties
from synth import PccBuilder, Props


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


# BioP_CerJcb streams two hubs, BioA_CerJcb and BioD_CerJcb, whose own lists hold the facility's
# areas, and BioP_Global, whose list holds the henchmen (the party, not the map)
CERJCB = [StreamingLevelRef("BioA_CerJcb", (10.0, 0.0, 0.0))] + _refs("BioD_CerJcb", "BioP_Global", "BioSnd_CerJcb")
HUBS = {
    "bioa_cerjcb": _refs("BioA_CerJcb_500Landing", "BioA_CerJcb_600DockingBay", "BioA_CerJcb_500Landing_LOC_INT"),
    "biod_cerjcb": _refs("BioD_CerJcb_500Landing", "BioA_CerJcb_600DockingBay", "BioD_CerJcb"),
    "biop_global": _refs("BioH_Liara_00", "BioH_Garrus_00"),
    "bioa_cerjcb_500landing": _refs("BioA_CerJcb_510LandPads"),
}


def test_hub_levels_follow_their_hub():
    hub = CERJCB[0]
    kids = hub_streaming_levels(hub, HUBS["bioa_cerjcb"])
    # Offset by the hub's own; localisation left out
    assert _names(kids) == ["BioA_CerJcb_500Landing", "BioA_CerJcb_600DockingBay"]
    assert kids[1].offset == (11.0, 0.0, 0.0)
    # A persistent level (BioP_Global) is not a hub of the map: its henchmen are not followed
    assert hub_streaming_levels(CERJCB[2], HUBS["biop_global"]) == []


def test_expand_lists_hub_levels_after_their_hub_once():
    out = expand_streaming_levels(CERJCB, "BioP_CerJcb", lambda name: HUBS.get(name.lower()))
    assert [(r.package_name, via) for r, via in out] == [
        ("BioA_CerJcb", ""),
        ("BioA_CerJcb_500Landing", "BioA_CerJcb"),
        ("BioA_CerJcb_510LandPads", "BioA_CerJcb_500Landing"),
        ("BioA_CerJcb_600DockingBay", "BioA_CerJcb"),
        ("BioD_CerJcb", ""),
        ("BioD_CerJcb_500Landing", "BioD_CerJcb"),
        ("BioP_Global", ""),
    ]


def test_listed_levels_follow_the_checklist_others_the_design_switch():
    only = frozenset({"bioa_cerjcb"})
    listed = frozenset({"bioa_cerjcb", "biod_cerjcb"})
    refs = _refs("BioA_CerJcb", "BioD_CerJcb", "BioA_CerJcb_500Landing", "BioD_CerJcb_500Landing")
    assert _names(select_streaming_levels(refs, "BioP_CerJcb", only=only, listed=listed)) == [
        "BioA_CerJcb", "BioA_CerJcb_500Landing", "BioD_CerJcb_500Landing",
    ]
    assert _names(select_streaming_levels(refs, "BioP_CerJcb", include_design_levels=False, only=only, listed=listed)) == [
        "BioA_CerJcb", "BioA_CerJcb_500Landing",
    ]
    # Levels seen before are not listed again
    seen = {"bioa_cerjcb_500landing"}
    assert _names(select_streaming_levels(refs, "BioP_CerJcb", visited=seen)) == ["BioA_CerJcb", "BioD_CerJcb", "BioD_CerJcb_500Landing"]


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


def _map_with_a_shared_material(cooked):
    """BioA_X_100 names BioT_X.Wall_MM, which only BioD_X_300 holds; BioD_X_200 is unreadable."""
    asset = PccBuilder()
    group = asset.add_import("Core", "Package", "BioT_X")
    wall = asset.add_import("Engine", "Material", "Wall_MM", outer=group)
    lost = asset.add_import("Engine", "Material", "Lost_MM", outer=group)
    (cooked / "BioA_X_100.pcc").write_bytes(asset.build())
    holder = PccBuilder()
    package_cls = holder.add_import("Core", "Class", "Package")
    material_cls = holder.add_import("Core", "Class", "Material")
    holder.add_export(material_cls, "Wall_MM", b"\0" * 16, outer=holder.add_export(package_cls, "BioT_X"))
    (cooked / "BioD_X_300.pcc").write_bytes(holder.build(compressed=True))
    (cooked / "BioD_X_200.pcc").write_bytes(b"not a package")
    for n in ("BioP_X", "BioA_X_400"):
        (cooked / f"{n}.pcc").write_bytes(PccBuilder().build())
    return wall, lost


def test_tables_only_hints_open_only_the_holder(tmp_path):
    """An import of its own finds what another package of the map holds, opening that one only."""
    cooked = tmp_path / "BIOGame" / "CookedPCConsole"
    cooked.mkdir(parents=True)
    wall, lost = _map_with_a_shared_material(cooked)
    res = AssetResolver(str(tmp_path))
    pkg = res.get_package("BioA_X_100")
    assert res.resolve_object(pkg, wall) is None  # its own package and the shared ones only
    hints = ["BioP_X", *res.map_packages("BioA_X_100")]
    with res.collect_issues() as issues, res.hint_scope(hints, tables_only=True):
        found, exp = res.resolve_object(pkg, wall)
        assert (found.name, exp.object_name, found.tables_only) == ("BioD_X_300", "Wall_MM", False)
        assert len(found.get_export_bytes(exp)) == 16
        assert res.resolve_object(pkg, lost) is None  # searched to the end of the map
    assert set(res._pkg_cache) == {"bioa_x_100", "biod_x_300"}
    assert [category for category, _what, _error in issues.entries] == ["package tables"]  # the unreadable one, passed over
    assert res.resolve_object(pkg, wall) is None  # only inside the scope

    # A level import's search, which opens every package, finds the same object
    (cooked / "BioD_X_200.pcc").unlink()
    whole = AssetResolver(str(tmp_path))
    with whole.hint_scope([h for h in hints if h != "BioD_X_200"]):
        found, exp = whole.resolve_object(whole.get_package("BioA_X_100"), wall)
        assert (found.name, exp.object_name) == ("BioD_X_300", "Wall_MM")
        assert whole.resolve_object(whole.get_package("BioA_X_100"), lost) is None
    assert len(whole._pkg_cache) == 4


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


def _prefab_package():
    """BioA_Nor_210CIC's Normandy hologram in miniature: a Prefab's template actor (location relative
    to the prefab, its scale and yaw) and the level's copy, which saves only its own location and yaw."""
    b = PccBuilder()
    cls = {c: b.add_import("Engine", "Class", c) for c in ("Level", "Prefab", "SkeletalMeshActor", "StaticMeshActor")}
    net = struct.pack("<i", 0)
    vec = lambda *v: struct.pack("<3f", *v)
    rot = lambda *v: struct.pack("<3i", *v)
    level = b.add_export(cls["Level"], "PersistentLevel")
    prefab = b.add_export(cls["Prefab"], "Nor2_Deck_Hologram_wUpgrades_Prefab")
    template = b.add_export(cls["SkeletalMeshActor"], "Nor2_Deck_Hologram_wUpgrades_Prefab_Arc0", net + Props(b)
                            .struct("location", "Vector", vec(0.0, 0.45, 90.0)).struct("Rotation", "Rotator", rot(0, -16384, 0))
                            .struct("DrawScale3D", "Vector", vec(0.035, 0.035, 0.035)).bool("bHidden", True).end(), outer=prefab)
    copy = b.add_export(cls["SkeletalMeshActor"], "SkeletalMeshActor", net + Props(b)
                        .struct("location", "Vector", vec(0.0, 2479.55, 88.0)).struct("Rotation", "Rotator", rot(0, 16384, 0))
                        .bool("bHidden", False).end(), outer=level, archetype=template, number=3)
    # A copy of the copy: what it leaves unset comes from the nearest archetype that sets it
    nested = b.add_export(cls["StaticMeshActor"], "StaticMeshActor", net + Props(b)
                          .struct("location", "Vector", vec(1.0, 2.0, 3.0)).end(), outer=level, archetype=copy, number=1)
    pkg = ME3Package("Synth.pcc", raw_bytes=b.build())
    return pkg, pkg.get_export(template), pkg.get_export(copy), pkg.get_export(nested)


def test_prefab_templates_are_not_placed():
    pkg, template, copy, nested = _prefab_package()
    assert not in_level(pkg, template) and in_level(pkg, copy) and in_level(pkg, nested)
    assert sorted(actor_index(pkg)) == [copy.uindex, nested.uindex]


def test_actor_keeps_its_archetypes_transform():
    pkg, template, copy, nested = _prefab_package()
    props, _ = parse_export_properties(pkg, copy)
    inherited = archetype_actor_props(pkg, copy, props)
    # Its own location, yaw and bHidden; the template's scale
    assert set(inherited) == {"drawscale3d"} and abs(inherited["drawscale3d"][0] - 0.035) < 1e-6
    m = _actor_matrix(props, inherited=inherited)
    assert abs(m[12 + 1] - 2479.55) < 1e-2 and abs(m[12 + 2] - 88.0) < 1e-4
    assert abs(sum(v * v for v in m[0:3]) ** 0.5 - 0.035) < 1e-6  # scaled, not 1.0
    assert abs(sum(v * v for v in _actor_matrix(props)[0:3]) ** 0.5 - 1.0) < 1e-6  # what was built before

    info = actor_index(pkg)[nested.uindex]
    assert info.location == (1.0, 2.0, 3.0) and info.rotation == (0, 16384, 0) and not info.hidden
    assert abs(info.draw_scale3d[2] - 0.035) < 1e-6


def _prefab_with_mesh(list_archetypes: bool = True):
    """A Prefab holding a StaticMeshActor template with its mesh component (placed in the prefab's
    frame), an Emitter template, and its Kismet sequence; and a level actor that is not the prefab's."""
    b = PccBuilder()
    cls = {c: b.add_import("Engine", "Class", c) for c in (
        "Level", "Prefab", "StaticMeshActor", "StaticMeshComponent", "StaticMesh", "Emitter", "PrefabSequence")}
    net = struct.pack("<i", 0)
    vec = lambda *v: struct.pack("<3f", *v)
    mesh = b.add_export(cls["StaticMesh"], "Crate01_S", b"\0" * 4)
    level = b.add_export(cls["Level"], "PersistentLevel")
    b.add_export(cls["StaticMeshActor"], "StaticMeshActor", net + Props(b).end(), outer=level)
    prefab = b.add_export(cls["Prefab"], "Crate01_S_Prefab")
    actor = b.add_export(cls["StaticMeshActor"], "Crate01_S_Prefab_Arc0", outer=prefab)
    comp = b.add_export(cls["StaticMeshComponent"], "StaticMeshComponent0",
                        struct.pack("<i", 0) + net + Props(b).object("StaticMesh", mesh).end(), outer=actor)
    b.exports[actor - 1].data = net + Props(b).struct("location", "Vector", vec(10.0, 20.0, 30.0)) \
        .object("StaticMeshComponent", comp).end()
    emitter = b.add_export(cls["Emitter"], "Crate01_S_Prefab_Arc1", net + Props(b).end(), outer=prefab)
    b.add_export(cls["PrefabSequence"], "PrefabSequence_0", net + Props(b).end(), outer=prefab)
    props = Props(b)
    if list_archetypes:
        props.array("PrefabArchetypes", 2, struct.pack("<2i", actor, emitter))
    b.exports[prefab - 1].data = net + props.end()
    pkg = ME3Package("Synth.pcc", raw_bytes=b.build())
    return pkg, pkg.get_export(prefab), pkg.get_export(actor), pkg.get_export(emitter)


def test_prefab_actors_and_their_parse():
    for listed in (True, False):  # PrefabArchetypes, else the actors saved inside the prefab
        pkg, prefab, actor, emitter = _prefab_with_mesh(listed)
        assert [e.uindex for e in prefab_actors(pkg, prefab)] == [actor.uindex, emitter.uindex]
        lvl = parse_level(pkg, actors=prefab_actors(pkg, prefab))
        # Only the template, in the prefab's frame; not the level's own actor; no streaming levels
        assert [i.mesh_export.object_name for i in lvl.static_instances] == ["Crate01_S"]
        assert lvl.static_instances[0].local_to_world[12:15] == (10.0, 20.0, 30.0)
        assert lvl.streaming_levels == []
    # The level's parse leaves the template out, as before
    assert all(i.actor_uid != actor.uindex for i in parse_level(pkg).static_instances)
