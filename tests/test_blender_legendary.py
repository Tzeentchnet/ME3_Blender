"""Headless Blender test of the importer on a Mass Effect Legendary Edition install.

Set LE_ROOT to the Legendary Edition folder (the one containing Game/ME1, Game/ME2 and
Game/ME3); the test is skipped when it is unset. It saves and reloads a .blend per game
in ME3_TEST_OUT (default: the system temp folder).

    blender -b --factory-startup --python tests/test_blender_legendary.py
"""

import importlib
import os
import sys
import tempfile

import bpy

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT = os.path.dirname(WORKSPACE)
PKG_NAME = os.path.basename(WORKSPACE)
if PARENT not in sys.path:
    sys.path.insert(0, PARENT)

ext = importlib.import_module(PKG_NAME)

LE_ROOT = os.environ.get("LE_ROOT", "")
# The sections below check the hand-built material graphs; check_material_graphs turns the
# authored graphs on for itself (they apply only when their archives are installed).
os.environ["ME3_GRAPH_MATERIALS"] = "off"
OUT_DIR = os.environ.get("ME3_TEST_OUT") or tempfile.gettempdir()

# Per game: a persistent level, text that picks a few of its sub-levels, a character package and
# a cutscene package (with the cutscene to import).
CASES = {
    "ME1": dict(key="LE1", level="BIOA_NOR00", persistent_kind="Map", subs=("nor10_01_", "nor10_02_"),
                design_kinds=("DSG", "PLC"), character="BIOG_HMM_ARM_MED_R", anims="BIOG_Asari_Hench_C",
                cutscene=("BIOA_ICE20_03_CIN", ""), families=("holo_card",), model_families=("hmm_arm", "hmm_hgr")),
    "ME2": dict(key="LE2", level="BioP_Nor", persistent_kind="BioP", subs=("bioa_nor_110", "bioa_nor_120"),
                design_kinds=("BioD",), character="BioH_Vixen_00", anims="BioH_Vixen_00",
                cutscene=("BioD_ProCer_100RezRoom", "ProCer_Waking"), families=("opaque_mm", "apl"), model_families=()),
    "ME3": dict(key="LE3", level="BioP_Cat002", persistent_kind="BioP", subs=("100intro", "200bridge"),
                design_kinds=("BioD",), character="BioH_Liara_00", anims="BioH_Liara_00",
                cutscene=("BioD_ProEar_440Escape", "InterpData_3"), families=(), model_families=()),
}


def _sub(module: str):
    return importlib.import_module(f"{PKG_NAME}.{module}")


def _settings():
    """The add-on preferences' values (the tests register the package itself: their defaults)."""
    return _sub("ui.settings").get_settings(bpy.context)


def _cooked(game: str, package: str) -> str:
    return os.path.join(LE_ROOT, "Game", game, "BioGame", "CookedPCConsole", f"{package}.pcc")


def _image_nodes(mat):
    return [n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image is not None] if mat.node_tree else []


