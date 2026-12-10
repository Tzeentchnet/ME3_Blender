"""Headless Blender 5.2 test for cutscene import (BioD_ProEar_140Invasion, the Earth trial): cameras,
characters and props.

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
    #    whole-frame keys, its world position is the key's first God key, through the actor
    #    (88 units down, the pawn's mesh offset).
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
        assert abs(anderson.matrix_world.translation.z + 0.88) < 1e-3 or f > 26.0 * 30, anderson.matrix_world.translation
        checked += 1
    assert checked >= 2, checked
    print(f"[PASS] Anderson's God bone matches the sequence at {checked} key starts")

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

    # 11. Save and reload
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
    print(f"[PASS] Saved and reloaded: {out_blend}")


if __name__ == "__main__":
    if not ME3_ROOT or not os.path.isdir(COOKED):
        print("[SKIP] Set ME3_ROOT to a Mass Effect 3 install (the folder containing BIOGame) to run these tests.")
    else:
        run_tests()
