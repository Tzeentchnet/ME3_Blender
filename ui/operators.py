"""Blender 5.2 operators for importing Mass Effect Levels, Models, Animations and Cutscenes."""

from __future__ import annotations

import math
import os
import traceback
from typing import Optional

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

from ..blender_import.anim_builder import build_action_on_armature, push_action_to_nla
from ..blender_import.cutscene_builder import (
    ActorFinder,
    build_cutscene_actors,
    build_cutscene_cameras,
    build_cutscene_effects,
    build_cutscene_keyed,
    build_cutscene_lights,
    save_player_faces,
)
from ..blender_import.level_builder import LevelImportOptions, exclude_from_view_layer, import_level_package
from ..blender_import.material_builder import MaterialBuilder
from ..blender_import.mesh_builder import EmptyMeshError, MeshBuilder
from ..me3_io.animation import list_anim_sets, parse_anim_set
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
from ..me3_io.level import parse_streaming_levels, select_streaming_levels
from ..me3_io.matinee import find_cutscene, list_cutscenes, parse_cutscene
from ..me3_io.skeletal_mesh import resolve_skeletal_mesh_parents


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


def get_me3_root(context: Optional[bpy.types.Context] = None) -> str:
    """Resolve the game install folder: scene setting, then add-on preference, then auto-detect.

    Returns '' when nothing is configured or found.
    """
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
    return detect_me3_root(get_game(ctx))


_NO_ROOT_MSG = (
    "Game folder not set. Set 'Game Directory' in the Mass Explorer sidebar tab "
    "or 'Game Installation Path' in the add-on Preferences."
)


def get_resolver(me3_root: str, game: str = "") -> AssetResolver:
    """The cached resolver of the game under `me3_root`; `game` picks one of a Legendary
    Edition folder's three ('' for the default, see me3_io.game.pick_install)."""
    norm = os.path.normpath(me3_root) if me3_root else ""
    inst = pick_install(norm, game) if norm else None
    key = (norm, inst.profile.key if inst is not None else (game or "").upper())
    res = _RESOLVER_CACHE.get(key)
    if res is None:
        res = AssetResolver(norm, game=key[1])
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


BAKED_LIGHTING_DESC = (
    "Import the game's baked light-maps onto level meshes, for the in-game look without re-lighting. "
    "Lights already baked into them stop lighting light-mapped meshes (light linking). Needs materials"
)
HIDE_VOLUMETRICS_DESC = (
    "Hide light shafts, glow shells and fog sheets in the viewport (the outliner's eye; Alt+H "
    "shows them again). They still render"
)
TERRAIN_DESC = "Build Terrain actors (the first game's uncharted worlds) as meshes, their layers blended by the game's weight maps"
TERRAIN_FULL_DESC = (
    "Keep every vertex of large terrains, and all of their foliage. Off, grids over about a million "
    "vertices keep every second (or fourth) vertex: the first game's 2049 x 2049 grids become "
    "1025 x 1025, and a terrain's foliage is thinned to a million instances"
)
FOLIAGE_DESC = (
    "Import foliage as Geometry Nodes instances: the meshes terrain layers scatter (grass, ferns, "
    "rocks; placed by the game's rules, as the game makes them at run time) and the instances "
    "FoliageFactory volumes store (the third game; exact). With Full Detail off, a terrain gets at "
    "most a million instances"
)
HIDE_LIGHTS_DESC = (
    "Hide point and spot lights in the viewport (the outliner's eye; Alt+H shows them again). "
    "Hidden lights don't light Material Preview or Rendered shading, but still light final renders"
)
MESH_NAMES_DESC = (
    "Name static mesh objects after their mesh (Water_RetinerWall02) instead of their actor "
    "(StaticMeshActor_SMC_1399). The actor name is kept in the me3_actor custom property"
)
INCLUDE_HIDDEN_DESC = (
    "Also import actors hidden at level start (mostly props Kismet shows during scenes). "
    "They go into an excluded <level>_Hidden collection"
)
IGNORE_CHARACTERS_DESC = (
    "Skip character actors (pawns and cinematic stunt actors with a character rig) together with "
    "their heads, hair, headgear and held props. Skeletal props such as doors are still imported"
)
AMBIENT_POSES_DESC = (
    "Loop the idle each placed character plays in the game instead of its reference pose: the pose "
    "of its ambient performance (arms crossed, typing at a console, an omni-tool scan) or its default "
    "pose in the third game, a lite pawn's anim tree idle in the second, the pose a looping Matinee "
    "vignette gives it (crew at their stations, guards at the ready) in any. The idle must be cooked "
    "into the map. Also closes shuttle doors and settles other skeletal props that have a default pose"
)
CINEMATIC_STAGES_DESC = (
    "Cinematic BioStage rigs (the armatures conversations and cutscenes play on), anything attached to "
    "them, and each stage's cameras and performer marks"
)
CINEMATIC_STAGES_ITEMS = (
    ("IMPORT", "Import", "Import BioStage rigs, their cameras and marks with the rest of the level"),
    ("HIDE", "Hide", "Put BioStage rigs, their cameras and marks in an excluded <level>_Stages collection: out "
     "of the viewport and renders until you tick it in the outliner"),
    ("SKIP", "Skip", "Leave BioStage rigs, their cameras and marks out of the import"),
)

