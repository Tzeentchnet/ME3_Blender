"""The sidebar's asset browser: the install's asset index, its category lists, and importing assets.

Scan Game Installation lists the levels at once and starts the asset index (me3_io.asset_index):
from the cache when the install hasn't changed, else from the index shipped for an unmodded
Legendary Edition game, else read in a background thread while the sidebar shows its progress.
The scene's asset list holds the browsed category only; Everything lists what the search text finds
in all of them, whole characters first.

A character's armature lists the animation sets made for its skeleton (fill_rig_animations):
those cooked into its own package first, then the index's whose bones it has; an imported
character gets its list at once, and picking a set lists its sequences.

A scan is remembered (scans.json beside the cache): a scene without the lists, a new one or one
in a new session, gets them back when the sidebar is first drawn (restore_scan), from the
cache only, never by reading the packages again.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import bpy
from bpy.props import EnumProperty, StringProperty

from ..blender_import.character_builder import BODY_PROP, build_character
from ..blender_import.level_builder import build_prefab, map_hint_packages
from ..blender_import.material_builder import MaterialBuilder
from ..blender_import.mesh_builder import EmptyMeshError, MeshBuilder
from ..me3_io import asset_index as ai
from ..me3_io.animation import list_anim_sets
from ..me3_io.characters import template_ref
from ..me3_io.diagnostics import note_issue
from ..me3_io.game import pick_install
from .operators import (
    _report_result,
    _resolver_key,
    _run_guarded,
    configured_me3_root,
    fill_level_items,
    get_game,
    get_me3_root,
    get_resolver,
    import_package_models,
    list_anim_sequences_into,
    refresh_sublevel_list,
)
from .placing import Placer, center_prefab
from .settings import get_settings

# The browser's views: the levels, the index's categories, and a search through all of them
LEVELS = "LEVEL"
EVERYTHING = "ALL"
# Everything lists this many of what the search finds: more is a search to refine, not to scroll
MAX_FOUND = 300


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


# (folder set, game picked) -> the key of its job, once it has one
_CONTEXT_KEYS: Dict[Tuple[str, str], tuple] = {}


def _context_key(context) -> Optional[tuple]:
    """The key of the picked game's job. Finding it reads the disk (the install's folders and a
    package of each game), and the sidebar asks several times per redraw, on every mouse move over
    it: once the game has a job, its key is kept."""
    picked = (configured_me3_root(context), get_game(context))
    key = _CONTEXT_KEYS.get(picked)
    if key is not None and key in _JOBS:
        return key
    root = get_me3_root(context)
    if not root:
        return None
    key = _resolver_key(os.path.normpath(root), picked[1])
    if key in _JOBS:
        _CONTEXT_KEYS[picked] = key
    return key


def current_job(context) -> Optional[_IndexJob]:
    key = _context_key(context)
    return _JOBS.get(key) if key is not None else None


def current_index(context) -> Optional[ai.AssetIndex]:
    job = current_job(context)
    return job.index if job is not None and job.state == "ready" else None


def _stored_index(cache_path: str, resolver) -> Tuple[Optional[ai.AssetIndex], str]:
    """The install's index without reading its packages: its cache, else the index shipped for
    its game when the install's packages are those it was built from (then cached). Returns
    (index or None, where it came from)."""
    signature = ai.install_signature(resolver)
    index = ai.load_cached(cache_path, resolver, signature)
    if index is not None:
        return index, "from the cache"
    index = ai.load_shipped(resolver)
    if index is None:
        return None, ""
    index.signature = signature
    try:
        index.save(cache_path)
    except OSError as ex:
        print(f"[ME3] Could not save the asset index to {cache_path}: {ex}")
    return index, "shipped with the add-on"


def start_index(context, resolver, force: bool = False, cache_only: bool = False) -> Optional[_IndexJob]:
    """Load the install's index from the cache or the shipped indexes, else read it: in this
    thread when Blender runs without a window (scripts and tests), else in the background.
    `force` reads it whatever is stored. `cache_only` never reads: it returns the index already
    loaded or stored, else None."""
    _CONTEXT_KEYS.clear()  # a scan: the folder may hold another game by now
    key = _resolver_key(resolver.me3_root, resolver.game.key)
    job = _JOBS.get(key)
    if job is not None and (job.state == "building" or (cache_only and job.state == "ready")):
        return job
    cache_path = ai.cache_file(cache_dir(), resolver)
    stored, source = (None, "") if force else _stored_index(cache_path, resolver)
    if stored is None and cache_only:
        return None
    job = _IndexJob(key)
    _JOBS[key] = job
    job.cache_path = cache_path
    if stored is not None:
        job.index, job.state = stored, "ready"
        job.message = f"{len(stored.entries):,} assets ({source})"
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
    for scene in bpy.data.scenes:
        props = getattr(scene, "me3_props", None)
        if props is not None and _context_key(scene_context(scene)) == job.key:
            _scene_index_ready(scene, job.index)


def _scene_index_ready(scene, index: ai.AssetIndex, keep: bool = False) -> None:
    """Fill what waited for the index in a scene: the browsed category's list, the map's
    cutscene and conversation packages, and a checklist whose hub levels it now knows. `keep`
    leaves lists made with the index as they are (a file saved with them: their ticks)."""
    from .panels import refresh_map_packages

    props = scene.me3_props
    ctx = scene_context(scene)
    if props.browse != LEVELS and not (keep and props.asset_items and not asset_list_stale(props)):
        fill_asset_items(props, index)
    try:
        refresh_map_packages(ctx, force=not keep)
        hubs_unlisted = props.sublevel_parent and not any(s.hub for s in props.sublevel_items) and any(
            (index.info(s.name) or ai.PackageInfo()).streams for s in props.sublevel_items
        )
        if hubs_unlisted:
            refresh_sublevel_list(ctx, force=True)
        arm_obj = bpy.data.objects.get(props.rig_anim_target) if props.rig_anim_target else None
        if arm_obj is not None and arm_obj.type == "ARMATURE" and not keep:
            fill_rig_animations(ctx, arm_obj)  # now with the index's sets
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
    _CONTEXT_KEYS.clear()
    _RESTORE_TRIED.clear()


# ---------------------------------------------------------------------------
# Scans remembered across scenes and sessions
# ---------------------------------------------------------------------------

_SCANS_FILE = "scans.json"
_MAX_SCANS = 8


def scan_records() -> List[dict]:
    """The installs scanned, the latest first: {root, game ('' for Auto), key (_resolver_key)}."""
    try:
        with open(os.path.join(cache_dir(), _SCANS_FILE), "r", encoding="utf-8") as f:
            records = json.load(f).get("scans", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [r for r in records if isinstance(r, dict) and r.get("root") and isinstance(r.get("key"), list)]


def remember_scan(me3_root: str, game: str) -> None:
    """Note that the install of `me3_root` and `game` was scanned, as the latest."""
    key = list(_resolver_key(me3_root, game))
    records = [r for r in scan_records() if r["key"] != key]
    records.insert(0, {"root": os.path.normpath(me3_root), "game": game, "key": key})
    path = os.path.join(cache_dir(), _SCANS_FILE)
    try:
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"scans": records[:_MAX_SCANS]}, f, indent=1)
        os.replace(path + ".tmp", path)
    except OSError as ex:
        print(f"[ME3] Could not note the scan in {path}: {ex}")


def _record_usable(record: dict) -> bool:
    return pick_install(record["root"], record.get("game", "")) is not None


def _scan_to_restore(ctx) -> Optional[Tuple[str, str, Dict[str, str]]]:
    """The remembered scan a scene without lists gets back: the one of the install its settings
    name; with Game on Auto, the folder's latest scan; with no folder set (scene or preference),
    the latest scan of all. Returns (folder, game, the scene settings to set: Game, and Game
    Directory when none is set), or None."""
    records = [r for r in scan_records() if _record_usable(r)]
    if not records:
        return None
    key = list(_context_key(ctx) or ())
    if any(r["key"] == key for r in records):
        return get_me3_root(ctx), get_game(ctx), {}
    if ctx.scene.me3_props.game != "AUTO":
        return None
    configured = configured_me3_root(ctx)
    if configured:
        norm = os.path.normcase(os.path.normpath(configured))
        record = next((r for r in records if os.path.normcase(r["root"]) == norm), None)
        if record is None:
            return None
        return configured, record["game"], {"game": record["game"] or "AUTO"}
    record = records[0]
    return record["root"], record["game"], {"me3_root": record["root"], "game": record["game"] or "AUTO"}


def restore_scan(scene) -> str:
    """Give a scene the scan it lacks: the level list and the asset index of the install it
    names, or of the last one scanned (see _scan_to_restore), when the index is stored; a
    scene whose lists were saved with it gets its index back. Nothing is read but the cache.
    Returns what was restored ('' for nothing)."""
    props = getattr(scene, "me3_props", None)
    if props is None:
        return ""
    ctx = scene_context(scene)
    listed = len(props.level_items) > 0
    if listed:
        if current_job(ctx) is not None:
            return ""
        root, game, settings = get_me3_root(ctx), get_game(ctx), {}
    else:
        found = _scan_to_restore(ctx)
        if found is None:
            return ""
        root, game, settings = found
    if not root or pick_install(root, game) is None:
        return ""
    res = get_resolver(root, game)
    job = start_index(ctx, res, cache_only=True)
    if job is None:
        return ""
    if not listed:
        for name, value in settings.items():  # their update empties the lists, filled below
            setattr(props, name, value)
    return _fill_scene(scene, ctx, res, job, listed)


def _fill_scene(scene, ctx, res, job: _IndexJob, listed: bool) -> str:
    """The levels (unless `listed`) and what waits for the index of a stored scan, in a scene."""
    props = scene.me3_props
    if not listed:
        fill_level_items(props, res)
        if props.active_level_index != 0:
            props.active_level_index = 0
        refresh_sublevel_list(ctx)
    if job.state == "ready":
        _scene_index_ready(scene, job.index, keep=listed)
    # else being read: _on_index_finished fills the scene when it is done
    what = f"{res.game.title}: {job.message or 'asset index being read'}" + (
        "" if listed else f", {len(props.level_items)} levels"
    )
    print(f"[ME3] Scene {scene.name}: restored the scan of {what}")
    return what


def open_picked_game(scene) -> str:
    """List the game the scene's folder and Game now name, when that takes no reading: it was
    scanned before, or its index comes with the add-on. Returns what was listed ('' for nothing:
    Scan reads it)."""
    done = restore_scan(scene)
    props = getattr(scene, "me3_props", None)
    if done or props is None or len(props.level_items):
        return done
    ctx = scene_context(scene)
    root, game = get_me3_root(ctx), get_game(ctx)
    if not root or pick_install(root, game) is None:
        return ""
    res = get_resolver(root, game)
    job = start_index(ctx, res, cache_only=True)
    if job is None:
        return ""
    remember_scan(os.path.normpath(root), game)
    return _fill_scene(scene, ctx, res, job, listed=False)


# Scenes the sidebar has asked to restore this session (pointer, name)
_RESTORE_TRIED: set = set()


def request_restore(scene) -> None:
    """From the sidebar's draw, which can't change the scene: restore its scan on a timer,
    once per scene and session."""
    tag = (scene.as_pointer(), scene.name)
    if tag in _RESTORE_TRIED:
        return
    _RESTORE_TRIED.add(tag)
    _run_soon(scene, restore_scan, "restore the scan")


def request_picked_game(scene) -> None:
    """After the folder or the game changed: list it when that takes no reading."""
    _run_soon(scene, open_picked_game, "list the picked game")


def request_asset_list(scene) -> None:
    """From the sidebar's draw: list the assets again, for another text or category."""
    def fill(target) -> bool:
        if not asset_list_stale(target.me3_props):
            return False
        fill_asset_items(target.me3_props, current_index(scene_context(target)))
        return True

    _run_soon(scene, fill, "list the assets")


