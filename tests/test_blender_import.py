"""Headless Blender 5.2 integration test for the Mass Explorer extension.

Needs a Mass Effect 3 install. Set ME3_ROOT to its folder (the one containing BIOGame);
the test is skipped when it is unset. The test saves and reloads a .blend in ME3_TEST_OUT
(default: the system temp folder).
"""

import json
import os
import sys
import tempfile

import bpy

# Add parent of ME3_Blender so we can import it as a package matching Blender extension behavior
WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT = os.path.dirname(WORKSPACE)
PKG_NAME = os.path.basename(WORKSPACE)
if PARENT not in sys.path:
    sys.path.insert(0, PARENT)

import importlib

ext = importlib.import_module(PKG_NAME)

ME3_ROOT = os.environ.get("ME3_ROOT", "")
OUT_DIR = os.environ.get("ME3_TEST_OUT") or tempfile.gettempdir()
# This suite checks the hand-built material graphs; the authored ones (when their archives are
# installed) are checked by tests/test_blender_legendary.py.
os.environ["ME3_GRAPH_MATERIALS"] = "off"
COOKED = os.path.join(ME3_ROOT, "BIOGame", "CookedPCConsole")


def _sub(module: str):
    return importlib.import_module(f"{PKG_NAME}.{module}")


def _check_vertex_data(obj, attr: str) -> None:
    """The object's shared mesh lacks `attr`; the evaluated mesh has it per vertex, from the data mesh."""
    import numpy as np

    want = _sub("blender_import.vertex_data").instance_vertex_colors(obj, attr)
    assert want is not None and len(want) == len(obj.data.vertices), obj.name
    shared = obj.data.attributes.get(attr)
    assert shared is None or shared.domain == "CORNER", f"{attr} written to the shared mesh of {obj.name}"
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    me = ev.to_mesh()
    try:
        col = me.color_attributes.get(attr)
        assert col is not None and col.domain == "POINT", (obj.name, attr)
        got = np.empty(len(col.data) * 4, dtype=np.float32)
        col.data.foreach_get("color", got)
        assert np.allclose(got.reshape(-1, 4), want, atol=1e-6), obj.name
    finally:
        ev.to_mesh_clear()


