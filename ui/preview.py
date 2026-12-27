"""Seeing a character's animations: previewing a listed sequence, and playing imported Actions.

Clicking a sequence in the Animations panel's list builds it on the target armature as its
preview Action (one per armature: the next click replaces it), fits the scene's frame range to
it and plays it in a loop. The armature's own Action and the scene's range are kept on the
armature (RESTORE_KEY) until Stop Preview puts them back; Keep turns the preview into an
imported Action. The panel's Actions list holds the Actions imported onto the armature: clicking
one plays it.
"""

from __future__ import annotations

import math
from typing import List, Optional

import bpy

from ..blender_import.anim_builder import build_action_on_armature
from ..me3_io.animation import load_anim_set
from .operators import _NO_ARMATURE_MSG, _open_package, _run_guarded, _target_armature
from .settings import get_settings

PREVIEW_KEY = "me3_preview"  # on a preview Action: the name of the armature it was made for
ARMATURE_KEY = "me3_armature"  # on an imported Action: the armature it was imported onto
RESTORE_KEY = "me3_preview_restore"  # on a previewing armature: its Action and the scene's range before
PREVIEW_PREFIX = "Preview "


def preview_action(arm_obj) -> Optional[bpy.types.Action]:
    """The armature's preview Action, or None."""
    for a in bpy.data.actions:
        if a.get(PREVIEW_KEY) == arm_obj.name:
            return a
    return None


def armature_actions(arm_obj) -> List[bpy.types.Action]:
    """The Actions imported onto the armature (ARMATURE_KEY), and any other Action it holds or
    has on its NLA tracks; not its preview."""
    held = set()
    ad = arm_obj.animation_data
    if ad is not None:
        if ad.action is not None:
            held.add(ad.action.name)
        for track in ad.nla_tracks:
            for strip in track.strips:
                if strip.action is not None:
                    held.add(strip.action.name)
    return [
        a for a in bpy.data.actions
        if a.get(PREVIEW_KEY) is None and (a.get(ARMATURE_KEY) == arm_obj.name or a.name in held)
    ]


def action_shown(action, arm_obj) -> bool:
    if arm_obj is None or action.get(PREVIEW_KEY) is not None:
        return False
    if action.get(ARMATURE_KEY) == arm_obj.name:
        return True
    ad = arm_obj.animation_data
    return ad is not None and ad.action == action


def assign_action(arm_obj, action) -> None:
    """Make `action` the armature's Action, with its slot."""
    if arm_obj.animation_data is None:
        arm_obj.animation_data_create()
    ad = arm_obj.animation_data
    ad.action = action
    if action is not None and ad.action_slot is None and len(action.slots):
        ad.action_slot = action.slots[0]


def fit_scene_range(scene, action) -> None:
    start, end = action.frame_range
    scene.frame_start = int(start)
    scene.frame_end = max(int(start) + 1, int(math.ceil(end)))
    scene.frame_current = int(start)


def is_playing(context=None) -> bool:
    screen = (context or bpy.context).screen
    if screen is not None:
        return screen.is_animation_playing
    wm = bpy.context.window_manager
    return any(w.screen is not None and w.screen.is_animation_playing for w in wm.windows)


def _play_soon(stop: bool = False) -> None:
    """Start (or stop) playback in the first window, from a timer: an operator run from a list's
    update may not have the screen it needs. Without a window (blender -b), nothing."""

    def go():
        for win in bpy.context.window_manager.windows:
            screen = win.screen
            if screen is None or screen.is_animation_playing != stop:
                continue
            area = next((a for a in screen.areas if a.type == "VIEW_3D"), None)
            try:
                with bpy.context.temp_override(window=win, screen=screen, area=area):
                    if stop:
                        bpy.ops.screen.animation_cancel(restore_frame=False)
                    else:
                        bpy.ops.screen.animation_play()
            except RuntimeError as ex:
                print(f"[ME3] playback: {ex}")
            return None
        return None

    if bpy.context.window_manager.windows:
        bpy.app.timers.register(go, first_interval=0.01)