def _run_soon(scene, action, what: str) -> None:
    """Run `action` on the scene from a timer (a draw and a property's update can't do everything),
    then redraw the sidebars if it did something."""
    pointer, name = scene.as_pointer(), scene.name

    def run():
        target = next((s for s in bpy.data.scenes if s.as_pointer() == pointer), None)
        if target is not None:
            try:
                if action(target):
                    _redraw_sidebars()
            except Exception as ex:  # a timer has nowhere to report
                import traceback

                traceback.print_exc()
                print(f"[ME3] Could not {what} in scene {name}: {type(ex).__name__}: {ex}")
        return None

    bpy.app.timers.register(run, first_interval=0.0)


@bpy.app.handlers.persistent
def on_file_loaded(_filepath="") -> None:
    """A loaded file's scenes are new: let the sidebar restore them, and follow its selection."""
    _RESTORE_TRIED.clear()
    _RIG_LISTS.clear()
    subscribe_selection()


# ---------------------------------------------------------------------------
# The scene's list
# ---------------------------------------------------------------------------

_KIND_ICONS = {
    ai.KIND_STATIC: "MESH_DATA",
    ai.KIND_SKELETAL: "ARMATURE_DATA",
    ai.KIND_ANIMSET: "ACTION",
    ai.KIND_PACKAGE: "OUTLINER_OB_ARMATURE",
    ai.KIND_PAWN: "OUTLINER_OB_ARMATURE",
    ai.KIND_PREFAB: "OUTLINER_COLLECTION",
}


