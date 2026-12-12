"""Headless Blender 5.2 test for cutscene import (BioD_ProEar_140Invasion, the Earth trial): cameras,
characters, props, light rigs, and the meshes and emitters the cutscene moves, shows and switches.
Move-track cameras and the actors a cutscene only places are checked on other Earth cutscenes,
keyed material parameters and level lights on a Kro cutscene.

Needs a Mass Effect 3 install: set ME3_ROOT to the folder containing BIOGame (skipped when unset).
Saves and reloads a .blend in ME3_TEST_OUT (default: the system temp folder).

    blender -b --factory-startup --python tests/test_blender_cutscene.py
"""

import math
import os
import sys
import tempfile

import bpy
import mathutils

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT = os.path.dirname(WORKSPACE)
PKG_NAME = os.path.basename(WORKSPACE)
if PARENT not in sys.path:
    sys.path.insert(0, PARENT)

import importlib

ext = importlib.import_module(PKG_NAME)

ME3_ROOT = os.environ.get("ME3_ROOT", "")
OUT_DIR = os.environ.get("ME3_TEST_OUT") or tempfile.gettempdir()
COOKED = os.path.join(ME3_ROOT, "BIOGame", "CookedPCConsole")
PACKAGE = "BioD_ProEar_140Invasion"
CUTSCENE = "ANIMCUTSCENE_proear_trial_reapers"


def _sub(module: str):
    return importlib.import_module(f"{PKG_NAME}.{module}")


def pytest_approx(want, tol=1e-6):
    """A tuple that compares equal to one within `tol` per component (no pytest inside Blender)."""
    class _Approx(tuple):
        def __eq__(self, other):
            return len(other) == len(self) and all(abs(a - b) <= tol for a, b in zip(self, other))
    return _Approx(want)


def _forward_up(obj):
    m = obj.matrix_world.to_3x3()
    return (-m.col[2]).normalized(), m.col[1].normalized()


