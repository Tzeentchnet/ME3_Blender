"""Blender 5.2 operators for importing Mass Effect Levels, Models, Animations and Cutscenes."""

from __future__ import annotations

import math
import os
import traceback
from typing import Optional

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

from ..blender_import.anim_builder import (
    ARMATURE_KEY,
    assign_action,
    build_action_on_armature,
    imported_action,
    is_additive,
    on_nla,
    push_action_to_nla,
    replace_action,
)
from ..blender_import.cutscene_builder import (
    ActorFinder,
    build_cutscene_actors,
    build_cutscene_cameras,
    build_cutscene_effects,
    build_cutscene_keyed,
    build_cutscene_lights,
    save_player_faces,
)
from ..blender_import.conversation_builder import (
    ConversationLineOptions,
    import_conversation_line,
    import_conversation_path,
)
from ..blender_import.character_builder import build_character, character_parts
from ..blender_import.gesture_builder import build_cutscene_gestures
from ..blender_import.level_builder import (
    LevelImportOptions,
    exclude_from_view_layer,
    import_level_package,
    map_hint_packages,
)
from ..blender_import.material_builder import MaterialBuilder
from ..blender_import.mesh_builder import EmptyMeshError, MeshBuilder
from ..me3_io.animation import anim_set_keys, list_anim_sets, load_anim_set
from ..me3_io.characters import character_label, is_character_package, template_exports
from ..me3_io.conversation import find_conversation, list_start_conversations, parse_conversation
from ..me3_io.asset_resolver import AssetResolver
from ..me3_io import oodle
from ..me3_io.diagnostics import IssueLog, note_issue
from ..me3_io.game import (
    UnsupportedGameError,
    find_installs,
    install_containing,
    pick_install,
    profile_for_versions,
    read_header_versions,
)
from ..me3_io.level import expand_streaming_levels, parse_streaming_levels
from ..me3_io.level_names import level_name
from ..me3_io.matinee import find_cutscene, list_cutscenes, parse_cutscene
from ..me3_io.skeletal_mesh import resolve_skeletal_mesh_parents

from .placing import Placer
from .settings import (
    AMBIENT_POSES_DESC,
    BAKED_LIGHTING_DESC,
    CINEMATIC_STAGES_DESC,
    CINEMATIC_STAGES_ITEMS,
    DECALS_DESC,
    FOLIAGE_DESC,
    HIDE_LIGHTS_DESC,
    HIDE_VOLUMETRICS_DESC,
    IGNORE_CHARACTERS_DESC,
    INCLUDE_HIDDEN_DESC,
    MESH_NAMES_DESC,
    PUSH_TO_NLA_DESC,
    SPLIT_PARTS_DESC,
    TERRAIN_DESC,
    TERRAIN_FULL_DESC,
    TEX_SIZE_ITEMS,
    get_settings,
)


_RESOLVER_CACHE: dict[tuple[str, str], AssetResolver] = {}

# Which game of a Legendary Edition folder to use; a folder with one game needs no choice
GAME_ITEMS = (
    ("AUTO", "Auto", "The game in the folder. A Legendary Edition folder holds three: Mass Effect 3 is used"),
    ("ME1", "Mass Effect 1", "Mass Effect 1 from a Legendary Edition folder"),
    ("ME2", "Mass Effect 2", "Mass Effect 2 from a Legendary Edition folder"),
    ("ME3", "Mass Effect 3", "Mass Effect 3: the 2012 release, or the one in a Legendary Edition folder"),
)

# Level list kinds that are a whole map with streaming sub-levels: BioP_* packages, and the
# first game's BIOA_<map>00
PERSISTENT_KINDS = ("BioP", "Map")


_COMMON_INSTALL_DIRS = (
    r"C:\Program Files (x86)\Steam\steamapps\common\Mass Effect 3",
    r"C:\Program Files\Steam\steamapps\common\Mass Effect 3",
    r"C:\Program Files (x86)\Origin Games\Mass Effect 3",
    r"C:\Program Files\Origin Games\Mass Effect 3",
    r"C:\Program Files\EA Games\Mass Effect 3",
    r"C:\Program Files (x86)\EA Games\Mass Effect 3",
    r"C:\Program Files (x86)\Steam\steamapps\common\Mass Effect Legendary Edition",
    r"C:\Program Files\Steam\steamapps\common\Mass Effect Legendary Edition",
    r"C:\Program Files\EA Games\Mass Effect Legendary Edition",
    r"C:\Program Files (x86)\EA Games\Mass Effect Legendary Edition",
    r"C:\Program Files (x86)\Origin Games\Mass Effect Legendary Edition",
)


def _looks_like_me3_root(path: str) -> bool:
    """`path` holds a game the importer reads: a game folder, or a Legendary Edition folder."""
    return bool(path) and bool(find_installs(path))


def detect_me3_root(game: str = "") -> str:
    """Return the first standard Steam/Origin/EA App install that exists (and has `game`), or ''."""
    for cand in _COMMON_INSTALL_DIRS:
        if os.path.isdir(cand) and pick_install(cand, game) is not None:
            return cand
    return ""


def get_game(context: Optional[bpy.types.Context] = None) -> str:
    """The game picked in the sidebar: 'ME1', 'ME2', 'ME3', or '' for Auto."""
    ctx = context or bpy.context
    if ctx and hasattr(ctx, "scene") and ctx.scene and hasattr(ctx.scene, "me3_props"):
        game = ctx.scene.me3_props.game
        return "" if game == "AUTO" else game
    return ""


def configured_me3_root(context: Optional[bpy.types.Context] = None) -> str:
    """The game folder set in the scene, else in the add-on preference; '' when neither is set."""
    ctx = context or bpy.context
    if ctx and hasattr(ctx, "scene") and ctx.scene and hasattr(ctx.scene, "me3_props"):
        p = ctx.scene.me3_props.me3_root.strip()
        if p:
            return bpy.path.abspath(p)
    if ctx and hasattr(ctx, "preferences"):
        addon = ctx.preferences.addons.get(__package__.rsplit(".", 1)[0])
        if addon:
            p = getattr(addon.preferences, "me3_root", "").strip()
            if p:
                return bpy.path.abspath(p)
    return ""


def get_me3_root(context: Optional[bpy.types.Context] = None) -> str:
    """Resolve the game install folder: scene setting, then add-on preference, then auto-detect.

    Returns '' when nothing is configured or found.
    """
    ctx = context or bpy.context
    return configured_me3_root(ctx) or detect_me3_root(get_game(ctx))


_NO_ROOT_MSG = (
    "Game folder not set. Set 'Folder' at the top of the Mass Explorer sidebar tab "
    "or 'Game Installation Path' in the add-on Preferences."
)


def _resolver_key(me3_root: str, game: str = "") -> tuple:
    """The cache key of a game's resolver: its install's own folder (`Game\\ME3` of a Legendary
    Edition folder) and profile, so the sidebar's folder and a package picked inside the install
    share one resolver, its file index and its package cache."""
    norm = os.path.normpath(me3_root) if me3_root else ""
    inst = pick_install(norm, game) if norm else None
    if inst is not None:
        return (os.path.normpath(inst.game_dir), inst.profile.key)
    return (norm, (game or "").upper())


def get_resolver(me3_root: str, game: str = "") -> AssetResolver:
    """The cached resolver of the game under `me3_root`; `game` picks one of a Legendary
    Edition folder's three ('' for the default, see me3_io.game.pick_install)."""
    key = _resolver_key(me3_root, game)
    res = _RESOLVER_CACHE.get(key)
    if res is None:
        res = AssetResolver(key[0], game=key[1])
        _RESOLVER_CACHE[key] = res
    return res


def get_context_resolver(context: Optional[bpy.types.Context] = None) -> AssetResolver:
    """The resolver of the game folder and game picked in the sidebar / preferences."""
    return get_resolver(get_me3_root(context), get_game(context))


def resolver_for_file(context: Optional[bpy.types.Context], filepath: str) -> AssetResolver:
    """The resolver for a .pcc picked on disk.

    A file inside a game install is read with that install, whatever the sidebar says.
    A loose file is read with the configured folder's game of the file's own version
    (its header says which game wrote it), or with no install when the folder lacks it.
    """
    inst = install_containing(filepath)
    if inst is not None:
        return get_resolver(inst.game_dir)
    root = get_me3_root(context)
    game = get_game(context)
    versions = read_header_versions(filepath)
    if versions is not None:
        try:
            game = profile_for_versions(*versions).key
        except UnsupportedGameError:
            pass  # opening the package reports it
    if root and pick_install(root, game) is not None:
        return get_resolver(root, game)
    # No install of that game: the file's own directory is all there is. The Legendary
    # Edition's Oodle library can still come from another of the folder's games.
    for other in find_installs(root) if root else ():
        if other.profile.legendary and not oodle.is_available():
            oodle.register_game_dir(other.game_dir)
    return get_resolver("", game)


def clear_resolver_cache() -> None:
    """Drop cached resolvers and the packages they hold (called on unregister)."""
    _RESOLVER_CACHE.clear()
    _SEQ_LISTS.clear()


