"""The sidebar's asset browser: the install's asset index, its category lists, and importing assets.

Scan Game Installation lists the levels at once and starts the asset index (me3_io.asset_index):
from the cache when the install hasn't changed, else read in a background thread while the
sidebar shows its progress. The scene's asset list holds the browsed category only.
"""

from __future__ import annotations

import os
import tempfile
import threading
import time
from typing import Dict, List, Optional, Tuple

import bpy
from bpy.props import EnumProperty
from mathutils import Vector

from ..blender_import.material_builder import MaterialBuilder
from ..blender_import.mesh_builder import EmptyMeshError, MeshBuilder
from ..me3_io import asset_index as ai
from ..me3_io.diagnostics import note_issue
from .operators import (
    _report_result,
    _resolver_key,
    _run_guarded,
    get_game,
    get_me3_root,
    get_resolver,
    import_package_models,
)

# The browser's views: the levels, then the index's categories
LEVELS = "LEVEL"


class _IndexJob:
    """One install's index: being read, or ready."""

    def __init__(self, key: tuple) -> None:
        self.key = key
        self.index: Optional[ai.AssetIndex] = None
        self.state = "idle"  # idle, building, ready, failed, cancelled
        self.done = 0
        self.total = 0
        self.message = ""
        self.started = 0.0
        self.cancel = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self.cache_path = ""


_JOBS: Dict[tuple, _IndexJob] = {}
_TIMER_RUNNING = False


def cache_dir() -> str:
    """The extension's own folder for the index cache, else the temporary folder."""
    root = __package__.rsplit(".", 1)[0]
    try:
        return bpy.utils.extension_path_user(root, path="asset_index", create=True)
    except (ValueError, AttributeError, OSError):
        path = os.path.join(tempfile.gettempdir(), "me3_asset_index")
        os.makedirs(path, exist_ok=True)
        return path


def _context_key(context) -> Optional[tuple]:
    root = get_me3_root(context)
    if not root:
        return None
    return _resolver_key(os.path.normpath(root), get_game(context))


def current_job(context) -> Optional[_IndexJob]:
    key = _context_key(context)
    return _JOBS.get(key) if key is not None else None


def current_index(context) -> Optional[ai.AssetIndex]:
    job = current_job(context)
    return job.index if job is not None and job.state == "ready" else None


def start_index(context, resolver, force: bool = False) -> _IndexJob:
    """Load the install's index from the cache, else read it: in this thread when Blender runs
    without a window (scripts and tests), else in the background."""
    key = _resolver_key(resolver.me3_root, resolver.game.key)
    job = _JOBS.get(key)
    if job is not None and job.state == "building":
        return job
    job = _IndexJob(key)
    _JOBS[key] = job
    job.cache_path = ai.cache_file(cache_dir(), resolver)
    if not force:
        cached = ai.load_cached(job.cache_path, resolver)
        if cached is not None:
            job.index, job.state = cached, "ready"
            job.message = f"{len(cached.entries):,} assets (from the cache)"
            return job
    job.state = "building"
    job.started = time.perf_counter()

    def progress(done: int, total: int) -> None:
        job.done, job.total = done, total

    def run() -> None:
        try:
            index = ai.build_index(resolver, progress=progress, cancel=job.cancel)
            try:
                index.save(job.cache_path)
            except OSError as ex:
                print(f"[ME3] Could not save the asset index to {job.cache_path}: {ex}")
            job.index = index
            job.message = f"{len(index.entries):,} assets in {time.perf_counter() - job.started:.0f} s"
            if index.errors:
                job.message += f", {len(index.errors)} package(s) unreadable"
                for name, err in index.errors[:20]:
                    print(f"[ME3] asset index: {name}: {err}")
            job.state = "ready"
        except ai.IndexCancelled:
            job.state, job.message = "cancelled", "Asset index cancelled"
        except Exception as ex:  # reported in the sidebar
            import traceback

            traceback.print_exc()
            job.state, job.message = "failed", f"Asset index failed: {type(ex).__name__}: {ex}"

    if bpy.app.background:
        run()
        _on_index_finished(job)
        return job
    job.thread = threading.Thread(target=run, name="me3_asset_index", daemon=True)
    job.thread.start()
    _ensure_timer()
    return job


def _ensure_timer() -> None:
    global _TIMER_RUNNING
    if not _TIMER_RUNNING:
        _TIMER_RUNNING = True
        bpy.app.timers.register(_poll_jobs, first_interval=0.5)


def _poll_jobs():
    """Redraw the sidebar while an index is read; fill the browsed list when it is done."""
    global _TIMER_RUNNING
    building = False
    for job in list(_JOBS.values()):
        if job.state == "building":
            building = True
        elif job.thread is not None and not job.thread.is_alive():
            job.thread = None
            _on_index_finished(job)
    _redraw_sidebars()
    if building:
        return 0.5
    _TIMER_RUNNING = False
    return None