def run_tests() -> None:
    ext.register()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.0
    scene.me3_props.me3_root = ME3_ROOT

    builder = _sub("blender_import.cutscene_builder")
    coords = _sub("blender_import.coords")
    matinee = _sub("me3_io.matinee")
    animation = _sub("me3_io.animation")
    ME3Package = _sub("me3_io.package").ME3Package

    # 0. Helpers without game data
    assert abs(builder.fov_to_lens(90.0) - 18.0) < 1e-6 and abs(builder.fov_to_lens(22.9) - 18.0 / math.tan(math.radians(11.45))) < 1e-6
    assert builder.cut_frame(56 / 30, 30.0) == 56 and builder.cut_frame(1.867, 30.0) == 57 and builder.cut_frame(0.0, 30.0, 10) == 10
    # f-stop: the lens blur meets the game's far blur at s + max(R, s) or its near maximum at
    # min(s / 2, 10 m), whichever gives less (k = kernel / 320 of the image width)
    def blur_frac(n, fov, s, d):  # Blender's blur radius as a fraction of the image width, s and d in cm
        t = math.tan(math.radians(fov) * 0.5)
        return builder.SENSOR_WIDTH * 0.1 * abs(d - s) / (8.0 * n * d * s * t * t)

    k = 2.9 / 320
    for st, fov, d, want in (
        (matinee.DofState(200.0, 450.0, 0.7, 0.6, 2.9), 22.9, 100.0, 0.7 * k),  # close-up: near limit at 1 m
        (matinee.DofState(200.0, 450.0, 0.0, 0.6, 2.9), 22.9, 650.0, 0.6 * k),  # far only
        (matinee.DofState(7600.0, 7600.0, 0.4, 0.0, 2.9), 38.6, 1000.0, 0.4 * k),  # wide shot: near limit at 10 m
        (matinee.DofState(1000.0, 300.0, 1.0, 0.25, 2.9), 30.0, 2000.0, 0.25 * k),  # far limit at 2s
    ):
        got = blur_frac(builder.dof_fstop(st, fov), fov, st.focus_distance, d)
        assert abs(got - want) < 1e-9, (st, got, want)
    assert builder.dof_fstop(matinee.DofState(100.0, 500.0, 0.0, 0.0, 2.9), 40.0) == builder.FSTOP_MAX
    print("[PASS] Lens, cut-frame and f-stop helpers")

    # Two stand-ins for level lights (the level import tags its lights with their channels): one
    # not light-linked yet, one that already leaves a mesh out. See 13.
    level_lights = []
    for i in range(2):
        lobj = bpy.data.objects.new(f"LevelLight{i}", bpy.data.lights.new(f"LevelLight{i}", "POINT"))
        lobj["me3_lighting_channels"] = "CompositeDynamic, Dynamic"
        scene.collection.objects.link(lobj)
        level_lights.append(lobj)
    wall = bpy.data.objects.new("Wall", bpy.data.meshes.new("Wall"))
    scene.collection.objects.link(wall)
    old_link = bpy.data.collections.new("Level_LightLink")
    old_link.objects.link(wall)
    old_link.collection_objects[0].light_linking.link_state = "EXCLUDE"
    level_lights[1].light_linking.receiver_collection = old_link

    # Stand-ins for what a level import leaves in the scene for the in-game desk, which the cutscene
    # finds by tag in the art level and hides: one tagged with its package, one from a file saved
    # before the tag existed (known by its collection), and the same actor name from another level.
    path = os.path.join(COOKED, PACKAGE + ".pcc")
    art = ME3Package(os.path.join(COOKED, "BioA_ProEar_200.pcc"))
    desk_uid = matinee.find_tagged_actor(art, matinee.parse_cutscenes(ME3Package(path))[0].group("IngameDesk").tag)
    desk_actor = f"{art.get_export(desk_uid).object_name}_{desk_uid}"
    level_col = bpy.data.collections.new("BioA_ProEar_200")
    scene.collection.children.link(level_col)
    copies = {}
    for label, package, parent_col in (("tagged", "BioA_ProEar_200", scene.collection), ("untagged", None, level_col),
                                       ("other", "BioA_ProEar_300", scene.collection)):
        obj = bpy.data.objects.new(f"LevelDesk_{label}", bpy.data.meshes.new(f"LevelDesk_{label}"))
        obj["me3_actor"] = desk_actor
        if package:
            obj["me3_package"] = package
        parent_col.objects.link(obj)
        copies[label] = obj

    # 1. Operator: the package has one cutscene with cameras, so no name is needed
    assert bpy.ops.import_scene.me3_cutscene(filepath=path) == {"FINISHED"}
    col = bpy.data.collections[CUTSCENE]
    cams = sorted((o for o in col.objects if o.type == "CAMERA"), key=lambda o: o.name)
    assert [c.name for c in cams] == ["Cam0Camera", "Cam1Camera"], [c.name for c in cams]
    assert scene.frame_start == 0 and scene.frame_end == math.ceil(76.9 * 30 - 1e-4), (scene.frame_start, scene.frame_end)
    try:
        bpy.ops.import_scene.me3_cutscene(filepath=path, cutscene="no_such_scene")
        raise AssertionError("an unknown cutscene name should fail")
    except RuntimeError as ex:  # bpy.ops turns the ERROR report into an exception
        assert "No cutscene" in str(ex), ex
    print(f"[PASS] Operator imported {CUTSCENE}: {len(cams)} cameras, frames {scene.frame_start}-{scene.frame_end}")

    # Reference data straight from the package
    pkg = ME3Package(path)
    cs = matinee.parse_cutscenes(pkg)[0]
    cam_by_group = {c["me3_group"]: c for c in cams}

    # 2. Markers: one per cut, bound to the cut's camera, and they switch scene.camera
    cuts = cs.cuts
    assert len(cuts) == 18
    markers = sorted((m for m in scene.timeline_markers if m.name.startswith(CUTSCENE)), key=lambda m: m.frame)
    assert len(markers) == len({builder.cut_frame(c.time, 30.0) for c in cuts}) >= 17, len(markers)
    for m, c in zip(markers, cuts):
        assert m.frame == builder.cut_frame(c.time, 30.0) and m.camera == cam_by_group[c.target_group], (m.name, m.frame, c)
    for c in cuts[:6]:
        scene.frame_set(builder.cut_frame(c.time, 30.0) + 1)
        assert scene.camera == cam_by_group[c.target_group], (c, scene.camera)
    print(f"[PASS] {len(markers)} director cuts as camera markers; scene.camera follows them")

    # 3. At a shot's first frame the camera sits on its sequence's first Root key
    sets = {e.object_name: e for e in pkg.find_exports_by_class("AnimSet")}
    cam_set = animation.parse_anim_set(pkg, sets["Camera_World"])
    cam_seqs = {s.sequence_name: s for s in cam_set.sequences}
    checked = 0
    for rig in cs.camera_rigs():
        obj = cam_by_group[rig.camera_group.name]
        for key in rig.anim_group.anim_track.anim_keys:
            f = key.start_time * 30.0
            if abs(f - round(f)) > 1e-3:
                continue
            scene.frame_set(int(round(f)))
            root = cam_seqs[key.seq_name].tracks[0]
            want_loc = coords.ue3_vec_to_blender(root.pos_keys[0][1])
            want_rot = coords.ue3_quat_to_blender(root.rot_keys[0][1])
            got = obj.matrix_world
            assert (got.to_translation() - want_loc).length < 0.01, (rig.name, key.seq_name, got.to_translation(), want_loc)
            ang = got.to_quaternion().rotation_difference(want_rot).angle
            ang = min(ang, 2 * math.pi - ang)  # q and -q are the same rotation
            assert ang < math.radians(0.5), (rig.name, key.seq_name, math.degrees(ang))
            checked += 1
    assert checked >= 4, checked
    print(f"[PASS] Camera transforms match the Camera_World Root keys at {checked} shot starts")

    # 4. Independent aim check from the characters' own tracks (their God bone is the world placement;
    #    aim 1.5 m above it). The wide shot at 1.87-4.90 s shows the whole court: Anderson, the three
    #    judges and the guard sit in different directions, all inside its 39 degree view.
    chars = ("HMM_Anderson", "HMM_Judge02", "HMM_Judge03", "HMF2_Judge1", "HMM_Guard")
    char_sets = {n: {s.sequence_name: s for s in animation.parse_anim_set(pkg, sets[n]).sequences} for n in chars}

    def in_view(cam, name: str, t: float) -> bool:
        seqs = char_sets[name]
        grp = cs.group(name + "_")
        hit = grp.anim_track.anim_at(t, lambda n: seqs[n].length if n in seqs else None)
        if hit is None or hit[0].seq_name not in seqs or t < hit[0].start_time - 1e-4:
            return False
        seq = seqs[hit[0].seq_name]
        src = matinee.source_frame(hit[1], seq.length, seq.num_frames)
        god = seq.tracks[0]
        k = min(range(len(god.pos_keys)), key=lambda i: abs(god.pos_keys[i][0] - src))
        target = coords.ue3_vec_to_blender(god.pos_keys[k][1]) + mathutils.Vector((0, 0, 1.5))
        fwd, _up = _forward_up(cam)
        half_fov = math.atan(cam.data.sensor_width * 0.5 / cam.data.lens)
        return fwd.angle(target - cam.matrix_world.to_translation()) < half_fov

    wide = cuts[1]
    assert wide.target_group == "Cam1Camera" and abs(wide.time - 1.867) < 1e-3
    f = int(round((wide.time + cuts[2].time) * 0.5 * 30))
    scene.frame_set(f)
    seen = [n for n in chars if in_view(scene.camera, n, f / 30.0)]
    assert seen == list(chars), seen
    # Upright: no shot is rolled or upside down. The right axis stays near horizontal (also for the
    # shot that looks straight down) and up never points below the horizon.
    shots = list(zip(cuts, cuts[1:] + [matinee.CutKey(cs.length, "")]))
    rolls = []
    for cut, nxt in shots:
        scene.frame_set(int(round(0.5 * (cut.time + nxt.time) * 30)))
        m = scene.camera.matrix_world.to_3x3()
        rolls.append(math.degrees(math.asin(max(-1.0, min(1.0, m.col[0].normalized().z)))))
        assert m.col[1].z > -0.1, (cut, m.col[1])
    print("    roll per shot (deg):", [round(r) for r in rolls])
    assert max(abs(r) for r in rolls) < 25, rolls
    print(f"[PASS] Wide shot frames {', '.join(seen)}; no shot rolled more than {max(abs(r) for r in rolls):.0f} degrees")

    # 5. Lens follows the FOVAngle track
    for rig in cs.camera_rigs():
        obj = cam_by_group[rig.camera_group.name]
        for f in (0, 60, 61, 900, 2000):
            scene.frame_set(f)
            want = builder.fov_to_lens(rig.fov_at(f / 30.0))
            assert abs(obj.data.lens - want) < 1e-3, (rig.name, f, obj.data.lens, want)
    print("[PASS] Lens keys follow FOVAngle")

    # 5b. Depth of field: the director's BioEvtSysTrackDOF keys every camera (32 keys, mostly on cuts)
    dof = cs.dof_track
    assert dof is not None and dof is cs.director.dof_track and len(dof.dof_keys) == 32, dof
    checked = 0
    for rig in cs.camera_rigs():
        cam = cam_by_group[rig.camera_group.name].data
        assert cam.animation_data.action.name.endswith(".Lens")
        for f in (0, 30, 57, 147, 450, 900, 1500, 2300):
            scene.frame_set(f)
            st = matinee.dof_at(dof.dof_keys, f / 30.0)
            assert cam.dof.use_dof == st.on, (rig.name, f, st)
            if st.on:
                want = builder.dof_fstop(st, rig.fov_at(f / 30.0))
                assert abs(cam.dof.aperture_fstop - want) < 1e-3 * want, (rig.name, f, cam.dof.aperture_fstop, want)
                assert abs(cam.dof.focus_distance - max(st.focus_distance, 10.0) * 0.01) < 1e-4, (rig.name, f)
                checked += 1
    assert checked >= 8, checked
    print(f"[PASS] Depth of field follows {len(dof.dof_keys)} DOF keys on every camera ({checked} checks)")

    # 6. Actors: one armature per animated group. The player group gets the stand-in (male by
    #    default; HMF_PC_ is skipped) and AndersonPt2Kai, a plot variant bound to the same stunt
    #    actor as AndersonPt2ASH, is left to the first group.
    actors = bpy.data.collections[f"{CUTSCENE}_Actors"]
    arms = {o["me3_group"]: o for o in actors.objects if o.type == "ARMATURE"}
    want = {g.name for g in cs.actor_groups()} - {"HMF_PC_", "AndersonPt2Kai"}
    assert set(arms) == want, (sorted(set(arms) ^ want))
    assert arms["HMM_PC_"].get("me3_stand_in") and not arms["HMM_Anderson_"].get("me3_stand_in")
    meshes = [o for o in actors.objects if o.type == "MESH"]
    assert all(o.parent in arms.values() for o in meshes), [o.name for o in meshes if o.parent not in arms.values()]
    heads = [o.name for o in meshes if o.parent == arms["HMM_Anderson_"]]
    assert sorted(heads) == ["HMM_Anderson", "HMM_Anderson_HeadSMC"], heads
    # The stand-in wears the default Shepard's own head; the judges and the guard their morph heads
    assert arms["HMM_PC_"]["me3_player_face"] == "default"
    assert any(o.name.endswith("HMM_HED_PROSheppard_MDL") for o in meshes if o.parent == arms["HMM_PC_"])
    morphs = {o.parent["me3_group"]: o["me3_morph_face"] for o in meshes if o.get("me3_morph_face")}
    assert morphs == {"HMM_Judge02_": "bioChar_ProEar.Faces.proear_Council01_F", "HMM_Judge03_": "bioChar_ProEar.Faces.proear_Council02_F",
                      "HMF2_Judge1_": "bioChar_ProEar.Faces.proear_Council03_F", "HMM_Guard_": "bioChar_ProEar.Faces.ProEar_FemaleMedic_F"}, morphs
    print(f"[PASS] {len(arms)} actors ({', '.join(sorted(n.rstrip('_') for n in arms))}); Shepard stand-in; Kai variant left out; {len(morphs)} morph heads")

    # 7. NLA: one strip per AnimControl key, starting at the key's time
    strips = 0
    for gname, arm in arms.items():
        keys = cs.group(gname).anim_track.anim_keys
        track = arm.animation_data.nla_tracks[CUTSCENE]
        got = [s.frame_start for s in track.strips]
        assert len(got) == len(keys), (gname, len(got), len(keys))
        for s, k in zip(got, keys):
            assert abs(s - k.start_time * 30) < 1e-2, (gname, k.seq_name, s, k.start_time * 30)
        strips += len(got)
    print(f"[PASS] {strips} NLA strips at their keys' start times")

    # 8. The God bone lands where the sequence puts it: at the start of each of Anderson's
    #    whole-frame keys, its world position is the key's first God key. The body's 88-unit
    #    mesh offset does not apply (Matinee places a character by its feet), which leaves the
    #    feet on the trial-room floor at 158.33 m.
    anderson = arms["HMM_Anderson_"]
    seqs = char_sets["HMM_Anderson"]
    checked = 0
    for key in cs.group("HMM_Anderson_").anim_track.anim_keys:
        f = key.start_time * 30
        if abs(f - round(f)) > 1e-3 or key.seq_name not in seqs or key.start_offset:
            continue
        scene.frame_set(int(round(f)))
        god = seqs[key.seq_name].tracks[0]
        want_pos = anderson.matrix_world @ coords.ue3_vec_to_blender(god.pos_keys[0][1])
        got_pos = anderson.matrix_world @ anderson.pose.bones["God"].head
        assert (got_pos - want_pos).length < 0.02, (key.seq_name, got_pos, want_pos)
        assert abs(anderson.matrix_world.translation.z) < 1e-3 or f > 26.0 * 30, anderson.matrix_world.translation
        checked += 1
    assert checked >= 2, checked
    scene.frame_set(100)
    feet = min((anderson.matrix_world @ b.head).z for b in anderson.pose.bones if "foot" in b.name.lower() or "toe" in b.name.lower())
    assert abs(feet - 158.33) < 0.06, feet
    print(f"[PASS] Anderson's God bone matches the sequence at {checked} key starts; feet at {feet:.2f} m (floor 158.33)")

    # 9. Move tracks: HMM_Anderson sinks 2.5 m out of sight at 26.05 s, when AndersonPt2ASH takes
    #    over; props carry their DrawScale3D (the debris is authored 4x and scaled to 0.25).
    scene.frame_set(0)
    z0 = anderson.matrix_world.translation.z
    scene.frame_set(900)
    z1 = anderson.matrix_world.translation.z
    assert abs((z0 - z1) - 2.5) < 0.01, (z0, z1)
    debris = arms["Trial_Debris2_"]
    for f in (0, 1300):
        scene.frame_set(f)
        sc = debris.matrix_world.to_scale()
        assert all(abs(v - 0.25) < 1e-3 for v in sc), (f, sc)
    print(f"[PASS] Anderson sinks {z0 - z1:.2f} m at 26 s; debris scaled 0.25")

    # 10. After the floor gives way, Shepard (stand-in) and Anderson (Pt2) are together on the
    #     level above, both inside the shot's view.
    scene.frame_set(1300)
    cam = scene.camera
    fwd, _up = _forward_up(cam)
    half_fov = math.atan(cam.data.sensor_width * 0.5 / cam.data.lens)
    for g in ("HMM_PC_", "AndersonPt2ASH"):
        arm = arms[g]
        head = arm.matrix_world @ arm.pose.bones["Head"].head
        assert head.z > 184.0, (g, head)
        assert fwd.angle(head - cam.matrix_world.to_translation()) < half_fov, (g, head)
    print("[PASS] Frame 1300: Shepard and Anderson on the upper level, in shot")

    # 11. Light rigs: each character with a lighting track gets a key, a fill and a rim sun under
    #     an empty that follows its chest; the lamps light, and are shadowed by, that character only.
    light_rig = _sub("me3_io.light_rig")
    rigs_col = bpy.data.collections[f"{CUTSCENE}_LightRigs"]
    lit_groups = [g for g in cs.groups if g.lighting_track is not None and g.name in arms]
    assert [g.name for g in lit_groups] == ["HMM_PC_", "HMM_Anderson_", "HMM_Judge02_", "HMM_Judge03_", "HMF2_Judge1_", "AndersonPt2ASH"]
    suns = {(o["me3_group"], o["me3_light"]): o for o in rigs_col.objects if o.type == "LIGHT"}
    assert len(suns) == 3 * len(lit_groups) and all(o.data.type == "SUN" for o in suns.values()), sorted(suns)
    rig_cache = {}

    def rig_of(key):
        if key.rig not in rig_cache:
            rig_cache[key.rig] = light_rig.parse_light_rig(pkg, pkg.get_export(key.rig))
        return rig_cache[key.rig]

    for g in lit_groups:
        arm = arms[g.name]
        meshes = {o.name for o in actors.objects if o.type == "MESH" and o.parent == arm}
        for role in ("key", "fill", "rim"):
            sun = suns[(g.name, role)]
            for linked in (sun.light_linking.receiver_collection, sun.light_linking.blocker_collection):
                assert linked is not None and {o.name for o in linked.objects} == meshes, (sun.name, meshes)
            assert sun.data.use_shadow == (role == "key"), sun.name
            assert sun.parent is not None and sun.parent["me3_group"] == g.name
    assert {rig_of(k).name for g in lit_groups for k in g.lighting_track.lighting_keys} == {"Anderson_trial_Rig", "Runner_Trial_Rig"}
    assert "HMM_Guard_" in arms and not any(grp == "HMM_Guard_" for grp, _role in suns)  # no lighting track
    print(f"[PASS] {len(suns)} rig lights on {len(lit_groups)} characters, light-linked to their own meshes")

    # 12. The lamps step with the lighting keys: direction, colour and strength on the frame a key is
    #     live on, and the earlier key's values on the frame before.
    def check_lights(g, key, frame):
        scene.frame_set(frame)
        want = light_rig.key_lights(key, rig_of(key))
        for role in ("key", "fill", "rim"):
            sun = suns[(g.name, role)]
            color = getattr(want, f"{role}_color")
            direction = getattr(want, f"{role}_dir")
            assert abs(sun.data.energy - max(color) * math.pi) < 1e-3 * max(1.0, max(color)), (sun.name, frame, sun.data.energy, color)
            if direction is None:
                continue
            got = sun.matrix_world.to_3x3().col[2].normalized()  # a sun shines down its -Z: +Z points at the light
            assert got.angle(mathutils.Vector((direction[0], -direction[1], direction[2]))) < math.radians(0.1), (sun.name, frame)
            peak = max(color)
            assert all(abs(c - v / peak) < 1e-3 for c, v in zip(sun.data.color, color)), (sun.name, frame, tuple(sun.data.color), color)

    steps = 0
    for g in lit_groups:
        keys = g.lighting_track.lighting_keys
        for i, key in enumerate(keys):
            frame = builder.cut_frame(key.time, 30.0)
            nxt = builder.cut_frame(keys[i + 1].time, 30.0) if i + 1 < len(keys) else scene.frame_end + 1
            if nxt <= frame:
                continue
            check_lights(g, key, frame)
            check_lights(g, key, nxt - 1)
            steps += 1
    pc = cs.group("HMM_PC_")
    first, flash = pc.lighting_track.lighting_keys[0], pc.lighting_track.lighting_keys[6]
    assert first.orientation == 0.0 and first.key_scale == pytest_approx((0.7, 0.7, 0.7))
    assert abs(flash.time - 21.283) < 1e-3 and flash.rim_scale == 10.0  # the Reaper beam: an orange flash for 9 frames
    scene.frame_set(builder.cut_frame(flash.time, 30.0))
    rim = suns[("HMM_PC_", "rim")].data
    assert rim.energy > 25.0 and rim.color[0] > rim.color[1] > rim.color[2], (rim.energy, tuple(rim.color))
    # The warm key from above and the cooler fill from the other side, more than 90 degrees apart
    scene.frame_set(0)
    key_sun, fill_sun = suns[("HMM_PC_", "key")], suns[("HMM_PC_", "fill")]
    key_dir, fill_dir = (s.matrix_world.to_3x3().col[2] for s in (key_sun, fill_sun))
    assert key_dir.z > 0.8 and key_dir.angle(fill_dir) > math.radians(90.0)
    assert key_sun.data.color[0] > key_sun.data.color[2] and fill_sun.data.color[2] > fill_sun.data.color[0]
    root = key_sun.parent
    chest = arms["HMM_PC_"].matrix_world @ arms["HMM_PC_"].pose.bones["Chest2"].head
    assert (root.matrix_world.translation - chest).length < 1e-3, (root.matrix_world.translation, chest)
    print(f"[PASS] Rig lights follow {steps} lighting keys; the rim flashes orange at {flash.time:.2f} s")

    # 13. Level lights in the scene stop lighting the rig-lit characters: an unlinked light gets a
    #     new exclusion collection, a linked one has the meshes added to its own.
    lit_meshes = {o.name for g in lit_groups for o in actors.objects if o.type == "MESH" and o.parent == arms[g.name]}
    for lobj in level_lights:
        col_ = lobj.light_linking.receiver_collection
        assert col_ is not None and lit_meshes <= {o.name for o in col_.objects}, lobj.name
        assert all(c.light_linking.link_state == "EXCLUDE" for c in col_.collection_objects), lobj.name
    assert level_lights[1].light_linking.receiver_collection == old_link and "Wall" in old_link.objects
    assert not any(o.parent == arms["HMM_Guard_"] for o in level_lights[0].light_linking.receiver_collection.objects)
    print(f"[PASS] {len(level_lights)} level lights leave out the {len(lit_meshes)} rig-lit meshes")

    # 13b. Effects: every group that only places, shows or switches an actor gets an object in
    #      <cutscene>_Effects. Emitters are empties named after their particle system; their
    #      me3_emitter_on and visibility step with the Toggle keys (a trigger is a short pulse).
    level = _sub("me3_io.level")
    effects = bpy.data.collections[f"{CUTSCENE}_Effects"]
    fx = {o["me3_group"]: o for o in effects.objects}
    placed = {g.name: g for g in cs.placed_groups()}
    assert set(fx) == set(placed) and len(fx) == len(effects.objects), sorted(set(fx) ^ set(placed))
    index = level.actor_index(pkg)
    toggled = checked = 0
    for name, g in placed.items():
        if g.toggle_track is None:
            continue
        obj = fx[name]
        info = index[matinee.group_actor(pkg, g)]
        assert obj.type == "EMPTY" and obj["me3_effect"] == info.effect and obj["me3_level_actor"] == f"{PACKAGE}.{info.name}", name
        states = matinee.group_toggle(g, info.auto_activate, builder.TRIGGER_PULSE)
        for i, (t, on) in enumerate(states):
            f = builder.cut_frame(t, 30.0)
            if i + 1 < len(states) and builder.cut_frame(states[i + 1][0], 30.0) <= f:
                continue  # replaced within the same frame
            scene.frame_set(f)
            assert bool(obj[builder.EMITTER_ON_PROP]) == on and obj.hide_viewport == (not on), (name, f, on)
            if f > 0:
                scene.frame_set(f - 1)
                assert bool(obj[builder.EMITTER_ON_PROP]) != on, (name, f - 1)
            checked += 1
        toggled += 1
    assert toggled >= 25 and fx["Splosion"]["me3_effect"], toggled
    # A one-shot explosion is off until its trigger, on for the pulse, then off again
    boom = placed["Splosion"].toggle_track.toggle_keys[0].time
    for t, want in ((0.0, False), (boom + 0.1, True), (boom + builder.TRIGGER_PULSE + 0.2, False)):
        scene.frame_set(int(t * 30))
        assert bool(fx["Splosion"][builder.EMITTER_ON_PROP]) == want, t
    print(f"[PASS] {toggled} emitters as empties, switched by their Toggle keys ({checked} states checked)")

    # 13c. Moved and shown meshes. The fighter (an InterpActor, hidden in the level) flies along its
    #      world-space Move keys; the ledge shows only for the last shots; the in-game desk, found
    #      by tag in the art level BioA_ProEar_200, goes when the cinematic one takes over.
    fighter, track = fx["fighterflyby"], placed["fighterflyby"].keyed_move_track
    assert fighter.type == "MESH" and len(fighter.data.vertices) > 100 and track.move_frame == "IMF_World"
    for t in (track.pos_curve.points[0].time, track.pos_curve.points[-1].time):
        scene.frame_set(int(round(t * 30)))
        k = track.pos_curve.eval(int(round(t * 30)) / 30.0)
        assert (fighter.matrix_world.translation - mathutils.Vector((k[0], -k[1], k[2])) * 0.01).length < 0.02, (t, fighter.matrix_world.translation, k)
    assert not fighter.hide_render
    ledge, desk = fx["Ledge"], fx["IngameDesk"]
    show_t, hide_t = (k.time for k in placed["Ledge"].visibility_track.visibility_keys)
    for f, hidden in ((0, True), (builder.cut_frame(show_t, 30.0) - 1, True), (builder.cut_frame(show_t, 30.0), False),
                      (builder.cut_frame(hide_t, 30.0) - 1, False), (builder.cut_frame(hide_t, 30.0), True)):
        scene.frame_set(f)
        assert ledge.hide_render == hidden and ledge.hide_viewport == hidden, (f, hidden)
    assert desk.type == "MESH" and desk["me3_level_actor"].startswith("BioA_ProEar_200."), desk["me3_level_actor"]
    desk_gone = builder.cut_frame(placed["IngameDesk"].visibility_track.visibility_keys[0].time, 30.0)
    for f, hidden in ((0, False), (desk_gone - 1, False), (desk_gone, True), (scene.frame_end, True)):
        scene.frame_set(f)
        assert desk.hide_render == hidden, (f, hidden)
    # The level's own desk is hidden for good (the cutscene has its copy); another level's actor of
    # the same name is left alone
    for label, hidden in (("tagged", True), ("untagged", True), ("other", False)):
        assert copies[label].hide_render == hidden and copies[label].hide_viewport == hidden, label
        assert (copies[label].get("me3_hidden_by_cutscene") == CUTSCENE) == hidden, label
    print(f"[PASS] Fighter on its Move keys; ledge shown {show_t:.1f}-{hide_t:.1f} s; in-game desk (BioA_ProEar_200) hidden at frame {desk_gone}, level copies hidden")

    # 14. Save and reload
    os.makedirs(OUT_DIR, exist_ok=True)
    out_blend = os.path.join(OUT_DIR, "me3_cutscene_test.blend")
    bpy.ops.wm.save_as_mainfile(filepath=out_blend)
    bpy.ops.wm.open_mainfile(filepath=out_blend)
    scene = bpy.context.scene
    cams = [o for o in bpy.data.collections[CUTSCENE].objects if o.type == "CAMERA"]
    assert len(cams) == 2 and all(o.animation_data and o.animation_data.action for o in cams)
    assert all(o.data.animation_data and o.data.animation_data.action for o in cams)
    assert sum(1 for m in scene.timeline_markers if m.camera is not None) == len(markers)
    arms = [o for o in bpy.data.collections[f"{CUTSCENE}_Actors"].objects if o.type == "ARMATURE"]
    assert sum(len(o.animation_data.nla_tracks[CUTSCENE].strips) for o in arms) == strips
    suns = [o for o in bpy.data.collections[f"{CUTSCENE}_LightRigs"].objects if o.type == "LIGHT"]
    assert len(suns) == 18 and all(o.light_linking.receiver_collection is not None for o in suns)
    # The judges have one lighting key each (lamps left unkeyed); Shepard and both Andersons are keyed
    keyed = [o for o in suns if o.animation_data and o.animation_data.action and o.data.animation_data and o.data.animation_data.action]
    assert len(keyed) == 9, [o.name for o in keyed]
    fx = {o["me3_group"]: o for o in bpy.data.collections[f"{CUTSCENE}_Effects"].objects}
    scene.frame_set(int((boom + 0.1) * 30))
    assert bool(fx["Splosion"][builder.EMITTER_ON_PROP]) and not fx["Splosion"].hide_viewport and not fx["IngameDesk"].hide_render
    scene.frame_set(scene.frame_end)
    assert not bool(fx["Splosion"][builder.EMITTER_ON_PROP]) and fx["IngameDesk"].hide_render
    print(f"[PASS] Saved and reloaded: {out_blend}")