def kind_icon(kind: str) -> str:
    return _KIND_ICONS.get(kind, "DOT")


def _list_key(props) -> str:
    """What the asset list is filled for: the category, or the text searched for in all."""
    if props.browse != EVERYTHING:
        return props.browse
    return f"{EVERYTHING} {' '.join(ai.search_words(props.asset_filter))}"


def asset_list_stale(props) -> bool:
    return props.asset_items_category != _list_key(props)


_FILLS = 0  # how often a list was filled: shown_assets' answers are for one filling


def fill_asset_items(props, index: Optional[ai.AssetIndex]) -> None:
    """Put the browsed category's assets in the scene's list, ticks dropped; for Everything, those
    the text finds (the first MAX_FOUND), below the ones ticked in an earlier search."""
    global _FILLS
    _FILLS += 1
    everything = props.browse == EVERYTHING
    kept = {(it.kind, it.path) for it in props.asset_items if it.selected} \
        if everything and props.asset_items_category.startswith(EVERYTHING) else set()
    props.asset_items.clear()
    props.active_asset_index = 0
    props.asset_items_category = ""
    if index is None or props.browse == LEVELS:
        return
    if everything:
        entries = [e for e in index.entries if (e.kind, e.path) in kept] if kept else []
        entries += [e for e in index.search(props.asset_filter)[:MAX_FOUND] if (e.kind, e.path) not in kept]
    else:
        entries = [e for e in index.entries if e.category == props.browse]
    items = props.asset_items
    for i, e in enumerate(entries):
        it = items.add()
        it.name = e.display
        it.object_name = e.name
        it.path = e.path
        it.kind = e.kind
        it.category = e.category
        it.group = e.group
        it.package = e.package
        it.copies = e.copies
        it.search = e.search_text
        it.selected = i < len(kept)
    props.asset_items_category = _list_key(props)
    if props.asset_group != "ALL" and props.asset_group not in {e.group for e in entries}:
        props.asset_group = "ALL"


