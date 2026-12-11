"""Per-instance vertex colours on shared meshes.

Some level instances carry their own per-vertex data: override vertex colours, and vertex
light-maps. Copying the mesh for each such instance writes its whole geometry into the
.blend again. Instead, every instance keeps the shared mesh, and the per-instance values
of one import go into a single point-only "data" mesh per attribute, one slice per
instance. A Geometry Nodes modifier on the instance ("ME3 Vertex Data" group) reads its
slice (vertex index + Offset) and stores it on the shared geometry as a per-vertex colour
attribute, which materials read by name as before.

The data objects are not linked to any scene. The modifiers referencing them keep them
in the file, and they go away with the last object using them.
"""

from __future__ import annotations

from typing import Dict, List, Optional

import bpy
import numpy as np

from .reuse import ME3_KEY

GROUP_NAME = "ME3 Vertex Data"
GROUP_KEY = "me3_vertex_data_group_v1"
MODIFIER_PREFIX = "ME3 "

_IN_DATA, _IN_OFFSET, _IN_ATTR = "Data", "Offset", "Attribute"


def _node_group() -> bpy.types.GeometryNodeTree:
    for ng in bpy.data.node_groups:
        if ng.get(ME3_KEY) == GROUP_KEY and ng.library is None:
            return ng
    ng = bpy.data.node_groups.new(GROUP_NAME, "GeometryNodeTree")
    ng[ME3_KEY] = GROUP_KEY
    iface = ng.interface
    iface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    iface.new_socket(_IN_DATA, in_out="INPUT", socket_type="NodeSocketObject")
    iface.new_socket(_IN_OFFSET, in_out="INPUT", socket_type="NodeSocketInt")
    iface.new_socket(_IN_ATTR, in_out="INPUT", socket_type="NodeSocketString")
    iface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes, links = ng.nodes, ng.links

    def node(kind: str, x: float, y: float, **attrs):
        n = nodes.new(kind)
        n.location = (x, y)
        for k, v in attrs.items():
            setattr(n, k, v)
        return n

    g_in = node("NodeGroupInput", -800, 0)
    g_out = node("NodeGroupOutput", 400, 0)
    info = node("GeometryNodeObjectInfo", -550, -150)
    named = node("GeometryNodeInputNamedAttribute", -550, -350, data_type="FLOAT_COLOR")
    index = node("GeometryNodeInputIndex", -550, -500)
    add = node("FunctionNodeIntegerMath", -350, -500, operation="ADD")
    sample = node("GeometryNodeSampleIndex", -150, -200, data_type="FLOAT_COLOR", domain="POINT")
    store = node("GeometryNodeStoreNamedAttribute", 150, 0, data_type="FLOAT_COLOR", domain="POINT")
    links.new(g_in.outputs[_IN_DATA], info.inputs["Object"])
    links.new(g_in.outputs[_IN_ATTR], named.inputs["Name"])
    links.new(info.outputs["Geometry"], sample.inputs["Geometry"])
    links.new(named.outputs["Attribute"], sample.inputs["Value"])
    links.new(index.outputs["Index"], add.inputs[0])
    links.new(g_in.outputs[_IN_OFFSET], add.inputs[1])
    links.new(add.outputs[0], sample.inputs["Index"])
    links.new(g_in.outputs["Geometry"], store.inputs["Geometry"])
    links.new(g_in.outputs[_IN_ATTR], store.inputs["Name"])
    links.new(sample.outputs["Value"], store.inputs["Value"])
    links.new(store.outputs["Geometry"], g_out.inputs["Geometry"])
    return ng


def _set_inputs(mod: bpy.types.NodesModifier, values: Dict[str, object]) -> None:
    ids = {s.name: s.identifier for s in mod.node_group.interface.items_tree if getattr(s, "in_out", "") == "INPUT"}
    inputs = mod.properties.inputs
    for name, value in values.items():
        getattr(inputs, ids[name]).value = value


