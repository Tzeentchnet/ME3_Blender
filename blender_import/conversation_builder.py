"""Import a conversation line: a cutscene played on a cinematic stage (me3_io.conversation).

The line is a Matinee in the level's `_LOC_` package. It is built by the cutscene builders, with
what the conversation's start action and stage add:

* the stage: its cameras (on the stage mesh's camera bones, in the reference pose, times the
  stage's placement in the level), which the line's view cuts to (StageShots); the stage is what
  `IMF_AnchorObject` Move keys sit on, standing in for the line's empty Anchor link;
* the actors: groups that find their actor as Owner or Node1 ... get the one the start action
  binds there (the player, a level actor, or a squad mate given at runtime); tagged actors are
  looked for in the level package first, then the rest of the map;
* the performers: the actors the start action puts on the stage's marks (Node1 ...) that the line
  itself doesn't move are placed on their mark, facing down its +X;
* gesture tracks (gesture_builder): each track's starting pose holds on the actor it names (Owner,
  Node2 and the squad mates' tags mapped to the groups built for them), and its keyed gestures
  and pose changes play over it. The poses come from the BioDynamicAnimSets in the `_LOC_`
  package.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

import bpy
import mathutils

from ..me3_io.appearance import is_pawn_type
from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.conversation import (
    Conversation,
    ConvNode,
    StartConversation,
    conversation_groups,
    performer_for,
    node_of,
    stage_actor,
    view_cuts,
)
from ..me3_io.diagnostics import note_issue
from ..me3_io.level import compose_ue3_matrix, mul_ue3_row_matrices
from ..me3_io.matinee import (
    CurvePoint,
    Cutscene,
    GroupBinding,
    InterpCurve,
    InterpGroup,
    InterpTrack,
    actor_placement,
    find_tagged_actor,
    parse_cutscene,
)
from ..me3_io.package import ME3Package
from ..me3_io.skeletal_mesh import parse_skeletal_mesh
from ..me3_io.stage import StageCamera, camera_frame, mark_placement, ref_bone_frames, stage_cameras
from .coords import ue3_matrix_to_blender
from .cutscene_builder import (
    CAMERA_FROM_ACTOR,
    ActorFinder,
    CutsceneActorStats,
    CutsceneEffectStats,
    CutsceneImportStats,
    CutsceneKeyedStats,
    CutsceneLightStats,
    StageShots,
    build_cutscene_actors,
    build_cutscene_cameras,
    build_cutscene_effects,
    build_cutscene_keyed,
    build_cutscene_lights,
)
from .gesture_builder import GestureStats, play_gestures, starting_poses
from .mesh_builder import MeshBuilder

Matrix = Tuple[float, ...]


# ---------------------------------------------------------------------------
# The stage
# ---------------------------------------------------------------------------


@dataclass
class StageRig:
    """A placed BioStage: where its bones are in the world, and its cameras."""

    name: str  # the stage actor's name (BioStage_2)
    pkg: ME3Package
    uid: int
    actor_matrix: Matrix  # the actor's Location and Rotation: what anchored Move keys sit on
    bones: Dict[str, Tuple[str, Matrix]]  # lower-cased bone name -> (name, UE3 world matrix)
    cameras: Dict[str, StageCamera]  # lower-cased tag -> camera
    # lower-cased tag -> the camera's world matrix with its deltas (camera_frame); else its bone's
    camera_frames: Dict[str, Matrix] = field(default_factory=dict)

    def shots(self, cuts, objects: Optional[Dict[str, bpy.types.Object]] = None) -> StageShots:
        """The stage cameras for a line's view cuts, as StageShots for build_cutscene_cameras;
        `objects` shares the cameras built between lines."""
        cams: Dict[str, Tuple[mathutils.Matrix, StageCamera]] = {}
        for key, cam in self.cameras.items():
            bone = self.bones.get(key)
            if bone is not None:
                frame = self.camera_frames.get(key, bone[1])
                cams[key] = (ue3_matrix_to_blender(frame) @ CAMERA_FROM_ACTOR, cam)
        shots = StageShots(list(cuts), cams, self.name)
        if objects is not None:
            shots.objects = objects
        return shots

    def mark(self, node: str) -> Optional[Tuple[Tuple[float, float, float], float]]:
        """(location, yaw) of the performer mark `node` (node1 ...), or None."""
        bone = self.bones.get(node.lower())
        return mark_placement(bone[1]) if bone is not None else None


def load_stage(
    level_pkg: ME3Package, start: StartConversation, resolver: AssetResolver, finder: ActorFinder
) -> Tuple[Optional[StageRig], str]:
    """The stage the start action names, or (None, why not)."""
    if not (start.stage.actors or start.stage.tags):
        return None, "the start action names no stage"
    hit = stage_actor(level_pkg, start, (resolver.get_package(n) for n in resolver.map_packages(level_pkg.name)))
    if hit is None:
        return None, f"stage {', '.join(start.stage.tags) or start.stage.actors} not found in the map"
    s_pkg, uid = hit
    exp = s_pkg.get_export(uid)
    insts = finder.skeletal(s_pkg, uid)
    if not insts:
        return None, f"{exp.object_name} has no skeletal mesh"
    inst = next((i for i in insts if i.mesh_export.object_name.upper().startswith("ST_")), insts[0])
    mesh = parse_skeletal_mesh(inst.mesh_pkg, inst.mesh_export)
    local = ref_bone_frames(mesh.bones)
    bones = {k: (n, mul_ue3_row_matrices(m, inst.local_to_world)) for k, (n, m) in local.items()}
    loc, rot, _, _ = actor_placement(s_pkg, uid)
    cams = {c.tag.lower(): c for c in stage_cameras(s_pkg, exp, resolver)}
    frames = {k: mul_ue3_row_matrices(camera_frame(local[k][1], c), inst.local_to_world) for k, c in cams.items() if k in local}
    name = f"{exp.object_name}_{exp.object_number - 1}" if exp.object_number > 0 else exp.object_name
    return StageRig(name, s_pkg, uid, compose_ue3_matrix(loc, rot), bones, cams, frames), ""


# ---------------------------------------------------------------------------
# The line's actors
# ---------------------------------------------------------------------------


def _bound_actor(
    level_pkg: ME3Package, b: GroupBinding, siblings: Sequence[ME3Package], finder: Optional[ActorFinder] = None
) -> Optional[Tuple[ME3Package, int]]:
    """The actor a start action's link binds: in the level package, by tag in the map, else (a
    squad mate) the pawn of its henchman package."""
    for uid in b.actors:
        if uid > 0 and level_pkg.get_export(uid) is not None:
            return level_pkg, uid
    for p in [level_pkg, *siblings]:
        for tag in b.tags:
            uid = find_tagged_actor(p, tag)
            if uid:
                return p, uid
    return finder.squad_member(b.tags) if finder is not None else None


def bind_performers(cs: Cutscene, start: StartConversation) -> None:
    """Groups and gesture tracks that find their actor by a name the start action binds to the
    player (Owner, Node1 ...) find it as the player.

    The first game's gesture tracks name their actor in sActorTag (InterpTrack.actor_tag), which
    becomes their find_actor; one with no name on the Conversation group, which has no actor of
    its own, is the player's."""
    first = start.first_game
    conv_groups = conversation_groups(cs)
    for g in cs.groups:
        b = performer_for(start, g.find_actor) if g.find_actor else None
        if b is not None and b.player:
            g.find_actor = "Player"
        own = bool(g.find_actor or g.binding.actors or g.binding.tags or g.binding.player)
        for t in g.tracks:
            if not (t.pose_anim or t.gesture_keys):
                continue
            if first and not t.find_actor and t.actor_tag:
                t.find_actor = t.actor_tag
                t.binding = GroupBinding(player=t.actor_tag.lower() == "player", tags=[t.actor_tag])
            elif first and not t.find_actor and not own and g.name.lower() in conv_groups:
                t.find_actor = "Player"
                t.binding = GroupBinding(player=True)
                continue
            if not t.find_actor:
                continue
            b = performer_for(start, t.find_actor)
            if b is not None and b.player:
                t.find_actor = "Player"
                t.binding = GroupBinding(player=True)


