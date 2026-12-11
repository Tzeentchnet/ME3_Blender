"""Foliage as Geometry Nodes instances (me3_io.foliage places them).

Each foliage mesh of a terrain or FoliageFactory becomes one object: a point per instance, with
the instance's rotation (`me3_rotation`, a quaternion) and scale (`me3_scale`) as attributes, and
the `ME3 Foliage` node group instancing a prototype object of the mesh on them. Instances cost
little memory, so the uncharted worlds' hundreds of thousands of rocks stay workable; the group's
Viewport Display input shows a share of them in the viewport while renders keep all.
"""

from __future__ import annotations

from typing import Callable, Dict, Optional, Tuple

import bpy
import numpy as np

from ..me3_io.diagnostics import note_issue
from ..me3_io.foliage import FoliageInstances, axes_to_blender

from .coords import ue3_positions_to_blender
from .material_builder import MaterialBuilder
from .mesh_builder import MeshBuilder
from .vertex_data import ensure_default_vertex_colors

GROUP_NAME = "ME3 Foliage"
GROUP_VERSION = 1
# Instances one foliage object shows in the viewport at most (Viewport Display); renders show all
VIEWPORT_BUDGET = 100_000


def _enabled(sockets, name: Optional[str] = None):
    return next(s for s in sockets if s.enabled and (name is None or s.name == name))


def foliage_node_group() -> bpy.types.NodeTree:
    """The shared group: Instance on Points of the Instance object, rotated and scaled by the
    points' me3_rotation / me3_scale; in the viewport only a random Viewport Display share."""
    ng = bpy.data.node_groups.get(GROUP_NAME)
    if ng is not None and ng.get("me3_version") == GROUP_VERSION:
        return ng
    ng = bpy.data.node_groups.new(GROUP_NAME, "GeometryNodeTree")
    ng["me3_version"] = GROUP_VERSION
    iface = ng.interface
    iface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    iface.new_socket("Instance", in_out="INPUT", socket_type="NodeSocketObject")
    vp = iface.new_socket("Viewport Display", in_out="INPUT", socket_type="NodeSocketFloat")
    vp.default_value, vp.min_value, vp.max_value = 1.0, 0.0, 1.0
    vp.subtype = "FACTOR"
    iface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    nodes, links = ng.nodes, ng.links
    gi = nodes.new("NodeGroupInput"); gi.location = (-900, 0)
    go = nodes.new("NodeGroupOutput"); go.location = (500, 0)
    is_vp = nodes.new("GeometryNodeIsViewport"); is_vp.location = (-700, -200)
    rnd = nodes.new("FunctionNodeRandomValue"); rnd.location = (-700, -320)
    rnd.data_type = "BOOLEAN"
    drop = nodes.new("FunctionNodeBooleanMath"); drop.location = (-500, -220)
    drop.operation = "NIMPLY"  # in the viewport and not picked
    delete = nodes.new("GeometryNodeDeleteGeometry"); delete.location = (-300, 0)
    delete.domain = "POINT"
    info = nodes.new("GeometryNodeObjectInfo"); info.location = (-300, -260)
    info.transform_space = "ORIGINAL"
    rot = nodes.new("GeometryNodeInputNamedAttribute"); rot.location = (-300, -460)
    rot.data_type = "QUATERNION"
    rot.inputs["Name"].default_value = "me3_rotation"
    scl = nodes.new("GeometryNodeInputNamedAttribute"); scl.location = (-300, -600)
    scl.data_type = "FLOAT_VECTOR"
    scl.inputs["Name"].default_value = "me3_scale"
    iop = nodes.new("GeometryNodeInstanceOnPoints"); iop.location = (200, 0)

    links.new(gi.outputs["Viewport Display"], _enabled(rnd.inputs, "Probability"))
    links.new(is_vp.outputs[0], drop.inputs[0])
    links.new(_enabled(rnd.outputs), drop.inputs[1])
    links.new(gi.outputs["Geometry"], delete.inputs["Geometry"])
    links.new(drop.outputs[0], delete.inputs["Selection"])
    links.new(gi.outputs["Instance"], info.inputs["Object"])
    links.new(delete.outputs["Geometry"], iop.inputs["Points"])
    links.new(info.outputs["Geometry"], iop.inputs["Instance"])
    links.new(_enabled(rot.outputs), iop.inputs["Rotation"])
    links.new(_enabled(scl.outputs), iop.inputs["Scale"])
    links.new(iop.outputs["Instances"], go.inputs[0])
    return ng