def _redraw_sidebars() -> None:
    wm = bpy.context.window_manager if bpy.context else None
    for window in wm.windows if wm else ():
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _on_index_finished(job: _IndexJob) -> None:
    """Fill what waited for the index in each scene browsing this install: the category's list,
    the map's cutscene and conversation packages, and a checklist whose hub levels it now knows."""
    if job.state != "ready":
        return
    from .operators import refresh_sublevel_list  # noqa: F401 (operators is loaded by now)
    from .panels import refresh_map_packages

    for scene in bpy.data.scenes:
        props = getattr(scene, "me3_props", None)
        if props is None:
            continue
        ctx = scene_context(scene)
        if _context_key(ctx) != job.key:
            continue
        if props.browse != LEVELS:
            fill_asset_items(props, job.index)
        try:
            refresh_map_packages(ctx, force=True)
            hubs_unlisted = props.sublevel_parent and not any(s.hub for s in props.sublevel_items) and any(
                (job.index.info(s.name) or ai.PackageInfo()).streams for s in props.sublevel_items
            )
            if hubs_unlisted:
                refresh_sublevel_list(ctx, force=True)
        except Exception as ex:  # a timer has nowhere to report
            print(f"[ME3] after the asset index: {type(ex).__name__}: {ex}")


class _SceneContext:
    """What the sidebar's helpers read of a context (scene, preferences), for one scene."""

    def __init__(self, scene) -> None:
        self.scene = scene
        self.preferences = bpy.context.preferences


def scene_context(scene) -> _SceneContext:
    return _SceneContext(scene)


def cancel_index(context) -> None:
    job = current_job(context)
    if job is not None and job.state == "building":
        job.cancel.set()


def clear_index_jobs() -> None:
    for job in _JOBS.values():
        job.cancel.set()
    _JOBS.clear()


# ---------------------------------------------------------------------------
# The scene's list
# ---------------------------------------------------------------------------

_KIND_ICONS = {
    ai.KIND_STATIC: "MESH_DATA",
    ai.KIND_SKELETAL: "ARMATURE_DATA",
    ai.KIND_ANIMSET: "ACTION",
    ai.KIND_PACKAGE: "OUTLINER_OB_ARMATURE",
}


def kind_icon(kind: str) -> str:
    return _KIND_ICONS.get(kind, "DOT")


def fill_asset_items(props, index: Optional[ai.AssetIndex]) -> None:
    """Put the browsed category's assets in the scene's list (ticks are dropped)."""
    props.asset_items.clear()
    props.active_asset_index = 0
    props.asset_items_category = ""
    if index is None or props.browse == LEVELS:
        return
    items = props.asset_items
    for i, e in enumerate(index.entries):
        if e.category != props.browse:
            continue
        it = items.add()
        it.name = e.display
        it.object_name = e.name
        it.path = e.path
        it.kind = e.kind
        it.group = e.group
        it.package = e.package
        it.copies = e.copies
    props.asset_items_category = props.browse
    if props.asset_group != "ALL" and props.asset_group not in {e.group for e in index.entries if e.category == props.browse}:
        props.asset_group = "ALL"


_GROUP_ITEMS: List[Tuple[str, str, str]] = []


def asset_group_items(self, context):
    """The browsed category's groups (the list is kept: Blender needs its strings to live)."""
    global _GROUP_ITEMS
    index = current_index(context) if context is not None else None
    items = [("ALL", "All Groups", "Show every group of the category")]
    if index is not None and self.browse != LEVELS:
        counts: Dict[str, int] = {}
        for e in index.entries:
            if e.category == self.browse:
                counts[e.group] = counts.get(e.group, 0) + 1
        for g in sorted(counts, key=str.lower):
            items.append((g, f"{g} ({counts[g]})", f"Show only {g}"))
    _GROUP_ITEMS = items
    return _GROUP_ITEMS


def asset_item_shown(item, props) -> bool:
    if props.asset_group != "ALL" and item.group != props.asset_group:
        return False
    text = props.asset_filter.strip().lower()
    return not text or text in item.name.lower() or text in item.path.lower() or text in item.group.lower()


def shown_asset_items(props) -> list:
    return [it for it in props.asset_items if asset_item_shown(it, props)]


def ticked_or_active(props) -> list:
    """The ticked assets the filter shows, else the active one."""
    ticked = [it for it in props.asset_items if it.selected and asset_item_shown(it, props)]
    if ticked:
        return ticked
    i = props.active_asset_index
    if 0 <= i < len(props.asset_items) and asset_item_shown(props.asset_items[i], props):
        return [props.asset_items[i]]
    return []


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------