def _mark_group(uindex: int, name: str, find_actor: str, location, yaw: float) -> InterpGroup:
    """A group that stands its actor on a stage mark: one world-space Move key."""
    move = InterpTrack(uindex=0, class_name="InterpTrackMove", move_frame="IMF_World")
    move.pos_curve = InterpCurve([CurvePoint(0.0, tuple(location), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))])
    move.euler_curve = InterpCurve([CurvePoint(0.0, (0.0, 0.0, yaw), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))])
    return InterpGroup(uindex=uindex, name=name, class_name="InterpGroup", tracks=[move], find_actor=find_actor)


def performer_groups(
    cs: Cutscene, start: StartConversation, rig: StageRig, line_actors: Set[str], line_player: bool
) -> List[InterpGroup]:
    """Groups for the actors the start action puts on the stage's marks that the line doesn't
    build itself (`line_actors`: the names its groups find their actors by, lower-cased;
    `line_player`: the line builds the player). Each stands on its node's mark."""
    out: List[InterpGroup] = []
    for i, (name, b) in enumerate(sorted(start.performers.items())):
        if not name.startswith("node"):
            continue
        if b.player:
            if line_player:
                continue
            find = "Player"
        else:
            names = {name} | {t.lower() for t in b.tags}
            names |= {k for k, other in start.performers.items() if node_of(start, k) == name}
            if names & line_actors:
                continue
            find = name
        mark = rig.mark(name)
        if mark is None:
            continue
        loc, yaw = mark
        out.append(_mark_group(-(1000 + i), name.capitalize(), find, loc, yaw))
    return out