def _remember(scene, arm_obj) -> None:
    """Keep the armature's own Action and the scene's range, the first time it previews."""
    if RESTORE_KEY in arm_obj:
        return
    ad = arm_obj.animation_data
    current = ad.action if ad is not None else None
    arm_obj[RESTORE_KEY] = {
        "action": current.name if current is not None and current.get(PREVIEW_KEY) is None else "",
        "start": scene.frame_start,
        "end": scene.frame_end,
        "frame": scene.frame_current,
    }


def preview_sequence(context, item, play: bool = True) -> str:
    """Build the sequence of `item` (an anim_items row) on the target armature as its preview
    Action, fit the scene's range to it and play it. Returns a message."""
    props = context.scene.me3_props
    arm_obj = _target_armature(context)
    if arm_obj is None:
        raise ValueError(_NO_ARMATURE_MSG)
    resolver, pkg = _open_package(context, props.anim_package_loaded)
    if pkg is None:
        raise FileNotFoundError(f"Package not found: {props.anim_package_loaded}")
    aset = load_anim_set(pkg, item.anim_set_uindex, resolver=resolver, only={item.sequence})
    seq = next((s for s in aset.sequences if (s.sequence_name or s.name) == item.sequence), None)
    if seq is None:
        raise LookupError(f"{item.anim_set}.{item.sequence} not found in {pkg.name}")
    scene = context.scene
    _remember(scene, arm_obj)
    old = preview_action(arm_obj)
    if old is not None:
        bpy.data.actions.remove(old)
    action = build_action_on_armature(
        seq, arm_obj, use_translation_bones=aset.use_translation_bones, anim_set_name=aset.name,
        apply_rate_scale=get_settings(context).anim_apply_rate_scale,
    )
    action.use_fake_user = False  # a preview is not saved once it is replaced
    action[PREVIEW_KEY] = arm_obj.name
    action.name = PREVIEW_PREFIX + action.name
    fit_scene_range(scene, action)
    if play:
        _play_soon()
    return f"Previewing {item.sequence} on {arm_obj.name}"


def stop_preview(context, arm_obj, restore: bool = True) -> None:
    """Remove the armature's preview; with `restore`, give it back its Action and the scene its
    range."""
    old = preview_action(arm_obj)
    if old is not None:
        bpy.data.actions.remove(old)
    kept = arm_obj.get(RESTORE_KEY)
    if kept is not None:
        if restore:
            scene = context.scene
            action = bpy.data.actions.get(kept.get("action", "")) if kept.get("action") else None
            if action is not None:
                assign_action(arm_obj, action)
            elif arm_obj.animation_data is not None:
                arm_obj.animation_data.action = None
            scene.frame_start, scene.frame_end = int(kept["start"]), int(kept["end"])
            scene.frame_current = int(kept["frame"])
        del arm_obj[RESTORE_KEY]
    if restore and arm_obj.animation_data is not None and arm_obj.animation_data.action is None:
        for pb in arm_obj.pose.bones:  # back to the rest pose the preview left
            pb.location = (0.0, 0.0, 0.0)
            pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)


def keep_preview(arm_obj) -> Optional[bpy.types.Action]:
    """Make the armature's preview an imported Action (saved with the file)."""
    action = preview_action(arm_obj)
    if action is None:
        return None
    del action[PREVIEW_KEY]
    action[ARMATURE_KEY] = arm_obj.name
    action.use_fake_user = True
    if action.name.startswith(PREVIEW_PREFIX):
        action.name = action.name[len(PREVIEW_PREFIX):]
    if RESTORE_KEY in arm_obj:
        del arm_obj[RESTORE_KEY]
    return action


def on_sequence_picked(context) -> None:
    """The sequence list's active row changed: preview it, when previewing on click."""
    props = context.scene.me3_props
    i = props.active_anim_index
    if not get_settings(context).anim_preview or not 0 <= i < len(props.anim_items) or _target_armature(context) is None:
        return
    print(f"[ME3] {preview_sequence(context, props.anim_items[i])}")