def _input_id(ng: bpy.types.NodeTree, name: str) -> str:
    return next(it.identifier for it in ng.interface.items_tree
                if getattr(it, "in_out", "") == "INPUT" and it.name == name)


def set_modifier_input(mod: bpy.types.Modifier, name: str, value) -> None:
    """Set a Geometry Nodes modifier's input by its socket name. Blender 5 keeps the values in
    mod.properties.inputs.<identifier>.value; earlier versions in ID properties."""
    ident = _input_id(mod.node_group, name)
    props = getattr(mod, "properties", None)
    if props is not None and hasattr(props, "inputs"):
        getattr(props.inputs, ident).value = value
    else:
        mod[ident] = value


def get_modifier_input(mod: bpy.types.Modifier, name: str):
    ident = _input_id(mod.node_group, name)
    props = getattr(mod, "properties", None)
    if props is not None and hasattr(props, "inputs"):
        return getattr(props.inputs, ident).value
    return mod[ident]


class FoliageBuilder:
    """Builds foliage objects for one import; prototypes are shared per mesh and material."""

    def __init__(self, mesh_builder: MeshBuilder, mat_builder: Optional[MaterialBuilder],
                 proto_collection: Callable[[], bpy.types.Collection]) -> None:
        """proto_collection: gives the (excluded) collection prototypes go in, made on first use."""
        self.mesh_builder = mesh_builder
        self.mat_builder = mat_builder
        self.proto_collection = proto_collection
        self._protos: Dict[Tuple[str, str], bpy.types.Object] = {}

    def prototype(self, fi: FoliageInstances) -> bpy.types.Object:
        """The mesh as an object at the origin, with the foliage's material in every slot."""
        mpkg, mexp = fi.mesh
        mat_key = fi.material[0].canonical_object_key(fi.material[1].uindex) if fi.material and self.mat_builder else ""
        key = (mpkg.canonical_object_key(mexp.uindex), mat_key)
        obj = self._protos.get(key)
        if obj is not None:
            return obj
        mesh = self.mesh_builder.get_or_create_static_mesh(mpkg, mexp)
        if mat_key:
            try:
                mat = self.mat_builder.get_or_create_material(*fi.material)
                mesh = mesh.copy()  # attribute arrays are shared; only the material list differs
                mesh.name = f"{mexp.object_name}.{fi.material[1].object_name}"
                for i in range(max(1, len(mesh.materials))):
                    if i < len(mesh.materials):
                        mesh.materials[i] = mat
                    else:
                        mesh.materials.append(mat)
                ensure_default_vertex_colors(mesh)
            except Exception as ex:
                note_issue(self.mesh_builder.resolver, "foliage material", f"{mexp.object_name}", ex)
        obj = bpy.data.objects.new(mesh.name, mesh)
        obj["me3_foliage_prototype"] = True
        self.proto_collection().objects.link(obj)
        self._protos[key] = obj
        return obj

    def build(self, fi: FoliageInstances, name: str, collection: bpy.types.Collection,
              offset: Tuple[float, float, float] = (0.0, 0.0, 0.0)) -> Optional[bpy.types.Object]:
        n = len(fi.locations)
        if n == 0:
            return None
        proto = self.prototype(fi)
        locs = fi.locations + np.asarray(offset, dtype=np.float64)
        quats, scales = axes_to_blender(fi.axes)
        me = bpy.data.meshes.new(name)
        me.vertices.add(n)
        me.vertices.foreach_set("co", ue3_positions_to_blender(locs.astype(np.float32)).astype(np.float32).ravel())
        me.attributes.new("me3_rotation", "QUATERNION", "POINT").data.foreach_set(
            "value", quats.astype(np.float32).ravel())
        me.attributes.new("me3_scale", "FLOAT_VECTOR", "POINT").data.foreach_set(
            "vector", scales.astype(np.float32).ravel())
        me.update()
        obj = bpy.data.objects.new(name, me)
        obj["me3_foliage_mesh"] = fi.name
        obj["me3_foliage_count"] = n
        obj["me3_foliage_exact"] = fi.exact
        obj["me3_foliage_source"] = fi.source
        ng = foliage_node_group()
        mod = obj.modifiers.new("ME3 Foliage", "NODES")
        mod.node_group = ng
        set_modifier_input(mod, "Instance", proto)
        set_modifier_input(mod, "Viewport Display", min(1.0, VIEWPORT_BUDGET / n))
        collection.objects.link(obj)
        return obj