def run_game(game: str, case: dict) -> None:
    operators = _sub("ui.operators")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    props = scene.me3_props

    # 1. Sidebar: the Legendary Edition folder plus the Game choice; Scan lists that game's levels
    props.me3_root = LE_ROOT
    props.game = game
    assert bpy.ops.me3.scan_install() == {"FINISHED"}
    resolver = operators.get_context_resolver(bpy.context)
    assert resolver.game.key == case["key"], resolver.game
    names = [it.name for it in props.level_items]
    kinds = {it.kind for it in props.level_items}
    assert case["level"] in names and case["persistent_kind"] in kinds, sorted(kinds)
    assert not any("_LOC_" in n.upper() for n in names)
    print(f"[PASS] {game} scan: {len(names)} levels of {resolver.game.title}, kinds {sorted(kinds)}")

    # 2. The persistent level lists its sub-levels; design levels follow the Design Levels switch
    props.active_level_index = names.index(case["level"])
    subs = props.sublevel_items
    assert props.sublevel_parent == case["level"].lower() and len(subs) > 20, len(subs)
    assert all(s.found for s in subs), [s.name for s in subs if not s.found][:5]
    assert any(s.kind in case["design_kinds"] for s in subs)
    props.include_design_levels = False
    bpy.ops.me3.list_sublevels()
    assert not any(s.selected for s in subs if s.kind in case["design_kinds"])
    assert any(s.selected for s in subs)
    props.include_design_levels = True
    bpy.ops.me3.list_sublevels()
    print(f"[PASS] {game} sub-level checklist: {len(subs)} listed for {case['level']}")

    # 3. Import a few ticked sub-levels with light-maps
    for s in subs:
        s.selected = any(t in s.name.lower() for t in case["subs"])
    ticked = [s.name for s in subs if s.selected]
    assert ticked, case["subs"]
    props.baked_lighting = True
    _settings().max_texture_size = "512"
    assert bpy.ops.me3.import_selected_level() == {"FINISHED"}
    root_col = bpy.data.collections[case["level"]]
    built = {c.name for c in root_col.children_recursive}
    assert all(t in built for t in ticked if not resolver.game.is_design_level(t)), sorted(built)
    meshes = [o for o in scene.objects if o.type == "MESH"]
    lights = [o for o in scene.objects if o.type == "LIGHT"]
    assert len(meshes) > 50 and len(lights) > 0, (len(meshes), len(lights))
    mats = [m for m in bpy.data.materials if m.node_tree]
    textured = [m for m in mats if _image_nodes(m)]
    assert len(textured) >= 0.6 * len(mats), (len(textured), len(mats))
    images = [i for i in bpy.data.images if i.packed_file is not None]
    assert len(images) > 20 and all(i.size[0] > 0 and i.size[1] > 0 for i in images)
    lightmapped = sum(1 for o in meshes if any(
        s.material is not None and s.material.get("me3_lightmap_base") for s in o.material_slots))
    assert lightmapped > 0, "no light-mapped object"
    print(f"[PASS] {game} level import: {ticked} -> {len(meshes)} meshes ({lightmapped} light-mapped), "
          f"{len(lights)} lights, {len(textured)}/{len(mats)} materials textured, {len(images)} packed images")

    # Material instances the first two games create on actors have no name of their own: they show
    # as their parent and actor. Masters translated from the shaders get their own graphs.
    assert not any(m.name.startswith("BioMaterialInstanceConstant") for m in mats), "generic material name"
    families = {m.get("me3_material_family") for m in mats}
    assert all(f in families for f in case["families"]), (case["families"], families)

    # 4. A BC7 or BC5 texture (Legendary Edition formats) reads back with real pixels
    import numpy as np

    texture = _sub("me3_io.texture")
    checked = {}
    for pname in ticked:
        pkg = resolver.get_package(pname)
        for texp in pkg.find_exports_by_class("Texture2D"):
            fmt = str(_sub("me3_io.properties").parse_export_properties(pkg, texp)[0].get("Format", ""))
            if fmt not in ("PF_BC7", "PF_BC5") or fmt in checked:
                continue
            td = texture.parse_texture2d(pkg, texp, resolver=resolver, max_size=256, as_dds=True)
            if td.dds is None:
                continue
            path = os.path.join(OUT_DIR, f"le_{game}_{fmt}.dds")
            with open(path, "wb") as f:
                f.write(td.dds)
            img = bpy.data.images.load(path)
            px = np.empty(img.size[0] * img.size[1] * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
            ref = texture.parse_texture2d(pkg, texp, resolver=resolver, max_size=256).rgba
            assert tuple(img.size) == (td.width, td.height) and ref is not None
            diff = np.abs(px.reshape(td.height, td.width, 4)[..., :2] - ref[..., :2]).max()
            assert diff <= 10.0 / 255.0, (texp.object_name, fmt, float(diff))
            checked[fmt] = texp.object_name
            bpy.data.images.remove(img)
    assert checked, "no BC5/BC7 texture in the imported levels"
    print(f"[PASS] {game} Blender reads the pass-through DDS like the decoder: {checked}")

    # 5. Save and reload
    out_blend = os.path.join(OUT_DIR, f"me3_blender_legendary_{game}.blend")
    def _counts():
        used = {s.material.name for o in bpy.context.scene.objects for s in o.material_slots if s.material}
        packed = sum(1 for m in used for n in _image_nodes(bpy.data.materials[m]) if n.image.packed_file)
        return len(bpy.context.scene.objects), len(used), packed

    before = _counts()
    bpy.ops.wm.save_as_mainfile(filepath=out_blend)
    bpy.ops.wm.open_mainfile(filepath=out_blend)
    assert _counts() == before, (before, _counts())
    print(f"[PASS] {game} saved and reloaded ({os.path.getsize(out_blend):,} bytes): {out_blend}")

    # 6. File > Import > Models and Animations for a .pcc picked on disk. The sidebar is left on
    #    another game: the file's own install decides.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.me3_props.me3_root = LE_ROOT
    scene.me3_props.game = "ME2" if game != "ME2" else "ME1"
    path = _cooked(game, case["character"])
    assert operators.resolver_for_file(bpy.context, path).game.key == case["key"]
    assert bpy.ops.import_scene.me3_models(filepath=path) == {"FINISHED"}
    arms = [o for o in scene.objects if o.type == "ARMATURE"]
    skinned = [o for o in scene.objects if o.type == "MESH" and o.find_armature() is not None]
    assert arms and skinned
    arm = max(arms, key=lambda a: len(a.data.bones))
    assert len(arm.data.bones) > 40, len(arm.data.bones)
    families = {s.material.get("me3_material_family") for o in skinned for s in o.material_slots if s.material}
    assert all(f in families for f in case["model_families"]), (case["model_families"], families)
    bpy.context.view_layer.objects.active = arm
    before = len(bpy.data.actions)
    assert bpy.ops.import_scene.me3_animset(filepath=_cooked(game, case["anims"]), max_sequences=4) == {"FINISHED"}
    actions = list(bpy.data.actions)[before:]
    assert actions, "no Action imported"
    print(f"[PASS] {game} models + animations: {len(arms)} armatures ({len(arm.data.bones)} bones), "
          f"{len(skinned)} skinned meshes, Actions {[a.name for a in actions]}")

    # 7. File > Import > Cutscene: cameras, cuts and the frame range
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    package, name = case["cutscene"]
    assert bpy.ops.import_scene.me3_cutscene(filepath=_cooked(game, package), cutscene=name) == {"FINISHED"}
    cams = [o for o in scene.objects if o.type == "CAMERA"]
    assert cams and scene.timeline_markers and scene.frame_end > scene.frame_start + 24
    assert scene.camera is not None
    print(f"[PASS] {game} cutscene {package}: {len(cams)} cameras, {len(scene.timeline_markers)} cuts, "
          f"frames {scene.frame_start}-{scene.frame_end}")


def check_terrain() -> None:
    """ME1's terrain: Therum's layout level (one 257 x 390 terrain, two weight maps, triplanar
    layers) imports as a mesh with one blended material; the Terrain switch leaves it out. Its
    layers' foliage (grass and scatter rocks) comes in as Geometry Nodes instances standing on it;
    the Foliage switch leaves them out."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    props = scene.me3_props
    props.me3_root = LE_ROOT
    props.game = "ME1"
    assert bpy.ops.me3.scan_install() == {"FINISHED"}
    names = [it.name for it in props.level_items]
    props.active_level_index = names.index("BIOA_LAV00")
    props.include_design_levels = True
    bpy.ops.me3.list_sublevels()

    def _import(terrain: bool, foliage: bool = True):
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o)
        for s in props.sublevel_items:
            s.selected = s.name.lower() == "bioa_lav60_00_lay"
        props.import_terrain = terrain
        props.import_foliage = foliage
        _settings().max_texture_size = "512"
        assert bpy.ops.me3.import_selected_level() == {"FINISHED"}
        return [o for o in scene.objects if o.type == "MESH" and "me3_terrain_size" in o.data]

    def _foliage():
        return [o for o in scene.objects if "me3_foliage_count" in o]

    assert _import(False) == [] and _foliage() == []
    assert len(_import(True, foliage=False)) == 1 and _foliage() == []
    terrains = _import(True)
    assert len(terrains) == 1, terrains
    obj = terrains[0]
    me = obj.data
    assert tuple(me["me3_terrain_size"]) == (257, 390) and me["me3_terrain_step"] == 1
    assert len(me.polygons) == 2 * 256 * 389 and {"TerrainGrid", "TerrainWeights"} <= set(me.uv_layers.keys())
    import numpy as np
    normals = np.empty(3 * len(me.polygons), dtype=np.float32)
    me.polygons.foreach_get("normal", normals)
    up = float(np.mean(normals[2::3]))  # the terrain actor is not rotated
    assert up > 0.5, up  # faces up after the Y flip
    mat = me.materials[0]
    assert mat.get("me3_material_family") == "terrain", mat.name
    labels = [n.label for n in _image_nodes(mat)]
    assert sum(lb.startswith("Weights") for lb in labels) == 2, labels
    assert any(lb.endswith(" XZ") for lb in labels), labels  # a triplanar layer
    assert not any("overlay" in (n.image.name.lower()) for n in _image_nodes(mat) if "diffuse" in n.label)
    print(f"[PASS] ME1 terrain: {obj.name}, {len(me.polygons)} triangles, {len(labels)} textures in {mat.name}")

    # Foliage: one object per layer mesh (gravel grass, scatter rocks), instanced on the ground
    from mathutils import Vector
    fol = _foliage()
    names = {o["me3_foliage_mesh"] for o in fol}
    assert {"JUG40_1GRASSSCATTERA", "LAV70_ROCKNB01_Scatter"} <= names and len(fol) >= 4, names
    dg = bpy.context.evaluated_depsgraph_get()
    counts = {}
    for di in dg.object_instances:
        if di.is_instance and di.parent is not None and "me3_foliage_count" in di.parent.original:
            counts[di.parent.original.name] = counts.get(di.parent.original.name, 0) + 1
    inv = obj.matrix_world.inverted()
    for o in fol:
        assert not o["me3_foliage_exact"] and o.modifiers[0].node_group.name.startswith("ME3 Foliage")
        assert counts.get(o.name) == o["me3_foliage_count"] > 0, (o.name, counts.get(o.name), o["me3_foliage_count"])
        co = np.empty(3 * len(o.data.vertices), dtype=np.float32)
        o.data.vertices.foreach_get("co", co)
        for p in co.reshape(-1, 3)[:: max(1, len(o.data.vertices) // 50)]:
            a = inv @ Vector((p[0], p[1], p[2] + 1.0))
            hit, loc, _n, _i = obj.ray_cast(a, (inv @ Vector((p[0], p[1], p[2] - 1.0)) - a).normalized())
            assert hit and abs((obj.matrix_world @ loc).z - p[2]) < 1e-3, (o.name, tuple(p))
    print(f"[PASS] ME1 terrain foliage: {len(fol)} meshes, {sum(o['me3_foliage_count'] for o in fol)} instances on the ground")

    # Authored layer graphs and the sections' light-maps: the six layers' materials translated
    # and blended by their weights; a material slot per light-map atlas (43 on Therum), each a
    # light-mapped variant read through the TerrainLightMap UVs and the faces' decode attributes.
    saved = os.environ.get("ME3_GRAPH_MATERIALS")
    os.environ["ME3_GRAPH_MATERIALS"] = "auto"
    props.baked_lighting = True
    try:
        terrains = _import(True, foliage=False)
    finally:
        props.baked_lighting = False
        if saved is None:
            os.environ.pop("ME3_GRAPH_MATERIALS", None)
        else:
            os.environ["ME3_GRAPH_MATERIALS"] = saved
    assert len(terrains) == 1, terrains
    obj = terrains[0]
    me = obj.data
    assert len(me.polygons) == 2 * 256 * 389  # every section of Therum's terrain has a light-map
    base = me.materials[0]
    assert base.get("me3_terrain_graphs") == 6 and not base.get("me3_graph_unsupported"), dict(base.items())
    slots = [s.material for s in obj.material_slots]
    assert len(slots) == 43 and all(m is not None and m.get("me3_lightmap_base") == base.name for m in slots), len(slots)
    assert len({img.name for m in slots for n in _image_nodes(m) for img in [n.image] if "Light-map" in n.label}) == 2 * 43
    uv = np.empty(2 * len(me.loops), dtype=np.float32)
    me.uv_layers["TerrainLightMap"].data.foreach_get("uv", uv)
    assert 0.0 <= uv.min() and uv.max() <= 1.0, (uv.min(), uv.max())
    assert {"me3_lm_scale0", "me3_lm_scale1", "me3_lm_bias0", "me3_lm_bias1"} <= set(me.attributes.keys())
    print(f"[PASS] ME1 terrain graphs and light-maps: {base['me3_terrain_graphs']} layer graphs, {len(slots)} light-map atlases")


def check_ambient_poses() -> None:
    """ME3's ambient characters: a Cerberus facility's ambient package imported with its characters
    loops each one's idle (arms crossed, omni-tools, crouching; the console worker's generic idle
    from GesturesConfig); every posed rig leaves its reference pose and repeats exactly over its
    key range. With Ambient Poses off the rigs keep their reference pose."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    props = scene.me3_props
    props.me3_root = LE_ROOT
    props.game = "ME3"
    assert bpy.ops.me3.scan_install() == {"FINISHED"}
    path = _cooked("ME3", "BioD_CerJcb_350FacilAmbs")

    def _import(ambient: bool):
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o)
        assert bpy.ops.import_scene.me3_level(
            filepath=path, import_streaming_levels=False, ignore_characters=False, ambient_poses=ambient,
            import_materials=False, import_lights=False,
        ) == {"FINISHED"}
        return [o for o in scene.objects if o.type == "ARMATURE" and "me3_ambient_pose" in o]

    assert _import(False) == []
    posed = _import(True)
    poses = {o["me3_ambient_pose"] for o in posed}
    assert len(posed) >= 12, len(posed)
    assert {"HMM_DP_ArmsCross.DP_ArmsCrossedIdle", "HMM_WI_OmniTool.WI_OmniIdle",
            "HMM_DP_Crouch.DP_CrouchIdle_LookAhead", "HMM_DL_StandingDefault.DL_Idle"} <= poses, poses
    assert {o["me3_ambient_source"] for o in posed} >= {"start pose", "own default pose"}
    for o in posed:
        fcs = [fc for layer in o.animation_data.action.layers for strip in layer.strips
               for bag in strip.channelbags for fc in bag.fcurves]
        assert fcs and all(any(m.type == "CYCLES" for m in fc.modifiers) for fc in fcs), o.name
        lo, hi = max((fc.range() for fc in fcs), key=lambda r: r[1] - r[0])  # one key on a constant curve
        period = int(round(hi - lo))
        assert period > 1, o.name
        scene.frame_set(7)
        first = [pb.matrix.copy() for pb in o.pose.bones]
        moved = max((pb.head - pb.bone.head_local).length for pb in o.pose.bones)
        scene.frame_set(7 + period)
        err = max((a.translation - pb.matrix.translation).length for a, pb in zip(first, o.pose.bones))
        assert moved > 0.05 and err < 1e-4, (o.name, moved, err)
    print(f"[PASS] ME3 ambient poses: {len(posed)} characters loop {len(poses)} idles")