_GROUP_ITEMS: List[Tuple[str, str, str]] = []
_GROUP_FOR: Tuple = (None, None)  # (index, category) _GROUP_ITEMS was counted for


def asset_group_items(self, context):
    """The browsed category's groups (the list is kept: Blender needs its strings to live).

    Blender calls this on every read of asset_group, so the counts are kept until the index or the
    category changes: counting walks the whole index (11,000 entries in the third game).
    """
    global _GROUP_ITEMS, _GROUP_FOR
    index = current_index(context) if context is not None else None
    category = None if index is None or self.browse in (LEVELS, EVERYTHING) else self.browse
    if _GROUP_ITEMS and _GROUP_FOR[0] is index and _GROUP_FOR[1] == category:
        return _GROUP_ITEMS
    items = [("ALL", "All Groups", "Show every group of the category")]
    if category is not None:
        counts: Dict[str, int] = {}
        for e in index.entries:
            if e.category == category:
                counts[e.group] = counts.get(e.group, 0) + 1
        for g in sorted(counts, key=str.lower):
            items.append((g, f"{g} ({counts[g]})", f"Show only {g}"))
    _GROUP_ITEMS = items
    _GROUP_FOR = (index, category)
    return _GROUP_ITEMS


def asset_filter(props):
    """A test of whether the list shows an item, reading the group and filter text once: an item
    shows when each word of the text is in its name, path or group.

    Read them once per pass, not per item: a category can list 7,000 assets, redrawn on every
    mouse move over the sidebar.
    """
    if props.browse == EVERYTHING:  # the list is what the text found
        return lambda item: True
    group = props.asset_group
    words = ai.search_words(props.asset_filter)

    def shown(item) -> bool:
        if group != "ALL" and item.group != group:
            return False
        if not words:
            return True
        text = item.search or f"{item.name}\n{item.path}\n{item.group}".lower()  # (listed by an older version)
        return all(w in text for w in words)

    return shown


_SHOWN: Tuple[Optional[tuple], List[bool]] = (None, [])  # shown_assets' last answer and what it was for


def shown_assets(props) -> List[bool]:
    """Whether the list shows each asset, by its row. Kept until the list or what filters it
    changes: a category can list 7,000 assets, and the sidebar asks on every redraw."""
    global _SHOWN
    items = props.asset_items
    n = len(items)
    key = (
        _FILLS, props.game, props.asset_items_category, n, items[0].path if n else "", items[n - 1].path if n else "",
        props.browse, props.asset_group, ai.search_words(props.asset_filter),
    )
    if _SHOWN[0] != key:
        shown = asset_filter(props)
        _SHOWN = (key, [shown(it) for it in items])
    return _SHOWN[1]


def shown_asset_items(props) -> list:
    return [it for it, shown in zip(props.asset_items, shown_assets(props)) if shown]


def found_elsewhere(props, index: Optional[ai.AssetIndex], text: str, shown: int) -> int:
    """How many assets the text finds in the whole index besides the `shown` ones: a search in one
    category or group says so instead of coming up empty."""
    if index is None or props.browse == EVERYTHING or not ai.search_words(text):
        return 0
    return max(0, len(index.search(text)) - shown)


def ticked_or_active(props) -> list:
    """The ticked assets the filter shows, else the active one."""
    shown = asset_filter(props)
    ticked = [it for it in props.asset_items if it.selected and shown(it)]
    if ticked:
        return ticked
    i = props.active_asset_index
    if 0 <= i < len(props.asset_items) and shown(props.asset_items[i]):
        return [props.asset_items[i]]
    return []


# ---------------------------------------------------------------------------
# A character's animations
# ---------------------------------------------------------------------------


def target_armature(context):
    """The active armature, or the armature the active mesh is bound to, or None."""
    obj = context.active_object
    if obj is not None and obj.type == "MESH":
        obj = obj.find_armature()
    return obj if obj is not None and obj.type == "ARMATURE" else None