# The first game's stages put the player's squad mates on Pup1_1 and Pup1_2, behind Node1 and
# facing the same way. Stages without them (ST_Rom01_locker, the one-person transmission
# stages): this far behind Node1 and to either side (UE3 units), about where Pup1_* are on the
# stages that have them.
SQUAD_MARKS = ("pup1_1", "pup1_2")
SQUAD_BEHIND = ((-120.0, -90.0), (-120.0, 90.0))
PARTY_SIZE = 2  # squad mates beside the player


def _beside(mark, back: float, side: float):
    """The point `back` along a mark's +X and `side` to its right, with the mark's yaw."""
    (x, y, z), yaw = mark
    r = math.radians(yaw)
    fx, fy = math.cos(r), math.sin(r)
    return (x + fx * back - fy * side, y + fy * back + fx * side, z), yaw


@dataclass
class TaggedPerformers:
    """The first game's performers (see tagged_performer_groups)."""

    groups: List[InterpGroup] = field(default_factory=list)
    marks: Dict[str, str] = field(default_factory=dict)  # group name -> the mark it stands on ("" where the level puts it)
    aliases: Dict[str, str] = field(default_factory=dict)  # actor name (lower-cased) -> the group built for the same actor
    left_out: List[str] = field(default_factory=list)  # squad mates past the party's two


def gesture_actor_order(cs: Cutscene) -> List[str]:
    """The names the line's gesture tracks find their actors by, in order of first use."""
    out: Dict[str, str] = {}
    for g in cs.groups:
        for t in g.tracks:
            if not t.disabled and (t.gesture_keys or t.pose_anim) and t.find_actor:
                out.setdefault(t.find_actor.lower(), t.find_actor)
    return list(out.values())


def _is_pawn(exp) -> bool:
    """A character: a placed BioPawn or a pawn type the game spawns (a squad mate)."""
    return exp is not None and exp.class_name.lower().startswith("biopawn")