class VertexDataStore:
    """Collects one import's per-instance vertex colours; call finish() once at the end."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._chunks: Dict[str, List[np.ndarray]] = {}
        self._sizes: Dict[str, int] = {}
        self._objects: Dict[str, bpy.types.Object] = {}
        self._group: Optional[bpy.types.GeometryNodeTree] = None

    def add(self, obj: bpy.types.Object, attr: str, rgba: np.ndarray) -> None:
        """Give `obj` the per-vertex colours `rgba` ((N, 4), N = its mesh's vertices) as `attr`."""
        rgba = np.ascontiguousarray(rgba, dtype=np.float32).reshape(-1, 4)
        data_obj = self._objects.get(attr)
        if data_obj is None:
            data_obj = bpy.data.objects.new(f"{self._name}_{attr}", bpy.data.meshes.new(f"{self._name}_{attr}"))
            data_obj["me3_vertex_data"] = attr
            self._objects[attr] = data_obj
            self._chunks[attr] = []
            self._sizes[attr] = 0
        if self._group is None:
            self._group = _node_group()
        mod = obj.modifiers.new(f"{MODIFIER_PREFIX}{attr}", "NODES")
        mod.node_group = self._group
        _set_inputs(mod, {_IN_DATA: data_obj, _IN_OFFSET: self._sizes[attr], _IN_ATTR: attr})
        self._chunks[attr].append(rgba)
        self._sizes[attr] += len(rgba)

    def finish(self) -> None:
        """Write the collected values into the data meshes."""
        for attr, chunks in self._chunks.items():
            if not chunks:
                continue
            values = np.concatenate(chunks)
            mesh = self._objects[attr].data
            mesh.vertices.add(len(values))  # positions stay at the origin
            col = mesh.color_attributes.new(name=attr, type="FLOAT_COLOR", domain="POINT")
            col.data.foreach_set("color", values.ravel())
            mesh.update()
            chunks.clear()


def ensure_default_vertex_colors(mesh: Optional[bpy.types.Mesh], materials=None) -> bool:
    """Give `mesh` an all-white "Color" attribute when it has none and one of its materials reads it.

    A mesh the game draws without a colour stream reads white (the engine's null colour buffer),
    but Blender's Color Attribute node reads black for a missing layer. Materials that read the
    layer are marked `me3_uses_vertex_color`. `materials` defaults to the mesh's own; pass the
    object's when its slots are linked to the object. Returns whether a layer was added.
    """
    if mesh is None or mesh.color_attributes.get("Color") is not None:
        return False
    mats = mesh.materials if materials is None else materials
    if not any(m is not None and m.get("me3_uses_vertex_color") for m in mats):
        return False
    col = mesh.color_attributes.new(name="Color", type="BYTE_COLOR", domain="POINT")
    col.data.foreach_set("color", np.ones(len(mesh.vertices) * 4, dtype=np.float32))
    return True


def instance_vertex_colors(obj: bpy.types.Object, attr: str) -> Optional[np.ndarray]:
    """The (N, 4) colours `obj` gets as `attr` from its vertex-data modifier, or None (for tests and tools)."""
    mod = obj.modifiers.get(f"{MODIFIER_PREFIX}{attr}")
    if mod is None or mod.node_group is None:
        return None
    ids = {s.name: s.identifier for s in mod.node_group.interface.items_tree if getattr(s, "in_out", "") == "INPUT"}
    inputs = mod.properties.inputs
    data_obj = getattr(inputs, ids[_IN_DATA]).value
    offset = getattr(inputs, ids[_IN_OFFSET]).value
    col = data_obj.data.color_attributes.get(attr) if data_obj is not None else None
    if col is None:
        return None
    n = len(obj.data.vertices)
    out = np.empty(len(col.data) * 4, dtype=np.float32)
    col.data.foreach_get("color", out)
    return out.reshape(-1, 4)[offset:offset + n]