class ME3_OT_scan_install(bpy.types.Operator):
    bl_idname = "me3.scan_install"
    bl_label = "Scan Game Installation"
    bl_description = (
        "Find the game's packages (CookedPCConsole and DLC): list its maps at once, and index its characters, "
        "weapons, vehicles, props and other assets (read once, then cached; the Legendary Edition's come with "
        "the add-on). New scenes and later sessions get the last scan back by themselves"
    )

    def execute(self, context):
        me3_root = get_me3_root(context)
        if not me3_root:
            self.report({"ERROR"}, _NO_ROOT_MSG)
            return {"CANCELLED"}
        found = find_installs(me3_root)
        if not found:
            self.report({"ERROR"}, f"No BIOGame/CookedPCConsole folder of a supported game found under {me3_root}")
            return {"CANCELLED"}
        game = get_game(context)
        inst = pick_install(me3_root, game)
        if inst is None:
            have = ", ".join(i.profile.title for i in found)
            self.report({"ERROR"}, f"No Mass Effect {game[2:]} under {me3_root} (it holds {have})")
            return {"CANCELLED"}
        if inst.profile.legendary and not os.path.isfile(inst.oodle_path) and not oodle.is_available():
            self.report({"ERROR"}, f"{oodle.OODLE_DLL} not found at {inst.oodle_path}: the Legendary Edition's "
                        "packages can't be decompressed without it")
            return {"CANCELLED"}
        norm = os.path.normpath(me3_root)
        _RESOLVER_CACHE.pop(_resolver_key(norm, game), None)
        res = get_resolver(norm, game)

        props = context.scene.me3_props
        n_maps, n_subs = fill_level_items(props, res)
        from .assets import fill_asset_items, remember_scan, start_index

        job = start_index(context, res)
        if job.state == "ready":
            fill_asset_items(props, job.index)
        props.active_level_index = 0
        props.show_game = False  # the folder and Scan have done their part
        refresh_sublevel_list(context)
        remember_scan(norm, game)
        msg = f"{res.game.title}: {len(res.pcc_index)} packages, {n_maps} maps, {n_subs} sub-levels"
        if job.state == "ready":
            msg += f"; {job.message}"
        elif job.state == "building":
            msg += "; reading the packages' assets (see the sidebar)"
        self.report({"INFO"}, msg)
        return {"FINISHED"}


def fill_level_items(props, res: AssetResolver) -> tuple:
    """Put the install's levels in the scene's list: the whole maps by their in-game names, those
    without one after them, then the sub-levels by package (the sub-level checklist is emptied).
    Returns (maps, sub-levels)."""
    biop, subs = res.list_level_packages()
    props.level_items.clear()
    props.sublevel_items.clear()
    props.sublevel_parent = ""
    props.game_title = res.game.title

    def by_title(stem: str) -> tuple:
        title = level_name(res.game.key, stem).name
        return not title, title.lower(), stem.lower()

    for name in sorted(biop, key=by_title) + subs:
        title = level_name(res.game.key, name)
        it = props.level_items.add()
        it.name = res.display_name(name)
        it.kind = res.game.level_kind(name)
        it.title = title.name
        it.mission = title.mission
        it.search = f"{it.name}\n{title.text}".lower()
    return len(biop), len(subs)


def _report_result(op: bpy.types.Operator, message: str, issues: Optional[IssueLog]) -> None:
    """Report success, or a warning naming how many items failed (details go to the console)."""
    if issues:
        op.report({"WARNING"}, f"{message}. {len(issues)} item(s) failed ({issues.summary()}); see System Console")
    else:
        op.report({"INFO"}, message)


def _run_guarded(op: bpy.types.Operator, what: str, fn) -> set:
    """Run an import step, turning unexpected errors into a clean operator report."""
    try:
        return fn()
    except FileNotFoundError as ex:
        op.report({"ERROR"}, str(ex))
    except Exception as ex:
        traceback.print_exc()
        op.report({"ERROR"}, f"{what} failed: {type(ex).__name__}: {ex} (see System Console)")
    return {"CANCELLED"}


def _import_level(op: bpy.types.Operator, name_or_path: str, resolver: AssetResolver, opts: LevelImportOptions) -> set:
    stats = import_level_package(name_or_path, resolver, options=opts)
    msg = (
        f"Imported {os.path.basename(name_or_path)}: {stats.sublevels_loaded} levels, {stats.static_instances} static "
        f"({stats.unique_static_meshes} unique), {stats.skeletal_instances} skel, {stats.lights} lights"
        + (f", {stats.terrains} terrain(s)" if stats.terrains else "")
        + (f", {stats.foliage_instances:,} foliage instances" if stats.foliage_instances else "")
        + (f", {stats.ambient_posed} ambient poses" if stats.ambient_posed else "")
    )
    if stats.skipped_characters:
        msg += f", {stats.skipped_characters} characters skipped"
    if stats.stages_hidden or stats.stages_skipped:
        msg += f", {stats.stages_hidden + stats.stages_skipped} cinematic stages {'hidden' if stats.stages_hidden else 'skipped'}"
    if stats.stage_cameras:
        msg += f", {stats.stage_cameras} stage cameras"
    if stats.missing_packages:
        msg += f", {len(stats.missing_packages)} sub-level(s) not found"
    _report_result(op, msg, stats.issues)
    return {"FINISHED"}


def _active_level_item(props):
    idx = props.active_level_index
    return props.level_items[idx] if 0 <= idx < len(props.level_items) else None


def refresh_sublevel_list(context, force: bool = False) -> None:
    """Fill the sub-level checklist with the active persistent level's streaming levels.

    Runs when the active level changes. The list is kept when it already belongs to the
    active level, so ticks survive re-selecting it. Design levels (BioD_*; the first game's
    _DSG, _PLC, _CIN) start ticked only when 'Design Levels' is on; levels missing from the
    install start unticked.
    """
    props = context.scene.me3_props
    item = _active_level_item(props)
    if item is None or item.kind not in PERSISTENT_KINDS:
        return
    if props.sublevel_parent == item.name.lower() and not force:
        return
    props.sublevel_items.clear()
    props.active_sublevel_index = 0
    props.sublevel_parent = item.name.lower()
    me3_root = get_me3_root(context)
    if not me3_root:
        return
    try:
        resolver = get_resolver(me3_root, get_game(context))
        pkg = resolver.get_package(item.name)
        refs = expand_streaming_levels(
            parse_streaming_levels(pkg), pkg.name, lambda name: _hub_refs(context, resolver, name), game=resolver.game,
        ) if pkg is not None else []
    except Exception as ex:
        print(f"[ME3] Could not list streaming levels of {item.name}: {type(ex).__name__}: {ex}")
        return
    for ref, via in refs:
        low = ref.package_name.lower()
        sub = props.sublevel_items.add()
        sub.name = resolver.display_name(ref.package_name)
        sub.kind = resolver.game.level_kind(ref.package_name)
        sub.hub = resolver.display_name(via) if via else ""
        sub.found = low in resolver.pcc_index
        sub.selected = sub.found and (props.include_design_levels or not resolver.game.is_design_level(low))


def _hub_refs(context, resolver: AssetResolver, name: str):
    """The streaming levels of `name` when it is a hub level (one that streams levels itself),
    which the asset index knows from its tables; without the index, none (an import still
    follows every hub)."""
    from .assets import current_index  # the asset browser imports this module

    index = current_index(context)
    info = index.info(name) if index is not None else None
    if info is None or not info.streams:
        return None
    hub = resolver.get_package(name)
    return parse_streaming_levels(hub) if hub is not None else None


def sublevel_filter_for(props, item) -> Optional[frozenset]:
    """Ticked sub-levels for an import of `item`, or None when the checklist doesn't apply."""
    if item.kind not in PERSISTENT_KINDS or props.sublevel_parent != item.name.lower() or not props.sublevel_items:
        return None
    return frozenset(s.name.lower() for s in props.sublevel_items if s.selected)


def sublevel_listed_for(props, item) -> Optional[frozenset]:
    """Every sub-level the checklist shows for an import of `item` (the levels a hub streams that
    it doesn't show follow Design Levels), or None when the checklist doesn't apply."""
    if sublevel_filter_for(props, item) is None:
        return None
    return frozenset(s.name.lower() for s in props.sublevel_items)


class ME3_OT_import_selected_level(bpy.types.Operator):
    bl_idname = "me3.import_selected_level"
    bl_label = "Import Selected Level"
    bl_description = (
        "Import the selected level and its streaming sub-levels. What to import is picked below; the "
        "add-on preferences say how"
    )
    bl_options = {"REGISTER", "UNDO"}

    # A level to import instead of the selected one (the cinematic panels import their map)
    level: StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        props = context.scene.me3_props
        item = _active_level_item(props)
        if self.level:
            item = next((it for it in props.level_items if it.name.lower() == self.level.lower()), None)
            if item is None:
                self.report({"ERROR"}, f"{self.level} is not in the level list; scan the game installation")
                return {"CANCELLED"}
        if item is None:
            self.report({"ERROR"}, "No level selected; click Scan Game Installation first.")
            return {"CANCELLED"}
        me3_root = get_me3_root(context)
        if not me3_root:
            self.report({"ERROR"}, _NO_ROOT_MSG)
            return {"CANCELLED"}
        resolver = get_resolver(me3_root, get_game(context))
        settings = get_settings(context)
        opts = LevelImportOptions(
            import_streaming_levels=props.import_streaming_levels,
            include_design_levels=props.include_design_levels,
            import_static_meshes=props.import_static_meshes,
            import_skeletal_meshes=props.import_skeletal_meshes,
            import_lights=props.import_lights,
            ignore_characters=props.ignore_characters,
            ambient_poses=settings.ambient_poses,
            include_hidden=settings.include_hidden,
            cinematic_stages=settings.cinematic_stages,
            import_materials=props.import_materials,
            import_textures=props.import_materials,
            max_texture_size=int(settings.max_texture_size),
            baked_lighting=props.baked_lighting,
            hide_volumetrics=settings.hide_volumetrics,
            hide_lights=settings.hide_lights,
            import_terrain=props.import_terrain,
            terrain_full_detail=settings.terrain_full_detail,
            import_foliage=props.import_foliage,
            import_decals=props.import_decals,
            mesh_names=settings.mesh_names,
            streaming_level_filter=sublevel_filter_for(props, item),
            streaming_level_listed=sublevel_listed_for(props, item),
        )
        return _run_guarded(self, f"Importing {item.name}", lambda: _import_level(self, item.name, resolver, opts))