def tagged_performer_groups(
    cs: Cutscene, start: StartConversation, rig: StageRig, finder: ActorFinder, line_actors: Set[str], line_player: bool,
    speakers: Sequence[str] = (),
) -> TaggedPerformers:
    """The first game's lines have no actor groups and its start actions bind no stage marks,
    only the Owner: the line's gesture tracks name its actors (bind_performers). The game stands
    them on the stage's marks (its cameras camN_* aim at NodeN; the level often has the owner on
    Node2 already, not always: Udina, owner of sta20_human_ambassador_enter, stands 1.9 m from
    it). Groups for them:

    * the player on Node1, in every line (it is in the conversation, named or not);
    * the owner on Node2, in every line;
    * the other characters on Node3, Node4 ... in the order of the conversation's speaker list
      (`speakers`, squad mates left out): sta20_captain, its first, is who its cam3_* shots
      frame. Those the list doesn't name, or past the stage's nodes, stand where the level puts
      them;
    * squad mates the game spawns (their pawn type, find_squad_member) on Pup1_1 and Pup1_2,
      else behind Node1 (SQUAD_BEHIND). A line often names every squad mate who might be in the
      party (Wrex's names four) and the party isn't known: the first two it names are built, the
      rest left out. Squad mates the level places (on the Normandy) stand where it puts them. A
      squad tag naming a squad mate built under another tag (Owner bound to
      hench_humanmale_dining, a track naming hench_humanmale) is that one.

    Actors that aren't characters (a locker, a terminal owning the conversation) stay where the
    level puts them. Returns nothing for the second and third games' start actions, which bind
    the marks' actors themselves (performer_groups)."""
    out = TaggedPerformers()
    if not start.first_game or any(k.startswith("node") for k in start.performers):
        return out
    node1 = rig.mark("node1")
    if not line_player and node1 is not None:
        g = _mark_group(-2000, "Player", "Player", *node1)
        out.groups.append(g)
        out.marks[g.name] = "Node1"
    names = gesture_actor_order(cs)
    if "owner" in start.performers and not any(n.lower() == "owner" for n in names):
        names.insert(0, "Owner")
    owner = [n for n in names if n.lower() == "owner"]
    squad = [n for n in names if n.lower().startswith("hench_")]
    others = [n for n in names if n not in owner and n not in squad]
    cast = [t.lower() for t in speakers if t and not t.lower().startswith("hench_")]
    slots = [(m.capitalize(), rig.mark(m)) for m in SQUAD_MARKS if rig.mark(m) is not None]
    if node1 is not None:
        slots += [(f"Node1 {'left' if side < 0 else 'right'} behind", _beside(node1, back, side)) for back, side in SQUAD_BEHIND]
    by_squad: Dict[Tuple[str, int], str] = {}
    party = 0
    for i, name in enumerate(owner + others + squad):
        low = name.lower()
        if low == "player" or low in line_actors:
            continue
        probe = InterpGroup(uindex=-(2001 + i), name=name, class_name="InterpGroup", find_actor=name)
        hit = finder.locate(probe)
        if hit is None:
            continue
        b = performer_for(start, name)
        tags = [name, *(b.tags if b is not None else [])]
        mate = finder.squad_member(tags) if any(t.lower().startswith("hench_") for t in tags) else None
        if mate is not None:
            key = (mate[0].name.lower(), mate[1])
            if key in by_squad:
                out.aliases[low] = by_squad[key]
                continue
            by_squad[key] = name
        exp = hit[0].get_export(hit[1])
        mark: Tuple[str, Optional[tuple]] = ("", None)
        if not _is_pawn(exp):
            pass
        elif low == "owner":
            mark = ("Node2", rig.mark("node2"))
        elif low in cast:
            node = f"Node{3 + cast.index(low)}"
            mark = (node, rig.mark(node))
        elif is_pawn_type(exp.class_name):
            if party >= PARTY_SIZE or not slots:
                out.left_out.append(name)
                continue
            mark = slots.pop(0)
            party += 1
        if mark[1] is not None:
            g = _mark_group(probe.uindex, name, name, *mark[1])
            out.marks[name] = mark[0]
        elif is_pawn_type(exp.class_name):
            continue  # spawned by the game, and no mark to stand on
        else:
            g = probe
            out.marks[name] = ""
        out.groups.append(g)
    return out



# ---------------------------------------------------------------------------
# The import
# ---------------------------------------------------------------------------