def run_blender_tests() -> None:
    # 1. Register / unregister / re-register cleanly
    ext.register()
    ext.unregister()
    ext.register()
    print("[PASS] Extension register/unregister")

    # Clear default scene
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # Re-register after factory reset clears scene props? read_factory_settings keeps registered classes & Scene props
    anim_builder = _sub("blender_import.anim_builder")
    build_action_on_armature = anim_builder.build_action_on_armature
    level_builder = _sub("blender_import.level_builder")
    LevelImportOptions = level_builder.LevelImportOptions
    import_level_package = level_builder.import_level_package
    MaterialBuilder = _sub("blender_import.material_builder").MaterialBuilder
    MeshBuilder = _sub("blender_import.mesh_builder").MeshBuilder
    animation = _sub("me3_io.animation")
    parse_anim_set = animation.parse_anim_set
    AssetResolver = _sub("me3_io.asset_resolver").AssetResolver

    # 1b. Sequence timing (no game data): 60 frames at 30 fps, RateScale 1.25
    seq_t = animation.AnimSequenceData(name="t", sequence_name="t", length=2.0, num_frames=60, rate_scale=1.25, tracks=[])
    src, dur = anim_builder.sequence_timing(seq_t, 30.0)
    assert abs(dur - 59 / 1.25) < 1e-6 and len(src) == 49 and src[-1] == 59.0 and abs(src[1] - 1.25) < 1e-9, (dur, len(src), src[:2])
    src, dur = anim_builder.sequence_timing(seq_t, 24.0, apply_rate_scale=False)
    assert abs(dur - 59 * 24 / 30) < 1e-6 and abs(src[1] - 1.25) < 1e-9, (dur, src[:2])
    assert animation._uniform_key_times(3, 61) == [0.0, 30.0, 60.0]
    print("[PASS] Sequence timing: RateScale and scene fps")

    resolver = AssetResolver(ME3_ROOT)
    mat_builder = MaterialBuilder(resolver=resolver, max_texture_size=512, import_textures=True)
    mesh_builder = MeshBuilder(resolver=resolver, mat_builder=mat_builder)

    # 2. Test scan_install operator
    bpy.context.scene.me3_props.me3_root = ME3_ROOT
    res = bpy.ops.me3.scan_install()
    assert res == {"FINISHED"}
    assert len(bpy.context.scene.me3_props.level_items) > 100
    print(f"[PASS] Operator me3.scan_install populated {len(bpy.context.scene.me3_props.level_items)} levels")

    # 2b. Selecting a BioP level lists its streaming sub-levels; only ticked ones are imported
    props = bpy.context.scene.me3_props
    names = [it.name for it in props.level_items]
    assert "BioP_Cat002" in names, "level list should show file names, not lower-cased keys"
    props.active_level_index = names.index("BioP_Cat002")
    subs = props.sublevel_items
    assert props.sublevel_parent == "biop_cat002" and len(subs) > 5, (props.sublevel_parent, len(subs))
    assert all("_LOC_" not in s.name.upper() and not s.name.lower().startswith("bios_") for s in subs)
    assert any(s.name.startswith("BioD_") for s in subs) and all(s.selected == s.found for s in subs)
    props.include_design_levels = False
    bpy.ops.me3.list_sublevels()
    assert not any(s.selected for s in subs if s.name.lower().startswith("biod_"))
    bpy.ops.me3.select_sublevels(action="NONE")
    assert not any(s.selected for s in subs)
    picked = [s.name for s in subs if s.found and s.name.startswith("BioA_")][:2]
    for s in subs:
        s.selected = s.name in picked
    props.import_materials = False
    props.import_skeletal_meshes = False
    props.import_lights = False
    assert bpy.ops.me3.import_selected_level() == {"FINISHED"}
    root_col = bpy.data.collections["BioP_Cat002"]
    assert sorted(c.name for c in root_col.children) == sorted(picked), [c.name for c in root_col.children]
    for col in [root_col, *root_col.children_recursive]:
        for obj in list(col.objects):
            bpy.data.objects.remove(obj)
    for col in [*root_col.children_recursive, root_col]:
        bpy.data.collections.remove(col)
    props.include_design_levels = True
    props.import_materials = props.import_skeletal_meshes = props.import_lights = True
    print(f"[PASS] Sub-level checklist: {len(subs)} listed for BioP_Cat002, imported only {picked}")

    # 3. Test StaticMesh + Material + TFC Texture import
    shuttle = resolver.get_package("BioA_Cat002_050Shuttle")
    sm_exp = shuttle.find_exports_by_class("StaticMesh")[0]
    sm_mesh = mesh_builder.get_or_create_static_mesh(shuttle, sm_exp)
    assert len(sm_mesh.vertices) > 100
    assert len(sm_mesh.polygons) > 100
    assert len(sm_mesh.uv_layers) >= 1
    assert len(sm_mesh.materials) >= 1
    assert sm_mesh.has_custom_normals
    sm_obj = bpy.data.objects.new(sm_exp.object_name, sm_mesh)
    bpy.context.scene.collection.objects.link(sm_obj)
    print(f"[PASS] StaticMesh imported: {sm_mesh.name} verts={len(sm_mesh.vertices)} polys={len(sm_mesh.polygons)} mats={len(sm_mesh.materials)}")

    # Check decoded images have non-zero pixel data
    assert len(bpy.data.images) > 0
    sample_img = bpy.data.images[0]
    assert sample_img.size[0] > 0 and sample_img.size[1] > 0
    print(f"[PASS] Packed TFC/PCC images created: {len(bpy.data.images)} (sample {sample_img.name} {sample_img.size[0]}x{sample_img.size[1]})")

    # 3a. A later import (new builders, as each operator call makes) reuses tagged datablocks;
    # different texture settings build new ones, and vertex-colour copies are not tagged.
    counts = lambda: (len(bpy.data.meshes), len(bpy.data.materials), len(bpy.data.images))
    before = counts()
    mb2 = MaterialBuilder(resolver=resolver, max_texture_size=512, import_textures=True)
    again = MeshBuilder(resolver=resolver, mat_builder=mb2).get_or_create_static_mesh(shuttle, sm_exp)
    assert again == sm_mesh and counts() == before, (before, counts())
    mb3 = MaterialBuilder(resolver=resolver, max_texture_size=256, import_textures=True)
    other = MeshBuilder(resolver=resolver, mat_builder=mb3).get_or_create_static_mesh(shuttle, sm_exp)
    assert other != sm_mesh and len(bpy.data.images) > before[2]
    assert other.materials[0] != sm_mesh.materials[0]
    vc_copy = sm_mesh.copy()
    vc_copy.pop("me3_key", None)
    assert "me3_key" in sm_mesh and "me3_key" not in vc_copy
    for m in {*other.materials} - {*sm_mesh.materials}:
        bpy.data.materials.remove(m)
    for img in [i for i in bpy.data.images if i.get("me3_key", "").endswith("|256")]:
        bpy.data.images.remove(img)
    bpy.data.meshes.remove(other)
    bpy.data.meshes.remove(vc_copy)
    assert counts() == before, (before, counts())
    print(f"[PASS] Cross-import reuse: second import added nothing; a 256 px import built its own copies")

    # 3a2. Packed-sheet and texture-less masters (shuttle + Thessia facades). Their textures and
    # parents live in BioP_Cat002, so build them under the level's hint packages.
    def _src(sock):
        return sock.links[0].from_node if sock.links else None

    with resolver.hint_scope(level_builder.level_hint_packages(shuttle, resolver, [])):
        def _shuttle_mat(name, pkg=shuttle):
            return mat_builder.get_or_create_material(pkg, next(e for e in pkg.exports if e.object_name == name and "Material" in e.class_name))

        ld = _shuttle_mat("SDetail_White09_Inst").node_tree.nodes["Principled BSDF"]
        seps = [n for n in ld.id_data.nodes if n.type == "SEPARATE_COLOR"]
        assert any(n.inputs[0].links[0].from_node.image.name.startswith("LD_Hardsurfaces_Sheet01") for n in seps), "LD sheet not split into masks"
        assert _src(ld.inputs["Base Color"]).type == "MIX", "LD sheet used as a colour map"
        assert _src(ld.inputs["Emission Color"]).type == "VECT_MATH"
        screens = _shuttle_mat("Shuttle_Interior_Screens").node_tree.nodes["Principled BSDF"]
        assert screens.inputs["Roughness"].default_value < 0.2 and max(screens.inputs["Base Color"].default_value[:3]) < 0.1
        light = _shuttle_mat("Shuttle_Interior_Light").node_tree.nodes["Principled BSDF"]
        assert light.inputs["Emission Strength"].default_value > 0 and min(light.inputs["Emission Color"].default_value[:3]) == 1.0
        cat = resolver.get_package("BioP_Cat002")
        fw = _shuttle_mat("FrameWindow_INST01", cat).node_tree.nodes["Principled BSDF"]
        assert _src(fw.inputs["Base Color"]).type == "SEPARATE_COLOR" and fw.inputs["Emission Color"].links
        bridge = resolver.get_package("BioA_Cat002_200Bridge")
        water = _shuttle_mat("Water_LitTrans_Optomized", bridge)
        wb = water.node_tree.nodes["Principled BSDF"]
        assert water.surface_render_method == "BLENDED" and not wb.inputs["Base Color"].links, "water sheet used as colour"
        assert any(n.type == "FRESNEL" for n in water.node_tree.nodes) and wb.inputs["Alpha"].links
        # Masked foliage with a DXT1 diffuse cuts out with R of its separate mask texture
        branch = _shuttle_mat("Branch_Move_inst", bridge).node_tree.nodes["Principled BSDF"]
        clip = _src(branch.inputs["Alpha"])
        assert clip is not None and clip.type == "MATH" and clip.operation == "GREATER_THAN"
        sep = clip.inputs[0].links[0].from_node
        assert sep.type == "SEPARATE_COLOR" and clip.inputs[0].links[0].from_socket.name == "Red"
        assert sep.inputs[0].links[0].from_node.image.name.startswith("Pres_Branch_01_Mask")
        # Cerberus gunship: Emissive_Dup_Map reuses the spec map, whose alpha marks large hull areas
        gun = _shuttle_mat("CBT_AGS_NKDa_MAT_1a_INST", resolver.get_package("BioD_Cat002_180Gunship")).node_tree.nodes["Principled BSDF"]
        assert gun.inputs["Base Color"].links and not gun.inputs["Emission Color"].links, "gunship spec map used as emission"
        # Temple force shield: additive caustics, not its distortion map (listed first)
        shield = _shuttle_mat("Temple_ForceSheild", resolver.get_package("BioD_Cat002_600Cover"))
        imgs = [n.image.name for n in shield.node_tree.nodes if n.type == "TEX_IMAGE"]
        assert len(imgs) == 1 and imgs[0].startswith("water_caustic_01"), imgs
        assert any(n.type == "EMISSION" and n.inputs["Color"].links for n in shield.node_tree.nodes)
        # Smoke cards (Smoke_Card_static): an unlit see-through plume, not an opaque brown sheet
        smoke = _shuttle_mat("Smoke_Thessia", cat)
        sb = smoke.node_tree.nodes["Principled BSDF"]
        assert smoke.get("me3_unlit") and smoke.surface_render_method == "BLENDED"
        assert not sb.inputs["Base Color"].links and sb.inputs["Emission Color"].links and sb.inputs["Alpha"].links
        smoke_tex = [n for n in smoke.node_tree.nodes if n.type == "TEX_IMAGE"]
        trail = [n for n in smoke_tex if n.image.name.startswith("env_smoke_trail")]
        # env_smoke_trail clamps U only (AddressX = TA_Clamp): its coordinate is clamped by hand
        assert len(trail) == 4 and all(n.inputs["Vector"].links[0].from_node.type == "COMBXYZ" for n in trail)
        assert next(n for n in smoke_tex if n.image.name.startswith("Gradient_Clamped")).extension == "EXTEND"
        # Tree trunks: the normal map is named ..._NormDreamTree01_Diff; its V8U8 format keeps it out of the colour slot
        trunk = _shuttle_mat("Trunk", bridge).node_tree.nodes["Principled BSDF"]
        assert _src(trunk.inputs["Base Color"]).image.name.startswith("DreamTree01_DiffDreamTree01_Diff")
        # Water_Cheap (opaque, reflection-only): Fresnel-weighted cube-map reflection, not flat white
        wc = _shuttle_mat("Water_Cheap", resolver.get_package("BioA_Cat002"))
        env = next(n for n in wc.node_tree.nodes if n.type == "TEX_ENVIRONMENT")
        assert env.image.name.startswith("thessia_map_Tex_equirect") and env.image.packed_file and env.inputs["Vector"].links
        assert wc.node_tree.nodes["Principled BSDF"].inputs["Base Color"].links
        # Blast decals: Scortchmark_Stack holds three masks (opacity), never colour; DECAL_Ash is
        # black (Brightness 0), DECAL_Burn_01 glows in Color where its fractal is bright
        for name, pkg, family in (("DECAL_Ash", bridge, "decal_ash"), ("BlastMark_plusAsh_Decal", cat, "blastmark_ash"),
                                  ("DECAL_Burn_01", cat, "decal_burn")):
            dm = _shuttle_mat(name, pkg)
            db = dm.node_tree.nodes["Principled BSDF"]
            assert dm.get("me3_material_family") == family and dm.surface_render_method == "BLENDED", (name, dm.get("me3_material_family"))
            assert not db.inputs["Base Color"].links and db.inputs["Alpha"].links, name
            stack = [n for n in dm.node_tree.nodes if n.type == "TEX_IMAGE" and n.image.name.startswith("Scortchmark_Stack")]
            assert stack and all(l.to_node.type == "SEPARATE_COLOR" for n in stack for l in n.outputs["Color"].links), f"{name}: mask stack used as colour"
            if family == "decal_ash":
                assert _src(db.inputs["Emission Color"]).type == "COMBXYZ"
            if family == "decal_burn":
                assert db.inputs["Emission Color"].links and any(n.type == "TEX_IMAGE" and n.image.name.startswith("fx_Fractal_04C") for n in dm.node_tree.nodes)
        # Decal_Unlit_MM: colour Diffuse Tint (unset: black) times its texture, opacity its alpha^Mask Sharpness
        du = _shuttle_mat("Decal_Unlit_MM", cat)
        dub = du.node_tree.nodes["Principled BSDF"]
        assert du.get("me3_material_family") == "decal_unlit" and not dub.inputs["Base Color"].links and dub.inputs["Alpha"].links
        tint = _sub("blender_import.material_builder").find_param_node(du.node_tree, "Diffuse Tint")
        assert tint is not None and max(tint.outputs[0].default_value[:3]) == 0.0, "Decal_Unlit_MM tint should default to black"
        assert _src(dub.inputs["Emission Color"]).type == "VECT_MATH"
    print("[PASS] Packed-sheet materials: LD_Hardsurfaces masks tinted, FrameWindow facade, flat screen/light, water, foliage mask, gunship, force shield, smoke card, tree trunk, cheap water, blast and unlit decals")

    # 3b. Character materials: hair/lash/eye/visor families, skin transmission is not a tint,
    # spec-map emissive masks use one channel, and alpha is a packed channel
    ash = resolver.get_package("BioH_Ashley_00")

    def _ash_mat(name):
        exp = next(e for e in ash.exports if e.object_name == name and e.class_name == "MaterialInstanceConstant")
        return mat_builder.get_or_create_material(ash, exp)

    fams = {
        "HMF_HIR_PROAshley_Mat_1a": "hair",
        "HMF_HED_PROLash_Mat_1a": "lash",
        "HMF_EYE_PROAshley_MAT_1a": "eye",
        "HMF_HGR_HVY_BRTb_VSR_MAT_1a": "visor",
    }
    for mname, fam in fams.items():
        assert _ash_mat(mname).get("me3_material_family") == fam, mname
    face = _ash_mat("HMF_HED_PROAshley_Face_Mat_1a")
    fb = face.node_tree.nodes["Principled BSDF"]
    assert fb.inputs["Base Color"].links and fb.inputs["Base Color"].links[0].from_node.type == "TEX_IMAGE", "face tinted"
    assert fb.inputs["Subsurface Weight"].default_value > 0.1
    assert all(img.alpha_mode == "CHANNEL_PACKED" for img in bpy.data.images)
    marine = resolver.get_package("BioH_Marine_00")
    san = mat_builder.get_or_create_material(marine, next(e for e in marine.exports if e.object_name == "HMM_ARM_SANa_MAT_1a"))
    em = san.node_tree.nodes["Principled BSDF"].inputs["Emission Color"].links[0].from_node
    assert em.type == "MIX" and em.inputs["A"].links[0].from_node.type == "MAP_RANGE", "emissive mask should be thresholded alpha"
    print(f"[PASS] Character materials: {sorted(fams.values())}, face SSS, packed alpha, masked emissive")

    # 3c. Tint masters: clothes, armour and the Citadel's hover-car copy of TNT_MASTER_MAT, each
    # with its tint colours as parameter nodes (graphs checked against the shaders by bake in
    # E:\tests\ME3_Blender_20261210_tnt\check_tnt_bake.py)
    find_param = _sub("blender_import.material_builder").find_param_node
    tints = {}
    for pkg_name, mname, fam, params in (
        ("BIOG_HMF_ARM_CTH_R", "HMF_ARM_CTHb_MAT_2a", "tint_clothes", ("TNT_Colour_01", "TNT_Param_01", "SkinTone", "TNT_Desaturation_Scalar")),
        ("BIOG_HMF_ARM_HVY_R", "HMF_ARM_HVYa_MAT_1a", "tint_armour", ("TNT_Colour_04", "Stripe_Parameter", "SPwr_Parameter_04", "Fresnel_Clamp_Value")),
        ("BioA_CitHub_Persidium_BankP2", "HoverCar01_MAT", "tint_vehicle", ("TNT_Colour_02", "Spec_Parameter_03", "SPwr_Parameter_01")),
    ):
        tp = resolver.get_package(pkg_name)
        m = mat_builder.get_or_create_material(tp, next(e for e in tp.exports if e.object_name == mname and "MaterialInstance" in e.class_name))
        assert m.get("me3_material_family") == fam, (mname, m.get("me3_material_family"))
        missing = [p for p in params if find_param(m.node_tree, p) is None]
        assert not missing, (mname, missing)
        b = m.node_tree.nodes["Principled BSDF"]
        assert b.inputs["Base Color"].is_linked and b.inputs["Roughness"].is_linked and b.inputs["Normal"].is_linked, mname
        tints[fam] = m
    hvy = tints["tint_armour"]
    assert hvy.node_tree.nodes["Principled BSDF"].inputs["Base Color"].links[0].from_node.label == "Facing term"
    assert abs(find_param(hvy.node_tree, "TNT_Colour_01").outputs[0].default_value[0] - 0.289) < 1e-3
    print(f"[PASS] Tint masters: {sorted(tints)}, colours as parameter nodes, the armour's facing term")

    # 3d. The krogan, turian and salarian head and eye masters, translated from this game's shaders
    # (graphs checked by bake in E:\tests\ME3_Blender_20261210_l5g\check_l5_bake.py). The krogan
    # head lights with its normal map alone: the Addn layer's normal feeds only the facing term.
    aliens = {}
    for pkg_name, mname, fam in (
        ("BioD_Kro002_650rendezvous", "KRO_HED_PROBASE_MAT_1a", "kro_head"),
        ("BioD_Kro002_650rendezvous", "KRO_EYE_PROBASE_MAT_1a", "kro_eye"),
        ("BioD_KroGar_230TowerGate", "TUR_HED_PROBase_MAT_1a", "tur_head"),
        ("BioH_Garrus_00", "TUR_HED_EYEGarrus_Mat_1a", "tur_eye"),
        ("BioD_Kro002_padok", "SAL_HED_PROBase_MAT_1a", "sal_head"),
    ):
        ap = resolver.get_package(pkg_name)
        m = mat_builder.get_or_create_material(ap, next(e for e in ap.exports if e.object_name == mname and "MaterialInstance" in e.class_name))
        assert m.get("me3_material_family") == fam, (mname, m.get("me3_material_family"))
        aliens[fam] = m
    kro = aliens["kro_head"].node_tree
    addn = next(n for n in kro.nodes if n.label == "Addn normal (facing term only)")
    assert addn.outputs["Normal"].is_linked and kro.nodes["Principled BSDF"].inputs["Normal"].links[0].from_node != addn
    assert find_param(aliens["tur_eye"].node_tree, "EYE_Spec_Power") is not None
    print(f"[PASS] Alien heads and eyes: {sorted(aliens)}, the krogan head's Addn normal in its facing term only")
    # The first game's other masters share names with this game's (Blank holograms, crates), whose
    # shaders differ: those take the generic graph (_MASTER_GAMES).
    hp = resolver.get_package("BioA_Cat004_100HangarBay")
    for mname, cls in (("Holomod_05_Ins2", "MaterialInstance"), ("Crate_SM_Mat", "Material")):
        e = next(e for e in hp.exports if e.object_name == mname and e.class_name.startswith(cls))
        fam = mat_builder.get_or_create_material(hp, e).get("me3_material_family")
        assert fam not in ("holo_card", "crate"), (mname, fam)
    print("[PASS] First-game masters by name: this game's Blank and Crate_SM_Mat keep the generic graph")

    # 4. Test SkeletalMesh + AnimSequence (Blender 5.2 Layered Action)
    asari = resolver.get_package("Asari_Adept_MP")
    sk_exp = asari.find_exports_by_class("SkeletalMesh")[0]
    arm_obj, sk_obj, sk_data = mesh_builder.build_skeletal_mesh(asari, sk_exp, bpy.context.scene.collection)
    assert arm_obj.type == "ARMATURE"
    assert len(arm_obj.data.bones) == len(sk_data.bones)
    assert len(sk_obj.vertex_groups) == len(sk_data.bones)
    assert len(sk_obj.data.vertices) == len(sk_data.positions)

    aset_exp = asari.find_exports_by_class("AnimSet")[0]
    aset = parse_anim_set(asari, aset_exp, resolver=resolver)
    seq = aset.sequences[0]
    action = build_action_on_armature(seq, arm_obj, ref_bones=sk_data.bones, fps=30, apply_rate_scale=False)
    assert len(action.slots) == 1
    assert len(action.layers) == 1
    assert len(action.layers[0].strips) == 1
    bag = action.layers[0].strips[0].channelbag(action.slots[0])
    assert len(bag.fcurves) > 0
    assert arm_obj.animation_data.action == action
    assert arm_obj.animation_data.action_slot == action.slots[0]

    # Evaluate two frames and confirm pose actually changes
    bpy.context.scene.frame_set(0)
    bpy.context.view_layer.update()
    m0 = arm_obj.pose.bones["LowerBack"].matrix.copy()
    bpy.context.scene.frame_set(min(10, seq.num_frames - 1))
    bpy.context.view_layer.update()
    m10 = arm_obj.pose.bones["LowerBack"].matrix.copy()
    diff = sum(abs(m0[r][c] - m10[r][c]) for r in range(4) for c in range(4))
    assert diff > 1e-4, f"Expected pose bone animation across frames, got diff={diff}"
    print(f"[PASS] SkeletalMesh + Blender 5.2 Layered Action: {sk_exp.object_name} ({len(sk_data.bones)} bones), action='{action.name}' fcurves={len(bag.fcurves)} pose_delta={diff:.4f}")

    # 4b. RateScale shortens the Action: (NumFrames - 1) source frames at 30 fps, sped up by RateScale
    fast_seq = next(
        sq
        for e in asari.find_exports_by_class("AnimSet")
        for sq in parse_anim_set(asari, e, resolver=resolver).sequences
        if sq.rate_scale > 1.05
    )
    fast = build_action_on_armature(fast_seq, arm_obj, ref_bones=sk_data.bones, fps=30)
    want = (fast_seq.num_frames - 1) / fast_seq.rate_scale
    got = fast.frame_range[1] - fast.frame_range[0]
    assert abs(got - want) < 1e-3, (fast.name, got, want)
    kp = action.layers[0].strips[0].channelbag(action.slots[0]).fcurves[0].keyframe_points
    assert all(k.interpolation == "LINEAR" for k in kp)
    print(f"[PASS] RateScale {fast_seq.rate_scale:.2f}: '{fast.name}' spans {got:.2f} frames (raw {fast_seq.num_frames - 1})")

    # 5. Test Garrus multi-part attachment + animation evaluation (Head & Headgear stay linked to body)
    res_gar = bpy.ops.import_scene.me3_models(
        filepath=os.path.join(COOKED, "BioH_Garrus_00.pcc"),
        import_static=False,
        import_materials=False,
        whole_characters=False,
    )
    assert res_gar == {"FINISHED"}
    gar_col = bpy.data.collections["BioH_Garrus_00_Models"]
    gar_arms = [o for o in gar_col.objects if o.type == "ARMATURE"]
    gar_meshes = {o.name: o for o in gar_col.objects if o.type == "MESH"}
    assert len(gar_arms) == 1, f"Expected 1 unified Armature for Garrus, got {[a.name for a in gar_arms]}"
    gar_arm = gar_arms[0]
    assert gar_arm.name == "TUR_ARM_GARa_MDL_Armature"
    assert set(gar_meshes.keys()) == {"TUR_ARM_GARa_MDL", "TUR_ARM_HGRa_MDL", "TUR_HED_PROGarrus_MDL"}
    for mname, mobj in gar_meshes.items():
        assert mobj.parent == gar_arm, f"Expected {mname} parented to {gar_arm.name}"
        arm_mods = [m for m in mobj.modifiers if m.type == "ARMATURE"]
        assert len(arm_mods) == 1 and arm_mods[0].object == gar_arm, f"Expected Armature modifier on {mname} -> {gar_arm.name}"

    # Sockets: bone-parented empties, one per name (the head repeats the body's sockets)
    socks = [o for o in gar_col.objects if o.type == "EMPTY" and o.get("me3_socket")]
    assert socks and len({o["me3_socket"].lower() for o in socks}) == len(socks), [o.name for o in socks]
    assert all(o.parent == gar_arm and o.parent_type == "BONE" for o in socks)
    mb_mod = _sub("blender_import.mesh_builder")
    raw_bones = json.loads(gar_arm["me3_ref_bones_json"])
    ue_rest = {e[0]: m for e, m in zip(raw_bones, mb_mod._ref_bone_world_mats(raw_bones))}
    gar_pkg = resolver.get_package("BioH_Garrus_00")
    body_exp = next(e for e in gar_pkg.find_exports_by_class("SkeletalMesh") if e.object_name == "TUR_ARM_GARa_MDL")
    want_socks = {s.name: s for s in _sub("me3_io.skeletal_mesh").parse_skeletal_mesh_sockets(gar_pkg, body_exp)}
    bpy.context.view_layer.update()
    for o in socks:
        ws = want_socks.get(o["me3_socket"])
        if ws is None:
            continue
        rel = mb_mod.ue3_matrix_to_blender(mb_mod.compose_ue3_matrix(ws.location, ws.rotation, 1.0, ws.scale))
        got = (gar_arm.matrix_world @ ue_rest[o["me3_bone"]]).inverted() @ o.matrix_world
        err = max(abs(got[r][c] - rel[r][c]) for r in range(4) for c in range(4))
        assert err < 1e-4, (o.name, err)

    def _sock_rel(o):
        return (gar_arm.matrix_world @ gar_arm.pose.bones[o["me3_bone"]].matrix).inverted() @ o.matrix_world

    sock_rest = {o.name: _sock_rel(o) for o in socks}

    def _eval_centroid(obj_eval_name: str):
        deps = bpy.context.evaluated_depsgraph_get()
        ev_obj = bpy.data.objects[obj_eval_name].evaluated_get(deps)
        me = ev_obj.to_mesh()
        try:
            acc = ev_obj.matrix_world @ me.vertices[0].co.copy()
            for v in me.vertices[1:]:
                acc += ev_obj.matrix_world @ v.co
            return acc / len(me.vertices)
        finally:
            ev_obj.to_mesh_clear()

    def _head_bone_world():
        return gar_arm.matrix_world @ gar_arm.pose.bones["Head"].matrix.translation

    bpy.context.view_layer.update()
    rest_head_bone = _head_bone_world().copy()
    rest_head_cent = _eval_centroid("TUR_HED_PROGarrus_MDL")
    rest_gear_cent = _eval_centroid("TUR_ARM_HGRa_MDL")
    rest_head_dist = (rest_head_cent - rest_head_bone).length
    rest_gear_dist = (rest_gear_cent - rest_head_bone).length

    # Select head mesh (not armature) to also verify Armature resolution in me3_animset
    bpy.context.view_layer.objects.active = gar_meshes["TUR_HED_PROGarrus_MDL"]
    bpy.context.scene.render.fps = 30
    res_anim = bpy.ops.import_scene.me3_animset(
        filepath=os.path.join(COOKED, "BioH_Garrus_00.pcc"),
        max_sequences=1,
        apply_rate_scale=False,
    )
    assert res_anim == {"FINISHED"}

    max_disp_head = 0.0
    max_disp_gear = 0.0
    for f in (0, 15):
        bpy.context.scene.frame_set(f)
        bpy.context.view_layer.update()
        hb = _head_bone_world()
        hc = _eval_centroid("TUR_HED_PROGarrus_MDL")
        gc = _eval_centroid("TUR_ARM_HGRa_MDL")
        max_disp_head = max(max_disp_head, (hc - rest_head_cent).length)
        max_disp_gear = max(max_disp_gear, (gc - rest_gear_cent).length)
        assert abs((hc - hb).length - rest_head_dist) < 0.03, f"Head mesh detached from Head bone at frame {f}"
        assert abs((gc - hb).length - rest_gear_dist) < 0.03, f"Headgear mesh detached from Head bone at frame {f}"
        for o in socks:
            d = _sock_rel(o) - sock_rest[o.name]
            assert max(abs(d[r][c]) for r in range(4) for c in range(4)) < 1e-3, f"socket {o.name} left its bone at frame {f}"

    assert max_disp_head > 0.05, f"Expected Garrus head mesh to animate, max_disp={max_disp_head:.4f}"
    assert max_disp_gear > 0.05, f"Expected Garrus headgear mesh to animate, max_disp={max_disp_gear:.4f}"
    print(f"[PASS] Garrus unified rig & animated head/headgear: head_disp={max_disp_head:.3f}m, gear_disp={max_disp_gear:.3f}m")
    print(f"[PASS] Sockets: {len(socks)} empties at their game transforms, following their bones")

    # 5b. Several sequences: every Action keeps a fake user, is named <AnimSet>.<Sequence>,
    # has its own frame range, and the scene frame rate is left alone.
    bpy.context.scene.render.fps = 24
    before = set(bpy.data.actions.keys())
    # BioH_Liara_00's first two AnimSets both hold CB_CoverNeutral and CB_CoverNeutral_Nav.
    res_multi = bpy.ops.import_scene.me3_animset(filepath=os.path.join(COOKED, "BioH_Liara_00.pcc"), max_sequences=4)
    assert res_multi == {"FINISHED"}
    new_actions = [a for a in bpy.data.actions if a.name not in before]
    assert len(new_actions) == 4, [a.name for a in new_actions]
    assert len({a["me3_sequence"] for a in new_actions}) == 2, "expected the CB_CoverNeutral name collision"
    for a in new_actions:
        assert a.use_fake_user, a.name
        assert a.use_frame_range and a.frame_range[1] > a.frame_range[0], (a.name, tuple(a.frame_range))
        assert a.name == f"{a['me3_anim_set']}.{a['me3_sequence']}", a.name
    assert bpy.context.scene.render.fps == 24
    assert bpy.context.scene.frame_end == int(-(-new_actions[-1].frame_range[1] // 1))
    kept_actions = sorted(a.name for a in new_actions)
    print(f"[PASS] Multi-sequence import: {kept_actions}")

    # 5c. AnimSet picker: list the package, tick by filter, import only the ticked sequences onto NLA tracks
    props = bpy.context.scene.me3_props
    props.anim_package = "BioH_Liara_00"
    assert bpy.ops.me3.list_anim_sequences() == {"FINISHED"}
    items = props.anim_items
    assert len(items) > 4 and all(it.num_frames > 0 for it in items), len(items)
    assert len({it.anim_set_uindex for it in items}) >= 2
    props.anim_filter = "CB_CoverNeutral_Nav"
    bpy.ops.me3.select_anim_sequences(action="ALL")
    ticked = [it.name for it in items if it.selected]
    assert len(ticked) == 2 and all(n.endswith(".CB_CoverNeutral_Nav") for n in ticked), ticked
    settings = _sub("ui.settings").get_settings(bpy.context)
    settings.anim_push_to_nla = True
    bpy.context.view_layer.objects.active = gar_arm
    nla_before = len(gar_arm.animation_data.nla_tracks)
    before = set(bpy.data.actions.keys())
    assert bpy.ops.me3.import_anim_sequences() == {"FINISHED"}
    # 5b imported both: they go on the NLA, and no second Action is made of them
    assert set(bpy.data.actions.keys()) == before, sorted(set(bpy.data.actions.keys()) - before)
    picked = sorted(a.name for a in bpy.data.actions if a.name in kept_actions and a["me3_sequence"] == "CB_CoverNeutral_Nav")
    assert len(picked) == 2 and all(a["me3_sequence"] == "CB_CoverNeutral_Nav" for a in map(bpy.data.actions.get, picked)), picked
    tracks = list(gar_arm.animation_data.nla_tracks)[nla_before:]
    assert len(tracks) == 2 and all(t.mute and len(t.strips) == 1 for t in tracks), [t.name for t in tracks]
    assert {t.strips[0].action.name for t in tracks} == set(picked)
    assert all(t.strips[0].action_slot is not None for t in tracks)
    print(f"[PASS] AnimSet picker: {len(items)} sequences listed, {picked} put onto muted NLA tracks, not imported twice")

    # 6a. By default, level imports leave characters out (Garrus, his head, his bed sheets stay)
    skip_stats = import_level_package(
        "BioD_Nor_134RomGarrus",
        resolver,
        options=LevelImportOptions(import_streaming_levels=False, import_materials=False),
    )
    skip_col = bpy.data.collections["BioD_Nor_134RomGarrus"]
    assert skip_stats.skipped_characters >= 1, skip_stats
    assert not any(o.name.startswith("SFXStuntActor_1864") for o in skip_col.objects), "Garrus imported despite ignore_characters"
    print(f"[PASS] Level ignore_characters: skipped {skip_stats.skipped_characters} character(s), kept {skip_stats.skeletal_instances} skeletal prop(s)")
    skip_col.name = "BioD_Nor_134RomGarrus_NoChars"

    # 6a2. Hidden actors stay out by default; with include_hidden they go to an excluded collection
    import_level_package("BioD_Nor_100Cabin", resolver, options=LevelImportOptions(
        import_streaming_levels=False, import_materials=False, import_lights=False))
    assert "BioD_Nor_100Cabin_Hidden" not in bpy.data.collections
    bpy.data.collections["BioD_Nor_100Cabin"].name = "BioD_Nor_100Cabin_Default"
    import_level_package("BioD_Nor_100Cabin", resolver, options=LevelImportOptions(
        import_streaming_levels=False, import_materials=False, import_lights=False, include_hidden=True,
        ignore_characters=False))
    hid_col = bpy.data.collections["BioD_Nor_100Cabin_Hidden"]
    assert hid_col.name in bpy.data.collections["BioD_Nor_100Cabin"].children
    hid_lc = level_builder._find_layer_collection(bpy.context.view_layer.layer_collection, hid_col)
    assert hid_lc is not None and hid_lc.exclude
    hid_types = {o.type for o in hid_col.objects}
    assert "MESH" in hid_types, hid_types
    # The hidden armour stations of Armor_Station_Prefab are the prefab's templates, never spawned
    cabin_all = bpy.data.collections["BioD_Nor_100Cabin"].all_objects
    assert not [o.name for o in cabin_all if "Armor_Station_Prefab" in o.name]
    print(f"[PASS] Hidden actors: {len(hid_col.objects)} objects in the excluded {hid_col.name} collection")

    # 6b. With characters, BioD_Nor_134RomGarrus shares one Armature between Garrus body & head
    import_level_package(
        "BioD_Nor_134RomGarrus",
        resolver,
        options=LevelImportOptions(import_streaming_levels=False, import_materials=False, ignore_characters=False),
    )
    nor_col = bpy.data.collections["BioD_Nor_134RomGarrus"]
    gar_body_lvl = nor_col.objects["SFXStuntActor_1864"]
    gar_head_lvl = nor_col.objects["SFXStuntActor_1864_HeadSMC"]
    assert gar_body_lvl.parent is not None and gar_head_lvl.parent == gar_body_lvl.parent, (
        f"Expected Garrus level head parent {gar_head_lvl.parent} == body parent {gar_body_lvl.parent}"
    )
    print(f"[PASS] Level Garrus unified armature: {gar_body_lvl.parent.name}")

    # 7. Test Full Level + Streaming Sub-Levels assembly (BioP_Cat002 with first 5 streaming levels)
    opts = LevelImportOptions(
        import_streaming_levels=True,
        include_design_levels=True,
        import_static_meshes=True,
        import_skeletal_meshes=True,
        import_lights=True,
        import_materials=True,
        import_textures=True,
        max_texture_size=512,
        max_streaming_levels=5,
    )
    stats = import_level_package("BioP_Cat002", resolver, options=opts)
    assert stats.sublevels_loaded >= 4
    assert stats.static_instances > 200
    assert stats.unique_static_meshes > 10
    assert stats.lights > 10
    spot = next(l for l in bpy.data.lights if l.type == "SPOT" and "me3_radius" in l)
    assert spot.use_custom_distance and abs(spot.cutoff_distance - spot["me3_radius"] * 0.01) < 1e-4
    # Hide Volumetrics (default on): glow shells / fog sheets lose their viewport eye, nothing else does
    cat_objs = [o for o in bpy.data.collections["BioP_Cat002"].all_objects if o.type == "MESH"]
    vol_objs = [o for o in cat_objs if level_builder.is_volumetric_object(o)]
    assert stats.volumetrics_hidden > 0 and stats.volumetrics_hidden == sum(o.hide_get() for o in vol_objs), stats.volumetrics_hidden
    assert not any(o.hide_get() for o in cat_objs if o not in vol_objs)
    shell = next(o.material_slots[0].material for o in vol_objs if o.material_slots[0].material["me3_volumetric"] == "shell")
    assert any(n.type == "NEW_GEOMETRY" for n in shell.node_tree.nodes), shell.name
    print(f"[PASS] Hide Volumetrics: {stats.volumetrics_hidden} volumetric objects hidden in the viewport")
    # Mesh Names (default on): static objects are named after their mesh, the actor is kept
    import re
    _base = lambda n: re.sub(r"\.\d{3,}$", "", n)
    terrain_objs = [o for o in cat_objs if "me3_terrain_size" in o.data]
    decal_objs = [o for o in cat_objs if o.get("me3_decal")]
    static_objs = [o for o in cat_objs if "me3_actor" in o and o not in terrain_objs and o not in decal_objs]
    assert len(static_objs) == stats.static_instances, (len(static_objs), stats.static_instances)
    # Decals: one object per cooked receiver, in the level's _Decals collections
    assert len(decal_objs) == stats.decal_objects and stats.decals > 0, (len(decal_objs), stats.decal_objects)
    assert all(o.users_collection[0].name.endswith(("_Decals", "_Hidden")) for o in decal_objs)
    # Thessia's bridge has a small terrain (planter soil): its own mesh and blended material
    assert len(terrain_objs) == stats.terrains and stats.terrains >= 1, (len(terrain_objs), stats.terrains)
    assert all(o.data.materials[0].get("me3_material_family") == "terrain" for o in terrain_objs)
    assert all(_base(o.name) == _base(o.data.name) for o in static_objs), [o.name for o in static_objs if _base(o.name) != _base(o.data.name)][:5]
    assert all(o["me3_actor"].rsplit("_", 1)[-1].isdigit() for o in static_objs)
    # Hide Lights is off by default
    cat_lights = [o for o in bpy.data.collections["BioP_Cat002"].all_objects if o.type == "LIGHT"]
    assert stats.lights_hidden == 0 and not any(o.hide_get() for o in cat_lights)
    # Lighting channels: character lights (CompositeDynamic only) leave every static mesh out
    char_lights = [o for o in cat_lights if o["me3_lighting_channels"] == "CompositeDynamic"]
    assert char_lights and stats.lights_linked >= len(char_lights), (len(char_lights), stats.lights_linked)
    excluded = char_lights[0].light_linking.receiver_collection
    assert excluded is not None and {o.as_pointer() for o in static_objs} <= {o.as_pointer() for o in excluded.objects}
    assert all(c.light_linking.link_state == "EXCLUDE" for c in excluded.collection_objects)
    world_lights = [o for o in cat_lights if "Static" in o["me3_lighting_channels"].split(", ")]
    # ...while a world light leaves out only the few meshes on other channels
    def _left_out(o):
        rc = o.light_linking.receiver_collection
        return len(rc.objects) if rc is not None else 0
    assert world_lights and min(_left_out(o) for o in world_lights) < len(static_objs) // 4, [_left_out(o) for o in world_lights[:5]]
    print(f"[PASS] Lighting channels: {len(char_lights)} character lights skip the level, {stats.lights_linked} lights light-linked")
    print(f"[PASS] Mesh Names: {len(static_objs)} static objects named after their mesh, actor kept in me3_actor")
    # Cinematic Stages (default Hide): the shuttle's BioStage rig goes to an excluded _Stages collection
    stage_col = bpy.data.collections.get("BioA_Cat002_050Shuttle_Stages")
    assert stats.stages_hidden >= 1 and stage_col is not None, stats.stages_hidden
    assert level_builder._find_layer_collection(bpy.context.view_layer.layer_collection, stage_col).exclude
    assert any(o.type == "ARMATURE" and o.name.startswith("BioStage_104") for o in stage_col.objects), [o.name for o in stage_col.objects]
    assert not any(o.name.startswith("BioStage") for o in bpy.data.collections["BioA_Cat002_050Shuttle"].objects)
    # ...with its cameras on its camera bones and its performer marks, children of the rig
    stage_cams = [o for o in stage_col.objects if "me3_stage_camera" in o]
    stage_marks = [o for o in stage_col.objects if "me3_stage_mark" in o]
    assert stats.stage_cameras == len(stage_cams) >= 6 and stats.stage_marks == len(stage_marks) >= 11, (stats.stage_cameras, stats.stage_marks)
    assert all(o.type == "CAMERA" and o.parent.type == "ARMATURE" for o in stage_cams)
    skip_stage = import_level_package("BioA_Cat002_050Shuttle", resolver, options=LevelImportOptions(
        import_streaming_levels=False, import_materials=False, import_lights=False, import_static_meshes=False,
        cinematic_stages="SKIP"))
    assert skip_stage.stages_skipped >= 1 and skip_stage.stages_hidden == 0, skip_stage
    shuttle_only = bpy.data.collections["BioA_Cat002_050Shuttle.001"]
    assert not any(o.name.startswith("BioStage") for o in shuttle_only.all_objects)
    assert skip_stage.stage_cameras == 0 and not any("me3_stage_camera" in o for o in shuttle_only.all_objects)
    print(f"[PASS] Cinematic Stages: {stats.stages_hidden} hidden in {stage_col.name} with {stats.stage_cameras} cameras and {stats.stage_marks} marks, {skip_stage.stages_skipped} skipped")
    print(f"[PASS] Level assembly BioP_Cat002 (5 streaming): sublevels={stats.sublevels_loaded}, static={stats.static_instances} ({stats.unique_static_meshes} unique), skel={stats.skeletal_instances}, lights={stats.lights}")

    # 7a. Override vertex colours (5 instances in BioA_MPNov_000_BG) keep the shared mesh
    import_level_package("BioA_MPNov_000_BG", resolver, options=LevelImportOptions(
        import_streaming_levels=False, import_materials=False, import_lights=False, import_skeletal_meshes=False,
        mesh_names=False))
    vcol_objs = [o for o in bpy.data.collections["BioA_MPNov_000_BG"].all_objects if o.modifiers.get("ME3 Color")]
    assert len(vcol_objs) == 5, len(vcol_objs)
    # Mesh Names off: actor names, as before
    assert all(o.name == o["me3_actor"] for o in bpy.data.collections["BioA_MPNov_000_BG"].all_objects if "me3_actor" in o)
    for o in vcol_objs:
        _check_vertex_data(o, "Color")
    assert all(o.data.get("me3_key") for o in vcol_objs)
    print(f"[PASS] Override vertex colours: {len(vcol_objs)} instances on {len({o.data.name for o in vcol_objs})} shared mesh(es)")

    # 7b. Baked lighting: BioA_Nor_200 has vertex (type 1) and texture (type 2) light-maps
    lm_stats = import_level_package("BioA_Nor_200", resolver, options=LevelImportOptions(
        import_streaming_levels=False, max_texture_size=512, baked_lighting=True, hide_lights=True))
    lm_col = bpy.data.collections["BioA_Nor_200"]
    # Hide Lights: point and spot lights lose their viewport eye, suns don't
    nor_lights = [o for o in lm_col.all_objects if o.type == "LIGHT"]
    ps = [o for o in nor_lights if o.data.type in ("POINT", "SPOT")]
    assert ps and lm_stats.lights_hidden == len(ps) and all(o.hide_get() for o in ps), (lm_stats.lights_hidden, len(ps))
    assert not any(o.hide_get() for o in nor_lights if o not in ps)
    lit = [o for o in lm_col.all_objects if o.type == "MESH"
           and any(s.material is not None and s.material.get("me3_lightmap_base") for s in o.material_slots)]
    vert_lit = [o for o in lit if o.modifiers.get("ME3 me3_lightmap") is not None]
    tex_lit = [o for o in lit if "me3_lm_uv_scale" in o]
    baked_lights = [o for o in lm_col.all_objects if o.type == "LIGHT" and o.get("me3_baked")]
    assert lm_stats.lightmapped_instances == len(lit) >= 10 and vert_lit and tex_lit, (lm_stats.lightmapped_instances, len(lit), len(vert_lit), len(tex_lit))
    assert baked_lights and baked_lights[0].light_linking.receiver_collection is not None
    bounce = bpy.data.node_groups["ME3 Baked Light"].nodes.get("No Diffuse Bounce")
    assert bounce is not None and bounce.outputs[0].links[0].to_node.type == "EMISSION"
    assert all(o.data.get("me3_key") is not None for o in vert_lit), "vertex light-mapped instance lost its shared mesh"
    for o in vert_lit:
        _check_vertex_data(o, "me3_lightmap")
    # Type 1's max components go in a second attribute, which the variants weight per pixel
    dir_lit = [o for o in vert_lit if o.modifiers.get("ME3 me3_lightmap_dir") is not None]
    assert dir_lit, "vertex light-maps lost their second coefficient"
    for o in dir_lit:
        _check_vertex_data(o, "me3_lightmap_dir")
    lm_variant_count = sum(1 for m in bpy.data.materials if m.get("me3_lightmap_base"))
    assert not any(m.get("me3_unlit") for m in bpy.data.materials if m.get("me3_lightmap_base")), "unlit material given baked light"
    print(f"[PASS] Baked lighting BioA_Nor_200: {len(vert_lit)} vertex + {len(tex_lit)} texture light-mapped, "
          f"{lm_variant_count} material variants, {len(baked_lights)} baked lights light-linked")

    # The Normandy's Opaque_MM (shared with the second game): Material_Tile, Specular_Power and the
    # specular colour as parameter nodes
    opaque = [m for m in bpy.data.materials if m.get("me3_material_family") == "opaque_mm" and not m.get("me3_lightmap_base")]
    assert opaque and all(m.get("me3_master") == "Opaque_MM" for m in opaque), [m.name for m in opaque]
    assert all(_sub("blender_import.material_builder").find_param_node(m.node_tree, "Specular_Power") is not None for m in opaque)
    assert any(m.node_tree.nodes["Principled BSDF"].inputs["Specular Tint"].is_linked for m in opaque)
    print(f"[PASS] Opaque_MM: {len(opaque)} materials from the shader's graph")

    # 8. Save and reload the .blend: packed data serializes and no imported Action is dropped
    out_blend = os.path.join(OUT_DIR, "me3_test_scene.blend")
    os.makedirs(OUT_DIR, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out_blend)
    assert os.path.isfile(out_blend) and os.path.getsize(out_blend) > 100_000
    bpy.ops.wm.open_mainfile(filepath=out_blend)
    missing = [n for n in kept_actions if n not in bpy.data.actions]
    assert not missing, f"Actions lost on save/reload: {missing}"
    assert sum(1 for m in bpy.data.materials if m.get("me3_lightmap_base")) == lm_variant_count
    rc = next(o for o in bpy.data.objects if o.type == "LIGHT" and o.get("me3_baked")).light_linking.receiver_collection
    assert rc is not None and len(rc.objects) >= 10, "light linking lost on save/reload"
    for o in [o for o in rc.objects if o.modifiers.get("ME3 me3_lightmap")][:3]:
        _check_vertex_data(o, "me3_lightmap")
    print(f"[PASS] Saved and reloaded .blend ({os.path.getsize(out_blend):,} bytes), {len(bpy.data.actions)} Actions kept: {out_blend}")

    # 9. Re-importing the level into the reloaded file reuses its meshes, materials and images
    before = (len(bpy.data.meshes), len(bpy.data.materials), len(bpy.data.images))
    t_stats = import_level_package("BioP_Cat002", resolver, options=LevelImportOptions(
        import_skeletal_meshes=False, import_lights=False, max_texture_size=512, max_streaming_levels=5))
    after = (len(bpy.data.meshes), len(bpy.data.materials), len(bpy.data.images))
    assert t_stats.static_instances > 50
    # Only the import's vertex-colour data mesh may be new.
    assert after[1:] == before[1:] and after[0] - before[0] <= 1, (before, after)
    print(f"[PASS] Re-import after reload: {t_stats.static_instances} instances, +{after[0] - before[0]} meshes (vertex-colour data), +0 materials, +0 images")


if __name__ == "__main__":
    if not ME3_ROOT or not os.path.isdir(COOKED):
        print("[SKIP] Set ME3_ROOT to a Mass Effect 3 install (the folder containing BIOGame) to run these tests.")
    else:
        run_blender_tests()