def check_me2_vignettes() -> None:
    """ME2's background characters: Afterlife's bar imported alone poses its lite pawns
    (SFXSkeletalMeshActorMAT) from their anim trees' idles, and the pawns its looping Matinee
    vignettes put to work (the Eclipse guards' rifles, the bartender) in the vignette's starting
    pose; each loops and leaves its reference pose."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    props = scene.me3_props
    props.me3_root = LE_ROOT
    props.game = "ME2"
    assert bpy.ops.me3.scan_install() == {"FINISHED"}
    assert bpy.ops.import_scene.me3_level(
        filepath=_cooked("ME2", "BioD_OmgHub_220DenBar"), import_streaming_levels=False, ignore_characters=False,
        import_materials=False, import_lights=False,
    ) == {"FINISHED"}
    posed = [o for o in scene.objects if o.type == "ARMATURE" and "me3_ambient_pose" in o]
    tree = [o for o in posed if o["me3_ambient_source"] == "anim tree"]
    vig = {o["me3_ambient_pose"] for o in posed if o["me3_ambient_source"] == "vignette gesture"}
    assert len(tree) >= 30, len(tree)
    assert {"HMM_DP_Rifle.DP_RifleIdle", "HMM_WI_Bartender.WI_BartenderIdle"} <= vig, vig
    assert all(o.get("me3_ambient_vignette") for o in posed if o["me3_ambient_source"].startswith("vignette"))
    scene.frame_set(7)
    for o in posed:
        fcs = [fc for layer in o.animation_data.action.layers for strip in layer.strips
               for bag in strip.channelbags for fc in bag.fcurves]
        loops = o["me3_ambient_source"] in ("anim tree", "vignette gesture")  # a mesh's node may hold its pose
        assert fcs and (not loops or all(any(m.type == "CYCLES" for m in fc.modifiers) for fc in fcs)), o.name
        moved = max((pb.head - pb.bone.head_local).length for pb in o.pose.bones)
        assert moved > 0.05, (o.name, moved)
    print(f"[PASS] ME2 ambient poses: {len(tree)} lite pawns, {len(posed) - len(tree)} others ({len(vig)} vignette idles)")


def check_material_graphs() -> None:
    """Authored material graphs (LegendaryExplorer's archives, see docs/materials.md): the white vertex
    colour a mesh without colours reads, then, when the archives are installed, which materials
    `auto` translates: those with no shader-checked builder (the third game's volumetric glow, the
    second game's Opaque_MM), not the checked ones (the third game's Opaque_MM). The parameters a
    graph reads are `ME3 Param` nodes, as in the hand-built graphs."""
    vd = _sub("blender_import.vertex_data")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    me = bpy.data.meshes.new("vcol_test")
    me.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    me.materials.append(bpy.data.materials.new("plain"))
    assert not vd.ensure_default_vertex_colors(me) and "Color" not in me.color_attributes
    vmat = bpy.data.materials.new("reads_vertex_colour")
    vmat["me3_uses_vertex_color"] = True
    me.materials.append(vmat)
    assert vd.ensure_default_vertex_colors(me) and not vd.ensure_default_vertex_colors(me)
    assert all(tuple(c.color) == (1.0, 1.0, 1.0, 1.0) for c in me.color_attributes["Color"].data)
    print("[PASS] Meshes without vertex colours read white where a material reads them")

    mg = _sub("me3_io.material_graph")
    mg.reset_archives()
    if not (mg.archive_installed("LE2") and mg.archive_installed("LE3")):
        print("[SKIP] Material graphs: no LE2/LE3 graph archives installed (see docs/materials.md)")
        return
    resolver_mod = _sub("me3_io.asset_resolver")
    mb = _sub("blender_import.material_builder")
    builders = {}

    def build(key: str, package: str, name: str):
        if key not in builders:
            builders[key] = mb.MaterialBuilder(resolver_mod.AssetResolver(LE_ROOT, game=key), max_texture_size=256)
        pkg = builders[key].resolver.get_package(package)
        exp = next(e for e in pkg.exports if e.object_name == name and "MaterialInstance" in e.class_name)
        return builders[key].get_or_create_material(pkg, exp)

    saved = os.environ.get("ME3_GRAPH_MATERIALS")
    os.environ["ME3_GRAPH_MATERIALS"] = "auto"
    try:
        vol = build("LE3", "BioA_Nor_100Cabin", "VolumeLightOrange")
        assert vol.get("me3_material_family") == "graph", vol.get("me3_material_family")
        assert vol["me3_graph"] == "BioT_Volumetric.LAG_MM_FalloffSphere_1Sided"
        assert vol.surface_render_method == "BLENDED"
        dist = vol.node_tree.nodes.get(mb.param_node_name("Distance"))
        assert dist is not None and abs(dist.outputs[0].default_value - 0.5) < 1e-6
        le3_wall = build("LE3", "BioA_Nor_100Cabin", "Rubber_Wall01")
        assert le3_wall.get("me3_material_family") != "graph", "the third game's Opaque_MM keeps its shader-checked builder"
        le2_wall = build("LE2", "BioD_Nor_250Henchmen", "Wall01")
        assert le2_wall.get("me3_material_family") == "graph" and le2_wall["me3_graph"] == "BioT_LevelMaster.Materials.Opaque_MM"
    finally:
        if saved is None:
            os.environ.pop("ME3_GRAPH_MATERIALS", None)
        else:
            os.environ["ME3_GRAPH_MATERIALS"] = saved
    print("[PASS] Material graphs: the volumetric glow and the second game's Opaque_MM translated, the third game's Opaque_MM hand-built")


def check_decals() -> None:
    """DecalActors: the Presidium's decals (burns, bullet holes, leaves, stickers) come in as one
    object per cooked receiver in <level>_Decals, with their material, UVs inside the 0-1 square
    the decal shader keeps, no shadow, and the receivers' light-maps; the Decals switch leaves
    them out."""
    import numpy as np

    def _import(decals: bool):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        path = _cooked("ME3", "BioA_CitHub_Persidium")
        assert bpy.ops.import_scene.me3_level(
            filepath=path, import_streaming_levels=False, import_decals=decals, baked_lighting=True,
            max_texture_size="512") == {"FINISHED"}
        return [o for o in bpy.context.scene.objects if o.get("me3_decal")]

    assert _import(False) == []
    objs = _import(True)
    actors = {o["me3_actor"] for o in objs}
    assert len(actors) >= 20 and len(objs) >= len(actors), (len(actors), len(objs))
    lit = unlit = 0
    for o in objs:
        assert o.users_collection[0].name == "BioA_CitHub_Persidium_Decals", o.users_collection[0].name
        assert not o.visible_shadow and o.active_material is not None, o.name
        assert o["me3_decal_material"].count(".") >= 1
        uv = np.empty(2 * len(o.data.loops), dtype=np.float32)
        o.data.uv_layers["UVMap"].data.foreach_get("uv", uv)
        assert uv.min() > -1e-3 and uv.max() < 1 + 1e-3, (o.name, uv.min(), uv.max())
        lit += o.active_material.get("me3_lightmap_base") is not None
        unlit += bool(o.active_material.get("me3_unlit"))
    # Light-mapped unless the material is unlit (or the receiver has only a vertex light-map, which
    # the decal can't use: two pieces here)
    assert lit + unlit >= len(objs) - 2 and lit >= len(objs) // 2, (lit, unlit, len(objs))
    print(f"[PASS] Decals: {len(actors)} DecalActors in {len(objs)} pieces on the Presidium, {lit} light-mapped, {unlit} unlit")


def check_stage_cameras() -> None:
    """Each game's cinematic stages get their cameras and performer marks with the stage rig,
    in the excluded _Stages collection: the third game's from the stage's own camera list, the
    first two games' from its BioStageType. Ticked in, the cameras aim at the marks, and a camera
    with a stored height delta sits that far above its bone."""
    import math
    import statistics

    import mathutils

    level_builder = _sub("blender_import.level_builder")
    for game, package, n_cams in (("ME1", "BIOA_NOR10_06locker_DSG", 11), ("ME2", "BioD_Nor_141aJacob", 19),
                                  ("ME3", "BioA_Cat002_050Shuttle", 6)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        props = scene.me3_props
        props.me3_root = LE_ROOT
        props.game = game
        assert bpy.ops.me3.scan_install() == {"FINISHED"}
        assert bpy.ops.import_scene.me3_level(
            filepath=_cooked(game, package), import_streaming_levels=False, import_materials=False,
            import_lights=False, import_static_meshes=False,
        ) == {"FINISHED"}
        stage_col = bpy.data.collections[f"{package}_Stages"]
        cams = [o for o in stage_col.objects if "me3_stage_camera" in o]
        marks = [o for o in stage_col.objects if "me3_stage_mark" in o]
        assert len(cams) == n_cams and marks, (game, len(cams), len(marks))
        assert all(o.type == "CAMERA" and o.parent is not None and o.parent.type == "ARMATURE" for o in cams)
        assert all(o.data.sensor_fit == "HORIZONTAL" and 5.0 < o.data.lens < 400.0 for o in cams)
        # Excluded objects aren't evaluated: tick the collection in to read where they are
        level_builder._find_layer_collection(bpy.context.view_layer.layer_collection, stage_col).exclude = False
        bpy.context.view_layer.update()
        aims = []
        for c in cams:
            fwd = c.matrix_world.to_3x3() @ mathutils.Vector((0.0, 0.0, -1.0))
            aims.append(min(math.degrees(fwd.angle(m.matrix_world.translation + mathutils.Vector((0.0, 0.0, 0.8))
                                                  - c.matrix_world.translation, math.pi))
                            for m in marks if m.parent == c.parent))
        assert statistics.median(aims) < 35.0, (game, aims)
        raised = 0
        for c in cams:
            if not c.get("me3_height_delta"):
                continue
            arm = c.parent
            bone = arm.data.bones[c["me3_bone"]]
            up = c.matrix_world.translation.z - (arm.matrix_world @ bone.head_local).z
            assert abs(up - c["me3_height_delta"]) < 1e-3, (game, c.name, up, c["me3_height_delta"])
            raised += 1
        print(f"[PASS] {game} stage cameras {package}: {len(cams)} cameras, {len(marks)} marks, "
              f"aimed within {statistics.median(aims):.0f} deg (median) of a mark, {raised} raised by their height delta")


def check_conversations() -> None:
    """Conversations in each game. The third game: the sidebar lists the shuttle level's
    conversation and its lines; a line's stage camera sits where the level import's stage camera
    does, its view cuts become markers (to the line's own cameras, then the stage's), and the
    player's stand-in stands on the stage's Node1 mark in the line's starting pose. The second
    game: a conversation played through, lines back to back, each line's objects shown only while
    it plays, the stage cameras shared. The first game: a line on a stage of a stage type."""
    import math

    level_builder = _sub("blender_import.level_builder")

    def setup(game):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        props = bpy.context.scene.me3_props
        props.me3_root = LE_ROOT
        props.game = game
        assert bpy.ops.me3.scan_install() == {"FINISHED"}
        return props

    # The third game, with the level imported first (stages hidden: their cameras and marks)
    package = "BioA_Cat002_050Shuttle"
    props = setup("ME3")
    scene = bpy.context.scene
    assert bpy.ops.import_scene.me3_level(
        filepath=_cooked("ME3", package), import_streaming_levels=False, import_materials=False,
        import_lights=False, import_static_meshes=False,
    ) == {"FINISHED"}
    props.conversation_package = package
    assert bpy.ops.me3.list_conversations() == {"FINISHED"}
    (item,) = [it for it in props.conversation_items if it.stage]
    assert item.name == "cat002_shuttle_ride_m_dlg" and item.lines == 47, (item.name, item.lines)
    lines = {it.name: it for it in props.conv_line_items}
    assert len(lines) == 47 and lines["R0"].on_path and abs(lines["R0"].length - 10.08) < 0.01
    assert bpy.ops.import_scene.me3_conversation(
        filepath=_cooked("ME3", package), conversation=item.start, line="R0", import_materials=False,
    ) == {"FINISHED"}
    col = bpy.data.collections["cat002_shuttle_ride_m_dlg.R0"]
    assert col["me3_line"] == "R0"
    stage_col = bpy.data.collections[f"{package}_Stages"]
    level_builder._find_layer_collection(bpy.context.view_layer.layer_collection, stage_col).exclude = False
    scene.frame_set(0)
    level_cams = {o["me3_stage_camera"]: o for o in stage_col.objects if "me3_stage_camera" in o}
    line_cams = [o for o in col.objects if "me3_stage_camera" in o]
    assert [o["me3_stage_camera"] for o in line_cams] == ["cam1_2_2"], [o.name for o in line_cams]
    a, b = line_cams[0].matrix_world, level_cams["cam1_2_2"].matrix_world
    turn = math.degrees(a.to_quaternion().rotation_difference(b.to_quaternion()).angle)
    assert (a.translation - b.translation).length < 1e-3 and turn < 0.01, ((a.translation - b.translation).length, turn)
    markers = sorted(scene.timeline_markers, key=lambda m: m.frame)
    assert [m.camera.name for m in markers][-1] == line_cams[0].name and len(markers) == 4, [(m.frame, m.camera.name) for m in markers]
    (player,) = [o for o in col.all_objects if o.type == "ARMATURE" and o.get("me3_stage_mark") == "Node1"]
    assert player.get("me3_stand_in") and player["me3_starting_pose"] == "HMM_DL_StandingDefault.DL_Idle"
    # Its pistol gesture track plays over the starting pose (the rifle one is the alternative)
    tracks = [t.name for t in player.animation_data.nla_tracks]
    assert tracks[0] == "Starting pose" and "Poses" in tracks and tracks.count("Gestures") == 2, tracks
    assert player["me3_gestures"] == 4, player.get("me3_gestures")
    strip = next(s for t in player.animation_data.nla_tracks if t.name == "Gestures" for s in t.strips if "WanderNorth" in s.name)
    assert strip.use_animated_influence and abs(strip.fcurves.find("influence").evaluate(strip.frame_start + 12) - 0.5) < 1e-3
    # Squad mates: Liara on her mark (Owner, Node2), Garrus moved by the line, both from their henchman packages
    liara = next(o for o in col.all_objects if o.type == "ARMATURE" and o.get("me3_stage_mark") == "Node2")
    garrus = next(o for o in col.all_objects if o.type == "ARMATURE" and o.get("me3_group") == "Hench1")
    assert (liara.get("me3_squad_member"), garrus.get("me3_squad_member")) == ("BioH_Liara_00", "BioH_Garrus_00")
    assert liara["me3_starting_pose"] == "HMF_WI_Sitting.WI_SittingIdle" and liara.get("me3_gestures")
    # A squad mate that only gestures is placed by its actor, its body 88 units below: feet on the floor
    scene.frame_set(20)
    floor = abs(garrus.matrix_world.translation.z - player.matrix_world.translation.z)
    assert floor < 0.05, floor
    mark = next(o for o in stage_col.objects if o.get("me3_stage_mark") == "Node1")
    off = (player.matrix_world.translation - mark.matrix_world.translation).length
    assert off < 0.01, off
    print(f"[PASS] ME3 conversation line {col.name}: {len(markers)} cuts, stage camera on the level's within "
          f"{(a.translation - b.translation).length * 100:.2f} cm and {turn:.3f} deg, the player on Node1 in its starting pose "
          f"with {player['me3_gestures']} gestures, Liara and Garrus from their henchman packages (Garrus's feet "
          f"{floor * 100:.1f} cm from the floor)")

    # The second game: played through
    props = setup("ME2")
    scene = bpy.context.scene
    assert bpy.ops.import_scene.me3_conversation(
        filepath=_cooked("ME2", "BioD_Nor_141aJacob"), conversation="norlm_relationship_00_dlg", play_through=True,
        import_materials=False,
    ) == {"FINISHED"}
    parent = bpy.data.collections["norlm_relationship_00_dlg"]
    line_cols = sorted(parent.children, key=lambda c: c["me3_frame_start"])
    assert len(line_cols) == 11, [c.name for c in line_cols]
    assert scene.frame_start == 0 and scene.frame_end > line_cols[-1]["me3_frame_start"]
    stage_cams = [o for o in bpy.data.objects if "me3_stage_camera" in o]
    tags = {o["me3_stage_camera"] for o in stage_cams}
    assert len(stage_cams) == len(tags) >= 3, sorted(o.name for o in stage_cams)
    second = line_cols[1]
    shown = [o for o in second.all_objects if o.type in ("ARMATURE", "MESH")]
    assert shown, second.name
    f0, f1 = line_cols[1]["me3_frame_start"], line_cols[2]["me3_frame_start"]
    for f, hidden in ((0, True), (f0, False), (f1 - 1, False), (f1 + 1, True)):
        scene.frame_set(f)
        assert shown[0].hide_render == hidden, (second.name, shown[0].name, f, hidden)
    print(f"[PASS] ME2 conversation played through: {len(line_cols)} lines in {scene.frame_end + 1} frames, "
          f"{len(stage_cams)} stage cameras shared, each line's actors shown while it plays")

    # The first game: a stage whose cameras come from its stage type
    setup("ME1")
    scene = bpy.context.scene
    assert bpy.ops.import_scene.me3_conversation(
        filepath=_cooked("ME1", "BIOA_NOR10_06locker_DSG"), conversation="", line="E0", import_materials=False,
    ) == {"FINISHED"}
    col = bpy.data.collections["nor20_empty_locker_dlg.E0"]
    cams = [o for o in col.objects if "me3_stage_camera" in o]
    assert [o["me3_stage_camera"] for o in cams] == ["Cam2_0_3"] and scene.camera == cams[0]
    print(f"[PASS] ME1 conversation line {col.name}: stage camera {cams[0].name}")


def check_cutscene_gestures() -> None:
    """A cutscene outside conversations plays its gesture tracks: in the Wards bar (Drinking), the
    salarian, the two patrons and the player's stand-in hold their starting poses (the player
    seated on the floor, injured) and play their keyed gestures over them."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    props = bpy.context.scene.me3_props
    props.me3_root = LE_ROOT
    props.game = "ME3"
    assert bpy.ops.me3.scan_install() == {"FINISHED"}
    assert bpy.ops.import_scene.me3_cutscene(
        filepath=_cooked("ME3", "BioD_CitHub_WardsFlux"), cutscene="Drinking.InterpData_1", import_materials=False,
    ) == {"FINISHED"}
    arms = {o["me3_group"]: o for o in bpy.data.objects if o.type == "ARMATURE" and "me3_group" in o}
    assert sorted(arms) == ["Girl", "Guy", "Player", "Salarian"], sorted(arms)
    assert arms["Player"].get("me3_stand_in") and arms["Player"]["me3_starting_pose"] == "HMM_DP_SitFloorInjured.DP_SitBehindCoverInjured_Idle"
    for name, arm in arms.items():
        tracks = [t.name for t in arm.animation_data.nla_tracks]
        assert arm.get("me3_starting_pose") and not arm.get("me3_reference_pose"), (name, dict(arm))
        assert tracks[0] == "Starting pose" and "Gestures" in tracks and arm.get("me3_gestures"), (name, tracks)
    total = sum(a["me3_gestures"] for a in arms.values())
    assert total >= 10, total
    # The bare import leaves gesture-only characters in their reference pose
    bpy.ops.wm.read_factory_settings(use_empty=True)
    props = bpy.context.scene.me3_props
    props.me3_root = LE_ROOT
    props.game = "ME3"
    assert bpy.ops.me3.scan_install() == {"FINISHED"}
    assert bpy.ops.import_scene.me3_cutscene(
        filepath=_cooked("ME3", "BioD_CitHub_WardsFlux"), cutscene="Drinking.InterpData_1", import_materials=False,
        starting_poses=False, gestures=False,
    ) == {"FINISHED"}
    bare = [o for o in bpy.data.objects if o.type == "ARMATURE" and "me3_group" in o]
    assert not bare or all(not o.get("me3_gestures") and not o.get("me3_starting_pose") for o in bare), [o.name for o in bare]
    print(f"[PASS] ME3 cutscene Drinking.InterpData_1: {len(arms)} characters in their starting poses with {total} gestures")