@dataclass
class ConversationLineOptions:
    depth_of_field: bool = True
    camera_markers: bool = True
    fit_scene_range: bool = True
    characters: bool = True
    props: bool = True
    player: str = "MALE"
    moved_actors: bool = True
    effects: bool = True
    hide_level_copies: bool = True
    light_rigs: bool = True
    keyed_materials: bool = True
    keyed_lights: bool = True
    performers: bool = True
    starting_poses: bool = True
    gestures: bool = True


@dataclass
class ConversationLineStats:
    cutscene: Optional[Cutscene] = None
    stage: str = ""
    stage_missing: str = ""  # why the stage isn't there
    cameras: Optional[CutsceneImportStats] = None
    actors: Optional[CutsceneActorStats] = None
    performers: Optional[CutsceneActorStats] = None
    performer_marks: Dict[str, str] = field(default_factory=dict)  # performer group -> its mark ("" where the level puts it)
    squad_left_out: List[str] = field(default_factory=list)  # squad mates past the party's two (the first game)
    effects: Optional[CutsceneEffectStats] = None
    lights: Optional[CutsceneLightStats] = None
    keyed: Optional[CutsceneKeyedStats] = None
    posed: int = 0
    poses_missing: List[str] = field(default_factory=list)
    gestures: Optional[GestureStats] = None


def line_name(conv: Conversation, node: ConvNode) -> str:
    return f"{conv.name}.{node.label}"


