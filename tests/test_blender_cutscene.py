"""Headless Blender 5.2 test for cutscene import (BioD_ProEar_140Invasion, the Earth trial): cameras,
characters, props and light rigs.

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
    print("[PASS] Lens and cut-frame helpers")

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

    # 1. Operator: the package has one cutscene with cameras, so no name is needed
    path = os.path.join(COOKED, PACKAGE + ".pcc")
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
    print(f"[PASS] {len(arms)} actors ({', '.join(sorted(n.rstrip('_') for n in arms))}); Shepard stand-in; Kai variant left out")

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
    #     The package's two prefab cutscenes share a name, so they get their prefab's name in front.
    path = os.path.join(COOKED, "BioD_Cat002_100Intro.pcc")
    pkg = ME3Package(path)
    names = [i.name for i in matinee.list_cutscenes(pkg)]
    assert len(names) == len(set(names)) and "Shuttle_CineInterior.PrefabSequence_5.InterpData_0" in names, names
    try:
        bpy.ops.import_scene.me3_cutscene(filepath=path, cutscene="", characters=False, props=False)
        raise AssertionError("an empty name should not pick one of three cutscenes with cameras")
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


if __name__ == "__main__":
    if not ME3_ROOT or not os.path.isdir(COOKED):
        print("[SKIP] Set ME3_ROOT to a Mass Effect 3 install (the folder containing BIOGame) to run these tests.")
    else:
        run_tests()
        run_move_camera_tests()