def _race_code(arm_obj) -> str:
    """The character code its meshes are named by (HMF_ARM_CTHa_MDL: hmf), or ''."""
    for name in (arm_obj.get(BODY_PROP, ""), arm_obj.get("me3_path", ""), arm_obj.name):
        token = str(name).rsplit(".", 1)[-1].split("_", 1)[0].lower()
        if token in ai.RACES:
            return token
    return ""


def _own_sets(context, package: str) -> list:
    """The animation sets of a package of the scanned install (its own data only: an import
    would make the resolver search the install), or []."""
    if not package or not get_me3_root(context):
        return []
    try:
        pkg = get_resolver(get_me3_root(context), get_game(context)).get_package(package)
        return [a for a in list_anim_sets(pkg) if a.sequences] if pkg is not None else []
    except Exception as ex:
        print(f"[ME3] animations of {package}: {type(ex).__name__}: {ex}")
        return []


# The sets a race's characters play besides their own code's: the third game animates asari and
# quarians with the human female sets (it has no ASA_* character set), turians, salarians, drell
# and batarians with the human male ones. Then the rest of the humanoid sets, then all others
_KIN_CODES: Dict[str, Tuple[str, ...]] = {
    "asa": ("hmf", "hmm"), "qrn": ("hmf", "hmm"), "tuf": ("hmf", "hmm"), "hmf": ("hmm",),
    "hmm": ("hmf",), "tur": ("hmm", "hmf"), "sal": ("hmm", "hmf"), "drl": ("hmm", "hmf"),
    "bat": ("hmm", "hmf"), "vor": ("hmm", "hmf"), "kro": ("hmm", "hmf"), "hmc": ("hmm", "hmf"),
}


@dataclass
class _RigList:
    """What fill_rig_animations lists for one armature, kept to list it again at once."""

    rows: list  # (name, package, group, sequences, fit, own)
    own_pkg: str
    own_uids: set
    n_own: int
    n_index: int


# Armature lists by (armature, its package, its bone count, the index they were made with)
_RIG_LISTS: Dict[tuple, _RigList] = {}
_MAX_RIG_LISTS = 64


def _rig_list(context, arm_obj, bones: set, own_pkg: str) -> _RigList:
    rows = []
    own: Dict[str, int] = {}  # set name -> its sequences in the own package
    own_uids = set()
    for a in _own_sets(context, own_pkg):
        fit = ai.set_fit(a.track_bones, bones)
        if fit <= 0:
            continue
        rows.append((a.name, own_pkg, "Own package", len(a.sequences), fit, True))
        own[a.name.lower()] = max(own.get(a.name.lower(), 0), len(a.sequences))
        own_uids.add(a.uindex)
    index = current_index(context)
    n_index = 0
    if index is not None:
        code = _race_code(arm_obj)
        # A copy elsewhere is listed only when it has more of the set's sequences than its own
        found = [
            (e, fit) for e, fit in ai.animsets_for_rig(index, bones)
            if e.sequences > own.get(e.name.lower(), 0)
        ]
        order = (code, *_KIN_CODES.get(code, ("hmm", "hmf"))) if code else ("hmm", "hmf")

        def rank(e) -> int:
            prefix = e.name.lower().split("_", 1)[0]
            return order.index(prefix) if prefix in order else len(order)

        found.sort(key=lambda ef: (rank(ef[0]), ef[0].group.lower(), ef[0].name.lower()))
        rows.extend((e.name, e.package, e.group, e.sequences, fit, False) for e, fit in found)
        n_index = len(found)
    return _RigList(rows, own_pkg, own_uids, len(own_uids), n_index)


def fill_rig_animations(context, arm_obj, force: bool = False) -> Tuple[int, int]:
    """List the animation sets made for the armature's skeleton (asset_index.set_fit): those
    cooked into its own package (its me3_package: a character's, or the level it stands in),
    then the index's, its own character code's first; and the sequences of its own package's
    sets, to tick at once. An armature listed before is listed again from what was kept, unless
    `force`. Returns (own, from the index)."""
    props = context.scene.me3_props
    bones = set(arm_obj.data.bones.keys())
    own_pkg = str(arm_obj.get("me3_package", ""))
    key = (arm_obj.name, own_pkg, len(bones), id(current_index(context)))
    listed = None if force else _RIG_LISTS.get(key)
    if listed is None:
        listed = _rig_list(context, arm_obj, bones, own_pkg)
        _RIG_LISTS.pop(key, None)
        _RIG_LISTS[key] = listed
        while len(_RIG_LISTS) > _MAX_RIG_LISTS:
            _RIG_LISTS.pop(next(iter(_RIG_LISTS)))
    props.rig_anim_items.clear()
    props.active_rig_anim_index = -1
    props.rig_anim_target = arm_obj.name
    props.anim_items.clear()  # another armature's
    props.anim_package_name = ""
    for name, package, group, n_seq, fit, own in listed.rows:
        it = props.rig_anim_items.add()
        it.name, it.package, it.group, it.sequences, it.fit, it.own = name, package, group, n_seq, fit, own
    if listed.n_own:
        props.anim_package = listed.own_pkg
        level, msg = list_anim_sequences_into(context, listed.own_pkg, only_sets=listed.own_uids)
        if level == "INFO":
            props.anim_filter = ""
        else:
            print(f"[ME3] {msg}")
    return listed.n_own, listed.n_index