def on_action_picked(context) -> None:
    """The Actions list's active row changed: play that Action on the target armature."""
    i = context.scene.me3_props.active_action_index
    arm_obj = _target_armature(context)
    if arm_obj is None or not 0 <= i < len(bpy.data.actions):
        return
    action = bpy.data.actions[i]
    if not action_shown(action, arm_obj):
        return
    stop_preview(context, arm_obj, restore=False)
    assign_action(arm_obj, action)
    fit_scene_range(context.scene, action)
    _play_soon()


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------


class ME3_OT_preview_anim_sequence(bpy.types.Operator):
    bl_idname = "me3.preview_anim_sequence"
    bl_label = "Preview"
    bl_description = (
        "Play the selected sequence on the target armature without importing it: the next preview replaces it, "
        "Stop puts the armature's own Action back"
    )
    bl_options = {"INTERNAL"}

    def execute(self, context):
        return _run_guarded(self, "Previewing", lambda: self._preview(context))

    def _preview(self, context) -> set:
        props = context.scene.me3_props
        i = props.active_anim_index
        if not 0 <= i < len(props.anim_items):
            self.report({"ERROR"}, "Select a sequence in the list")
            return {"CANCELLED"}
        self.report({"INFO"}, preview_sequence(context, props.anim_items[i]))
        return {"FINISHED"}


class ME3_OT_stop_anim_preview(bpy.types.Operator):
    bl_idname = "me3.stop_anim_preview"
    bl_label = "Stop Preview"
    bl_description = "Stop playing, remove the preview and give the armature back its own Action and the scene its frame range"
    bl_options = {"INTERNAL", "UNDO"}

    def execute(self, context):
        arm_obj = _target_armature(context)
        if arm_obj is None:
            return {"CANCELLED"}
        if is_playing(context):
            try:
                bpy.ops.screen.animation_cancel(restore_frame=False)
            except RuntimeError:
                pass
        stop_preview(context, arm_obj)
        return {"FINISHED"}


class ME3_OT_keep_anim_preview(bpy.types.Operator):
    bl_idname = "me3.keep_anim_preview"
    bl_label = "Keep"
    bl_description = "Keep the previewed sequence as an imported Action on the armature (saved with the file)"
    bl_options = {"INTERNAL", "UNDO"}

    def execute(self, context):
        arm_obj = _target_armature(context)
        action = keep_preview(arm_obj) if arm_obj is not None else None
        if action is None:
            self.report({"ERROR"}, "Nothing is being previewed")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Kept {action.name} on {arm_obj.name}")
        return {"FINISHED"}


def draw_transport(layout, context, arm_obj) -> None:
    """Play / pause, back to the start, the current frame, and the preview's Keep and Stop."""
    scene = context.scene
    ad = arm_obj.animation_data
    action = ad.action if ad is not None else None
    row = layout.row(align=True)
    row.operator("screen.frame_jump", text="", icon="REW").end = False
    playing = is_playing(context)
    row.operator("screen.animation_play", text="", icon="PAUSE" if playing else "PLAY")
    row.prop(scene, "frame_current", text="")
    sub = row.row(align=True)
    sub.enabled = False
    sub.label(text=f"/ {scene.frame_end}")
    previewing = action is not None and action.get(PREVIEW_KEY) is not None
    if previewing:
        row.operator("me3.keep_anim_preview", text="Keep", icon="CHECKMARK")
        row.operator("me3.stop_anim_preview", text="", icon="X")
    if action is not None:
        label = action.name[len(PREVIEW_PREFIX):] if previewing else action.name
        layout.label(text=("Previewing " if previewing else "Its Action: ") + label, icon="HIDE_OFF" if previewing else "ACTION")


PREVIEW_CLASSES = (
    ME3_OT_preview_anim_sequence,
    ME3_OT_stop_anim_preview,
    ME3_OT_keep_anim_preview,
)
