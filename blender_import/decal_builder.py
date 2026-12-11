"""Decals: DecalActors' cooked receiver geometry as meshes over the surfaces they lie on.

Each receiver of a decal (the part of one static mesh it covers) becomes one object, clipped
to what the game's decal shader draws (me3_io.decal.decal_geometry), with the decal's UVs on
`UVMap` and its light-map coordinates on `UVMap_1`. The object sits a millimetre off the
surface (DECAL_BIAS) in place of the game's depth bias, casts no shadow, and takes the
decal's material as any mesh does, so DecalMaterials go through the authored-graph translator
when its archives are installed.

Light-maps (the Light-Maps option) follow the game: a decal's own vertex light-map where the
cook stored one, else its receiver's texture light-map, read at the decal's light-map
coordinates. The object is lit by the lights its receiver is lit by (the receiver's lighting
channels).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Callable, Optional, Tuple

import bpy
import numpy as np

from ..me3_io.decal import decal_geometry
from ..me3_io.diagnostics import note_issue
from ..me3_io.level import DecalInstance, DecalReceiverRef
from ..me3_io.lightmap import vertex_coefficients
from .coords import ue3_normals_to_blender, ue3_positions_to_blender, ue3_vec_to_blender
from .lightmap_builder import LIGHTMAP_UV_PROP, LightMapBuilder
from .material_builder import MaterialBuilder
from .reuse import DatablockIndex
from .vertex_data import VertexDataStore, ensure_default_vertex_colors

# Game units (cm) a decal is lifted off its surface; decals with a higher SortOrder sit a
# little higher, so overlapping decals draw in the game's order.
DECAL_BIAS = 0.1
SORT_STEP = 0.02


class DecalBuilder:
    def __init__(
        self,
        mat_builder: Optional[MaterialBuilder],
        lm_builder: Optional[LightMapBuilder] = None,
        vertex_data: Optional[VertexDataStore] = None,
        add_receiver: Optional[Callable[[bpy.types.Object, frozenset], None]] = None,
    ) -> None:
        self.mat_builder = mat_builder
        self.lm_builder = lm_builder
        self.vertex_data = vertex_data
        self.add_receiver = add_receiver
        self.resolver = mat_builder.resolver if mat_builder is not None else None
        # Decal meshes from earlier imports into this file (see reuse.py)
        self._existing_meshes = DatablockIndex("meshes")
        self.objects = 0
        self.lightmapped = 0
        self.clipped_away = 0  # receivers the shader's clip leaves nothing of

    def build(
        self,
        decal: DecalInstance,
        collection: bpy.types.Collection,
        package_name: str,
        offset: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> int:
        """Build the decal's receivers into `collection`. Returns how many objects were made."""
        material = None
        if self.mat_builder is not None and decal.material is not None:
            try:
                material = self.mat_builder.get_or_create_material(*decal.material)
            except Exception as ex:
                note_issue(self.resolver, "decal material", decal.name, ex)
        bias = DECAL_BIAS + SORT_STEP * max(0, min(20, decal.projection.sort_order))
        made = 0
        tag = self.mat_builder.build_tag if self.mat_builder is not None else "nomat"
        component_key = decal.pkg.canonical_object_key(decal.component.uindex)
        for i, ref in enumerate(decal.receivers):
            key = f"decal|{component_key}|{i}|{bias:g}|{tag}"
            try:
                obj = self._build_receiver(decal, ref, material, bias, offset, key)
            except Exception as ex:
                note_issue(self.resolver, "decal", decal.name, ex)
                continue
            if obj is None:
                self.clipped_away += 1
                continue
            obj["me3_actor"] = decal.name
            obj["me3_package"] = package_name
            obj["me3_decal"] = True
            if decal.material is not None:
                obj["me3_decal_material"] = decal.material[0].get_full_object_path(decal.material[1].uindex)
            collection.objects.link(obj)
            if self.add_receiver is not None:
                self.add_receiver(obj, ref.receiver.lighting_channels)
            made += 1
        self.objects += made
        return made

    def _build_receiver(
        self,
        decal: DecalInstance,
        ref: DecalReceiverRef,
        material: Optional[bpy.types.Material],
        bias: float,
        offset: Tuple[float, float, float],
        key: str,
    ) -> Optional[bpy.types.Object]:
        own_lm = ref.data.light_map
        coeffs = vertex_coefficients(own_lm) if own_lm is not None and own_lm.is_vertex else None
        if coeffs is not None and len(coeffs[0]) != len(ref.data.positions):
            coeffs = None
        extra = [a for a in coeffs if a is not None] if coeffs is not None else []
        geo = decal_geometry(decal.projection, ref.data, ref.local_to_world, extra, bias=bias)
        if geo is None:
            return None

        origin = np.asarray(decal.projection.location, dtype=np.float64)
        mesh = self._existing_meshes.get(key)
        if mesh is None or len(mesh.vertices) != len(geo.positions):
            mesh = self._new_mesh(decal.name, geo, origin, material)
            self._existing_meshes.add(key, mesh)

        obj = bpy.data.objects.new(decal.name, mesh)
        obj.location = ue3_vec_to_blender(tuple(origin + np.asarray(offset)))
        # The decal is lifted a millimetre off its surface: its shadow would fall on that surface
        obj.visible_shadow = False

        if self.lm_builder is not None and material is not None:
            if coeffs is not None:
                lm_coeffs = (geo.extra[0], geo.extra[1] if len(geo.extra) > 1 else None)
                lit = self.lm_builder.apply(
                    obj, SimpleNamespace(light_map=own_lm, light_map_pkg=decal.pkg), self.vertex_data, lm_coeffs)
            elif ref.receiver.light_map is not None and ref.receiver.light_map.is_texture:
                lit = self.lm_builder.apply(obj, ref.receiver, self.vertex_data)
            else:
                lit = False
            # (an unlit material is left as it is: it ignores light, baked or not)
            self.lightmapped += bool(lit) and obj.active_material.get("me3_lightmap_base") is not None
        return obj

    @staticmethod
    def _new_mesh(name: str, geo, origin: np.ndarray, material: Optional[bpy.types.Material]) -> bpy.types.Mesh:
        """The piece's mesh, its vertices relative to the decal's HitLocation."""
        mesh = bpy.data.meshes.new(name)
        verts = ue3_positions_to_blender((geo.positions.astype(np.float64) - origin).astype(np.float32))
        tris = geo.triangles.ravel()
        n_loops = len(tris)
        mesh.vertices.add(len(verts))
        mesh.vertices.foreach_set("co", verts.ravel())
        mesh.loops.add(n_loops)
        mesh.loops.foreach_set("vertex_index", tris.astype(np.int32))
        mesh.polygons.add(n_loops // 3)
        mesh.polygons.foreach_set("loop_start", np.arange(0, n_loops, 3, dtype=np.int32))
        mesh.polygons.foreach_set("loop_total", np.full(n_loops // 3, 3, dtype=np.int32))
        for uv_name, uv in (("UVMap", geo.uvs), ("UVMap_1", geo.light_map_uvs)):
            layer = mesh.uv_layers.new(name=uv_name)
            flipped = uv.copy()
            flipped[:, 1] = 1.0 - flipped[:, 1]
            layer.data.foreach_set("uv", flipped[tris].ravel())
        mesh[LIGHTMAP_UV_PROP] = 1
        mesh.validate(verbose=False)  # may drop degenerate faces, never vertices
        mesh.update()
        mesh.normals_split_custom_set_from_vertices(ue3_normals_to_blender(geo.normals))
        if material is not None:
            mesh.materials.append(material)
            ensure_default_vertex_colors(mesh, [material])
        return mesh