TEX_SIZE_ITEMS = (
    ("512", "512 px (Fast)", "Cap imported textures at 512 px"),
    ("1024", "1024 px (Balanced)", "Cap imported textures at 1024 px"),
    ("2048", "2048 px (High)", "Cap imported textures at 2048 px"),
    ("4096", "4096 px (Max)", "Cap imported textures at 4096 px"),
)


class ME3_OT_scan_install(bpy.types.Operator):
    bl_idname = "me3.scan_install"
    bl_label = "Scan Game Installation"
    bl_description = "Index CookedPCConsole and DLC packages/TFCs from the game directory"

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
        _RESOLVER_CACHE.pop((norm, inst.profile.key), None)
        res = get_resolver(norm, game)
        biop, subs = res.list_level_packages()

        props = context.scene.me3_props
        props.level_items.clear()
        props.sublevel_items.clear()
        props.sublevel_parent = ""
        for name in biop:
            it = props.level_items.add()
            it.name = res.display_name(name)
            it.kind = res.game.level_kind(name)
        for name in subs:
            it = props.level_items.add()
            it.name = res.display_name(name)
            it.kind = res.game.level_kind(name)
        props.active_level_index = 0
        refresh_sublevel_list(context)
        self.report(
            {"INFO"},
            f"{res.game.title}: indexed {len(res.pcc_index)} PCCs, {len(biop)} persistent levels, {len(subs)} sub-levels",
        )
        return {"FINISHED"}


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
        refs = (
            select_streaming_levels(parse_streaming_levels(pkg), pkg.name, game=resolver.game)
            if pkg is not None
            else []
        )
    except Exception as ex:
        print(f"[ME3] Could not list streaming levels of {item.name}: {type(ex).__name__}: {ex}")
        return
    for ref in refs:
        low = ref.package_name.lower()
        sub = props.sublevel_items.add()
        sub.name = resolver.display_name(ref.package_name)
        sub.kind = resolver.game.level_kind(ref.package_name)
        sub.found = low in resolver.pcc_index
        sub.selected = sub.found and (props.include_design_levels or not resolver.game.is_design_level(low))


def sublevel_filter_for(props, item) -> Optional[frozenset]:
    """Ticked sub-levels for an import of `item`, or None when the checklist doesn't apply."""
    if item.kind not in PERSISTENT_KINDS or props.sublevel_parent != item.name.lower() or not props.sublevel_items:
        return None
    return frozenset(s.name.lower() for s in props.sublevel_items if s.selected)