def check_me1_conversation_characters() -> None:
    """The first game's conversation lines have no actor groups: their gesture tracks name the
    characters (sActorTag), which stand on the stage's marks. In Udina's line on the Presidium:
    the player on Node1, Udina (the owner, whom the level places for another stage) on Node2,
    Anderson (first in the speaker list) on Node3, where the cam3_* shot looks, and Ashley and
    Kaidan, built from their appearance, on Pup1_1 and Pup1_2 behind the player."""
    import math

    import mathutils

    bpy.ops.wm.read_factory_settings(use_empty=True)
    props = bpy.context.scene.me3_props
    props.me3_root = LE_ROOT
    props.game = "ME1"
    assert bpy.ops.me3.scan_install() == {"FINISHED"}
    scene = bpy.context.scene
    assert bpy.ops.import_scene.me3_conversation(
        filepath=_cooked("ME1", "BIOA_STA30_02A_DSG"), conversation="sta20_human_ambassador_enter_dlg", line="E2",
        import_materials=False,
    ) == {"FINISHED"}
    arms = {o["me3_group"]: o for o in bpy.data.objects if o.type == "ARMATURE" and "me3_group" in o}
    marks = {k: a.get("me3_stage_mark") for k, a in arms.items()}
    assert marks == {"Player": "Node1", "Owner": "Node2", "sta20_captain": "Node3", "hench_humanfemale": "Pup1_1",
                     "hench_humanmale": "Pup1_2"}, marks
    assert arms["hench_humanmale"].get("me3_squad_member") == "BIOG_HumanMale_Hench_C"
    assert arms["sta20_captain"].get("me3_gestures") and all(a.get("me3_starting_pose") for a in arms.values()), \
        {k: (a.get("me3_starting_pose"), a.get("me3_gestures")) for k, a in arms.items()}
    cam = next(o for o in bpy.data.objects if o.get("me3_stage_camera", "").lower() == "cam3_1_1")
    scene.frame_set(scene.frame_start + 1)
    head = arms["sta20_captain"].matrix_world.translation + mathutils.Vector((0.0, 0.0, 1.6))
    axis = cam.matrix_world.to_3x3() @ mathutils.Vector((0.0, 0.0, -1.0))
    aim = math.degrees(axis.angle(head - cam.matrix_world.translation))
    assert aim < 4.0, aim
    print(f"[PASS] ME1 conversation line sta20_human_ambassador_enter_dlg.E2: {len(arms)} characters on the stage's "
          f"marks ({', '.join(f'{k} {v}' for k, v in marks.items())}), cam3_1_1 {aim:.1f} deg off Anderson's head")