def _ue3_forward(euler_deg):
    """UE3 forward (+X of the rotator) of a Move track's Euler key (X roll, Y pitch, Z yaw), in Blender space."""
    p, y = math.radians(euler_deg[1]), math.radians(euler_deg[2])
    return mathutils.Vector((math.cos(p) * math.cos(y), -math.cos(p) * math.sin(y), math.sin(p)))


def _check_camera_at(obj, want_loc, want_fwd, label, tol_deg=0.05, level=True):
    m = obj.matrix_world
    fwd, right, up = -m.col[2].xyz.normalized(), m.col[0].xyz.normalized(), m.col[1].xyz.normalized()
    assert (m.translation - want_loc).length < 1e-3, (label, m.translation, want_loc)
    assert math.degrees(fwd.angle(want_fwd.normalized())) < tol_deg, (label, fwd, want_fwd)
    assert up.z > 0.0, (label, up)
    if level:  # no roll: the camera's right is level, to the right of where it looks
        assert abs(right.z) < 1e-3 and (right - fwd.cross(mathutils.Vector((0, 0, 1))).normalized()).length < 1e-3, (label, right, up)


def run_move_camera_tests() -> None:
    """Cameras keyed with their own Move track, one cutscene per MoveFrame, checked against the
    track's keys and the actors they are relative to (read straight from the package)."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.0
    scene.me3_props.me3_root = ME3_ROOT
    builder = _sub("blender_import.cutscene_builder")
    matinee = _sub("me3_io.matinee")
    level = _sub("me3_io.level")
    ME3Package = _sub("me3_io.package").ME3Package

    # 15. World space (IMF_World): the Earth child scene. The camera sits on its Move keys and looks
    #     down their rotation; its lens follows FOVAngle.
    path = os.path.join(COOKED, "BioD_ProEar_210Child.pcc")
    name = "Seq_Anderson_Finds_Corpse.InterpData_3"
    bpy.ops.import_scene.me3_cutscene(filepath=path, cutscene=name, characters=False, props=False)
    pkg = ME3Package(path)
    cs = next(c for c in matinee.parse_cutscenes(pkg) if c.name == name)
    rig = cs.camera_rigs()[0]
    track = rig.camera_group.move_track
    assert track.move_frame == "IMF_World"
    cam = next(o for o in bpy.data.collections[name].objects if o.type == "CAMERA")
    assert cam["me3_move_frame"] == "IMF_World" and scene.camera == cam
    n = 0
    for f in (0, 60, int(cs.length * 30)):
        scene.frame_set(f)
        t = f / 30.0
        want_loc = mathutils.Vector(track.pos_curve.eval(t)) * 0.01
        want_loc.y = -want_loc.y
        _check_camera_at(cam, want_loc, _ue3_forward(track.euler_curve.eval(t)), (name, f))
        assert abs(cam.data.lens - builder.fov_to_lens(rig.fov_at(t))) < 1e-3
        n += 1
    print(f"[PASS] World-space Move camera on its keys at {n} frames, lens from FOVAngle")

    # 16. Relative to an Anchor actor (IMF_AnchorObject): a cut back to the player's view gets no
    #     marker. The key is placed in the anchor's frame: anchor location + anchor rotation x key.
    name0 = "Seq_Anderson_Finds_Corpse.InterpData_0"
    cs0 = next(c for c in matinee.parse_cutscenes(pkg) if c.name == name0)
    stats = builder.build_cutscene_cameras(pkg, cs0, None, scene=scene, fit_scene_range=False)
    assert (stats.cameras, stats.move_cameras, stats.markers, stats.gameplay_cuts, stats.skipped_cameras) == (1, 1, 1, 1, [])
    cam0 = stats.camera_objects[0]
    tr0 = cs0.group("Cam1").move_track
    a_loc, a_rot, _, _ = matinee.actor_placement(pkg, cs0.anchor.actors[0])
    rows = level.ue3_rotator_to_matrix4x4(a_rot)
    axes = [mathutils.Vector(rows[4 * i: 4 * i + 3]) for i in range(3)]  # anchor X, Y, Z in UE3 world
    for f in (0, 40, 80):
        t = f / 30.0
        scene.frame_set(f)
        k = tr0.pos_curve.eval(t)
        w = mathutils.Vector(a_loc) + axes[0] * k[0] + axes[1] * k[1] + axes[2] * k[2]
        e = tr0.euler_curve.eval(t)
        kf = _ue3_forward(e)  # the key's forward in the anchor frame (Blender handedness)
        kf.y = -kf.y  # back to UE3 for the rotation by the anchor's axes
        wf = axes[0] * kf.x + axes[1] * kf.y + axes[2] * kf.z
        _check_camera_at(cam0, mathutils.Vector((w.x, -w.y, w.z)) * 0.01, mathutils.Vector((wf.x, -wf.y, wf.z)), (name0, f),
                         level=abs(a_rot[0]) < 1 and abs(a_rot[2]) < 1 and abs(e[0]) < 1e-3)
    assert cam0["me3_relative_to"] == "TargetPoint_0"
    print("[PASS] Anchored Move camera in its TargetPoint's frame; the cut back to gameplay has no marker")

    # 17. Relative to the camera actor (IMF_RelativeToInitial), found by its tag: the shuttle landing.
    #     The package keeps 19 versions of two shuttle prefabs' sequences: templates the game never
    #     plays, so not listed. The level's copy of one is, under its own name.
    path = os.path.join(COOKED, "BioD_Cat002_100Intro.pcc")
    pkg = ME3Package(path)
    names = [i.name for i in matinee.list_cutscenes(pkg)]
    assert len(names) == len(set(names)) and "AlliDropShip_Full_Seq" in names, names
    assert not any("PrefabSequence" in n for n in names), names
    try:
        bpy.ops.import_scene.me3_cutscene(filepath=path, cutscene="", characters=False, props=False)
        raise AssertionError("an empty name should not pick one of two cutscenes with cameras")
    except RuntimeError as ex:
        assert "cutscenes match" in str(ex), ex
    name = "Shuttle_Landing.InterpData_2"
    bpy.ops.import_scene.me3_cutscene(filepath=path, cutscene=name, characters=False, props=False)
    cs = next(c for c in matinee.parse_cutscenes(pkg) if c.name == name)
    tr = cs.group("Cam").move_track
    cam = next(o for o in bpy.data.collections[name].objects if o.type == "CAMERA")
    assert cam["me3_move_frame"] == "IMF_RelativeToInitial" and cam["me3_relative_to"] == "CameraActor_0"
    a_loc, a_rot, _, _ = matinee.actor_placement(pkg, matinee.find_tagged_actor(pkg, "shuttle_cam1"))
    rows = level.ue3_rotator_to_matrix4x4(a_rot)
    axes = [mathutils.Vector(rows[4 * i: 4 * i + 3]) for i in range(3)]
    scene.frame_set(0)  # the first key is (0, 0, 0): the camera stands where its actor does
    _check_camera_at(cam, mathutils.Vector((a_loc[0], -a_loc[1], a_loc[2])) * 0.01,
                     mathutils.Vector((axes[0].x, -axes[0].y, axes[0].z)), (name, 0), level=abs(a_rot[2]) < 1)
    for f in (30, 150):
        scene.frame_set(f)
        k = tr.pos_curve.eval(f / 30.0)
        w = mathutils.Vector(a_loc) + axes[0] * k[0] + axes[1] * k[1] + axes[2] * k[2]
        assert (cam.matrix_world.translation - mathutils.Vector((w.x, -w.y, w.z)) * 0.01).length < 1e-3, (f, cam.matrix_world.translation, w)
    print(f"[PASS] Relative Move camera starts on {cam['me3_relative_to']} (found by tag) and moves in its frame; {len(names)} unique cutscene names")

    # 18. Independent aim check: in the Normandy's arrival (three world-space cameras, nine cuts) each
    #     shot points at something the cutscene moves: Anderson, the Normandy 390 m out, a shuttle,
    #     the husks. Halfway through a cut, the nearest such group is inside the frame in 8 of 9 shots.
    path = os.path.join(COOKED, "BioD_ProEar_440Escape.pcc")
    name = "Seq_Last_StandNormandyArrival.InterpData_2"
    bpy.ops.import_scene.me3_cutscene(filepath=path, cutscene=name, characters=False, props=False)
    pkg = ME3Package(path)
    cs = next(c for c in matinee.parse_cutscenes(pkg) if c.name == name)
    cams = {o["me3_group"].lower(): o for o in bpy.data.collections[name].objects if o.type == "CAMERA"}
    assert len(cams) == 3 and all(o["me3_move_frame"] == "IMF_World" for o in cams.values())
    movers = {}
    for g in cs.groups:
        f = matinee.group_location_fn(pkg, cs, g) if g.name.lower() not in cams else None
        if f is not None:
            movers[g.name] = f
    assert {"Anderson", "Normandy", "Shuttle1"} <= set(movers), sorted(movers)
    cuts = cs.cuts
    framed = []
    for i, c in enumerate(cuts):
        t = 0.5 * (c.time + (cuts[i + 1].time if i + 1 < len(cuts) else cs.length))
        scene.frame_set(int(round(t * 30)))
        obj = cams[c.target_group.lower()]
        eye = obj.matrix_world.translation
        fwd = -obj.matrix_world.col[2].xyz
        half = math.degrees(math.atan(18.0 / obj.data.lens))  # horizontal half-FOV on the 36 mm sensor
        best = min((math.degrees(fwd.angle(mathutils.Vector((p[0], -p[1], p[2])) * 0.01 - eye)), g)
                   for g, p in ((g, f(t)) for g, f in movers.items()))
        framed.append((best[0] < half, c.target_group, best[1], round(best[0])))
    assert sum(1 for f in framed if f[0]) >= 8, framed
    print(f"[PASS] {sum(1 for f in framed if f[0])} of {len(framed)} Normandy-arrival shots frame a group the cutscene moves: "
          + ", ".join(f"{f[1]}->{f[2]}" for f in framed if f[0]))


def run_placed_actor_tests() -> None:
    """Actors a cutscene only places: the Normandy's arrival over Earth (BioD_ProEar_440Escape)."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.0
    scene.me3_props.me3_root = ME3_ROOT
    builder = _sub("blender_import.cutscene_builder")
    coords = _sub("blender_import.coords")
    matinee = _sub("me3_io.matinee")
    level = _sub("me3_io.level")
    MeshBuilder = _sub("blender_import.mesh_builder").MeshBuilder
    resolver = _sub("me3_io.asset_resolver").AssetResolver(ME3_ROOT)
    pkg = resolver.get_package("BioD_ProEar_440Escape")
    index = level.actor_index(pkg)

    def build(name, **options):
        cs = next(c for c in matinee.parse_cutscenes(pkg) if c.name == name)
        cams = builder.build_cutscene_cameras(pkg, cs, resolver, scene=scene)
        finder = builder.ActorFinder(pkg, resolver)
        mesh_builder = MeshBuilder(resolver=resolver, mat_builder=None)
        actors = builder.build_cutscene_actors(pkg, cs, resolver, mesh_builder, collection=cams.collection, scene=scene, finder=finder, **options)
        fx = builder.build_cutscene_effects(pkg, cs, resolver, mesh_builder, collection=cams.collection, scene=scene, finder=finder, built=actors.built)
        return cs, actors, fx

    def on_keys(obj, track, frames, label, tol=0.02, below=0.0):
        for f in frames:
            scene.frame_set(f)
            k = track.pos_curve.eval(f / 30.0)
            got = obj.matrix_world.translation
            want = mathutils.Vector((k[0], -k[1], k[2] - below)) * 0.01
            assert (got - want).length < tol, (label, f, got, k)

    # 19. The arrival: the Normandy (a SkeletalMeshActor found by tag, hidden in the level) and
    #     Anderson (a stunt actor that only plays gestures) are placed by their Move tracks. Anderson
    #     stands in his reference pose; his keys place the actor, and his body hangs its 88 units
    #     below (feet 4.5 cm from the floor under him; on the keys he stood 0.92 m up). The husks,
    #     shuttles and soldiers are spawned by the game, so no package has them.
    cs, actors, fx = build("Seq_Last_StandNormandyArrival.InterpData_2")
    assert actors.props == ["Normandy"] and actors.characters == ["Anderson"] and actors.posed == ["Anderson"], (actors.props, actors.characters)
    ship, anderson = actors.armatures["Normandy"], actors.armatures["Anderson"]
    assert ship["me3_level_actor"] == "BioD_ProEar_440Escape.SkeletalMeshActor_0" and index[matinee.find_tagged_actor(pkg, "cine_normandy")].hidden
    assert anderson.get("me3_reference_pose") and not ship.get("me3_reference_pose")
    assert not anderson.animation_data.nla_tracks and not any(o.hide_render for o in (ship, *ship.children))
    last = int(cs.length * 30)
    on_keys(ship, cs.group("Normandy").keyed_move_track, (0, last // 2, last), "Normandy")
    on_keys(anderson, cs.group("Anderson").keyed_move_track, (0, last), "Anderson", below=88.0)
    scene.frame_set(0)
    fwd = _ue3_forward(cs.group("Normandy").keyed_move_track.euler_curve.eval(0.0))
    assert (ship.matrix_world.col[0].xyz.normalized() - fwd).length < 1e-3, (ship.matrix_world.col[0], fwd)
    runtime = {s.split(" ")[0] for s in fx.runtime}
    assert runtime == {"Shuttle1", "Shuttle2", "Husk1", "Husk2", "Husk3", "soldier5", "soldier6"}, fx.runtime
    print(f"[PASS] Normandy and Anderson (reference pose, 88 units below his actor) on their Move keys; {len(runtime)} runtime-spawned actors reported")

    # 19b. His gesture tracks then play on him (gesture_builder): the starting pose held, the keyed
    #      gestures over it. The ship has none; the soldiers' and husks' tracks have no actor here.
    gb = _sub("blender_import.gesture_builder")
    played = gb.build_cutscene_gestures(pkg, cs, resolver, actors.armatures, finder=builder.ActorFinder(pkg, resolver), scene=scene)
    assert anderson.get("me3_starting_pose") and not anderson.get("me3_reference_pose"), dict(anderson)
    tracks = [t.name for t in anderson.animation_data.nla_tracks]
    assert tracks[0] == "Starting pose" and "Gestures" in tracks and anderson["me3_gestures"] >= 5, (tracks, anderson.get("me3_gestures"))
    assert not ship.animation_data or not ship.animation_data.nla_tracks
    assert played.posed == 1 and played.gestures.actors == 1 and any(u.startswith("Soldier1") for u in played.unbuilt), played
    on_keys(anderson, cs.group("Anderson").keyed_move_track, (0, last), "Anderson", below=88.0)  # still on his keys
    print(f"[PASS] Anderson's gesture tracks: {anderson['me3_starting_pose']} with {anderson['me3_gestures']} gestures; "
          f"{len(played.unbuilt)} tracks of runtime-spawned actors reported")

    # 20. Emitters the cutscene finds by tag in another package of the map (BioD_ProEar_400), and
    #     the Normandy's engine flames and flares, attached to a bone of the ship: they keep the
    #     place the level saved relative to it wherever the ship flies.
    assert sorted(fx.emitters) == ["Rifle_flash", "Rifle_smoke", "Tracers", "huskhit"], fx.emitters
    assert all(fx.objects[n]["me3_level_actor"].startswith("BioD_ProEar_400.Emitter_") for n in fx.emitters)
    assert fx.toggled == 4 and "shuttletracer" not in fx.objects  # its tracks are disabled
    ship_uid = matinee.find_tagged_actor(pkg, "cine_normandy")
    ship_saved = coords.ue3_matrix_to_blender(index[ship_uid].matrix)
    attached = [o for o in fx.collection.objects if o.parent == ship]
    assert fx.attached == len(attached) == len(level.attached_actors(pkg, ship_uid)) == 11, (fx.attached, len(attached))
    on_bone = [o for o in attached if o.parent_type == "BONE"]
    assert len(on_bone) == 8 and {o.parent_bone for o in on_bone} == {"RENDERMESH_Normandy2"}
    assert sorted({o["me3_effect"] for o in on_bone}) == ["ME_Flare_Nor_Engines", "Nor_Engines"]
    by_name = {f"BioD_ProEar_440Escape.{a.name}": a for a in level.attached_actors(pkg, ship_uid)}
    off = [o for o in attached if o.hide_viewport]  # emitters nothing switches on: hidden, so not evaluated
    assert len(off) == 3 and all(not by_name[o["me3_level_actor"]].auto_activate for o in off), [o.name for o in off]
    for o in off:
        o.hide_viewport = False
    for f in (0, last):
        scene.frame_set(f)
        bpy.context.view_layer.update()
        for o in attached:
            want = ship.matrix_world @ ship_saved.inverted() @ coords.ue3_matrix_to_blender(by_name[o["me3_level_actor"]].matrix)
            assert (o.matrix_world.translation - want.translation).length < 0.02, (o.name, f, o.matrix_world.translation, want.translation)
    print(f"[PASS] 4 emitters found by tag in BioD_ProEar_400; {len(attached)} engine flames and flares ride the Normandy ({len(on_bone)} on a bone)")

    # 21. The Normandy fires: two rockets (InterpActors with a static mesh) fly their Move keys with
    #     their smoke emitters attached; without `placed`, the skeletal actors that are only moved
    #     are left out.
    cs4, actors4, fx4 = build("Seq_Last_StandNormandyArrival.InterpData_4")
    assert actors4.props == ["Normandy_Hero"] and fx4.meshes == ["Rocket_1", "Rocket_2"], (actors4.props, fx4.meshes)
    assert len(fx4.emitters) == 9 and fx4.toggled == 9 and not fx4.runtime and not fx4.other, (fx4.emitters, fx4.runtime, fx4.other)
    for n in fx4.meshes:
        rocket, track = fx4.objects[n], cs4.group(n).keyed_move_track
        assert rocket.type == "MESH" and len(rocket.data.vertices) > 20
        on_keys(rocket, track, [int(p.time * 30) + 1 for p in track.pos_curve.points[:-1]], n, tol=0.05)
    smoke = fx4.objects["rocket1_smoke"]
    assert smoke.parent == fx4.objects["Rocket_1"] and smoke["me3_effect"] == "Nor_Projectile"
    # While the smoke is on (off, the empty is hidden and Blender leaves it unevaluated) it keeps its
    # distance to the rocket, which flies on
    states = matinee.group_toggle(cs4.group("rocket1_smoke"), index[matinee.group_actor(pkg, cs4.group("rocket1_smoke"))].auto_activate, builder.TRIGGER_PULSE)
    t_on = next(t for t, on in states if on)
    t_off = next((t for t, on in states if not on and t > t_on), cs4.length)
    f0, f1 = builder.cut_frame(t_on, 30.0) + 1, min(builder.cut_frame(t_off, 30.0), int(cs4.length * 30)) - 1
    assert f1 > f0, states
    seen = []
    for f in (f0, f1):
        scene.frame_set(f)
        bpy.context.view_layer.update()
        assert not smoke.hide_viewport and bool(smoke[builder.EMITTER_ON_PROP])
        seen.append((smoke.matrix_world.translation.copy(), smoke.parent.matrix_world.translation.copy()))
    assert (seen[1][1] - seen[0][1]).length > 1.0 and abs((seen[0][0] - seen[0][1]).length - (seen[1][0] - seen[1][1]).length) < 1e-3, seen
    _, moved_only, _ = build("Seq_Last_StandNormandyArrival.InterpData_2", placed=False)
    assert not moved_only.armatures and not moved_only.posed
    print(f"[PASS] {len(fx4.meshes)} rockets on their Move keys with their smoke attached; {len(fx4.emitters)} emitters toggled")


def _synthetic_save(pkg, face_exp) -> bytes:
    """A BioMorphFace written the way a save stores the player's MorphHead (references as full
    paths), between random bytes and after HasMorphHead = 1."""
    import struct

    import numpy as np

    from_props = _sub("me3_io.properties")
    morph = _sub("me3_io.morph_face")

    def fstr(text):
        raw = text.encode("latin-1") + b"\0"
        return struct.pack("<i", len(raw)) + raw

    def path(uid):
        return pkg.get_full_object_path(uid) if uid else "None"

    props, r = from_props.parse_export_properties(pkg, face_exp)
    lods = morph.parse_lod_vertices(bytes(r.read_bytes(r.size - r.tell())))
    over, _ = from_props.parse_export_properties(pkg, pkg.get_export(props["m_oMaterialOverrides"]))
    out = fstr(path(props.get("m_oHairMesh", 0))) + struct.pack("<ii", 0, 0)
    bones = props.get("m_aFinalSkeleton")
    out += struct.pack("<i", len(bones)) + b"".join(fstr(str(b.get("nName"))) + struct.pack("<3f", *b.get("vPos")) for b in bones)
    for i in range(4):
        v = lods[i] if i < len(lods) else np.zeros((0, 3), np.float32)
        out += struct.pack("<i", len(v)) + v.astype(np.float32).tobytes()
    sc, co = over.get("m_aScalarOverrides") or [], over.get("m_aColorOverrides") or []
    tx = [x for x in over.get("m_aTextureOverrides") or [] if x.get("m_pTexture", 0)]
    out += struct.pack("<i", len(sc)) + b"".join(fstr(str(x.get("nName"))) + struct.pack("<f", x.get("sValue")) for x in sc)
    out += struct.pack("<i", len(co)) + b"".join(fstr(str(x.get("nName"))) + struct.pack("<4f", *x.get("cValue")) for x in co)
    out += struct.pack("<i", len(tx)) + b"".join(fstr(str(x.get("nName"))) + fstr(path(x.get("m_pTexture"))) for x in tx)
    rng = np.random.default_rng(0)
    return rng.bytes(30000) + fstr("Jane") + struct.pack("<i", 1) + out + rng.bytes(100000)


def run_player_face_tests() -> None:
    """Shepard's face from a save: a synthetic one holding the female medic's morph head."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.0
    scene.me3_props.me3_root = ME3_ROOT
    resolver = _sub("me3_io.asset_resolver").AssetResolver(ME3_ROOT)
    pkg = resolver.get_package(PACKAGE)
    save = os.path.join(OUT_DIR, "me3_test_morph.pcsav")
    with open(save, "wb") as f:
        f.write(_synthetic_save(pkg, pkg.find_export_by_path("bioChar_ProEar.Faces.ProEar_FemaleMedic_F")))
    path = os.path.join(COOKED, PACKAGE + ".pcc")
    assert bpy.ops.import_scene.me3_cutscene(
        filepath=path, player="FEMALE", player_save=save, moved_actors=False, effects=False, light_rigs=False,
    ) == {"FINISHED"}
    arm = next(o for o in scene.objects if o.get("me3_group") == "HMF_PC_")
    assert arm["me3_player_face"] == "me3_test_morph.pcsav"
    parts = {o.name: o for o in arm.children if o.type == "MESH"}
    assert set(parts) == {"HMF_PC", "HMF_PC_HMF_HED_PROCustom_MDL", "HMF_PC_HMF_HIR_Mom_MDL"}, sorted(parts)
    head = parts["HMF_PC_HMF_HED_PROCustom_MDL"]
    assert head["me3_morph_face"] == "me3_test_morph.pcsav" and len(head.data.vertices) == 2390
    assert all(m.name.endswith(".me3_test_morph") for m in head.data.materials), [m.name for m in head.data.materials]
    face_mat = next(m for m in head.data.materials if m.get("me3_material_family") == "face")
    images = {n.image.name for n in face_mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image}
    assert any("HMF_HED_PROBase_Face_Diff" in i for i in images), images
    # The same face on the guard, the NPC it comes from: the same vertices, to within the face
    # bones' moves (the guard's base head, HMF_HED_PROBase_MDL, has slightly other skin weights)
    guard = next(o for o in scene.objects if o.get("me3_morph_face") == "bioChar_ProEar.Faces.ProEar_FemaleMedic_F")
    import numpy as np
    a = np.empty(len(head.data.vertices) * 3, np.float32)
    b = np.empty(len(guard.data.vertices) * 3, np.float32)
    head.data.vertices.foreach_get("co", a)
    guard.data.vertices.foreach_get("co", b)
    assert np.abs(a - b).max() < 1e-3, np.abs(a - b).max()
    # A male Shepard keeps the default head when the save's is female
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.me3_props.me3_root = ME3_ROOT
    assert bpy.ops.import_scene.me3_cutscene(
        filepath=path, player="MALE", player_save=save, moved_actors=False, effects=False, light_rigs=False,
    ) == {"FINISHED"}
    arm = next(o for o in bpy.context.scene.objects if o.get("me3_group") == "HMM_PC_")
    assert arm["me3_player_face"] == "default"
    # This import runs at the factory 24 fps: every key still gets its strip, at its time (a float32
    # strip end a hair past a whole frame used to make strips.new refuse the next one)
    assert bpy.context.scene.render.fps == 24
    cs = _sub("me3_io.matinee").parse_cutscene(pkg, _sub("me3_io.matinee").find_cutscene(
        _sub("me3_io.matinee").list_cutscenes(pkg), CUTSCENE)[0].interp_uindex)
    strips = 0
    for o in bpy.context.scene.objects:
        if o.type != "ARMATURE" or o.get("me3_group") not in {"Trial_Debris1_", "AndersonPt2ASH"}:
            continue
        keys = cs.group(o["me3_group"]).anim_track.anim_keys
        got = [s.frame_start for s in o.animation_data.nla_tracks[CUTSCENE].strips]
        assert len(got) == len(keys), (o.name, len(got), len(keys))
        assert all(abs(s - k.start_time * 24) < 1e-2 for s, k in zip(got, keys)), (o.name, got)
        strips += len(got)
    assert strips, "no debris or Anderson armature"
    print("[PASS] Shepard's face from a save: base head morphed like the NPC it came from, its hair and materials; "
          f"a male Shepard keeps the default head; {strips} strips at 24 fps")


def run_keyed_tests() -> None:
    """Material parameters and level lights a cutscene keys: the Kro power switch
    (BioD_Kro001_600FourthFlr, POWER_SWITCH_LIGHTS_ETC.InterpData_1). The lights it brightens live in
    BioD_Kro001_605FourthPaths; the switch panel's MaterialInstanceActor keys Emissive_Switch and
    Emiss_Intensity of an LD_Hardsurfaces instance."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.0
    scene.me3_props.me3_root = ME3_ROOT
    builder = _sub("blender_import.cutscene_builder")
    lb = _sub("blender_import.level_builder")
    mb = _sub("blender_import.material_builder")
    matinee = _sub("me3_io.matinee")
    resolver = _sub("me3_io.asset_resolver").AssetResolver(ME3_ROOT)
    for name in ("BioA_Kro001_600FourthFlr", "BioD_Kro001_600FourthFlr", "BioD_Kro001_605FourthPaths"):
        lb.import_level_package(name, resolver, options=lb.LevelImportOptions(
            import_streaming_levels=False, max_texture_size=256, baked_lighting=True))
    pkg = resolver.get_package("BioD_Kro001_600FourthFlr")
    cs = next(c for c in matinee.parse_cutscenes(pkg) if c.name == "POWER_SWITCH_LIGHTS_ETC.InterpData_1")
    finder = builder.ActorFinder(pkg, resolver)
    st = builder.build_cutscene_keyed(pkg, cs, resolver, scene=scene, finder=finder)
    print(f"    keyed: {len(st.params)} params on {st.materials} materials, {st.light_objects} lights, unwired {st.unwired}, other {st.other}")
    frames = range(0, int(cs.length * 30) + 1, 3)

    # 22. Level lights: each light the cutscene's groups bind (in another package of the map) follows
    #     the Brightness and LightColor curves; no bound light is missing.
    assert not st.missing_lights and st.light_objects >= 5, (st.missing_lights, st.light_objects)
    tracks = {}
    for g in cs.keyed_groups():
        for a_pkg, u in finder.locate_all(g):
            if u > 0 and g.light_tracks:
                tracks[(a_pkg.name.lower(), f"{a_pkg.get_export(u).object_name}_{u}")] = g.light_tracks
    lights = [o for o in scene.objects if o.type == "LIGHT" and o.get("me3_keyed_by_cutscene") == cs.name]
    assert len(lights) == st.light_objects
    checked = 0
    for obj in lights:
        for t in tracks[(obj["me3_package"].lower(), obj["me3_actor"])]:
            for f in frames:
                scene.frame_set(f)
                if t.light_property == "brightness":
                    want = lb.light_energy(obj.data.type, max(0.0, t.float_curve.eval(f / 30.0, 0.0)))
                    assert abs(obj.data.energy - want) < 1e-3 * max(1.0, want), (obj.name, f, obj.data.energy, want)
                else:
                    want = matinee.light_color(t.vector_curve.eval(f / 30.0, (1.0, 1.0, 1.0)))
                    assert max(abs(a - b) for a, b in zip(obj.data.color, want)) < 1e-3, (obj.name, f, tuple(obj.data.color), want)
                checked += 1
    print(f"[PASS] {len(lights)} level lights keyed in BioD_Kro001_605FourthPaths: {checked} brightness and colour values on their curves")

    # 23. Material parameters: the panel's light-map variant has a node per keyed parameter, wired into
    #     its emissive (Emissive_Switch lerps the two base colours, Emiss_Intensity scales the glow),
    #     and the node follows the curve. A material no mesh uses (the base the variant was copied
    #     from) is not keyed: Blender wouldn't evaluate it, and a save drops it.
    assert not st.missing_materials and not st.unwired, (st.missing_materials, st.unwired)
    panel = cs.group(next(p.split(".")[0] for p in st.params if p.endswith("Emiss_Intensity")))
    mats = [m for m in bpy.data.materials if m.get("me3_keyed_by_cutscene") == cs.name]
    assert mats and all(m.users for m in mats) and len(mats) == st.materials
    switch = [m for m in mats if mb.find_param_node(m.node_tree, "Emissive_Switch") is not None]
    assert switch, [m.name for m in mats]
    checked = 0
    for m in switch:
        for t in panel.material_param_tracks:
            node = mb.find_param_node(m.node_tree, t.property_name)
            assert node is not None and node.outputs[0].is_linked, (m.name, t.property_name)
            for f in frames:
                scene.frame_set(f)
                if t.vector_curve:
                    want, got = tuple(t.vector_curve.eval(f / 30.0, (0.0, 0.0, 0.0)))[:3], tuple(node.outputs[0].default_value)[:3]
                else:
                    want, got = (t.float_curve.eval(f / 30.0, 0.0),), (node.outputs[0].default_value,)
                assert max(abs(a - b) for a, b in zip(want, got)) < 1e-3, (m.name, t.property_name, f, got, want)
                checked += 1
    print(f"[PASS] {', '.join(sorted(t.property_name for t in panel.material_param_tracks))} wired and keyed on "
          f"{len(switch)} material(s): {checked} values on their curves; {len(st.params)} parameters keyed in all")


class _StubLayout:
    """Stands in for a panel's UILayout: records every call, gives back itself (or a namespace for
    operator(), whose properties the panel sets)."""

    def __init__(self):
        self.calls = []
        self.ops = []

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if name == "operator":
                import types
                op = types.SimpleNamespace(idname=args[0], **kwargs)
                self.ops.append(op)
                return op
            if name == "panel":
                return self, self  # a sub-panel's header and its open body
            return self
        return call


def run_sidebar_tests() -> None:
    """The sidebar's cutscene list: a package listed by name, a cutscene picked and imported from it."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.0
    props = scene.me3_props
    props.me3_root = ME3_ROOT
    props.cutscene_package = PACKAGE
    assert bpy.ops.me3.list_cutscenes() == {"FINISHED"}
    matinee = _sub("me3_io.matinee")
    resolver = _sub("me3_io.asset_resolver").AssetResolver(ME3_ROOT)
    infos = matinee.list_cutscenes(resolver.get_package(PACKAGE))
    got = [(it.name, round(it.length, 3), it.groups, it.cameras, it.cuts) for it in props.cutscene_items]
    assert got == [(i.name, round(i.length, 3), i.groups, i.cameras, i.cuts) for i in infos], got
    assert os.path.normcase(props.cutscene_package_loaded) == os.path.normcase(os.path.join(COOKED, PACKAGE + ".pcc"))
    first = props.cutscene_items[props.active_cutscene_index]
    assert first.cameras > 0 and all(not it.cameras for it in props.cutscene_items[:props.active_cutscene_index])
    panels = _sub("ui.panels")
    shown = [it.name for it in props.cutscene_items if panels.cutscene_item_shown(it, props)]
    assert shown == [i.name for i in infos if i.cameras], shown
    props.cutscene_cameras_only = False
    assert len([it for it in props.cutscene_items if panels.cutscene_item_shown(it, props)]) == len(infos)
    props.cutscene_filter = "TRIAL_REAPERS"
    shown = [it.name for it in props.cutscene_items if panels.cutscene_item_shown(it, props)]
    assert shown == [CUTSCENE], shown
    # The panel offers the picked cutscene's import, set up to open as a dialog
    props.active_cutscene_index = next(i for i, it in enumerate(props.cutscene_items) if it.name == CUTSCENE)
    layout = _StubLayout()
    import types
    panels.VIEW3D_PT_me3_cutscenes.draw(types.SimpleNamespace(layout=layout), bpy.context)
    op = next(o for o in layout.ops if o.idname == "import_scene.me3_cutscene")
    assert (op.cutscene, op.from_sidebar) == (CUTSCENE, True) and op.filepath == props.cutscene_package_loaded
    # A filtered-out active item offers nothing
    props.cutscene_filter = "no_such_scene"
    layout = _StubLayout()
    panels.VIEW3D_PT_me3_cutscenes.draw(types.SimpleNamespace(layout=layout), bpy.context)
    assert not any(o.idname == "import_scene.me3_cutscene" for o in layout.ops)
    # What the dialog's Import runs
    assert bpy.ops.import_scene.me3_cutscene(
        "EXEC_DEFAULT", filepath=op.filepath, cutscene=op.cutscene, from_sidebar=True,
        characters=False, props=False, moved_actors=False, effects=False, light_rigs=False,
        keyed_materials=False, keyed_lights=False,
    ) == {"FINISHED"}
    cams = [o for o in scene.objects if o.type == "CAMERA"]
    want = next(i for i in infos if i.name == CUTSCENE).cameras
    assert len(cams) == want, [o.name for o in cams]
    # A package listed by its path, with many cutscenes: most have no camera, and two names
    # share "Shuttle_Landing", which the import tells apart by the exact name the list hands it
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    props = scene.me3_props
    props.me3_root = ME3_ROOT
    path = os.path.join(COOKED, "BioD_Cat002_100Intro.pcc")
    props.cutscene_package = path
    assert bpy.ops.me3.list_cutscenes() == {"FINISHED"}
    items = props.cutscene_items
    with_cams = [it.name for it in items if it.cameras]
    assert len(items) == 92 and len(with_cams) == 2, (len(items), with_cams)
    assert items[props.active_cutscene_index].name == with_cams[0] and props.cutscene_package_loaded == path
    props.cutscene_filter = "shuttle_landing"
    shown = [it.name for it in items if panels.cutscene_item_shown(it, props)]
    assert shown == ["Shuttle_Landing.InterpData_2"], shown
    props.cutscene_cameras_only = False
    assert len([it for it in items if panels.cutscene_item_shown(it, props)]) > 1
    assert bpy.ops.import_scene.me3_cutscene(
        "EXEC_DEFAULT", filepath=props.cutscene_package_loaded, cutscene=shown[0], from_sidebar=True,
        characters=False, props=False, moved_actors=False, effects=False, light_rigs=False,
        keyed_materials=False, keyed_lights=False,
    ) == {"FINISHED"}
    coll = next(c for c in bpy.data.collections if c.get("me3_cutscene"))
    assert coll["me3_cutscene"] == shown[0], coll["me3_cutscene"]
    print(f"[PASS] Sidebar list: {PACKAGE} by name and BioD_Cat002_100Intro by path ({len(items)} cutscenes, "
          f"{len(with_cams)} with cameras), filtered, picked and imported")

    # The map first: after a scan, picking BioP_ProEar lists its packages that hold cutscenes, from
    # the asset index; picking one lists its cutscenes
    bpy.ops.wm.read_factory_settings(use_empty=True)
    props = bpy.context.scene.me3_props
    props.me3_root = ME3_ROOT
    assert bpy.ops.me3.scan_install() == {"FINISHED"}
    names = [it.name for it in props.level_items]
    props.active_level_index = names.index("BioP_ProEar")
    pkgs = {p.name: p for p in props.map_packages}
    assert PACKAGE in pkgs and pkgs[PACKAGE].directors >= 1, sorted(pkgs)
    layout = _StubLayout()
    panels.VIEW3D_PT_me3_cutscenes.draw(types.SimpleNamespace(layout=layout), bpy.context)
    op = next(o for o in layout.ops if o.idname == "me3.import_selected_level")  # the map isn't in the scene
    assert op.level == "BioP_ProEar", op.level
    props.active_cutscene_pkg_index = list(props.map_packages).index(pkgs[PACKAGE])
    assert props.cutscene_package_name == PACKAGE, props.cutscene_package_name
    assert CUTSCENE in [it.name for it in props.cutscene_items], [it.name for it in props.cutscene_items]
    print(f"[PASS] Sidebar map first: BioP_ProEar lists {sum(1 for p in pkgs.values() if p.cutscenes)} packages "
          f"with cutscenes; {PACKAGE} picked lists {CUTSCENE}")


if __name__ == "__main__":
    if not ME3_ROOT or not os.path.isdir(COOKED):
        print("[SKIP] Set ME3_ROOT to a Mass Effect 3 install (the folder containing BIOGame) to run these tests.")
    else:
        run_tests()
        run_sidebar_tests()
        run_player_face_tests()
        run_move_camera_tests()
        run_placed_actor_tests()
        run_keyed_tests()