class ME3_OT_import_selected_level(bpy.types.Operator):
    bl_idname = "me3.import_selected_level"
    bl_label = "Import Selected Level"
    bl_description = "Import the selected level and its streaming sub-levels"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.me3_props
        item = _active_level_item(props)
        if item is None:
            self.report({"ERROR"}, "No level selected; click Scan Game Installation first.")
            return {"CANCELLED"}
        me3_root = get_me3_root(context)
        if not me3_root:
            self.report({"ERROR"}, _NO_ROOT_MSG)
            return {"CANCELLED"}
        resolver = get_resolver(me3_root, get_game(context))
        opts = LevelImportOptions(
            import_streaming_levels=props.import_streaming_levels,
            include_design_levels=props.include_design_levels,
            import_static_meshes=props.import_static_meshes,
            import_skeletal_meshes=props.import_skeletal_meshes,
            import_lights=props.import_lights,
            ignore_characters=props.ignore_characters,
            ambient_poses=props.ambient_poses,
            include_hidden=props.include_hidden,
            cinematic_stages=props.cinematic_stages,
            import_materials=props.import_materials,
            import_textures=props.import_materials,
            max_texture_size=int(props.max_texture_size),
            baked_lighting=props.baked_lighting,
            hide_volumetrics=props.hide_volumetrics,
            hide_lights=props.hide_lights,
            import_terrain=props.import_terrain,
            terrain_full_detail=props.terrain_full_detail,
            import_foliage=props.import_foliage,
            mesh_names=props.mesh_names,
            streaming_level_filter=sublevel_filter_for(props, item),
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

        filt = self.name_filter.strip().lower()
        sm_exps = (
            [e for e in pkg.find_exports_by_class("StaticMesh") if not filt or filt in e.object_name.lower()]
            if self.import_static
            else []
        )
        sk_exps = (
            [e for e in pkg.find_exports_by_class("SkeletalMesh") if not filt or filt in e.object_name.lower()]
            if self.import_skeletal
            else []
        )

        col = bpy.data.collections.new(f"{pkg.name}_Models")
        context.scene.collection.children.link(col)

        mat_builder = (
            MaterialBuilder(resolver=resolver, max_texture_size=int(self.max_texture_size), import_textures=True)
            if self.import_materials
            else None
        )
        mesh_builder = MeshBuilder(resolver=resolver, mat_builder=mat_builder)

        wm = context.window_manager
        wm.progress_begin(0, max(1, len(sm_exps) + len(sk_exps)))
        try:
            with resolver.collect_issues() as issues:
                sm_cnt, static_hidden = self._import_static(context, pkg, col, sm_exps, bool(sk_exps), mesh_builder, wm)
                sk_cnt = self._import_skeletal(pkg, col, sk_exps, resolver, mesh_builder, wm, len(sm_exps))
        finally:
            wm.progress_end()

        issues.print_report(f"{pkg.name} models import")
        msg = f"Imported {sm_cnt} StaticMeshes and {sk_cnt} SkeletalMeshes from {pkg.name}"
        if static_hidden:
            msg += " (StaticMeshes are in the hidden _EffectMeshes collection)"
        _report_result(self, msg, issues)
        return {"FINISHED"}

    def _import_static(self, context, pkg, col, sm_exps, has_skeletal, mesh_builder, wm):
        if not sm_exps:
            return 0, False
        static_col = col
        hidden = False
        if self.hide_static_with_skeletal and has_skeletal:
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

    def _import_skeletal(self, pkg, col, sk_exps, resolver, mesh_builder, wm, progress_base) -> int:
        if not sk_exps:
            return 0
        sk_by_uid = {e.uindex: e for e in sk_exps}
        parent_map = (
            resolve_skeletal_mesh_parents(pkg, resolver=resolver)
            if self.link_attachments and len(sk_exps) > 1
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
                )
                built_armatures[exp.uindex] = arm_obj
                count += 1
            except EmptyMeshError:
                continue
            except Exception as ex:
                note_issue(resolver, "skeletal mesh", f"{pkg.name}.{exp.object_name}", ex)
                continue
            if self.import_sockets:
                try:
                    mesh_builder.add_sockets(arm_obj, pkg, exp, col)
                except Exception as ex:
                    note_issue(resolver, "sockets", f"{pkg.name}.{exp.object_name}", ex)
        return count


PUSH_TO_NLA_DESC = (
    "Also put each imported Action on its own muted NLA track, so a batch can be browsed and blended "
    "in the NLA editor"
)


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
    """Build an Action per sequence. `selection` maps AnimSet export index -> sequence names to import.

    Returns (number imported, IssueLog).
    """
    filt = name_filter.strip().lower()
    imported = 0
    last_action = None
    with resolver.collect_issues() as issues:
        for exp in pkg.find_exports_by_class("AnimSet"):
            if limit > 0 and imported >= limit:
                break
            only = None
            if selection is not None:
                only = selection.get(exp.uindex)
                if not only:
                    continue
            try:
                aset = parse_anim_set(pkg, exp, resolver=resolver, only=only)
            except Exception as ex:
                note_issue(resolver, "AnimSet", f"{pkg.name}.{exp.object_name}", ex)
                continue
            for seq in aset.sequences:
                sname = seq.sequence_name or seq.name
                if filt and filt not in sname.lower():
                    continue
                try:
                    last_action = build_action_on_armature(
                        seq,
                        arm_obj,
                        use_translation_bones=aset.use_translation_bones,
                        anim_set_name=aset.name,
                        apply_rate_scale=apply_rate_scale,
                    )
                    if push_to_nla:
                        push_action_to_nla(arm_obj, last_action)
                except Exception as ex:
                    note_issue(resolver, "animation", f"{exp.object_name}.{sname}", ex)
                    continue
                imported += 1
                if limit > 0 and imported >= limit:
                    break

    if last_action is not None and fit_scene_range:
        context.scene.frame_start = int(last_action.frame_range[0])
        context.scene.frame_end = int(math.ceil(last_action.frame_range[1]))
    issues.print_report(f"{pkg.name} animation import")
    return imported, issues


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
        imported, issues = _import_sequences(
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
        _report_result(self, f"Imported {imported} animation actions onto {arm_obj.name}", issues)
        return {"FINISHED"}


class IMPORT_SCENE_OT_me3_cutscene(bpy.types.Operator, ImportHelper):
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
            "that play gestures (they stand in their reference pose). Actors attached to them come along. "
            "Characters and Props above still decide which skeletal actors are imported"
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
    # Set by the sidebar's cutscene list, which has already picked the package and the cutscene:
    # show the options in a dialog instead of the file browser
    from_sidebar: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        if self.from_sidebar:
            return context.window_manager.invoke_props_dialog(
                self, width=420, title=f"Import {self.cutscene}", confirm_text="Import", translate=False,
            )
        return ImportHelper.invoke(self, context, event)

    def execute(self, context):
        return _run_guarded(self, f"Importing {os.path.basename(self.filepath)}", lambda: self._import(context))

    def _import(self, context) -> set:
        resolver = resolver_for_file(context, self.filepath)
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
        with resolver.collect_issues() as issues, resolver.large_cache():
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
                    faces = None
                    if self.player_save.strip() and self.player != "NONE":
                        save = bpy.path.abspath(self.player_save.strip())
                        faces = save_player_faces(save, resolver, mesh_builder)
                        want = "HMF" if self.player == "FEMALE" else "HMM"
                        if faces and want not in faces:
                            note_issue(
                                resolver, "save morph head", os.path.basename(save),
                                ValueError(f"the save's Shepard is {'female' if 'HMF' in faces else 'male'}: the stand-in keeps the default face"),
                            )
                    actors = build_cutscene_actors(
                        pkg, cs, resolver, mesh_builder,
                        collection=stats.collection, scene=context.scene,
                        characters=self.characters, props=self.props, player=self.player,
                        placed=self.moved_actors, hide_level_copies=self.hide_level_copies, finder=finder,
                        player_faces=faces,
                    )
                if self.moved_actors or self.effects:
                    effects = build_cutscene_effects(
                        pkg, cs, resolver, mesh_builder,
                        collection=stats.collection, scene=context.scene,
                        meshes=self.moved_actors, emitters=self.effects,
                        hide_level_copies=self.hide_level_copies, finder=finder,
                        built=actors.built if actors is not None else None,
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
        msg = f"Imported {cs.name}: {stats.cameras} cameras, {stats.markers} cuts, {stats.frames} frames"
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
                ("in their reference pose (the game picks their gestures at runtime)", actors.posed),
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
        _report_result(self, msg, issues)
        return {"FINISHED"}


class ME3_OT_list_anim_sequences(bpy.types.Operator):
    bl_idname = "me3.list_anim_sequences"
    bl_label = "List Sequences"
    bl_description = "List the AnimSets and sequences in the chosen package so you can pick which to import"

    def execute(self, context):
        return _run_guarded(self, "Listing sequences", lambda: self._list(context))

    def _list(self, context) -> set:
        props = context.scene.me3_props
        src = bpy.path.abspath(props.anim_package.strip())
        if not src:
            self.report({"ERROR"}, "Choose an animation package (.pcc path or package name) first.")
            return {"CANCELLED"}
        resolver, pkg = _open_package(context, src)
        if pkg is None:
            self.report({"ERROR"}, f"Package not found: {src}")
            return {"CANCELLED"}
        sets = list_anim_sets(pkg, resolver=resolver)
        props.anim_items.clear()
        for aset in sets:
            for seq in aset.sequences:
                it = props.anim_items.add()
                it.name = f"{aset.name}.{seq.sequence_name}"
                it.anim_set = aset.name
                it.anim_set_uindex = aset.uindex
                it.sequence = seq.sequence_name
                it.num_frames = seq.num_frames
                it.length = seq.length
                it.rate_scale = seq.rate_scale
        props.anim_package_loaded = src
        props.active_anim_index = 0
        n = len(props.anim_items)
        self.report({"INFO"}, f"{pkg.name}: {len(sets)} AnimSets, {n} sequences")
        return {"FINISHED"}


class ME3_OT_list_cutscenes(bpy.types.Operator):
    bl_idname = "me3.list_cutscenes"
    bl_label = "List Cutscenes"
    bl_description = "List the Matinee cutscenes in the chosen package with their length, cameras and cuts"

    def execute(self, context):
        return _run_guarded(self, "Listing cutscenes", lambda: self._list(context))

    def _list(self, context) -> set:
        props = context.scene.me3_props
        src = bpy.path.abspath(props.cutscene_package.strip())
        if not src:
            self.report({"ERROR"}, "Choose a cutscene package (.pcc path or package name) first.")
            return {"CANCELLED"}
        _, pkg = _open_package(context, src)
        if pkg is None:
            self.report({"ERROR"}, f"Package not found: {src}")
            return {"CANCELLED"}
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
        props.active_cutscene_index = next((i for i, info in enumerate(infos) if info.cameras), 0)
        n_cams = sum(1 for info in infos if info.cameras)
        self.report({"INFO"}, f"{pkg.name}: {len(infos)} Matinee sequences, {n_cams} with cameras")
        return {"FINISHED"}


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
        imported, issues = _import_sequences(
            context,
            arm_obj,
            pkg,
            resolver,
            selection=selection,
            apply_rate_scale=props.anim_apply_rate_scale,
            fit_scene_range=props.anim_fit_scene_range,
            push_to_nla=props.anim_push_to_nla,
        )
        _report_result(self, f"Imported {imported} animation actions onto {arm_obj.name}", issues)
        return {"FINISHED"}