def check_me1_squad_mates() -> None:
    """The first game's squad mates, which no level places, are built from their pawn types'
    appearances: on the Citadel arrival, Ashley, Kaidan and Joker (tags with a place after the
    name, hench_pilot_cockpit) get their body, head and hair, the morph's parameters on Joker's
    head and cap."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    props = bpy.context.scene.me3_props
    props.me3_root = LE_ROOT
    props.game = "ME1"
    assert bpy.ops.me3.scan_install() == {"FINISHED"}
    assert bpy.ops.import_scene.me3_cutscene(
        filepath=_cooked("ME1", "BIOA_STA20_A_Arrival_CIN"), cutscene="ANIMCUTSCENE_STA_20_A_Arrival_SEQ04.InterpData_1",
    ) == {"FINISHED"}
    arms = {o["me3_group"]: o for o in bpy.data.objects if o.type == "ARMATURE" and "me3_group" in o}
    squad = {g: a.get("me3_squad_member") for g, a in arms.items()}
    assert squad == {"Ash_": "BIOG_HumanFemale_Hench_C", "Joker_": "BIOG_Pilot_Hench_C",
                     "Kaiden1_": "BIOG_HumanMale_Hench_C", "PC_": None}, squad
    parts = {g: sorted(c.name.rsplit("_", 1)[-1] for c in a.children if c.type == "MESH") for g, a in arms.items() if squad[g]}
    assert all(len(p) == 3 and {"Hair", "Head"} <= set(p) for p in parts.values()), parts  # body, head, hair
    body = next(c for c in arms["Ash_"].children if c.type == "MESH" and not c.name.endswith(("_Head", "_Hair")))
    assert [s.material.name for s in body.material_slots] == ["HMF_ARM_HVYa_MAT_11a"], [s.material.name for s in body.material_slots]
    joker = {c.name.rsplit("_", 1)[-1]: c for c in arms["Joker_"].children if c.type == "MESH"}
    assert all(s.material.name.endswith(".hench_pilot") for part in ("Head", "Hair") for s in joker[part].material_slots), (
        [s.material.name for s in joker["Hair"].material_slots])
    assert joker["Hair"].material_slots[0].material.name.startswith("HMM_HAT_Cap_MAT_1a")
    print(f"[PASS] ME1 squad mates from their appearances: {', '.join(f'{g} ({squad[g]})' for g in sorted(parts))}")


def check_me2_cutscene_players() -> None:
    """The second game's cutscenes take the player from a shared sequence's outputs: PM for the
    male Shepard and PF for the female, whatever the group is called (Thane's son on the Citadel:
    Shep_ and HMF_PCFem_). The female stand-in wears her head, spelled HMF_HED_PROSheppard_MDL
    in this game. A cutscene whose only player group is HMM_PC_ (the guards' perp walk, through
    the Player Pawn output) plays it on either Shepard."""
    built = {}
    for package, cutscene, player in (
        ("BioD_CitAsL", "ANIMCUTSCENE_CitAsl_300_Success", "FEMALE"),
        ("BioD_CitAsL", "ANIMCUTSCENE_CitAsl_300_Success", "MALE"),
        ("BioD_CitHub_200Dialogue", "ANIMCUTSCENE_CitAsL_100_PerpWalk", "FEMALE"),
    ):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        props = bpy.context.scene.me3_props
        props.me3_root = LE_ROOT
        props.game = "ME2"
        assert bpy.ops.me3.scan_install() == {"FINISHED"}
        assert bpy.ops.import_scene.me3_cutscene(
            filepath=_cooked("ME2", package), cutscene=cutscene, player=player, import_materials=False,
        ) == {"FINISHED"}
        arms = {o["me3_group"]: o for o in bpy.data.objects if o.type == "ARMATURE" and "me3_group" in o}
        players = {g: sorted(c.name.rsplit("_", 1)[-1] for c in a.children if c.type == "MESH")
                   for g, a in arms.items() if "me3_player_face" in a}
        built[(cutscene, player)] = players
        meshes = sorted({c.data.name for a in arms.values() if "me3_player_face" in a for c in a.children if c.type == "MESH"})
        if player == "FEMALE":
            assert any("HMF_HED_PROSheppard_MDL" in m for m in meshes), meshes
    assert list(built[("ANIMCUTSCENE_CitAsl_300_Success", "FEMALE")]) == ["HMF_PCFem_"], built
    assert list(built[("ANIMCUTSCENE_CitAsl_300_Success", "MALE")]) == ["Shep_"], built
    assert list(built[("ANIMCUTSCENE_CitAsL_100_PerpWalk", "FEMALE")]) == ["HMM_PC_"], built
    print("[PASS] ME2 cutscene players from the shared sequence: PF -> HMF_PCFem_ (her head), PM -> Shep_, "
          "Player Pawn's HMM_PC_ on a female Shepard")


def check_scan_restore() -> None:
    """A scan comes back in new scenes, after a restart and in a reopened file, from the cache;
    with an empty cache, an unmodded install's index is the shipped one."""
    assets = _sub("ui.assets")
    operators = _sub("ui.operators")
    ai = _sub("me3_io.asset_index")
    cache = tempfile.mkdtemp(prefix="me3_scan_restore_", dir=OUT_DIR)
    real_cache_dir = assets.cache_dir
    assets.cache_dir = lambda: cache
    try:
        assets.clear_index_jobs()
        operators.clear_resolver_cache()
        bpy.ops.wm.read_factory_settings(use_empty=True)
        props = bpy.context.scene.me3_props
        props.me3_root = LE_ROOT
        props.game = "ME1"
        assert bpy.ops.me3.scan_install() == {"FINISHED"}
        job = assets.current_job(bpy.context)
        shipped = os.path.isfile(ai.shipped_file("LE1"))
        assert job.state == "ready", job.state
        if shipped:  # read nothing: the shipped index fits the install, and is now its cache
            assert "shipped" in job.message, job.message
            assert os.path.isfile(job.cache_path)
        n_levels = len(props.level_items)
        assert assets.scan_records()[0]["game"] == "ME1"

        def new_scene(name):
            scene = bpy.data.scenes.new(name)
            assert len(scene.me3_props.level_items) == 0
            return scene

        # A new scene (no folder set anywhere): the last scan's folder and game, and its lists
        s2 = new_scene("Restore2")
        assert assets.restore_scan(s2)
        p2 = s2.me3_props
        assert (p2.game, os.path.normpath(p2.me3_root)) == ("ME1", os.path.normpath(LE_ROOT))
        assert len(p2.level_items) == n_levels
        assert assets.current_index(assets.scene_context(s2)) is job.index  # the loaded index, shared
        assert not assets.restore_scan(s2)  # nothing left to restore

        # A new session: nothing in memory, the index from the cache
        assets.clear_index_jobs()
        operators.clear_resolver_cache()
        s3 = new_scene("Restore3")
        assert "from the cache" in assets.restore_scan(s3)
        assert len(s3.me3_props.level_items) == n_levels

        # The folder set, Game on Auto: the folder's latest scan (Mass Effect 1, not Auto's 3)
        s4 = new_scene("Restore4")
        s4.me3_props.me3_root = LE_ROOT
        assert assets.restore_scan(s4) and s4.me3_props.game == "ME1"
        # A game never scanned: nothing
        s5 = new_scene("Restore5")
        s5.me3_props.me3_root = LE_ROOT
        s5.me3_props.game = "ME2"
        assert not assets.restore_scan(s5) and len(s5.me3_props.level_items) == 0

        # A saved file reopened in a new session: its lists are kept (browsed category, ticks), the
        # index comes back
        p2.browse = "WEAPON"
        assert len(p2.asset_items) > 0
        p2.asset_items[0].selected = True
        path = os.path.join(OUT_DIR, "scan_restore.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path)
        assets.clear_index_jobs()
        operators.clear_resolver_cache()
        bpy.ops.wm.open_mainfile(filepath=path)
        s2 = bpy.data.scenes["Restore2"]
        assert assets.current_job(assets.scene_context(s2)) is None
        assert assets.restore_scan(s2)
        assert s2.me3_props.asset_items[0].selected and s2.me3_props.asset_items_category == "WEAPON"
        assert assets.current_index(assets.scene_context(s2)) is not None
    finally:
        assets.cache_dir = real_cache_dir
        assets.clear_index_jobs()
    print(f"[PASS] scan restore: new scene, new session, folder on Auto, reopened file ({n_levels} levels, "
          f"{'shipped' if shipped else 'read'} index)")


def check_split_parts() -> None:
    """Split into Parts: the Atlas and the Avenger as one object per bone, the same faces and
    materials as the whole mesh, and every part vertex posed where the whole mesh's is."""
    import math
    from collections import Counter

    import numpy as np

    resolver_mod = _sub("me3_io.asset_resolver")
    meshes = _sub("blender_import.mesh_builder")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    col = bpy.context.scene.collection
    builder = meshes.MeshBuilder(resolver_mod.AssetResolver(LE_ROOT, game="LE3"), None)

    def coords(obj, evaluated: bool):
        me = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh() if evaluated else obj.data
        co = np.empty(len(me.vertices) * 3)
        me.vertices.foreach_get("co", co)
        if evaluated:
            obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
        return co.reshape(-1, 3)

    def face_mats(obj):
        idx = np.empty(len(obj.data.polygons), dtype=np.int32)
        obj.data.polygons.foreach_get("material_index", idx)
        return Counter(getattr(obj.data.materials[i], "name", None) for i in idx.tolist())

    for package, name, min_parts, bone in (("SFXPawn_Atlas", "CRB_ATA_NKDa_MDL", 30, "LeftArm"),
                                           ("SFXGUI_W_A_Avenger", "WPN_ASLa_MDL", 8, "Butt")):
        pkg = builder.resolver.get_package(package)
        exp = next(e for e in pkg.find_exports_by_class("SkeletalMesh") if e.object_name == name)
        arm_w, whole, _ = builder.build_skeletal_mesh(pkg, exp, col)
        arm_s, first, _ = builder.build_skeletal_mesh(pkg, exp, col, split_parts=True)
        parts = [o for o in arm_s.children if o.type == "MESH"]
        assert first in parts and len(parts) >= min_parts, (name, len(parts))
        assert all(o.get(meshes.PART_OF_PROP) == name for o in parts)
        assert bone in {o[meshes.PART_BONE_PROP] for o in parts}, sorted(o[meshes.PART_BONE_PROP] for o in parts)
        assert sum(len(o.data.polygons) for o in parts) == len(whole.data.polygons)
        merged = Counter()
        for o in parts:
            merged.update(face_mats(o))
        assert merged == face_mats(whole)
        assert max(len(o.vertex_groups) for o in parts) < len(whole.vertex_groups)
        for arm in (arm_w, arm_s):
            for k, pb in enumerate(arm.pose.bones):
                pb.rotation_mode = "XYZ"
                pb.rotation_euler = (math.radians(7 + k % 5), math.radians(-4 - k % 3), math.radians(3))
        bpy.context.view_layer.update()
        rest, posed = coords(whole, False), coords(whole, True)
        at = {}  # rest position -> the whole mesh's vertices there (twins may be weighted apart)
        for i, c in enumerate(rest):
            at.setdefault(tuple(np.round(c, 5)), []).append(i)
        worst = 0.0
        for o in parts:
            for c, e in zip(coords(o, False), coords(o, True)):
                twins = at[tuple(np.round(c, 5))]
                worst = max(worst, float(np.abs(posed[twins] - e).max(axis=1).min()))
        assert worst < 1e-5, (name, worst)
        print(f"[PASS] {name} split into {len(parts)} parts: same faces and materials, posed within {worst:.1e} m")


def check_whole_characters() -> None:
    """Whole characters through the sidebar: found by any words of their name, built from the template
    the game spawns, with the armour pieces no mesh component carries, and their animations listed."""
    assets = _sub("ui.assets")
    panels = _sub("ui.panels")
    ai = _sub("me3_io.asset_index")
    # game, search, name, (body mesh, an object of it), pieces hung on bones, its own animation set
    cases = (
        ("ME3", "cerberus atlas", "Atlas", ("CRB_ATA_NKDa_MDL", "Canopy"), 7, "CRB_ATA_CB_Atlas"),
        ("ME2", "tali", "Tali", ("QRN_TLI_LGTa_MDL", "Tali"), 0, ""),
        ("ME1", "saren", "Saren", ("", ""), 0, ""),
    )
    for game, text, name, (body, part), n_pieces, own_set in cases:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        props = scene.me3_props
        props.me3_root = LE_ROOT
        props.game = game
        assert bpy.ops.me3.scan_install() == {"FINISHED"}
        # A search in another category says there is more; Everything lists whole characters first
        props.browse = "WEAPON"
        props.asset_filter = text
        shown = len(assets.shown_asset_items(props))
        assert assets.found_elsewhere(props, assets.current_index(bpy.context), text, shown) > 0
        assert bpy.ops.me3.search_everything(text=text) == {"FINISHED"} and props.browse == assets.EVERYTHING
        listed = [(it.name, it.kind) for it in props.asset_items]
        assert (name, ai.KIND_PAWN) in listed[:3], listed[:5]
        props.active_asset_index = listed.index((name, ai.KIND_PAWN))
        _settings().asset_max_texture_size = "512"
        assert bpy.ops.me3.import_assets() == {"FINISHED"}
        arm = assets.target_armature(bpy.context)
        assert arm is not None and arm.name.startswith(name) and arm["me3_template"], arm
        meshes = [o for o in scene.objects if o.type == "MESH"]
        assert meshes and all(o.visible_get() for o in meshes)
        hung = [o for o in meshes if o.parent is arm and o.parent_type == "BONE"]
        assert len(hung) == n_pieces, [o.name for o in hung]
        names = " ".join(o.name for o in meshes)
        assert body in arm["me3_body"] and part in names, (arm["me3_body"], names)
        assert not any("Broken" in o.name for o in meshes), names  # the shattered canopy stays out
        assert len(props.rig_anim_items) > 0
        if own_set:
            i = next(i for i, it in enumerate(props.rig_anim_items) if it.name == own_set)
            assert props.rig_anim_items[i].own
            props.active_rig_anim_index = i
            seqs = [it for it in props.anim_items if panels.anim_item_shown(it, props.anim_filter)]
            assert len(seqs) > 10 and all(it.anim_set == own_set for it in seqs)
        print(f"[PASS] {game} whole character: {name}, {len(meshes)} meshes ({len(hung)} hung on bones), "
              f"{len(props.rig_anim_items)} animation sets")


def check_imported_animations() -> None:
    """The Animations panel's Actions on the Atlas: a sequence is imported once however it is asked for,
    an additive one moves the reference pose instead of folding it up, and removing takes an imported
    Action off the armature, its NLA strips with it, but not one made by hand or used elsewhere."""
    assets, preview = _sub("ui.assets"), _sub("ui.preview")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    props = scene.me3_props
    props.me3_root, props.game = LE_ROOT, "ME3"
    assert bpy.ops.me3.scan_install() == {"FINISHED"}
    assert bpy.ops.me3.search_everything(text="cerberus atlas") == {"FINISHED"}
    props.active_asset_index = next(i for i, it in enumerate(props.asset_items) if it.name == "Atlas")
    props.asset_materials = False
    assert bpy.ops.me3.import_assets() == {"FINISHED"}
    arm = assets.target_armature(bpy.context)
    ad = lambda: arm.animation_data
    row = lambda: bpy.data.actions[props.active_action_index] if props.active_action_index >= 0 else None
    rest = {b.name: b.head_local.copy() for b in arm.data.bones}

    def tick(*sequences) -> None:
        for it in props.anim_items:
            it.selected = it.sequence in sequences

    def farthest(action) -> float:
        """How far any joint gets from the rest pose, in metres."""
        worst = 0.0
        for f in range(int(action.frame_range[0]), int(action.frame_range[1]) + 1, 3):
            scene.frame_set(f)
            worst = max(worst, max((arm.pose.bones[n].head - p).length for n, p in rest.items()))
        return worst

    idle, flinch, base = "CRB_ATA_CB_Atlas.CB_Idle", "CRB_ATA_DG_HitReacts.ADD_DG_Light_HitReact1", "CRB_ATA_CB_Atlas.ADD_CB_BasePose"
    tick("CB_Idle", "ADD_DG_Light_HitReact1", "ADD_CB_BasePose")
    for _ in range(3):
        assert bpy.ops.me3.import_anim_sequences() == {"FINISHED"}
        assert sorted(bpy.data.actions.keys()) == sorted((idle, flinch, base)), bpy.data.actions.keys()
        assert row() == ad().action and row() is not None

    # The keys are offsets: the base pose has none, a light flinch a few degrees a joint
    actions = bpy.data.actions
    assert actions[flinch]["me3_additive"] and actions[base]["me3_additive"] and "me3_additive" not in actions[idle]
    reach = {}
    for name in (base, flinch):
        preview.assign_action(arm, actions[name])
        reach[name] = farthest(actions[name])
    assert reach[base] < 0.001 and 0.01 < reach[flinch] < 0.5, reach

    # Previewing and keeping an imported sequence gives the Action it has
    props.active_anim_index = next(i for i, it in enumerate(props.anim_items) if it.name == idle)
    assert ad().action.name == "Preview " + idle and row() is None
    assert bpy.ops.me3.keep_anim_preview() == {"FINISHED"}
    assert ad().action == actions[idle] == row() and len(actions) == 3

    # An additive sequence version 1.5.0 imported as a pose is replaced where it is used
    del actions[flinch]["me3_additive"]
    _sub("blender_import.anim_builder").push_action_to_nla(arm, actions[flinch])
    tick("ADD_DG_Light_HitReact1")
    assert bpy.ops.me3.import_anim_sequences() == {"FINISHED"}
    assert len(actions) == 3 and actions[flinch]["me3_additive"]
    strip = ad().nla_tracks[0].strips[0]
    assert strip.action == actions[flinch] and strip.action_slot is not None

    # Removing: the armature's Action (back to the rest pose), its strips; not an Action made by hand
    assert ad().action == actions[flinch]
    assert bpy.ops.me3.remove_action(action=flinch) == {"FINISHED"}
    assert flinch not in actions and ad().action is None and not len(ad().nla_tracks) and row() is None
    scene.frame_set(5)
    assert max((arm.pose.bones[n].head - p).length for n, p in rest.items()) < 1e-4
    mine = actions.new("Mine")
    mine.slots.new("OBJECT", arm.name)
    preview.assign_action(arm, mine)
    try:
        bpy.ops.me3.remove_action(action="Mine")
        raise AssertionError("removed an Action the add-on didn't import")
    except RuntimeError:
        pass
    # One that another armature plays leaves this one's list and stays in the file
    other = bpy.data.objects.new("Other", arm.data)
    scene.collection.objects.link(other)
    preview.assign_action(other, actions[idle])
    assert bpy.ops.me3.remove_all_actions() == {"FINISHED"}
    assert sorted(actions.keys()) == [idle, "Mine"] and other.animation_data.action == actions[idle]
    assert ad().action == mine and not preview.action_shown(actions[idle], arm)
    print(f"[PASS] Imported animations: once each, additive ones within {reach[flinch] * 100:.0f} cm of the rest pose, removed")


def check_unhurt_reapers() -> None:
    """The Reapers' masters cut the mesh away around wounds: an imported Brute has none, so none of its
    opaque or masked materials ends up see-through."""
    characters = _sub("me3_io.characters")
    resolver = _sub("me3_io.asset_resolver").AssetResolver(LE_ROOT, game="LE3")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    before = os.environ.get("ME3_GRAPH_MATERIALS")
    os.environ.pop("ME3_GRAPH_MATERIALS", None)
    try:
        materials = _sub("blender_import.material_builder").MaterialBuilder(
            resolver=resolver, max_texture_size=256, import_textures=True)
        builder = _sub("blender_import.mesh_builder").MeshBuilder(resolver=resolver, mat_builder=materials)
        pkg = resolver.get_package("SFXPawn_Brute")
        template = next(e for e in characters.template_exports(pkg) if e.object_name.lower() == "brute")
        with resolver.hint_scope(_sub("blender_import.level_builder").map_hint_packages(pkg, resolver), tables_only=True):
            arm = _sub("blender_import.character_builder").build_character(
                pkg, template, resolver, builder, bpy.context.scene.collection, "Brute")
    finally:
        if before is not None:
            os.environ["ME3_GRAPH_MATERIALS"] = before
    mats = {s.material for o in arm.children_recursive if o.type == "MESH" for s in o.material_slots if s.material}
    alphas = {}
    for m in mats:
        bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            alpha = bsdf.inputs["Alpha"]
            alphas[m.name] = None if alpha.is_linked else alpha.default_value
    assert alphas and all(a is None or a > 0.5 for a in alphas.values()), alphas
    print(f"[PASS] Brute: {len(mats)} materials, none cut away: {alphas}")


def run_blender_tests() -> None:
    ext.register()
    check_scan_restore()
    check_whole_characters()
    check_imported_animations()
    check_unhurt_reapers()
    for game, case in CASES.items():
        run_game(game, case)
    check_terrain()
    check_ambient_poses()
    check_me2_vignettes()
    check_material_graphs()
    check_decals()
    check_stage_cameras()
    check_conversations()
    check_cutscene_gestures()
    check_me1_squad_mates()
    check_me1_conversation_characters()
    check_split_parts()
    check_me2_cutscene_players()
    # The original game's kind of error for the 2007 / 2010 releases is clear, not a crash
    game_mod = _sub("me3_io.game")
    try:
        game_mod.profile_for_versions(491, 1008)
    except game_mod.UnsupportedGameError as ex:
        assert "Legendary Edition" in str(ex)
    print("[PASS] Legendary Edition: Mass Effect 1, 2 and 3")


if __name__ == "__main__":
    if not LE_ROOT or not os.path.isdir(os.path.join(LE_ROOT, "Game")):
        print("[SKIP] Set LE_ROOT to a Mass Effect Legendary Edition install (the folder containing Game) to run these tests.")
    else:
        run_blender_tests()
