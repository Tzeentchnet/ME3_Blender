"""Terrain actors as Blender meshes (me3_io.terrain parses them)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import bpy
import numpy as np

from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.level import TerrainActor
from ..me3_io.lightmap import LMT_VECTOR_TEXTURE
from ..me3_io.terrain import (
    FOLIAGE_BUDGET,
    TerrainData,
    auto_step,
    light_map_layout,
    parse_terrain,
    terrain_foliage,
    terrain_geometry,
)

from .coords import ue3_positions_to_blender
from .material_builder import TERRAIN_TANGENT_UV, MaterialBuilder
from .reuse import DatablockIndex

# The terrain's light-map UVs, already in the atlas (Blender's V convention)
TERRAIN_LIGHTMAP_UV = "TerrainLightMap"
# Mesh custom property: per material slot, the light-map its faces read, as
# "<kind>|<package>|<texture uindex>,..." ("" for a slot without one)
TERRAIN_LM_SLOTS = "me3_terrain_lightmap_slots"
# Face attributes: each face's light-map decode scale and bias (its section's)
TERRAIN_LM_SCALE = ("me3_lm_scale0", "me3_lm_scale1")
TERRAIN_LM_BIAS = ("me3_lm_bias0", "me3_lm_bias1")


@dataclass
class TerrainMeshes:
    """What build_terrain_mesh made: the terrain's mesh, and with light-maps asked for, the faces
    whose section has none (a few components of some terrains) as a mesh of their own, so that
    the lights baked into the others still light them."""

    mesh: Optional[bpy.types.Mesh] = None
    no_light_map: Optional[bpy.types.Mesh] = None
    sections: list = field(default_factory=list)


def _new_mesh(name: str, positions: np.ndarray, triangles: np.ndarray, uvs: List[Tuple[str, np.ndarray]]) -> bpy.types.Mesh:
    """A triangle mesh with per-corner UV maps (name, (3T, 2) array)."""
    used, inverse = np.unique(triangles.ravel(), return_inverse=True)
    corners = inverse.astype(np.int32)
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(used))
    mesh.vertices.foreach_set("co", ue3_positions_to_blender(positions[used]).ravel())
    mesh.loops.add(len(corners))
    mesh.loops.foreach_set("vertex_index", corners)
    n_tris = len(triangles)
    mesh.polygons.add(n_tris)
    mesh.polygons.foreach_set("loop_start", np.arange(0, len(corners), 3, dtype=np.int32))
    mesh.polygons.foreach_set("loop_total", np.full(n_tris, 3, dtype=np.int32))
    for uv_name, uv in uvs:
        layer = mesh.uv_layers.new(name=uv_name)
        layer.data.foreach_set("uv", np.ascontiguousarray(uv, dtype=np.float32).ravel())
    return mesh


def _finish(mesh: bpy.types.Mesh, td: TerrainData, step: int) -> None:
    mesh.validate(verbose=False)
    mesh.shade_smooth()  # a heightfield: the game lights it with smooth vertex normals
    mesh.update()
    mesh["me3_terrain_step"] = step
    mesh["me3_terrain_size"] = (td.num_x, td.num_y)


def _light_map_key(sec) -> str:
    lm = sec.light_map
    return f"{lm.kind}|{sec.pkg.name}|{','.join(str(t) for t in lm.used_textures())}"


def build_terrain_mesh(t: TerrainActor, resolver: Optional[AssetResolver], mat_builder: Optional[MaterialBuilder],
                       full_detail: bool = False, existing: Optional[DatablockIndex] = None,
                       light_maps: bool = False) -> TerrainMeshes:
    """The terrain's height grid as a mesh in its actor's local space (place it with the actor's
    matrix); none when the actor has no heights. Big grids keep every n-th vertex (auto_step)
    unless full_detail. UV maps: UVMap (the tangent frame: TERRAIN_TANGENT_UV), TerrainGrid
    (grid coordinates, for the layer mappings) and TerrainWeights (the weight maps).

    `light_maps`: also lay out the game's light-maps (me3_io.terrain.light_map_layout). The faces
    get one material slot per light-map atlas (TERRAIN_LM_SLOTS names it; LightMapBuilder.
    apply_terrain makes the slots' variants), the TerrainLightMap UVs and, per face, their
    section's decode scale and bias (TERRAIN_LM_SCALE / _BIAS). `existing`: meshes of earlier
    imports (reuse.py), to share those an earlier import of the same terrain built alike."""
    tag = mat_builder.build_tag if mat_builder is not None else "nomat"
    reuse_key = "|".join((t.pkg.canonical_object_key(t.export.uindex), "terrain", "full" if full_detail else "auto",
                          tag, "lm" if light_maps else "nolm"))
    if existing is not None:
        mesh = existing.get(reuse_key)
        if mesh is not None:
            return TerrainMeshes(mesh=mesh, no_light_map=existing.get(reuse_key + "|nolightmap"))
    td = parse_terrain(t.pkg, t.export, resolver, sections=light_maps)
    if td is None:
        return TerrainMeshes()
    step = 1 if full_detail else auto_step(td.num_x, td.num_y)
    g = terrain_geometry(td, step)
    corners = g.triangles.ravel()
    tangent_uv = g.grid * np.array([1.0, -1.0], dtype=np.float32)
    uvs = [(TERRAIN_TANGENT_UV, tangent_uv[corners]), ("TerrainGrid", g.grid[corners]), ("TerrainWeights", g.weight_uv[corners])]

    face_sec = lm_uv = None
    if light_maps and td.sections:
        face_sec, lm_uv = light_map_layout(td, g)
        has_lm = np.array([s.light_map is not None and s.light_map.is_texture for s in td.sections] + [False])[face_sec]
        if not has_lm.any():
            face_sec = None  # no light-maps: the mesh as without them
    material = None
    if mat_builder is not None:
        material = mat_builder.build_terrain_material(td, f"{t.pkg.canonical_object_key(t.export.uindex)}|terrain")

    out = TerrainMeshes(sections=td.sections)
    if face_sec is None:
        mesh = _new_mesh(t.name, g.positions, g.triangles, uvs)
        _finish(mesh, td, step)
        if material is not None:
            mesh.materials.append(material)
        out.mesh = mesh
    else:
        keep = has_lm
        lm_uv_bl = lm_uv.copy()
        lm_uv_bl[:, 1] = 1.0 - lm_uv_bl[:, 1]  # images are bottom-up in Blender
        corner_keep = np.repeat(keep, 3)
        mesh = _new_mesh(t.name, g.positions, g.triangles[keep],
                         [(n, uv[corner_keep]) for n, uv in uvs] + [(TERRAIN_LIGHTMAP_UV, lm_uv_bl[corner_keep])])
        # One slot per light-map atlas (and kind); each face's section's decode scale and bias
        secs = face_sec[keep]
        keys = [_light_map_key(s) if s.light_map is not None else "" for s in td.sections]
        slot_keys = sorted({keys[i] for i in np.unique(secs)})
        slot_of_key = {k: i for i, k in enumerate(slot_keys)}
        sec_slot = np.array([slot_of_key.get(k, 0) for k in keys], dtype=np.int32)
        mesh.polygons.foreach_set("material_index", sec_slot[secs])
        for names, attr in ((TERRAIN_LM_SCALE, "scales"), (TERRAIN_LM_BIAS, "biases")):
            for i, name in enumerate(names):
                per_sec = np.zeros((len(td.sections), 3), dtype=np.float32)
                for j, s in enumerate(td.sections):
                    vals = getattr(s.light_map, attr, ()) if s.light_map is not None else ()
                    if i < len(vals):
                        per_sec[j] = vals[i]
                        if i == 1 and s.light_map.kind == LMT_VECTOR_TEXTURE:
                            per_sec[j, 1] = -per_sec[j, 1]  # a UE3 world direction: Blender's Y is flipped
                a = mesh.attributes.new(name, "FLOAT_VECTOR", "FACE")
                a.data.foreach_set("vector", per_sec[secs].ravel())
        _finish(mesh, td, step)
        mesh[TERRAIN_LM_SLOTS] = slot_keys
        if material is not None:
            for _ in slot_keys:
                mesh.materials.append(material)
        out.mesh = mesh
        if not keep.all():
            rest = _new_mesh(f"{t.name}_NoLightMap", g.positions, g.triangles[~keep], [(n, uv[~corner_keep]) for n, uv in uvs])
            _finish(rest, td, step)
            if material is not None:
                rest.materials.append(material)
            out.no_light_map = rest
    if existing is not None:
        existing.add(reuse_key, out.mesh)
        if out.no_light_map is not None:
            existing.add(reuse_key + "|nolightmap", out.no_light_map)
    return out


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