def import_conversation_line(
    level_pkg: ME3Package,
    start: StartConversation,
    conv_pkg: ME3Package,
    conv: Conversation,
    node: ConvNode,
    resolver: AssetResolver,
    mesh_builder: Optional[MeshBuilder],
    *,
    scene: Optional[bpy.types.Scene] = None,
    frame_start: int = 0,
    options: Optional[ConversationLineOptions] = None,
    player_faces=None,
    stage_objects: Optional[Dict[str, bpy.types.Object]] = None,
) -> ConversationLineStats:
    """Build one line of `conv` (its node `node`) on its stage. `mesh_builder` None leaves the
    actors out. `stage_objects` shares stage cameras between lines (StageShots.objects)."""
    scene = scene or bpy.context.scene
    opt = options or ConversationLineOptions()
    out = ConversationLineStats()
    if not node.interp_uindex:
        raise ValueError(f"{node.label} of {conv.name} has no Matinee")
    cs = parse_cutscene(conv_pkg, node.interp_uindex)
    cs.name = line_name(conv, node)
    out.cutscene = cs
    bind_performers(cs, start)

    map_names = [level_pkg.name] + [n for n in resolver.map_packages(level_pkg.name) if n.lower() != level_pkg.name.lower()]
    finder = ActorFinder(conv_pkg, resolver, map_names=map_names)
    siblings = [p for p in (resolver.get_package(n) for n in map_names[1:]) if p is not None]
    for name in list(start.performers):
        b = start.performers[name]
        if b.player:
            continue
        hit = _bound_actor(level_pkg, b, siblings, finder)
        if hit is not None:
            finder.bindings[name] = hit

    rig, why = (None, "")
    try:
        rig, why = load_stage(level_pkg, start, resolver, finder)
    except Exception as ex:
        why = str(ex)
        note_issue(resolver, "conversation stage", cs.name, ex)
    out.stage_missing = why
    shots = None
    if rig is not None:
        out.stage = rig.name
        if not (cs.anchor.actors or cs.anchor.tags or cs.anchor.player):
            cs.anchor_world, cs.anchor_name = rig.actor_matrix, rig.name
        shots = rig.shots(view_cuts(cs), stage_objects)

    out.cameras = build_cutscene_cameras(
        conv_pkg, cs, resolver, scene=scene, frame_start=frame_start, fit_scene_range=opt.fit_scene_range,
        add_markers=opt.camera_markers, depth_of_field=opt.depth_of_field, stage=shots,
    )
    col = out.cameras.collection
    col["me3_conversation"] = conv.name
    col["me3_line"] = node.label
    if mesh_builder is None:
        return out

    want_actors = opt.characters or opt.props
    if want_actors:
        out.actors = build_cutscene_actors(
            conv_pkg, cs, resolver, mesh_builder, collection=col, scene=scene, frame_start=frame_start,
            characters=opt.characters, props=opt.props, player=opt.player, placed=opt.moved_actors,
            hide_level_copies=opt.hide_level_copies, finder=finder, player_faces=player_faces,
        )
    armatures: Dict[str, bpy.types.Object] = dict(out.actors.armatures) if out.actors is not None else {}
    names: Dict[str, str] = {}
    for g in cs.groups:
        if g.name in armatures:
            names.setdefault(g.tag.lower() if g.tag else g.name.lower(), g.name)
            if g.binding.player or g.find_actor.lower() == "player":
                names.setdefault("player", g.name)
    for key, hit in finder.bindings.items():
        for g in cs.groups:
            if g.name in armatures and finder.locate(g) == hit:
                names.setdefault(key, g.name)

    if want_actors and opt.performers and rig is not None:
        built_player = bool(out.actors and out.actors.stand_ins)
        groups = performer_groups(cs, start, rig, set(names), built_player)
        marks = {g.name: g.name for g in groups}
        tagged = tagged_performer_groups(cs, start, rig, finder, set(names), built_player, conv.speakers)
        groups += tagged.groups
        marks.update(tagged.marks)
        out.performer_marks = dict(marks)
        out.squad_left_out = list(tagged.left_out)
        if groups:
            stage_cs = Cutscene(f"{cs.name} Stage", 0, 0, cs.length, groups=groups)
            out.performers = build_cutscene_actors(
                conv_pkg, stage_cs, resolver, mesh_builder, collection=col, scene=scene, frame_start=frame_start,
                characters=opt.characters, props=opt.props, player=opt.player, placed=True,
                hide_level_copies=opt.hide_level_copies, finder=finder, player_faces=player_faces,
                groups=[(g, False) for g in groups], placed_by_feet=True,
            )
            for g in groups:
                arm = out.performers.armatures.get(g.name)
                if arm is None:
                    continue
                if marks.get(g.name):
                    arm["me3_stage_mark"] = marks[g.name]
                armatures[g.name] = arm
                key = "player" if g.find_actor == "Player" else g.find_actor.lower()
                names.setdefault(key, g.name)
                b = start.performers.get(key)
                for tag in (b.tags if b is not None else []):
                    names.setdefault(tag.lower(), g.name)
                for other in start.performers:
                    if node_of(start, other) == key:
                        names.setdefault(other, g.name)
            for alias, target in tagged.aliases.items():
                if target.lower() in names:
                    names.setdefault(alias, names[target.lower()])

    animated = {g.name for g in cs.actor_groups()}
    if opt.starting_poses and armatures:
        out.posed, out.poses_missing = starting_poses(cs, conv_pkg, resolver, armatures, names, animated)
    if opt.gestures and armatures:
        fps = scene.render.fps / scene.render.fps_base
        try:
            out.gestures = play_gestures(cs, conv_pkg, resolver, armatures, names, animated, fps, frame_start)
        except Exception as ex:
            note_issue(resolver, "conversation gestures", cs.name, ex)

    if opt.moved_actors or opt.effects:
        out.effects = build_cutscene_effects(
            conv_pkg, cs, resolver, mesh_builder, collection=col, scene=scene, frame_start=frame_start,
            meshes=opt.moved_actors, emitters=opt.effects, hide_level_copies=opt.hide_level_copies, finder=finder,
            built=out.actors.built if out.actors is not None else None,
        )
    if opt.light_rigs and out.actors is not None and out.actors.armatures:
        out.lights = build_cutscene_lights(conv_pkg, cs, resolver, out.actors.armatures, collection=col, scene=scene,
                                           frame_start=frame_start)
    if opt.keyed_materials or opt.keyed_lights:
        out.keyed = build_cutscene_keyed(conv_pkg, cs, resolver, scene=scene, frame_start=frame_start,
                                         materials=opt.keyed_materials, lights=opt.keyed_lights, finder=finder)
    return out


# ---------------------------------------------------------------------------
# Lines back to back
# ---------------------------------------------------------------------------


