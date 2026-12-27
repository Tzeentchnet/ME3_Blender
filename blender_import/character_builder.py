"""Builds whole characters from the templates the games spawn them from (me3_io.characters).

One armature carries the body and everything bound to it: head, hair, helmet, armour rigged on the
skeleton; armour plates, canopies and shields follow the bone or socket they sit on. Each mesh
has the material instances of the template, not its own defaults. What the game shows only on a
damaged or shielded character (the Atlas's shattered canopy) is left out.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

import bpy
import mathutils

from ..me3_io.appearance import WORN_INSTEAD, appearance_instances, is_pawn_type, pawn_appearance
from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.characters import template_ref
from ..me3_io.diagnostics import note_issue
from ..me3_io.level import SkeletalMeshInstance, parse_level
from ..me3_io.package import ExportEntry, ME3Package

from .cutscene_builder import _build_parts
from .level_builder import order_skeletal_instances
from .mesh_builder import EmptyMeshError, MeshBuilder

# On a character's armature: the template it was built from, and its body mesh's name
TEMPLATE_PROP = "me3_template"
BODY_PROP = "me3_body"

# A mesh's object path -> (the package to load it from, its path there), or None (AssetIndex.find_mesh)
MeshFinder = Callable[[str], Optional[Tuple[str, str]]]


@dataclass
class CharacterParts:
    """The meshes of a character template: its body first, then what is bound to it."""

    instances: List[SkeletalMeshInstance] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)  # names of its appearance that no package has

    def meshes_of(self, pkg: ME3Package) -> set:
        """The export indexes of the package's meshes it uses, armour pieces included."""
        used = {i.mesh_export.uindex for i in self.instances if i.mesh_pkg is pkg}
        used.update(p.mesh_export.uindex for i in self.instances for p in i.pieces if p.mesh_pkg is pkg)
        return used


def character_parts(
    pkg: ME3Package,
    template: ExportEntry,
    resolver: AssetResolver,
    find_mesh: Optional[MeshFinder] = None,
) -> CharacterParts:
    """The template's skeletal meshes with their materials and armour pieces.

    The first two games' pawn types name their meshes by rule; `find_mesh` says where to find one
    that is cooked in neither the type's own package nor one of its map's."""
    if is_pawn_type(template.class_name):
        holders: List[str] = []

        def look(path: str) -> Optional[Tuple[ME3Package, ExportEntry]]:
            at = find_mesh(path) if find_mesh is not None else None
            holder = resolver.get_package(at[0]) if at is not None else None
            exp = template_ref(holder, at[1]) if holder is not None else None
            if exp is None:
                return None
            holders.append(holder.name)  # its materials are cooked beside it
            return holder, exp

        with resolver.hint_scope([pkg.name], tables_only=True):
            app = pawn_appearance(resolver, pkg, template, look)
        if holders:
            with resolver.hint_scope([pkg.name, *holders], tables_only=True):
                app = pawn_appearance(resolver, pkg, template, look)
        return CharacterParts(appearance_instances(app, template.uindex, template.object_name), app.missing)
    lvl = parse_level(pkg, resolver, include_hidden=True, ignore_characters=False, actors=[template])
    shown = [i for i in lvl.skeletal_instances if not i.hidden]
    body = next((i for i in shown if not i.parent_component_uid), None)
    if body is None:
        return CharacterParts()
    # Its body and what hangs on it; a mesh of its own (a knife the game puts in the hand when the
    # character draws it) would lie at the origin
    keep = {body.component_uid}
    parts = [body]
    for inst in order_skeletal_instances(shown):
        if inst is not body and inst.parent_component_uid in keep:
            keep.add(inst.component_uid)
            parts.append(inst)
    return CharacterParts(parts)


def build_character(
    pkg: ME3Package,
    template: ExportEntry,
    resolver: AssetResolver,
    mesh_builder: MeshBuilder,
    collection: bpy.types.Collection,
    name: str = "",
    sockets: bool = False,
    split_parts: bool = False,
    find_mesh: Optional[MeshFinder] = None,
    found: Optional[CharacterParts] = None,
) -> Optional[bpy.types.Object]:
    """Build a character template standing at the origin, its feet on the ground, facing as its
    meshes do, in a collection of its own under `collection`. Returns its armature, or None when the
    template has no mesh to build. `found` is what character_parts gave for it, when it was asked
    before."""
    if found is None:
        found = character_parts(pkg, template, resolver, find_mesh)
    label = name or template.object_name
    for path in found.missing:
        # The game itself lacks these, and the character is whole without them: not a failure
        if "_MAT_" in path.upper():
            print(f"[ME3] {label}: the game has no {path}; the mesh's own material is used")
        elif path.endswith(WORN_INSTEAD):
            print(f"[ME3] {label}: the game has no {path}")
        else:
            note_issue(resolver, "character", f"{label}: {path}", FileNotFoundError("not in the game's packages"))
    if not found.instances:
        return None
    parts = [(i.mesh_pkg, i.mesh_export, i) for i in found.instances]
    own = bpy.data.collections.new(label)
    collection.children.link(own)
    arm = None
    try:
        arm = _build_parts(mesh_builder, parts, own, label, mesh_builder.mat_builder, split_parts=split_parts)
    finally:
        if arm is None and not own.all_objects:
            bpy.data.collections.remove(own)
    if arm is None:  # a swarm, a drone: the game draws it with effects
        raise EmptyMeshError(f"{label} has no mesh with vertices: the game draws it with effects")
    # The template's own scale (component and actor), without the place and turn it is saved with
    arm.matrix_world = mathutils.Matrix.Diagonal((*_scale(found.instances[0].local_to_world), 1.0))
    arm["me3_package"] = pkg.name
    arm["me3_path"] = pkg.get_full_object_path(template.uindex)
    arm[TEMPLATE_PROP] = template.object_name
    arm[BODY_PROP] = found.instances[0].mesh_export.object_name
    if sockets:
        for m_pkg, m_exp, _inst in parts:
            try:
                mesh_builder.add_sockets(arm, m_pkg, m_exp, own)
            except Exception as ex:
                note_issue(resolver, "sockets", f"{m_pkg.name}.{m_exp.object_name}", ex)
    return arm


def _scale(m: Tuple[float, ...]) -> Tuple[float, float, float]:
    """The scale along each axis of a UE3 row-major matrix."""
    return tuple(max(1e-6, (m[r] ** 2 + m[r + 1] ** 2 + m[r + 2] ** 2) ** 0.5) for r in (0, 4, 8))