def follow_selection(context) -> bool:
    """List the animations of the selected armature (or the armature of the selected mesh) when
    the Animations panel lists another's. Returns whether it listed them."""
    props = getattr(context.scene, "me3_props", None) if context.scene is not None else None
    arm_obj = target_armature(context) if props is not None else None
    if arm_obj is None or props.rig_anim_target == arm_obj.name:
        return False
    fill_rig_animations(context, arm_obj)
    return True


# The message-bus owner of the active-object subscription
_SELECTION_OWNER = object()


def _on_active_object() -> None:
    try:
        if follow_selection(bpy.context):
            _redraw_sidebars()
    except Exception as ex:  # a message-bus callback has nowhere to report
        import traceback

        traceback.print_exc()
        print(f"[ME3] animations of the selected armature: {type(ex).__name__}: {ex}")


def subscribe_selection() -> None:
    """Follow the active object (the message bus forgets its subscribers when a file loads:
    on_file_loaded subscribes again)."""
    bpy.msgbus.clear_by_owner(_SELECTION_OWNER)
    bpy.msgbus.subscribe_rna(
        key=(bpy.types.LayerObjects, "active"), owner=_SELECTION_OWNER, args=(), notify=_on_active_object,
    )


def unsubscribe_selection() -> None:
    bpy.msgbus.clear_by_owner(_SELECTION_OWNER)
    _RIG_LISTS.clear()


def rig_anim_picked(context) -> None:
    """List the picked set's sequences in the Animations panel (its package's, filtered to it)."""
    props = context.scene.me3_props
    i = props.active_rig_anim_index
    if not 0 <= i < len(props.rig_anim_items):
        return
    item = props.rig_anim_items[i]
    if props.anim_package_name.lower() != item.package.lower() or not props.anim_items:
        props.anim_package = item.package
        level, msg = list_anim_sequences_into(context, item.package)
        if level != "INFO":
            print(f"[ME3] {msg}")
            return
    props.anim_filter = item.name + "."


def character_armature(context, arms: list, package: str):
    """Of a character's new armatures, the one its package's animation sets are made for (the
    Atlas mech, not its pilot): the most of their sequences, then the most bones."""
    if len(arms) <= 1:
        return arms[0] if arms else None
    sets = _own_sets(context, package)

    def score(arm):
        bones = set(arm.data.bones.keys())
        return sum(len(a.sequences) for a in sets if ai.set_fit(a.track_bones, bones) > 0), len(bones)

    return max(arms, key=score)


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
        shown = asset_filter(props)
        for it in props.asset_items:
            if self.action == "NONE":
                it.selected = False
            elif shown(it):
                it.selected = True if self.action == "ALL" else not it.selected
        return {"FINISHED"}


class ME3_OT_search_everything(bpy.types.Operator):
    bl_idname = "me3.search_everything"
    bl_label = "Search Everything"
    bl_description = "Search every category of the game's assets for this text"
    bl_options = {"INTERNAL", "UNDO"}

    text: StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        props = context.scene.me3_props
        props.asset_filter = self.text
        props.browse = EVERYTHING
        if asset_list_stale(props):
            fill_asset_items(props, current_index(context))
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