def _object_fcurve(obj: bpy.types.Object, path: str):
    """The F-curve keying `path` on the object's action (layered), made if missing."""
    ad = obj.animation_data or obj.animation_data_create()
    action = ad.action
    if action is None:
        action = bpy.data.actions.new(f"{obj.name}.Shown")
        action.slots.new("OBJECT", obj.name)
        action.layers.new("Base").strips.new(type="KEYFRAME")
        ad.action = action
    if ad.action_slot is None:
        ad.action_slot = action.slots[0] if len(action.slots) else action.slots.new("OBJECT", obj.name)
    if not len(action.layers):
        action.layers.new("Base").strips.new(type="KEYFRAME")
    elif not len(action.layers[0].strips):
        action.layers[0].strips.new(type="KEYFRAME")
    bag = action.layers[0].strips[0].channelbag(ad.action_slot, ensure=True)
    return bag.fcurves.find(path, index=0) or bag.fcurves.new(path, index=0)


def key_line_span(objects, first: int, last: int) -> None:
    """Show `objects` only from frame `first` to `last`: their visibility keys (the line's own
    Visibility tracks) stay as they are in between, and they are hidden before and after."""
    for obj in objects:
        for path in ("hide_viewport", "hide_render"):
            fc = _object_fcurve(obj, path)
            pts = fc.keyframe_points
            if not len(pts) or pts[0].co.x > first:
                pts.insert(first, float(getattr(obj, path)) if not len(pts) else fc.evaluate(first), options={"FAST"})
            pts.insert(first - 1, 1.0, options={"FAST"})
            pts.insert(last + 1, 1.0, options={"FAST"})
            for kp in pts:
                kp.interpolation = "CONSTANT"
            fc.update()


@dataclass
class ConversationPathStats:
    lines: List[ConversationLineStats] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)  # nodes without a Matinee
    collection: Optional[bpy.types.Collection] = None
    frames: int = 0


def import_conversation_path(
    level_pkg: ME3Package,
    start: StartConversation,
    conv_pkg: ME3Package,
    conv: Conversation,
    nodes: Sequence[ConvNode],
    resolver: AssetResolver,
    mesh_builder: Optional[MeshBuilder],
    *,
    scene: Optional[bpy.types.Scene] = None,
    frame_start: int = 0,
    options: Optional[ConversationLineOptions] = None,
    player_faces=None,
) -> ConversationPathStats:
    """Build `nodes`' lines back to back from `frame_start`, each line's objects shown only while
    it plays, its stage cameras shared, under one collection named after the conversation. Nodes
    without a Matinee (most replies on the wheel) take no time."""
    scene = scene or bpy.context.scene
    opt = options or ConversationLineOptions()
    fit = opt.fit_scene_range
    line_opt = ConversationLineOptions(**{**opt.__dict__, "fit_scene_range": False})
    fps = scene.render.fps / scene.render.fps_base
    out = ConversationPathStats()
    parent = bpy.data.collections.new(conv.name)
    scene.collection.children.link(parent)
    parent["me3_conversation"] = conv.name
    parent["me3_package"] = conv_pkg.name
    out.collection = parent
    shared: Dict[str, bpy.types.Object] = {}
    frame = frame_start
    for node in nodes:
        if not node.interp_uindex:
            out.skipped.append(node.label)
            continue
        st = import_conversation_line(
            level_pkg, start, conv_pkg, conv, node, resolver, mesh_builder, scene=scene, frame_start=frame,
            options=line_opt, player_faces=player_faces, stage_objects=shared,
        )
        out.lines.append(st)
        col = st.cameras.collection
        scene.collection.children.unlink(col)
        parent.children.link(col)
        n = max(1, int(math.ceil(st.cutscene.length * fps - 1e-4)))
        stage_cams = set(shared.values())
        key_line_span([o for o in col.all_objects if o not in stage_cams], frame, frame + n - 1)
        frame += n
    out.frames = frame - frame_start
    if fit and out.frames:
        scene.frame_start = frame_start
        scene.frame_end = frame - 1
    return out
