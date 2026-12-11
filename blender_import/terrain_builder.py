"""Terrain actors as Blender meshes (me3_io.terrain parses them)."""

from __future__ import annotations

from typing import Optional

import bpy
import numpy as np

from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.level import TerrainActor
from ..me3_io.terrain import FOLIAGE_BUDGET, auto_step, parse_terrain, terrain_foliage, terrain_geometry

from .coords import ue3_positions_to_blender
from .material_builder import MaterialBuilder
from .reuse import DatablockIndex


def build_terrain_mesh(t: TerrainActor, resolver: Optional[AssetResolver], mat_builder: Optional[MaterialBuilder],
                       full_detail: bool = False, existing: Optional[DatablockIndex] = None) -> Optional[bpy.types.Mesh]:
    """The terrain's height grid as a mesh in its actor's local space (place it with the actor's
    matrix), or None when the actor has no heights. Big grids keep every n-th vertex (auto_step)
    unless full_detail. UV maps: TerrainGrid (grid coordinates, for the layer mappings) and
    TerrainWeights (the weight maps). `existing`: meshes of earlier imports (reuse.py), to share
    the one an earlier import of the same terrain built with the same settings."""
    reuse_key = "|".join((t.pkg.canonical_object_key(t.export.uindex), "terrain", "full" if full_detail else "auto",
                          mat_builder.build_tag if mat_builder is not None else "nomat"))
    if existing is not None:
        mesh = existing.get(reuse_key)
        if mesh is not None:
            return mesh
    td = parse_terrain(t.pkg, t.export, resolver)
    if td is None:
        return None
    step = 1 if full_detail else auto_step(td.num_x, td.num_y)
    g = terrain_geometry(td, step)
    mesh = bpy.data.meshes.new(t.name)
    mesh.vertices.add(len(g.positions))
    mesh.vertices.foreach_set("co", ue3_positions_to_blender(g.positions).ravel())
    corners = g.triangles.ravel()
    mesh.loops.add(len(corners))
    mesh.loops.foreach_set("vertex_index", corners)
    n_tris = len(g.triangles)
    mesh.polygons.add(n_tris)
    mesh.polygons.foreach_set("loop_start", np.arange(0, len(corners), 3, dtype=np.int32))
    mesh.polygons.foreach_set("loop_total", np.full(n_tris, 3, dtype=np.int32))
    for name, uv in (("TerrainGrid", g.grid), ("TerrainWeights", g.weight_uv)):
        layer = mesh.uv_layers.new(name=name)
        layer.data.foreach_set("uv", uv[corners].ravel())
    mesh.validate(verbose=False)
    mesh.shade_smooth()  # a heightfield: the game lights it with smooth vertex normals
    mesh.update()
    mesh["me3_terrain_step"] = step
    mesh["me3_terrain_size"] = (td.num_x, td.num_y)
    if mat_builder is not None:
        key = f"{t.pkg.canonical_object_key(t.export.uindex)}|terrain"
        mesh.materials.append(mat_builder.build_terrain_material(td, key))
    if existing is not None:
        existing.add(reuse_key, mesh)
    return mesh


def build_terrain_foliage(t: TerrainActor, mesh: bpy.types.Mesh, resolver: Optional[AssetResolver],
                          full_detail: bool = False):
    """The terrain's layer foliage (me3_io.terrain.terrain_foliage) standing on `mesh`, the terrain
    mesh built for it (its me3_terrain_step), and the density kept: all of it with full_detail,
    else up to FOLIAGE_BUDGET instances."""
    td = parse_terrain(t.pkg, t.export, resolver)
    if td is None:
        return [], 1.0
    step = int(mesh.get("me3_terrain_step", 1)) if mesh is not None else 1
    return terrain_foliage(td, t.local_to_world, resolver, step=step,
                           budget=None if full_detail else FOLIAGE_BUDGET, name=t.name)