class ME3_OT_rebuild_asset_index(bpy.types.Operator):
    bl_idname = "me3.rebuild_asset_index"
    bl_label = "Rebuild Asset Index"
    bl_description = (
        "Read every package of the game again to list its assets, ignoring the cached index (after installing "
        "mods or DLC; a changed install is noticed on its own)"
    )

    def execute(self, context):
        root = get_me3_root(context)
        if not root:
            self.report({"ERROR"}, "Scan the game installation first")
            return {"CANCELLED"}
        start_index(context, get_resolver(root, get_game(context)), force=True)
        return {"FINISHED"}


class ME3_OT_cancel_asset_index(bpy.types.Operator):
    bl_idname = "me3.cancel_asset_index"
    bl_label = "Cancel"
    bl_description = "Stop reading the game's packages for the asset index"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        cancel_index(context)
        return {"FINISHED"}


class ME3_OT_select_assets(bpy.types.Operator):
    bl_idname = "me3.select_assets"
    bl_label = "Select Assets"
    bl_description = "Tick or untick the assets the filter shows"
    bl_options = {"INTERNAL", "UNDO"}

    action: EnumProperty(
        items=(
            ("ALL", "All", "Tick every shown asset"),
            ("NONE", "None", "Untick every asset"),
            ("INVERT", "Invert", "Flip the tick of every shown asset"),
        ),
        default="ALL",
    )

    def execute(self, context):
        props = context.scene.me3_props
        for it in props.asset_items:
            if self.action == "NONE":
                it.selected = False
            elif asset_item_shown(it, props):
                it.selected = True if self.action == "ALL" else not it.selected
        return {"FINISHED"}


def _category_label(category: str) -> str:
    return next((c[1] for c in ai.CATEGORIES if c[0] == category), category.title())


def _collection_for(context, category: str) -> bpy.types.Collection:
    """The scene's ME3 <Category> collection, made when missing."""
    name = f"ME3 {_category_label(category)}"
    col = context.scene.collection.children.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        context.scene.collection.children.link(col)
    return col


def _find_export(pkg, path: str):
    exp = pkg.find_export_by_path(path)
    if exp is None and path.lower().startswith(pkg.name.lower() + "."):
        exp = pkg.find_export_by_path(path[len(pkg.name) + 1:])
    return exp


def _roots(objs) -> list:
    return [o for o in objs if o.parent is None]


def _bounds(objs) -> Optional[Tuple[Vector, Vector]]:
    """World-space box around the objects' meshes (their armatures and empties have no extent)."""
    lo = Vector((float("inf"),) * 3)
    hi = Vector((float("-inf"),) * 3)
    found = False
    for o in objs:
        if o.type != "MESH":
            continue
        for corner in o.bound_box:
            w = o.matrix_world @ Vector(corner)
            lo = Vector(map(min, lo, w))
            hi = Vector(map(max, hi, w))
            found = True
    return (lo, hi) if found else None


class _Placer:
    """Puts each imported asset at the 3D cursor, or in a row along +X from it."""

    GAP = 0.5  # metres between assets in a row

    def __init__(self, context, at_cursor: bool, row: bool) -> None:
        self.context = context
        self.origin = context.scene.cursor.location.copy() if at_cursor else Vector((0.0, 0.0, 0.0))
        self.row = row
        self.x = 0.0

    def place(self, new_objects) -> None:
        roots = _roots(new_objects)
        if not roots:
            return
        self.context.view_layer.update()
        box = _bounds(new_objects)
        if self.row and box is not None:
            lo, hi = box
            shift = self.origin + Vector((self.x - lo.x, -(lo.y + hi.y) / 2.0, 0.0))
            self.x += (hi.x - lo.x) + self.GAP
        else:
            shift = self.origin.copy()
        for o in roots:
            o.location += shift