class IMPORT_SCENE_OT_me3_level(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.me3_level"
    bl_label = "Import Mass Effect Level (.pcc)"
    bl_description = (
        "Import a level PCC (BioP_*/BioA_*/BioD_*; the first game's BIOA_*) with streaming levels, instances, "
        "materials, and lights"
    )
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pcc"
    filter_glob: StringProperty(default="*.pcc", options={"HIDDEN"})

    import_streaming_levels: BoolProperty(name="Import Streaming Sub-Levels", default=True)
    include_design_levels: BoolProperty(name="Include Design Sub-Levels (BioD_*, *_DSG)", default=True)
    import_static_meshes: BoolProperty(name="Import Static Meshes", default=True)
    import_skeletal_meshes: BoolProperty(name="Import Skeletal Meshes", default=True)
    import_lights: BoolProperty(name="Import Lights", default=True)
    hide_lights: BoolProperty(name="Hide Lights", description=HIDE_LIGHTS_DESC, default=False)
    import_terrain: BoolProperty(name="Import Terrain", description=TERRAIN_DESC, default=True)
    terrain_full_detail: BoolProperty(name="Full Terrain Detail", description=TERRAIN_FULL_DESC, default=False)
    import_foliage: BoolProperty(name="Import Foliage", description=FOLIAGE_DESC, default=True)
    import_decals: BoolProperty(name="Import Decals", description=DECALS_DESC, default=True)
    mesh_names: BoolProperty(name="Mesh Names", description=MESH_NAMES_DESC, default=True)
    ignore_characters: BoolProperty(
        name="Ignore Characters",
        description=IGNORE_CHARACTERS_DESC,
        default=True,
    )
    ambient_poses: BoolProperty(name="Ambient Poses", description=AMBIENT_POSES_DESC, default=True)
    include_hidden: BoolProperty(name="Hidden Actors", description=INCLUDE_HIDDEN_DESC, default=False)
    cinematic_stages: EnumProperty(
        name="Cinematic Stages", description=CINEMATIC_STAGES_DESC, items=CINEMATIC_STAGES_ITEMS, default="HIDE"
    )
    import_materials: BoolProperty(name="Import Materials & Textures", default=True)
    baked_lighting: BoolProperty(name="Light-Maps", description=BAKED_LIGHTING_DESC, default=False)
    hide_volumetrics: BoolProperty(name="Hide Volumetrics", description=HIDE_VOLUMETRICS_DESC, default=True)
    max_texture_size: EnumProperty(name="Max Texture Size", items=TEX_SIZE_ITEMS, default="1024")

    def execute(self, context):
        try:
            resolver = resolver_for_file(context, self.filepath)
        except Exception as ex:
            self.report({"ERROR"}, f"{type(ex).__name__}: {ex}")
            return {"CANCELLED"}
        opts = LevelImportOptions(
            import_streaming_levels=self.import_streaming_levels,
            include_design_levels=self.include_design_levels,
            import_static_meshes=self.import_static_meshes,
            import_skeletal_meshes=self.import_skeletal_meshes,
            import_lights=self.import_lights,
            ignore_characters=self.ignore_characters,
            ambient_poses=self.ambient_poses,
            include_hidden=self.include_hidden,
            cinematic_stages=self.cinematic_stages,
            import_materials=self.import_materials,
            import_textures=self.import_materials,
            max_texture_size=int(self.max_texture_size),
            baked_lighting=self.baked_lighting,
            hide_volumetrics=self.hide_volumetrics,
            hide_lights=self.hide_lights,
            import_terrain=self.import_terrain,
            terrain_full_detail=self.terrain_full_detail,
            import_foliage=self.import_foliage,
            import_decals=self.import_decals,
            mesh_names=self.mesh_names,
        )
        name = os.path.basename(self.filepath)
        return _run_guarded(self, f"Importing {name}", lambda: _import_level(self, self.filepath, resolver, opts))


class IMPORT_SCENE_OT_me3_models(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.me3_models"
    bl_label = "Import Mass Effect Models (.pcc)"
    bl_description = "Import all StaticMeshes and/or SkeletalMeshes from a .pcc package"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pcc"
    filter_glob: StringProperty(default="*.pcc", options={"HIDDEN"})

    whole_characters: BoolProperty(
        name="Whole Characters",
        description="A character package (SFXPawn_Atlas): build each character as the game does, its body with "
        "its head, armour plates and own materials, side by side. The package's other models (a damaged "
        "canopy, a pilot, a pistol) go into an excluded _OtherMeshes collection",
        default=True,
    )
    import_static: BoolProperty(name="StaticMeshes", default=True)
    import_skeletal: BoolProperty(name="SkeletalMeshes", default=True)
    link_attachments: BoolProperty(
        name="Link Character Parts to Body Armature",
        description="Attach Head, Hair, and Headgear SkeletalMeshes to their parent body Armature",
        default=True,
    )
    import_sockets: BoolProperty(
        name="Sockets",
        description="Add each SkeletalMesh socket (weapon, prop and effect attachment points) as an empty "
        "parented to its bone",
        default=True,
    )
    hide_static_with_skeletal: BoolProperty(
        name="Hide Effect Meshes",
        description=(
            "When the package contains SkeletalMeshes (characters), put its StaticMeshes "
            "(mostly power/VFX meshes that would enclose the character at the origin) in a "
            "collection excluded from the view layer"
        ),
        default=True,
    )
    split_parts: BoolProperty(name="Split into Parts", description=SPLIT_PARTS_DESC, default=False)
    import_materials: BoolProperty(name="Materials & Textures", default=True)
    max_texture_size: EnumProperty(name="Max Texture Size", items=TEX_SIZE_ITEMS, default="2048")
    name_filter: StringProperty(name="Name Filter", default="")

    def execute(self, context):
        return _run_guarded(self, f"Importing {os.path.basename(self.filepath)}", lambda: self._import(context))

    def _import(self, context) -> set:
        resolver = resolver_for_file(context, self.filepath)
        resolver.register_extra_dir(os.path.dirname(self.filepath))
        pkg = resolver.get_package(self.filepath)
        if pkg is None:
            self.report({"ERROR"}, f"Failed to open {self.filepath}")
            return {"CANCELLED"}
        result = import_package_models(
            context, resolver, pkg,
            static=self.import_static, skeletal=self.import_skeletal, link_attachments=self.link_attachments,
            sockets=self.import_sockets, hide_effect_meshes=self.hide_static_with_skeletal,
            split_parts=self.split_parts, materials=self.import_materials, max_texture_size=int(self.max_texture_size),
            name_filter=self.name_filter, characters=self.whole_characters,
        )
        msg = f"Imported {result.static} StaticMeshes and {result.skeletal} SkeletalMeshes from {pkg.name}"
        if result.characters:
            msg = f"Imported {', '.join(result.characters)} from {pkg.name}"
            if result.static or result.skeletal:
                msg += f"; its {result.static + result.skeletal} other models are in the hidden _OtherMeshes collection"
        elif result.static_hidden:
            msg += " (StaticMeshes are in the hidden _EffectMeshes collection)"
        _report_result(self, msg, result.issues)
        return {"FINISHED"}


class ModelsResult:
    """What import_package_models built."""

    def __init__(
        self, collection, static: int, skeletal: int, static_hidden: bool, issues: IssueLog, characters=(),
    ) -> None:
        self.collection = collection
        self.characters = list(characters)  # the whole characters' names
        self.static = static
        self.skeletal = skeletal
        self.static_hidden = static_hidden
        self.issues = issues


def import_package_models(
    context,
    resolver: AssetResolver,
    pkg,
    *,
    static: bool = True,
    skeletal: bool = True,
    link_attachments: bool = True,
    sockets: bool = True,
    hide_effect_meshes: bool = True,
    split_parts: bool = False,
    materials: bool = True,
    max_texture_size: int = 2048,
    name_filter: str = "",
    parent_collection: Optional[bpy.types.Collection] = None,
    characters: bool = False,
) -> ModelsResult:
    """Import a package's StaticMeshes and SkeletalMeshes into a new <package>_Models collection:
    heads, hair and headgear bound to their body's armature (link_attachments), sockets as
    empties, and with a character's StaticMeshes (mostly its powers' effect meshes) in an
    excluded _EffectMeshes collection (hide_effect_meshes). split_parts: each SkeletalMesh as one object
    per bone (MeshBuilder.build_skeletal_mesh). `characters`: a character package's templates are built
    whole (character_builder) and side by side, the meshes they don't use into an excluded
    _OtherMeshes collection; a package without any is imported as above."""
    filt = name_filter.strip().lower()
    sm_exps = (
        [e for e in pkg.find_exports_by_class("StaticMesh") if not filt or filt in e.object_name.lower()]
        if static
        else []
    )
    sk_exps = (
        [e for e in pkg.find_exports_by_class("SkeletalMesh") if not filt or filt in e.object_name.lower()]
        if skeletal
        else []
    )

    col = bpy.data.collections.new(f"{pkg.name}_Models")
    (parent_collection or context.scene.collection).children.link(col)

    mat_builder = (
        MaterialBuilder(resolver=resolver, max_texture_size=max_texture_size, import_textures=True)
        if materials
        else None
    )
    mesh_builder = MeshBuilder(resolver=resolver, mat_builder=mat_builder)

    wm = context.window_manager
    wm.progress_begin(0, max(1, len(sm_exps) + len(sk_exps)))
    try:
        with (
            resolver.collect_issues() as issues,
            resolver.hint_scope(map_hint_packages(pkg, resolver), tables_only=True),
            resolver.large_cache(),
        ):
            names: list = []
            loose = col
            if characters and not filt and is_character_package(pkg.name):
                names, used = _import_package_characters(context, pkg, col, resolver, mesh_builder, sockets, split_parts)
                if names:
                    sm_exps = [e for e in sm_exps if e.uindex not in used]
                    sk_exps = [e for e in sk_exps if e.uindex not in used]
                    if sm_exps or sk_exps:
                        loose = bpy.data.collections.new(f"{pkg.name}_OtherMeshes")
                        col.children.link(loose)
                        exclude_from_view_layer(loose, context)
            sm_cnt, static_hidden = _import_package_static(
                context, pkg, loose, sm_exps, bool(sk_exps) and hide_effect_meshes and not names, mesh_builder, wm
            )
            sk_cnt = _import_package_skeletal(
                pkg, loose, sk_exps, resolver, mesh_builder, wm, len(sm_exps), link_attachments, sockets, split_parts
            )
    finally:
        wm.progress_end()

    issues.print_report(f"{pkg.name} models import")
    return ModelsResult(col, sm_cnt, sk_cnt, static_hidden, issues, names)


def _import_package_characters(context, pkg, col, resolver, mesh_builder, sockets: bool, split_parts: bool) -> tuple:
    """Build the package's character templates side by side, one per outfit: Liara's combat and
    conversation templates wear the same meshes. Returns (their names, the export indexes of the
    meshes they use)."""
    names: list = []
    used: set = set()
    outfits: set = set()
    placer = Placer(context, at_cursor=False, row=True)
    for template in template_exports(pkg):
        label = character_label(pkg.get_full_object_path(template.uindex), resolver.game.key)
        try:
            found = character_parts(pkg, template, resolver)
            outfit = tuple((i.mesh_pkg.name.lower(), i.mesh_export.uindex) for i in found.instances)
            if not outfit or outfit in outfits:
                continue
            before = set(bpy.data.objects)
            arm = build_character(
                pkg, template, resolver, mesh_builder, col, label, sockets=sockets, split_parts=split_parts, found=found,
            )
        except EmptyMeshError:
            continue  # drawn by its effects only
        except Exception as ex:
            note_issue(resolver, "character", f"{pkg.name}: {label}", ex)
            continue
        if arm is None:
            continue
        placer.place([o for o in bpy.data.objects if o not in before])
        outfits.add(outfit)
        used |= found.meshes_of(pkg)
        names.append(label)
    return names, used


def _import_package_static(context, pkg, col, sm_exps, hide, mesh_builder, wm):
    if not sm_exps:
        return 0, False
    static_col = col
    hidden = False
    if hide:
        static_col = bpy.data.collections.new(f"{pkg.name}_EffectMeshes")
        col.children.link(static_col)
        hidden = exclude_from_view_layer(static_col, context)
    count = 0
    for i, exp in enumerate(sm_exps):
        wm.progress_update(i)
        try:
            m = mesh_builder.get_or_create_static_mesh(pkg, exp)
            obj = bpy.data.objects.new(exp.object_name, m)
            static_col.objects.link(obj)
            count += 1
        except Exception as ex:
            note_issue(mesh_builder.resolver, "static mesh", f"{pkg.name}.{exp.object_name}", ex)
    return count, hidden


def _import_package_skeletal(
    pkg, col, sk_exps, resolver, mesh_builder, wm, progress_base, link_attachments, sockets, split_parts=False
) -> int:
    if not sk_exps:
        return 0
    sk_by_uid = {e.uindex: e for e in sk_exps}
    parent_map = (
        resolve_skeletal_mesh_parents(pkg, resolver=resolver)
        if link_attachments and len(sk_exps) > 1
        else {}
    )

    # Build parents before children so attachments can bind to an existing armature.
    ordered_exps = []
    visited_uids = set()

    def _visit_sk(uid: int) -> None:
        if uid in visited_uids or uid not in sk_by_uid:
            return
        visited_uids.add(uid)
        p_uid = parent_map.get(uid)
        if p_uid is not None and p_uid in sk_by_uid and p_uid not in visited_uids:
            _visit_sk(p_uid)
        ordered_exps.append(sk_by_uid[uid])

    for exp in sk_exps:
        _visit_sk(exp.uindex)

    count = 0
    built_armatures: dict[int, bpy.types.Object] = {}
    for i, exp in enumerate(ordered_exps):
        wm.progress_update(progress_base + i)
        p_uid = parent_map.get(exp.uindex)
        target_arm = built_armatures.get(p_uid) if p_uid is not None else None
        try:
            arm_obj, _mesh_obj, _sk = mesh_builder.build_skeletal_mesh(
                pkg,
                exp,
                col,
                target_armature=target_arm,
                split_parts=split_parts,
            )
            built_armatures[exp.uindex] = arm_obj
            if "me3_package" not in arm_obj:  # its animations are cooked into the package
                arm_obj["me3_package"] = pkg.name
            count += 1
        except EmptyMeshError:
            continue
        except Exception as ex:
            note_issue(resolver, "skeletal mesh", f"{pkg.name}.{exp.object_name}", ex)
            continue
        if sockets:
            try:
                mesh_builder.add_sockets(arm_obj, pkg, exp, col)
            except Exception as ex:
                note_issue(resolver, "sockets", f"{pkg.name}.{exp.object_name}", ex)
    return count


def _target_armature(context) -> Optional[bpy.types.Object]:
    """The active Armature, or the Armature the active mesh is bound to."""
    obj = context.active_object
    if obj is not None and obj.type == "MESH":
        obj = obj.find_armature()
    return obj if obj is not None and obj.type == "ARMATURE" else None


_NO_ARMATURE_MSG = "Select a target Armature object (or a mesh bound to one) before importing animations."


def _open_package(context, path_or_name: str):
    """`path_or_name`: a .pcc on disk, or a package name of the scanned install."""
    if os.path.isfile(path_or_name):
        resolver = resolver_for_file(context, path_or_name)
    else:
        resolver = get_context_resolver(context)
    return resolver, resolver.get_package(path_or_name)


def _import_sequences(
    context,
    arm_obj: bpy.types.Object,
    pkg,
    resolver: AssetResolver,
    *,
    selection: Optional[dict[int, set[str]]] = None,
    name_filter: str = "",
    limit: int = 0,
    apply_rate_scale: bool = True,
    fit_scene_range: bool = True,
    push_to_nla: bool = False,
):
    """Build an Action per sequence. `selection` maps a set (an AnimSet's export index, a loose
    set's BioAnimSetData's: me3_io.animation.load_anim_set) -> sequence names to import; without
    it, every set's sequences (name_filter, limit). A sequence the armature already has is not
    imported again. The last one is left as the armature's Action.

    Returns (number imported, number it already had, IssueLog).
    """
    filt = name_filter.strip().lower()
    imported = already = 0
    last_action = None
    with resolver.collect_issues() as issues:
        for uid in (list(selection) if selection is not None else anim_set_keys(pkg)):
            if limit > 0 and imported + already >= limit:
                break
            only = None
            if selection is not None:
                only = selection.get(uid)
                if not only:
                    continue
            try:
                aset = load_anim_set(pkg, uid, resolver=resolver, only=only)
            except Exception as ex:
                note_issue(resolver, "AnimSet", f"{pkg.name}.{pkg.resolve_object_name(uid)}", ex)
                continue
            for seq in aset.sequences:
                sname = seq.sequence_name or seq.name
                if filt and filt not in sname.lower():
                    continue
                if limit > 0 and imported + already >= limit:
                    break
                old = imported_action(arm_obj, aset.name, sname, seq.length)
                if old is not None and is_additive(old) == seq.additive:
                    already += 1
                    last_action = old
                    if push_to_nla and not on_nla(arm_obj, old):
                        push_action_to_nla(arm_obj, old)
                    continue
                try:
                    last_action = build_action_on_armature(
                        seq,
                        arm_obj,
                        use_translation_bones=aset.use_translation_bones,
                        anim_set_name=aset.name,
                        apply_rate_scale=apply_rate_scale,
                    )
                    last_action[ARMATURE_KEY] = arm_obj.name  # the Animations panel's Actions list
                    if old is not None:  # version 1.5.0 or older made a pose of an additive sequence
                        replace_action(old, last_action)
                    if push_to_nla and not on_nla(arm_obj, last_action):
                        push_action_to_nla(arm_obj, last_action)
                except Exception as ex:
                    note_issue(resolver, "animation", f"{aset.name}.{sname}", ex)
                    continue
                imported += 1

    if last_action is not None:
        from .preview import select_action_row, stop_preview  # (preview imports this module)

        stop_preview(context, arm_obj, restore=False)  # the import replaces the preview
        assign_action(arm_obj, last_action)
        select_action_row(context.scene, arm_obj)
        if fit_scene_range:
            context.scene.frame_start = int(last_action.frame_range[0])
            context.scene.frame_end = int(math.ceil(last_action.frame_range[1]))
    issues.print_report(f"{pkg.name} animation import")
    return imported, already, issues


def _imported_message(imported: int, already: int, arm_obj) -> str:
    had = f"{already} already imported onto {arm_obj.name}"
    if already and not imported:
        return f"Nothing new: {had}"
    return f"Imported {imported} animation actions onto {arm_obj.name}" + (f" ({already} it already had)" if already else "")


class IMPORT_SCENE_OT_me3_animset(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.me3_animset"
    bl_label = "Import Mass Effect Animations (.pcc)"
    bl_description = "Import AnimSets/AnimSequences from a .pcc onto the active Armature"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pcc"
    filter_glob: StringProperty(default="*.pcc", options={"HIDDEN"})

    name_filter: StringProperty(name="Sequence Filter", default="")
    max_sequences: IntProperty(name="Max Sequences (0=all)", default=0, min=0)
    apply_rate_scale: BoolProperty(
        name="Apply Rate Scale",
        description="Play each sequence at its in-game speed (RateScale). Off keeps the raw 30 fps timing",
        default=True,
    )
    fit_scene_range: BoolProperty(
        name="Fit Scene Frame Range",
        description="Set the scene's frame range to the last imported Action. The scene frame rate is never changed",
        default=True,
    )
    push_to_nla: BoolProperty(name="Push to NLA Tracks", description=PUSH_TO_NLA_DESC, default=False)

    def execute(self, context):
        return _run_guarded(self, f"Importing {os.path.basename(self.filepath)}", lambda: self._import(context))

    def _import(self, context) -> set:
        arm_obj = _target_armature(context)
        if arm_obj is None:
            self.report({"ERROR"}, _NO_ARMATURE_MSG)
            return {"CANCELLED"}
        resolver, pkg = _open_package(context, self.filepath)
        if pkg is None:
            self.report({"ERROR"}, f"Failed to open {self.filepath}")
            return {"CANCELLED"}
        imported, already, issues = _import_sequences(
            context,
            arm_obj,
            pkg,
            resolver,
            name_filter=self.name_filter,
            limit=self.max_sequences,
            apply_rate_scale=self.apply_rate_scale,
            fit_scene_range=self.fit_scene_range,
            push_to_nla=self.push_to_nla,
        )
        _report_result(self, _imported_message(imported, already, arm_obj), issues)
        return {"FINISHED"}


def _save_faces(op, resolver, mesh_builder):
    """The player stand-in's faces from the save the options name (save_player_faces), or None."""
    if not op.player_save.strip() or op.player == "NONE":
        return None
    save = bpy.path.abspath(op.player_save.strip())
    faces = save_player_faces(save, resolver, mesh_builder)
    want = "HMF" if op.player == "FEMALE" else "HMM"
    if faces and want not in faces:
        note_issue(
            resolver, "save morph head", os.path.basename(save),
            ValueError(f"the save's Shepard is {'female' if 'HMF' in faces else 'male'}: the stand-in keeps the default face"),
        )
    return faces


def _posed_by_gestures(actors, how: str):
    """The characters actors.posed lists (not animated) that the gesture tracks left in their
    reference pose (how "none"), or that gesture over it, having no starting pose ("over")."""
    out = []
    for g in actors.posed:
        arm = actors.armatures.get(g)
        start = arm is not None and bool(arm.get("me3_starting_pose"))
        gest = arm is not None and bool(arm.get("me3_gestures"))
        if (how == "none" and not (start or gest)) or (how == "over" and gest and not start):
            out.append(g)
    return out


def _cinematic_message(name, stats, actors, effects, lights, keyed) -> str:
    """The one-line report of a cinematic import; the details go to the System Console."""
    msg = f"Imported {name}: {stats.cameras} cameras, {stats.markers} cuts, {stats.frames} frames"
    if stats.dof_keys:
        msg += f", {stats.dof_keys} depth-of-field keys"
        if stats.dof_tracks_left_out:
            print(f"    {stats.dof_tracks_left_out} more depth-of-field tracks left out: the cameras follow the first")
    if actors is not None:
        msg += f", {len(actors.characters) + len(actors.stand_ins)} characters, {len(actors.props)} props"
        for group, source in actors.player_faces.items():
            print(f"    {group.rstrip('_')}'s face: {source}")
        for label, names in (
            ("stand-in", actors.stand_ins),
            ("squad mates (their henchman package's model; in the first game, their appearance)", actors.squad),
            ("in their reference pose", _posed_by_gestures(actors, "none")),
            ("gesturing over their reference pose (no starting pose)", _posed_by_gestures(actors, "over")),
            ("plot variants left out", actors.alternates),
            ("not found", actors.missing),
            ("spawned by the game at runtime (not in the map's packages)", actors.runtime),
        ):
            if names:
                print(f"    {label}: {', '.join(names)}")
    if effects is not None:
        if effects.meshes:
            msg += f", {len(effects.meshes)} moved meshes"
            print(f"    moved meshes: {', '.join(effects.meshes)}")
        n_empties = len(effects.emitters) + len(effects.flares)
        if n_empties:
            msg += f", {n_empties} emitters"
            print(f"    emitters and lens flares as empties: {', '.join(effects.emitters + effects.flares)}")
        if effects.attached:
            print(f"    {effects.attached} attached actors follow the ones the cutscene moves")
        if effects.toggled or effects.shown:
            print(f"    keyed: {effects.toggled} toggle tracks, {effects.shown} visibility tracks")
        for label, names in (
            ("spawned by the game at runtime (not in the map's packages)", effects.runtime),
            ("given to the cutscene at runtime", effects.unbound),
        ):
            if names:
                print(f"    {label}: {', '.join(names)}")
        if effects.other:
            print("    nothing to build for: " + ", ".join(f"{n} {c}" for c, n in sorted(effects.other.items())))
    hidden = (actors.level_copies_hidden if actors is not None else 0) + (effects.level_copies_hidden if effects is not None else 0)
    if hidden:
        print(f"    {hidden} level objects hidden: the cutscene has its own copies of those actors")
    if lights is not None and lights.rigs:
        msg += f", {len(lights.rigs)} light rigs"
        print(f"    light rigs: {lights.lights} lights on {', '.join(n.rstrip('_') for n in lights.rigs)}; {lights.keys} lighting keys")
        if lights.level_lights_excluded:
            print(f"    {lights.level_lights_excluded} level lights no longer light the rig-lit characters")
        for label, n in (("keys that light from the level (rim light only)", lights.level_keys),
                         ("camera-relative rim lights placed from the key light", lights.camera_rims)):
            if n:
                print(f"    {n} {label}")
        if lights.missing_rigs:
            print(f"    light rigs not found: {', '.join(lights.missing_rigs)}")
    if keyed is not None:
        if keyed.params:
            msg += f", {len(keyed.params)} keyed material parameters"
            print(f"    material parameters keyed on {keyed.materials} materials: {', '.join(keyed.params)}")
        if keyed.unwired:
            print(f"    keyed onto a node the material graph doesn't use (wire it by hand): {', '.join(keyed.unwired)}")
        if keyed.lights:
            msg += f", {len(keyed.lights)} keyed lights"
            print(f"    level lights keyed ({keyed.light_objects} objects): {', '.join(keyed.lights)}")
        for label, names in (
            ("material instances no material in the file uses (import the level first)", keyed.missing_materials),
            ("lights not in the scene (import the level first)", keyed.missing_lights),
            ("keyed actors spawned by the game at runtime", keyed.runtime),
            ("keyed actors given to the cutscene at runtime", keyed.unbound),
        ):
            if names:
                print(f"    {label}: {', '.join(names)}")
        if keyed.other:
            print("    tracks not keyed: " + ", ".join(f"{n} {c}" for c, n in sorted(keyed.other.items())))
    if stats.gameplay_cuts:
        print(f"    {stats.gameplay_cuts} cuts back to the gameplay camera (no marker; the previous camera stays live)")
    if stats.skipped_cameras:
        msg += f"; {len(stats.skipped_cameras)} cameras left out (see System Console)"
        for s in stats.skipped_cameras:
            print(f"    camera left out: {s}")
    return msg


class _CinematicOptions:
    """The options of a cinematic import, shared by cutscenes and conversations."""

    fit_scene_range: BoolProperty(
        name="Fit Scene Frame Range",
        description="Set the scene's frame range to the cutscene. The scene frame rate is never changed",
        default=True,
    )
    camera_markers: BoolProperty(
        name="Camera Cuts as Markers",
        description="Add a timeline marker bound to the live camera at each director cut, so playback and renders follow the edit",
        default=True,
    )
    depth_of_field: BoolProperty(
        name="Depth of Field",
        description=(
            "Key each camera's focus distance and f-stop from the cutscene's depth-of-field track. The game's "
            "blur model differs from a lens: the f-stop is matched to its blur one in-focus radius past the focus"
        ),
        default=True,
    )
    characters: BoolProperty(
        name="Characters",
        description="Import the characters the cutscene animates, with their animation as NLA strips and their moves as object keys",
        default=True,
    )
    props: BoolProperty(
        name="Props",
        description="Import the animated skeletal props too (furniture, debris, ships)",
        default=True,
    )
    player: EnumProperty(
        name="Shepard",
        description=(
            "The game fills in the player at runtime. Pick which Shepard group gets a stand-in model "
            "(casual outfit, with the default face or the one from the save below)"
        ),
        items=(
            ("MALE", "Male", "Stand-in for the male Shepard group (HMM_PC_)"),
            ("FEMALE", "Female", "Stand-in for the female Shepard group (HMF_PC_)"),
            ("NONE", "None", "No Shepard"),
        ),
        default="MALE",
    )
    player_save: StringProperty(
        name="Shepard's Face From Save",
        description=(
            "A Mass Effect 3 save (.pcsav) whose custom Shepard face the stand-in wears: head shape, skin, eyes, "
            "hair and make-up. Empty: the game's default face. The save's Shepard must match the Shepard picked above"
        ),
        subtype="FILE_PATH",
        default="",
    )
    moved_actors: BoolProperty(
        name="Moved Actors",
        description=(
            "Import the actors the cutscene only moves, shows or hides: ships, rockets, doors, and the characters "
            "it moves while they gesture. Actors attached to them come along. Characters and Props above still "
            "decide which skeletal actors are imported"
        ),
        default=True,
    )
    starting_poses: BoolProperty(
        name="Starting Poses",
        description=(
            "Hold each character in the starting pose its gesture tracks give it (seated, holding a rail, arms "
            "crossed)"
        ),
        default=True,
    )
    gestures: BoolProperty(
        name="Gestures",
        description=(
            "Play the gestures and pose changes the gesture tracks key, over the starting pose, on NLA tracks "
            "(each gesture's weight is its strip's influence)"
        ),
        default=True,
    )
    effects: BoolProperty(
        name="Emitters",
        description=(
            "Add an empty for each emitter and lens flare the cutscene moves or switches, named after its group, "
            "with the particle system's name. Its me3_emitter_on property and its visibility follow the cutscene's "
            "toggle keys"
        ),
        default=True,
    )
    hide_level_copies: BoolProperty(
        name="Hide the Level's Copies",
        description=(
            "Hide the objects a level import already made for the actors the cutscene builds, so the animated "
            "actor isn't doubled by the one standing in the level"
        ),
        default=True,
    )
    light_rigs: BoolProperty(
        name="Light Rigs",
        description=(
            "Build each character's cinematic lights: a key, a fill and a rim sun lamp that light only that "
            "character and change with each shot. Level lights already in the scene stop lighting those "
            "characters, as in the game (import the level first)"
        ),
        default=True,
    )
    keyed_materials: BoolProperty(
        name="Keyed Materials",
        description=(
            "Key the material parameters the cutscene changes (hologram glitches, barrier colours, emissive "
            "pulses) on the materials already in the file: every material built from that instance changes, "
            "as in the game (import the level first)"
        ),
        default=True,
    )
    keyed_lights: BoolProperty(
        name="Keyed Lights",
        description=(
            "Key the brightness and colour the cutscene gives level lights, and switch them on and off, on "
            "the lights a level import made (import the level first)"
        ),
        default=True,
    )
    import_materials: BoolProperty(name="Materials & Textures", default=True)
    max_texture_size: EnumProperty(name="Max Texture Size", items=TEX_SIZE_ITEMS, default="1024")


def _option_box(layout, title: str, icon: str, note: str = ""):
    box = layout.box()
    head = box.row()
    head.label(text=title, icon=icon)
    if note:
        sub = head.row()
        sub.alignment = "RIGHT"
        sub.enabled = False
        sub.label(text=note)
    return box.column(align=True)


def draw_cinematic_options(layout, op, conversation: bool = False) -> None:
    """A cinematic import's options in groups, each saying what it builds."""
    col = _option_box(layout, "Timeline & Cameras", "CAMERA_DATA")
    col.prop(op, "fit_scene_range")
    col.prop(op, "camera_markers")
    col.prop(op, "depth_of_field")

    col = _option_box(layout, "Cast", "COMMUNITY", "who appears")
    row = col.row(align=True)
    row.prop(op, "characters", toggle=True)
    row.prop(op, "props", toggle=True)
    if conversation:
        col.prop(op, "performers")
    col.prop(op, "moved_actors")
    col.prop(op, "effects")
    sub = col.column(align=True)
    sub.active = op.characters or (conversation and op.performers)
    sub.prop(op, "starting_poses")
    sub.prop(op, "gestures")
    col.prop(op, "hide_level_copies")

    col = _option_box(layout, "Shepard", "USER", "filled in by the game")
    col.active = op.characters or (conversation and op.performers)
    col.row().prop(op, "player", expand=True)
    sub = col.column()
    sub.active = op.player != "NONE"
    sub.prop(op, "player_save", text="Face From Save")

    col = _option_box(layout, "Lighting & Materials", "LIGHT", "keys the imported level")
    sub = col.column(align=True)
    sub.active = op.characters
    sub.prop(op, "light_rigs")
    col.prop(op, "keyed_lights")
    col.prop(op, "keyed_materials")

    col = _option_box(layout, "Textures", "TEXTURE")
    col.prop(op, "import_materials")
    sub = col.column()
    sub.active = op.import_materials
    sub.prop(op, "max_texture_size")


def draw_cinematic_intro(layout, lines) -> None:
    col = layout.column(align=True)
    for i, text in enumerate(lines):
        col.label(text=text, icon="INFO" if i == 0 else "BLANK1")


class IMPORT_SCENE_OT_me3_cutscene(bpy.types.Operator, ImportHelper, _CinematicOptions):
    bl_idname = "import_scene.me3_cutscene"
    bl_label = "Import Mass Effect Cutscene (.pcc)"
    bl_description = (
        "Import a Matinee cutscene from a .pcc: animated cameras with their field of view and depth of field, the director's "
        "cuts as camera markers on the timeline, the animated characters and props, the characters' light rigs, "
        "the ships, props and emitters the cutscene moves, shows and switches, and the material parameters and "
        "level lights it keys"
    )
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pcc"
    filter_glob: StringProperty(default="*.pcc", options={"HIDDEN"})

    cutscene: StringProperty(
        name="Cutscene",
        description=(
            "Name (or part of it) of the cutscene to import, e.g. ANIMCUTSCENE_proear_trial_reapers. "
            "Leave empty when the package has a single cutscene with cameras. "
            "The System Console lists the package's cutscenes"
        ),
        default="",
    )
    # Set by the sidebar's cutscene list, which has already picked the package and the cutscene:
    # show the options in a dialog instead of the file browser
    from_sidebar: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        if self.from_sidebar:
            return context.window_manager.invoke_props_dialog(
                self, width=460, title=f"Import Cutscene {self.cutscene}", confirm_text="Import", translate=False,
            )
        return ImportHelper.invoke(self, context, event)

    def draw(self, context):
        layout = self.layout
        if self.from_sidebar:
            draw_cinematic_intro(layout, (
                "Builds the cutscene in this scene: its cameras with the director's cuts as",
                "timeline markers, the characters and props it animates, and the lights and",
                "materials it changes. Lights and materials are keyed on the imported level.",
            ))
        else:
            layout.prop(self, "cutscene")
        draw_cinematic_options(layout, self)

    def execute(self, context):
        return _run_guarded(self, f"Importing {os.path.basename(self.filepath)}", lambda: self._import(context))

    def _import(self, context) -> set:
        resolver = resolver_for_file(context, self.filepath) if os.path.isfile(self.filepath) else get_context_resolver(context)
        pkg = resolver.get_package(self.filepath)
        if pkg is None:
            self.report({"ERROR"}, f"Failed to open {self.filepath}")
            return {"CANCELLED"}
        infos = list_cutscenes(pkg)
        with_cams = [i for i in infos if i.cameras]
        print(f"[ME3] {pkg.name}: {len(infos)} Matinee sequences, {len(with_cams)} with cameras")
        for i in with_cams:
            print(f"    {i.name}: {i.length:.1f} s, {i.cameras} cameras, {i.cuts} cuts")
        pick, cands = find_cutscene(infos, self.cutscene)
        if pick is None:
            if not cands:
                what = f"matches '{self.cutscene}'" if self.cutscene.strip() else "has cameras"
                self.report({"ERROR"}, f"No cutscene in {pkg.name} {what}. See System Console for the list.")
            else:
                shown = ", ".join(c.name for c in cands[:5]) + (", ..." if len(cands) > 5 else "")
                self.report({"ERROR"}, f"{len(cands)} cutscenes match; type one in Cutscene: {shown}")
            return {"CANCELLED"}
        with (
            resolver.collect_issues() as issues,
            resolver.hint_scope(map_hint_packages(pkg, resolver), tables_only=True),
            resolver.large_cache(),
        ):
            cs = parse_cutscene(pkg, pick.interp_uindex)
            stats = build_cutscene_cameras(
                pkg, cs, resolver, scene=context.scene,
                fit_scene_range=self.fit_scene_range, add_markers=self.camera_markers,
                depth_of_field=self.depth_of_field,
            )
            actors = None
            effects = None
            finder = ActorFinder(pkg, resolver)
            want_actors = self.characters or self.props
            if want_actors or self.moved_actors or self.effects:
                mat_builder = (
                    MaterialBuilder(resolver=resolver, max_texture_size=int(self.max_texture_size), import_textures=True)
                    if self.import_materials
                    else None
                )
                mesh_builder = MeshBuilder(resolver=resolver, mat_builder=mat_builder)
                if want_actors:
                    faces = _save_faces(self, resolver, mesh_builder)
                    actors = build_cutscene_actors(
                        pkg, cs, resolver, mesh_builder,
                        collection=stats.collection, scene=context.scene,
                        characters=self.characters, props=self.props, player=self.player,
                        placed=self.moved_actors, hide_level_copies=self.hide_level_copies, finder=finder,
                        player_faces=faces, gesturing=self.starting_poses or self.gestures,
                    )
                if self.moved_actors or self.effects:
                    effects = build_cutscene_effects(
                        pkg, cs, resolver, mesh_builder,
                        collection=stats.collection, scene=context.scene,
                        meshes=self.moved_actors, emitters=self.effects,
                        hide_level_copies=self.hide_level_copies, finder=finder,
                        built=actors.built if actors is not None else None,
                    )
            gestures = None
            if actors is not None and actors.armatures and (self.starting_poses or self.gestures):
                gestures = build_cutscene_gestures(
                    pkg, cs, resolver, actors.armatures, finder=finder, scene=context.scene,
                    poses=self.starting_poses, gestures=self.gestures,
                )
            lights = None
            if self.light_rigs and actors is not None and actors.armatures:
                lights = build_cutscene_lights(
                    pkg, cs, resolver, actors.armatures, collection=stats.collection, scene=context.scene,
                )
            keyed = None
            if self.keyed_materials or self.keyed_lights:
                keyed = build_cutscene_keyed(
                    pkg, cs, resolver, scene=context.scene,
                    materials=self.keyed_materials, lights=self.keyed_lights, finder=finder,
                )
        issues.print_report(f"{pkg.name} cutscene import")
        msg = _cinematic_message(cs.name, stats, actors, effects, lights, keyed)
        if gestures is not None:
            msg += _gesture_message(gestures.posed, gestures.poses_missing, gestures.gestures)
            if gestures.unbuilt:
                print(f"    gesture tracks with no actor here (spawned by the game, or not imported): {', '.join(gestures.unbuilt)}")
        _report_result(self, msg, issues)
        return {"FINISHED"}


def pick_start(starts, query: str):
    """The start action a conversation query names: a conversation name (exact, case ignored) or
    a start action's path, else a unique substring of either; an empty query takes the only
    conversation played on a stage. Several starts of one conversation: the first with a stage.
    Returns (start or None, candidates)."""
    q = query.strip().lower()
    staged = [s for s in starts if s.stage.actors or s.stage.tags]
    if not q:
        cands = staged
    else:
        cands = [s for s in starts if q in (s.conv_name.lower(), s.name.lower())]
        if not cands:
            cands = [s for s in starts if q in s.conv_path.lower() or q in s.name.lower()]
    convs = {s.conv_path.lower() for s in cands}
    if len(convs) == 1:
        best = next((s for s in cands if s.stage.actors or s.stage.tags), cands[0])
        return best, cands
    return None, cands


class IMPORT_SCENE_OT_me3_conversation(bpy.types.Operator, ImportHelper, _CinematicOptions):
    bl_idname = "import_scene.me3_conversation"
    bl_label = "Import Mass Effect Conversation (.pcc)"
    bl_description = (
        "Import a conversation from a level package: one line, or the conversation played through, on the stage "
        "it plays on, with the stage's cameras, the line's own cameras and cuts, the actors on the stage's marks "
        "in their starting poses, and the characters, props, lights and materials the line keys"
    )
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pcc"
    filter_glob: StringProperty(default="*.pcc", options={"HIDDEN"})

    conversation: StringProperty(
        name="Conversation",
        description=(
            "Name (or part of it) of the conversation, e.g. cat002_shuttle_ride_m_dlg, or of the Kismet action that "
            "starts it. Leave empty when the level starts a single conversation on a stage. The System Console lists "
            "the level's conversations"
        ),
        default="",
    )
    line: StringProperty(
        name="Line",
        description="The line to import: E<n> for entry n, R<n> for reply n. Empty: the conversation's first line",
        default="",
    )
    play_through: BoolProperty(
        name="Play Through",
        description=(
            "Import the conversation played through instead of one line: from its first line, taking the first "
            "branch at every choice (the game picks them by plot and by the player), lines back to back, each "
            "line's actors shown while it plays"
        ),
        default=False,
    )
    performers: BoolProperty(
        name="Actors on Marks",
        description=(
            "Stand the actors the conversation puts on the stage's marks (Node1 ...) on their mark, the player "
            "among them, when the line doesn't move them itself. In the first game, build the actors the line's "
            "gesture tracks name: the player on Node1, squad mates behind it, the owner and other characters "
            "where the level puts them"
        ),
        default=True,
    )
    from_sidebar: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    # The conversation's name, for the sidebar dialog (conversation holds its start action's path)
    title_name: StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        if self.from_sidebar:
            name = self.title_name or self.conversation
            what = f"line {self.line} of {name}" if self.line and not self.play_through else f"{name}, played through"
            return context.window_manager.invoke_props_dialog(
                self, width=460, title=f"Import {what}", confirm_text="Import", translate=False,
            )
        return ImportHelper.invoke(self, context, event)

    def draw(self, context):
        layout = self.layout
        if self.from_sidebar:
            if self.play_through:
                intro = (
                    "Builds the conversation from its first line, taking the first reply at every",
                    "choice, the lines back to back on the timeline: each line's cameras and cuts,",
                    "the actors on the stage's marks, and what each line animates and keys.",
                )
            else:
                intro = (
                    "Builds one line on the stage the conversation plays on: the stage's cameras,",
                    "the line's own cameras and cuts, the actors on the stage's marks in their",
                    "starting poses, and the characters, lights and materials the line keys.",
                )
            draw_cinematic_intro(layout, intro)
        else:
            col = layout.column(align=True)
            col.prop(self, "conversation")
            row = col.row(align=True)
            row.active = not self.play_through
            row.prop(self, "line")
            col.prop(self, "play_through")
        draw_cinematic_options(layout, self, conversation=True)

    def execute(self, context):
        return _run_guarded(self, f"Importing {os.path.basename(self.filepath)}", lambda: self._import(context))

    def _options(self) -> ConversationLineOptions:
        return ConversationLineOptions(
            depth_of_field=self.depth_of_field, camera_markers=self.camera_markers, fit_scene_range=self.fit_scene_range,
            characters=self.characters, props=self.props, player=self.player, moved_actors=self.moved_actors,
            effects=self.effects, hide_level_copies=self.hide_level_copies, light_rigs=self.light_rigs,
            keyed_materials=self.keyed_materials, keyed_lights=self.keyed_lights, performers=self.performers,
            starting_poses=self.starting_poses, gestures=self.gestures,
        )

    def _import(self, context) -> set:
        resolver = resolver_for_file(context, self.filepath) if os.path.isfile(self.filepath) else get_context_resolver(context)
        pkg = resolver.get_package(self.filepath)
        if pkg is None:
            self.report({"ERROR"}, f"Failed to open {self.filepath}")
            return {"CANCELLED"}
        starts = list_start_conversations(pkg)
        print(f"[ME3] {pkg.name}: {len(starts)} conversations started")
        for s in starts:
            stage = ", ".join(s.stage.tags) or ("bound" if s.stage.actors else "none")
            print(f"    {s.conv_name} (stage: {stage}) from {s.name}")
        start, cands = pick_start(starts, self.conversation)
        if start is None:
            if not cands:
                what = f"matches '{self.conversation}'" if self.conversation.strip() else "plays on a stage"
                self.report({"ERROR"}, f"No conversation of {pkg.name} {what}. See System Console for the list.")
            else:
                names = sorted({c.conv_name for c in cands})
                shown = ", ".join(names[:5]) + (", ..." if len(names) > 5 else "")
                self.report({"ERROR"}, f"{len(names)} conversations match; type one in Conversation: {shown}")
            return {"CANCELLED"}
        hit = find_conversation(resolver, pkg, start)
        if hit is None:
            self.report({"ERROR"}, f"{start.conv_path} not found (it should be in {pkg.name}_LOC_INT)")
            return {"CANCELLED"}
        conv_pkg, conv_exp = hit
        conv = parse_conversation(conv_pkg, conv_exp)
        path = conv.default_path()
        if self.play_through:
            nodes = path
        else:
            node = conv.node(self.line) if self.line.strip() else next((n for n in path if n.interp_uindex), None)
            if node is None and not self.line.strip():
                node = next(iter(conv.lines()), None)
            if node is None or not node.interp_uindex:
                why = f"{self.line} has no Matinee" if node is not None else (f"no line {self.line}" if self.line.strip() else "no line has a Matinee")
                self.report({"ERROR"}, f"{conv.name}: {why}")
                return {"CANCELLED"}
            nodes = [node]
        opt = self._options()
        with (
            resolver.collect_issues() as issues,
            resolver.hint_scope(map_hint_packages(pkg, resolver), tables_only=True),
            resolver.large_cache(),
        ):
            mesh_builder = None
            if self.characters or self.props or self.moved_actors or self.effects:
                mat_builder = (
                    MaterialBuilder(resolver=resolver, max_texture_size=int(self.max_texture_size), import_textures=True)
                    if self.import_materials
                    else None
                )
                mesh_builder = MeshBuilder(resolver=resolver, mat_builder=mat_builder)
            faces = _save_faces(self, resolver, mesh_builder) if mesh_builder is not None and (self.characters or self.props) else None
            if self.play_through:
                result = import_conversation_path(pkg, start, conv_pkg, conv, nodes, resolver, mesh_builder,
                                                  scene=context.scene, options=opt, player_faces=faces)
                lines = result.lines
            else:
                lines = [import_conversation_line(pkg, start, conv_pkg, conv, nodes[0], resolver, mesh_builder,
                                                  scene=context.scene, options=opt, player_faces=faces)]
        issues.print_report(f"{pkg.name} conversation import")
        for st in lines:
            print(f"[ME3] {st.cutscene.name} ({conv.speaker_name(conv.node(st.cutscene.name.rsplit('.', 1)[-1]))}, {st.cutscene.length:.1f} s)")
            msg = _conversation_line_message(st)
        if self.play_through:
            msg = f"Imported {conv.name} played through: {len(lines)} lines, {result.frames} frames"
            if not lines:
                msg += " (no line on the path has a Matinee)"
        _report_result(self, msg, issues)
        return {"FINISHED"}


def _conversation_line_message(st) -> str:
    """The report of one conversation line (details to the System Console)."""
    msg = _cinematic_message(st.cutscene.name, st.cameras, st.actors, st.effects, st.lights, st.keyed)
    if st.stage:
        print(f"    stage {st.stage}: {st.cameras.stage_cameras} stage cameras")
    elif st.stage_missing:
        print(f"    no stage: {st.stage_missing}")
    if st.cameras.missing_stage_cameras:
        print(f"    stage cameras the stage doesn't have (the previous camera stays live): {', '.join(st.cameras.missing_stage_cameras)}")
    p = st.performers
    if p is not None:
        built = p.characters + p.stand_ins + p.props
        on_marks = [n for n in built if st.performer_marks.get(n, n)]
        placed = [n for n in built if n not in on_marks]
        if on_marks:
            msg += f", {len(on_marks)} on the stage's marks"
            shown = [n if st.performer_marks.get(n, n) == n else f"{n} ({st.performer_marks[n]})" for n in on_marks]
            print(f"    on the stage's marks: {', '.join(shown)}")
        if placed:
            msg += f", {len(placed)} where the level puts them"
            print(f"    performers where the level puts them: {', '.join(placed)}")
        if p.squad:
            print(f"    squad mates on the stage's marks (their henchman package's model; in the first game, their appearance): {', '.join(p.squad)}")
        if p.runtime or p.missing:
            print(f"    performers given at runtime or not found: {', '.join(p.runtime + p.missing)}")
    if st.squad_left_out:
        print(f"    squad mates the line names past the party's two (left out): {', '.join(st.squad_left_out)}")
    return msg + _gesture_message(st.posed, st.poses_missing, st.gestures)


def _gesture_message(posed, poses_missing, gs) -> str:
    """What a cinematic import's gesture tracks did, for its one-line report (details to the
    System Console)."""
    msg = ""
    if posed:
        msg += f", {posed} starting poses"
    if poses_missing:
        print(f"    starting poses not found: {', '.join(poses_missing)}")
    if gs is not None and gs.strips:
        msg += f", {gs.strips} gestures on {gs.actors} actors"
    if gs is not None and gs.missing:
        print(f"    gesture sequences not found: {', '.join(gs.missing)}")
    if gs is not None and gs.alternatives:
        print(f"    alternative gesture tracks left out (the first plays): {', '.join(gs.alternatives)}")
    return msg


def list_conversations_into(context, src: str) -> tuple:
    """Fill the scene's conversation list with the conversations level package `src` starts.
    Returns (level, message) as list_cutscenes_into."""
    props = context.scene.me3_props
    src = bpy.path.abspath(src.strip())
    if not src:
        return "ERROR", "Choose a level package first"
    resolver, pkg = _open_package(context, src)
    if pkg is None:
        return "ERROR", f"Package not found: {src}"
    starts = list_start_conversations(pkg)
    props.conversation_items.clear()
    props.conv_line_items.clear()
    seen = set()
    for s in starts:
        key = (s.conv_path.lower(), tuple(s.stage.actors), tuple(s.stage.tags))
        if key in seen:
            continue
        seen.add(key)
        it = props.conversation_items.add()
        it.name = s.conv_name
        it.start = s.name
        if s.stage.tags:
            it.stage = s.stage.tags[0]
        elif s.stage.actors:
            exp = pkg.get_export(s.stage.actors[0]) if s.stage.actors[0] > 0 else None
            it.stage = (f"{exp.object_name}_{exp.object_number - 1}" if exp.object_number > 0 else exp.object_name) if exp else "bound"
        try:
            hit = find_conversation(resolver, pkg, s)
            if hit is not None:
                conv = parse_conversation(*hit)
                it.lines = len(conv.lines())
                it.path_lines = sum(1 for n in conv.default_path() if n.interp_uindex)
        except Exception as ex:
            note_issue(resolver, "conversation", s.conv_path, ex)
    props.conversation_package_loaded = src if os.path.isfile(src) else (pkg.path if os.path.isfile(pkg.path) else pkg.name)
    props.conversation_package_name = pkg.name
    items = props.conversation_items
    first = next((i for i, it in enumerate(items) if it.stage and it.lines), 0)
    props.active_conversation_index = first  # fills the line list
    staged = sum(1 for it in items if it.stage)
    return "INFO", f"{pkg.name}: {len(items)} conversations, {staged} on a stage"


class ME3_OT_list_conversations(bpy.types.Operator):
    bl_idname = "me3.list_conversations"
    bl_label = "List Conversations"
    bl_description = "List the conversations the chosen level starts, with the stage they play on and their lines"

    def execute(self, context):
        return _run_guarded(self, "Listing conversations", lambda: self._list(context))

    def _list(self, context) -> set:
        level, msg = list_conversations_into(context, context.scene.me3_props.conversation_package)
        self.report({level}, msg)
        return {"FINISHED"} if level == "INFO" else {"CANCELLED"}


def refresh_conversation_lines(context) -> None:
    """Fill the line list with the picked conversation's lines (speaker, length, on the default path)."""
    props = context.scene.me3_props
    props.conv_line_items.clear()
    i = props.active_conversation_index
    if not (0 <= i < len(props.conversation_items)) or not props.conversation_package_loaded:
        return
    item = props.conversation_items[i]
    resolver, pkg = _open_package(context, props.conversation_package_loaded)
    if pkg is None:
        return
    start = next((s for s in list_start_conversations(pkg) if s.name == item.start), None)
    hit = find_conversation(resolver, pkg, start) if start is not None else None
    if hit is None:
        return
    c_pkg = hit[0]
    conv = parse_conversation(*hit)
    on_path = {(n.kind, n.index) for n in conv.default_path()}
    from ..me3_io.properties import parse_export_properties

    for n in conv.lines():
        it = props.conv_line_items.add()
        it.name = n.label
        it.speaker = conv.speaker_name(n)
        it.on_path = (n.kind, n.index) in on_path
        try:
            it.length = float(parse_export_properties(c_pkg, c_pkg.get_export(n.interp_uindex))[0].get("InterpLength", 0.0) or 0.0)
        except Exception:
            it.length = 0.0
    props.active_conv_line_index = 0


class ME3_OT_list_anim_sequences(bpy.types.Operator):
    bl_idname = "me3.list_anim_sequences"
    bl_label = "List Sequences"
    bl_description = "List the AnimSets and sequences in the chosen package so you can pick which to import"

    def execute(self, context):
        return _run_guarded(self, "Listing sequences", lambda: self._list(context))

    def _list(self, context) -> set:
        level, msg = list_anim_sequences_into(context, context.scene.me3_props.anim_package, fresh=True)
        self.report({level}, msg)
        return {"FINISHED"} if level == "INFO" else {"CANCELLED"}


# Sequence lists by (resolver, package, sets): switching between characters lists them again at once
_SEQ_LISTS: dict = {}
_MAX_SEQ_LISTS = 32


def list_anim_sequences_into(context, src: str, only_sets: Optional[set] = None, fresh: bool = False) -> tuple:
    """Fill the scene's sequence list with every set of `src` (a .pcc path or a package name):
    its AnimSets and loose sets, or those of `only_sets` (AnimSetInfo.uindex); from the list kept
    of it, unless `fresh`. Returns (level, message): level is 'INFO' or 'ERROR'."""
    props = context.scene.me3_props
    src = bpy.path.abspath(src.strip())
    if not src:
        return "ERROR", "Choose an animation package (.pcc path or package name) first."
    resolver, pkg = _open_package(context, src)
    if pkg is None:
        return "ERROR", f"Package not found: {src}"
    key = (id(resolver), pkg.name.lower(), frozenset(only_sets) if only_sets is not None else None)
    listed = None if fresh else _SEQ_LISTS.get(key)
    if listed is None:
        sets = list_anim_sets(pkg, resolver=resolver)
        if only_sets is not None:
            sets = [a for a in sets if a.uindex in only_sets]
        rows = [
            (aset.name, aset.uindex, seq.sequence_name, seq.num_frames, seq.length, seq.rate_scale)
            for aset in sets
            for seq in aset.sequences
        ]
        listed = (len(sets), rows)
        _SEQ_LISTS[key] = listed
        while len(_SEQ_LISTS) > _MAX_SEQ_LISTS:
            _SEQ_LISTS.pop(next(iter(_SEQ_LISTS)))
    n_sets, rows = listed
    props.anim_items.clear()
    for set_name, uindex, sequence, num_frames, length, rate_scale in rows:
        it = props.anim_items.add()
        it.name = f"{set_name}.{sequence}"
        it.anim_set = set_name
        it.anim_set_uindex = uindex
        it.sequence = sequence
        it.num_frames = num_frames
        it.length = length
        it.rate_scale = rate_scale
    props.anim_package_loaded = src
    props.anim_package_name = pkg.name
    props.active_anim_index = -1  # nothing picked: picking a sequence previews it
    return "INFO", f"{pkg.name}: {n_sets} animation sets, {len(rows)} sequences"


def list_cutscenes_into(context, src: str) -> tuple:
    """Fill the scene's cutscene list from `src` (a .pcc path or a package name). Returns
    (level, message): level is 'INFO' or 'ERROR'."""
    props = context.scene.me3_props
    src = bpy.path.abspath(src.strip())
    if not src:
        return "ERROR", "Choose a cutscene package first"
    _, pkg = _open_package(context, src)
    if pkg is None:
        return "ERROR", f"Package not found: {src}"
    infos = list_cutscenes(pkg)
    props.cutscene_items.clear()
    for info in infos:
        it = props.cutscene_items.add()
        it.name = info.name
        it.length = info.length
        it.groups = info.groups
        it.cameras = info.cameras
        it.cuts = info.cuts
    # The import reads the file the list came from: a path when there is one on disk, else the
    # name (a package inside a DLC archive), which the import looks up in the install
    if os.path.isfile(src):
        props.cutscene_package_loaded = src
    else:
        props.cutscene_package_loaded = pkg.path if os.path.isfile(pkg.path) else pkg.name
    props.cutscene_package_name = pkg.name
    props.active_cutscene_index = next((i for i, info in enumerate(infos) if info.cameras), 0)
    n_cams = sum(1 for info in infos if info.cameras)
    return "INFO", f"{pkg.name}: {len(infos)} Matinee sequences, {n_cams} with cameras"


class ME3_OT_list_cutscenes(bpy.types.Operator):
    bl_idname = "me3.list_cutscenes"
    bl_label = "List Cutscenes"
    bl_description = "List the Matinee cutscenes in the chosen package with their length, cameras and cuts"

    def execute(self, context):
        return _run_guarded(self, "Listing cutscenes", lambda: self._list(context))

    def _list(self, context) -> set:
        level, msg = list_cutscenes_into(context, context.scene.me3_props.cutscene_package)
        self.report({level}, msg)
        return {"FINISHED"} if level == "INFO" else {"CANCELLED"}


_SELECT_ITEMS = (
    ("ALL", "All", "Tick every shown item"),
    ("NONE", "None", "Untick every shown item"),
    ("INVERT", "Invert", "Flip the tick of every shown item"),
)


def _tick_shown(items, filter_text: str, action: str) -> None:
    text = filter_text.strip().lower()
    for it in items:
        if text and text not in it.name.lower():
            continue
        it.selected = True if action == "ALL" else False if action == "NONE" else not it.selected


class ME3_OT_select_anim_sequences(bpy.types.Operator):
    bl_idname = "me3.select_anim_sequences"
    bl_label = "Select Sequences"
    bl_description = "Tick or untick the sequences shown by the filter"
    bl_options = {"INTERNAL", "UNDO"}

    action: EnumProperty(items=_SELECT_ITEMS, default="ALL")

    def execute(self, context):
        props = context.scene.me3_props
        _tick_shown(props.anim_items, props.anim_filter, self.action)
        return {"FINISHED"}


class ME3_OT_select_sublevels(bpy.types.Operator):
    bl_idname = "me3.select_sublevels"
    bl_label = "Select Sub-Levels"
    bl_description = "Tick or untick the streaming sub-levels shown by the filter"
    bl_options = {"INTERNAL", "UNDO"}

    action: EnumProperty(items=_SELECT_ITEMS, default="ALL")

    def execute(self, context):
        props = context.scene.me3_props
        _tick_shown(props.sublevel_items, props.sublevel_filter, self.action)
        return {"FINISHED"}


class ME3_OT_list_sublevels(bpy.types.Operator):
    bl_idname = "me3.list_sublevels"
    bl_label = "Reload Sub-Levels"
    bl_description = "Re-read the selected level's streaming sub-levels and reset the ticks"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        refresh_sublevel_list(context, force=True)
        return {"FINISHED"}


class ME3_OT_import_anim_sequences(bpy.types.Operator):
    bl_idname = "me3.import_anim_sequences"
    bl_label = "Import Ticked Sequences"
    bl_description = "Import the ticked sequences as Actions on the active Armature"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        return _run_guarded(self, "Importing animations", lambda: self._import(context))

    def _import(self, context) -> set:
        props = context.scene.me3_props
        selection: dict[int, set[str]] = {}
        for it in props.anim_items:
            if it.selected:
                selection.setdefault(it.anim_set_uindex, set()).add(it.sequence)
        if not selection:
            self.report({"ERROR"}, "No sequences ticked.")
            return {"CANCELLED"}
        arm_obj = _target_armature(context)
        if arm_obj is None:
            self.report({"ERROR"}, _NO_ARMATURE_MSG)
            return {"CANCELLED"}
        resolver, pkg = _open_package(context, props.anim_package_loaded)
        if pkg is None:
            self.report({"ERROR"}, f"Package not found: {props.anim_package_loaded}")
            return {"CANCELLED"}
        settings = get_settings(context)
        imported, already, issues = _import_sequences(
            context,
            arm_obj,
            pkg,
            resolver,
            selection=selection,
            apply_rate_scale=settings.anim_apply_rate_scale,
            fit_scene_range=settings.anim_fit_scene_range,
            push_to_nla=settings.anim_push_to_nla,
        )
        _report_result(self, _imported_message(imported, already, arm_obj), issues)
        return {"FINISHED"}