class ME3_OT_import_assets(bpy.types.Operator):
    bl_idname = "me3.import_assets"
    bl_label = "Import Assets"
    bl_description = (
        "Import the ticked assets (or the selected one) into an ME3 <Category> collection. The add-on "
        "preferences say how they are built and placed"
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
        settings = get_settings(context)
        resolver = get_resolver(get_me3_root(context), get_game(context))
        placer = Placer(context, settings.asset_at_cursor, settings.asset_in_row and len(picked) > 1)
        mat_builder = (
            MaterialBuilder(resolver=resolver, max_texture_size=int(settings.asset_max_texture_size), import_textures=True)
            if props.asset_materials
            else None
        )
        mesh_builder = MeshBuilder(resolver=resolver, mat_builder=mat_builder)
        index = current_index(context)
        built = 0
        issues_all = None
        new_armatures = []
        cols: list = []
        done_paths: set = set()  # the meshes built: a part another one's outfit brought is not built again
        wm = context.window_manager
        wm.progress_begin(0, len(picked))
        t0 = time.perf_counter()
        try:
            with resolver.collect_issues() as issues, resolver.large_cache():
                issues_all = issues
                for i, it in enumerate(picked):
                    wm.progress_update(i)
                    before = set(bpy.data.objects)
                    col = _collection_for(context, it.category or props.browse)
                    if col not in cols:
                        cols.append(col)
                    try:
                        if it.kind == ai.KIND_PAWN:
                            ok = self._import_character(resolver, mesh_builder, index, it, col, settings)
                        elif it.kind == ai.KIND_PACKAGE:
                            ok = self._import_package(context, resolver, it, col, settings, props.asset_materials)
                        elif it.kind == ai.KIND_PREFAB:
                            ok = self._import_prefab(
                                context, resolver, mesh_builder, mat_builder, it, col, settings.asset_prefab_centered
                            )
                        else:
                            parts = self._outfit(index, it, settings)
                            if all(p[1].lower() in done_paths for p in parts):
                                continue
                            ok = self._import_outfit(resolver, mesh_builder, parts, col, settings, done_paths)
                    except Exception as ex:
                        note_issue(resolver, "asset", f"{it.package}.{it.path}", ex)
                        ok = False
                    new = [o for o in bpy.data.objects if o not in before]
                    if ok:
                        built += 1
                        placer.place(new)
                        arms = [o for o in new if o.type == "ARMATURE"]
                        for arm in arms:
                            if "me3_package" not in arm:
                                arm["me3_package"] = it.package
                        main = character_armature(context, arms, it.package)
                        if main is not None:
                            new_armatures.append(main)
        finally:
            wm.progress_end()
        if issues_all is not None:
            issues_all.print_report("asset import")
        what = picked[0].name if len(picked) == 1 else f"{built} of {len(picked)} assets"
        into = ", ".join(c.name for c in cols)
        msg = f"Imported {what} into {into} in {time.perf_counter() - t0:.1f} s"
        if new_armatures:
            msg += self._animations(context, new_armatures[-1])
        _report_result(self, msg, issues_all)
        return {"FINISHED"} if built else {"CANCELLED"}

    @staticmethod
    def _animations(context, arm_obj) -> str:
        """Make the (last) character's armature the active object, the target of the Animations
        panel, and list the animation sets made for it there."""
        for o in context.view_layer.objects.selected:
            o.select_set(False)
        try:
            arm_obj.select_set(True)
            context.view_layer.objects.active = arm_obj
        except RuntimeError:  # not in the view layer (an excluded collection)
            return ""
        try:
            own, other = fill_rig_animations(context, arm_obj)
        except Exception as ex:
            print(f"[ME3] animations for {arm_obj.name}: {type(ex).__name__}: {ex}")
            return ""
        n = own + other
        if not n:
            return ""
        return f"; {n} animation sets fit {arm_obj.name} ({own} its own): see Animations"

    @staticmethod
    def _outfit(index, it, settings) -> list:
        """The meshes to build for a picked mesh, as (package, path, kind, name): a character part
        with what the game puts together with it (asset_index.outfit_for), its body first; else
        the mesh alone."""
        alone = [(it.package, it.path, it.kind, it.object_name)]
        if index is None or it.kind != ai.KIND_SKELETAL or it.category != "PART" or not settings.asset_outfit:
            return alone
        parts = index.outfit_for(it.path)
        return [(e.package, e.path, e.kind, e.name) for e in parts] or alone

    @staticmethod
    def _import_character(resolver, mesh_builder, index, it, col, settings) -> bool:
        """Build a whole character from the template the game spawns it from, in a collection of
        its own (character_builder.build_character)."""
        pkg = resolver.get_package(it.package)
        if pkg is None:
            raise FileNotFoundError(f"package {it.package} not found")
        template = template_ref(pkg, it.path)
        if template is None:
            raise LookupError(f"{it.path} not found in {pkg.name}")
        # Its materials' masters may be cooked only into other packages of the map
        with resolver.hint_scope(map_hint_packages(pkg, resolver), tables_only=True):
            arm_obj = build_character(
                pkg, template, resolver, mesh_builder, col, it.name, sockets=settings.asset_sockets,
                split_parts=settings.asset_split_parts, find_mesh=index.find_mesh if index is not None else None,
            )
        if arm_obj is None:
            raise LookupError(f"{it.name}: its template names no body mesh")
        return True

    @classmethod
    def _import_outfit(cls, resolver, mesh_builder, parts, col, settings, done_paths: set) -> bool:
        """Build the first part, then the others bound to its armature."""
        arm_obj = None
        built = False
        for package, path, kind, name in parts:
            if path.lower() in done_paths:
                continue
            done_paths.add(path.lower())
            try:
                made = cls._import_mesh(resolver, mesh_builder, package, path, kind, name, col, settings, arm_obj)
            except Exception as ex:
                if arm_obj is None:
                    raise  # the body: the outfit fails with it
                note_issue(resolver, "asset", f"{package}.{path}", ex)
                continue
            if made is not None:
                built = True
                if arm_obj is None and made is not True:
                    arm_obj = made
        return built

    @classmethod
    def _import_mesh(cls, resolver, mesh_builder, package, path, kind, name, col, settings, target_armature=None):
        """Build one mesh. Returns its armature (a skeletal mesh), True (a static mesh) or None
        (a skeletal mesh without vertices)."""
        pkg = resolver.get_package(package)
        if pkg is None:
            raise FileNotFoundError(f"package {package} not found")
        exp = _find_export(pkg, path)
        if exp is None:
            raise LookupError(f"{path} not found in {pkg.name}")
        # Its materials' masters may be cooked only into other packages of the map
        with resolver.hint_scope(map_hint_packages(pkg, resolver), tables_only=True):
            return cls._build_mesh(resolver, mesh_builder, pkg, exp, path, kind, name, col, settings, target_armature)

    @staticmethod
    def _build_mesh(resolver, mesh_builder, pkg, exp, path, kind, name, col, settings, target_armature):
        if kind == ai.KIND_STATIC:
            mesh = mesh_builder.get_or_create_static_mesh(pkg, exp)
            obj = bpy.data.objects.new(name, mesh)
            obj["me3_package"] = pkg.name
            obj["me3_path"] = path
            col.objects.link(obj)
            return True
        try:
            arm_obj, _mesh_obj, _sk = mesh_builder.build_skeletal_mesh(
                pkg, exp, col, target_armature=target_armature, split_parts=settings.asset_split_parts
            )
        except EmptyMeshError:
            return None
        if target_armature is None:
            arm_obj["me3_package"] = pkg.name
            arm_obj["me3_path"] = path
        if settings.asset_sockets:
            try:
                mesh_builder.add_sockets(arm_obj, pkg, exp, col)
            except Exception as ex:
                note_issue(resolver, "sockets", f"{pkg.name}.{exp.object_name}", ex)
        return arm_obj

    @staticmethod
    def _import_prefab(context, resolver, mesh_builder, mat_builder, it, col, centered: bool = False) -> bool:
        """Build a prefab's actors under an empty at its origin (level_builder.build_prefab). With
        `centered`, the empty is moved so the visible meshes' box is centred on the origin in X and
        Y and stands on it in Z: a prefab's saved actors often keep their place in the level it
        was made from, far from its origin."""
        pkg = resolver.get_package(it.package)
        if pkg is None:
            raise FileNotFoundError(f"package {it.package} not found")
        exp = _find_export(pkg, it.path)
        if exp is None:
            raise LookupError(f"{it.path} not found in {pkg.name}")
        with resolver.hint_scope(map_hint_packages(pkg, resolver), tables_only=True):
            root, stats = build_prefab(pkg, exp, resolver, mesh_builder, mat_builder, col)
        if root is None:
            raise LookupError(f"{it.path}: no mesh or light to build")
        if centered:
            center_prefab(context, root)
        print(f"[ME3] Prefab {it.path}: {stats.static_instances} static, {stats.skeletal_instances} skeletal, "
              f"{stats.lights} lights")
        return True

    @staticmethod
    def _import_package(context, resolver, it, col, settings, materials: bool) -> bool:
        pkg = resolver.get_package(it.package)
        if pkg is None:
            raise FileNotFoundError(f"package {it.package} not found")
        outer = resolver.issues
        result = import_package_models(
            context, resolver, pkg,
            static=True, skeletal=True, link_attachments=True, sockets=settings.asset_sockets,
            hide_effect_meshes=True, split_parts=settings.asset_split_parts, materials=materials,
            max_texture_size=int(settings.asset_max_texture_size), parent_collection=col,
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


class ME3_OT_find_rig_animations(bpy.types.Operator):
    bl_idname = "me3.find_rig_animations"
    bl_label = "Find Animations"
    bl_description = (
        "List the animation sets made for the selected armature's skeleton: those cooked into its own package "
        "(a character's, or the level it stands in), then the scanned install's"
    )

    def execute(self, context):
        arm_obj = target_armature(context)
        if arm_obj is None:
            self.report({"ERROR"}, "Select a character's armature, or a mesh bound to one")
            return {"CANCELLED"}
        own, other = fill_rig_animations(context, arm_obj, force=True)
        if current_index(context) is None:
            self.report({"WARNING"}, f"{own} animation sets of its own package fit {arm_obj.name}; scan the game "
                        "installation to find the rest")
        else:
            self.report({"INFO"}, f"{own + other} animation sets fit {arm_obj.name} ({own} of its own package)")
        return {"FINISHED"}


ASSET_CLASSES = (
    ME3_OT_rebuild_asset_index,
    ME3_OT_cancel_asset_index,
    ME3_OT_select_assets,
    ME3_OT_search_everything,
    ME3_OT_import_assets,
    ME3_OT_show_asset_sequences,
    ME3_OT_find_rig_animations,
)