class ME3_OT_import_assets(bpy.types.Operator):
    bl_idname = "me3.import_assets"
    bl_label = "Import Assets"
    bl_description = (
        "Import the ticked assets (or the selected one) into an ME3 <Category> collection, with the options "
        "shown above"
    )
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        return _run_guarded(self, "Importing assets", lambda: self._import(context))

    def _import(self, context) -> set:
        props = context.scene.me3_props
        picked = ticked_or_active(props)
        if not picked:
            self.report({"ERROR"}, "Select an asset in the list, or tick some")
            return {"CANCELLED"}
        if any(it.kind == ai.KIND_ANIMSET for it in picked):
            self.report({"ERROR"}, "AnimSets are imported onto an armature: use Show Sequences")
            return {"CANCELLED"}
        root = get_me3_root(context)
        resolver = get_resolver(root, get_game(context))
        category = props.asset_items_category or props.browse
        col = _collection_for(context, category)
        placer = _Placer(context, props.asset_at_cursor, props.asset_in_row and len(picked) > 1)
        mat_builder = (
            MaterialBuilder(resolver=resolver, max_texture_size=int(props.asset_max_texture_size), import_textures=True)
            if props.asset_materials
            else None
        )
        mesh_builder = MeshBuilder(resolver=resolver, mat_builder=mat_builder)
        built = 0
        issues_all = None
        wm = context.window_manager
        wm.progress_begin(0, len(picked))
        t0 = time.perf_counter()
        try:
            with resolver.collect_issues() as issues, resolver.large_cache():
                issues_all = issues
                for i, it in enumerate(picked):
                    wm.progress_update(i)
                    before = set(bpy.data.objects)
                    try:
                        if it.kind == ai.KIND_PACKAGE:
                            ok = self._import_package(context, resolver, it, col, props)
                        else:
                            ok = self._import_mesh(resolver, mesh_builder, it, col, props)
                    except Exception as ex:
                        note_issue(resolver, "asset", f"{it.package}.{it.path}", ex)
                        ok = False
                    new = [o for o in bpy.data.objects if o not in before]
                    if ok:
                        built += 1
                        placer.place(new)
        finally:
            wm.progress_end()
        if issues_all is not None:
            issues_all.print_report("asset import")
        what = picked[0].name if len(picked) == 1 else f"{built} of {len(picked)} assets"
        _report_result(
            self, f"Imported {what} into {col.name} in {time.perf_counter() - t0:.1f} s", issues_all,
        )
        return {"FINISHED"} if built else {"CANCELLED"}

    @staticmethod
    def _import_mesh(resolver, mesh_builder, it, col, props) -> bool:
        pkg = resolver.get_package(it.package)
        if pkg is None:
            raise FileNotFoundError(f"package {it.package} not found")
        exp = _find_export(pkg, it.path)
        if exp is None:
            raise LookupError(f"{it.path} not found in {pkg.name}")
        if it.kind == ai.KIND_STATIC:
            mesh = mesh_builder.get_or_create_static_mesh(pkg, exp)
            obj = bpy.data.objects.new(it.object_name, mesh)
            obj["me3_package"] = pkg.name
            obj["me3_path"] = it.path
            col.objects.link(obj)
            return True
        try:
            arm_obj, _mesh_obj, _sk = mesh_builder.build_skeletal_mesh(pkg, exp, col)
        except EmptyMeshError:
            return False
        arm_obj["me3_package"] = pkg.name
        arm_obj["me3_path"] = it.path
        if props.asset_sockets:
            try:
                mesh_builder.add_sockets(arm_obj, pkg, exp, col)
            except Exception as ex:
                note_issue(resolver, "sockets", f"{pkg.name}.{exp.object_name}", ex)
        return True

    @staticmethod
    def _import_package(context, resolver, it, col, props) -> bool:
        pkg = resolver.get_package(it.package)
        if pkg is None:
            raise FileNotFoundError(f"package {it.package} not found")
        outer = resolver.issues
        result = import_package_models(
            context, resolver, pkg,
            static=True, skeletal=True, link_attachments=props.asset_link_parts, sockets=props.asset_sockets,
            hide_effect_meshes=props.asset_hide_effects, materials=props.asset_materials,
            max_texture_size=int(props.asset_max_texture_size), parent_collection=col,
        )
        if outer is not None:  # the package's own log, into the import's
            outer.entries.extend(result.issues.entries)
            outer.counts.update(result.issues.counts)
        return result.skeletal + result.static > 0


class ME3_OT_show_asset_sequences(bpy.types.Operator):
    bl_idname = "me3.show_asset_sequences"
    bl_label = "Show Sequences"
    bl_description = (
        "List the selected AnimSet's sequences in the Animations panel below, to tick and import onto an "
        "armature"
    )

    def execute(self, context):
        props = context.scene.me3_props
        picked = ticked_or_active(props)
        it = next((p for p in picked if p.kind == ai.KIND_ANIMSET), None)
        if it is None:
            self.report({"ERROR"}, "Select an AnimSet in the list")
            return {"CANCELLED"}
        props.anim_package = it.package
        props.anim_filter = it.object_name + "."
        result = bpy.ops.me3.list_anim_sequences()
        if "FINISHED" not in result:
            return {"CANCELLED"}
        shown = sum(1 for a in props.anim_items if a.name.lower().startswith(props.anim_filter.lower()))
        self.report({"INFO"}, f"{it.object_name}: {shown} sequences listed in the Animations panel")
        return {"FINISHED"}


ASSET_CLASSES = (
    ME3_OT_rebuild_asset_index,
    ME3_OT_cancel_asset_index,
    ME3_OT_select_assets,
    ME3_OT_import_assets,
    ME3_OT_show_asset_sequences,
)
