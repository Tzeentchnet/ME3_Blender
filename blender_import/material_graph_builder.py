"""Material graphs translated node by node from the materials' authored expression graphs.

Cooking strips a Material's expression graph; LegendaryExplorer's graph archives hold the authored
graphs of the Legendary Edition's materials (see me3_io/material_graph.py). GraphTranslator walks a
graph from the material's inputs and builds the same maths in Blender nodes, so every master in the
archive is shaded as its graph says, not by a hand-built approximation. The expressions follow
LegendaryExplorer's material compiler (LegendaryExplorerCore/Shaders/MaterialShaderCompiler.cs),
whose output reproduces the shipping shaders.

Spaces. The graph sees what the game's shader sees:
- UVs are the game's (v down): the TexCoord's Blender UV becomes (u, 1 - v), and a sample's game UV
  goes back the same way (meshes store 1 - v and images are bottom-up, so the two flips cancel).
- Tangent space is UE3's: X the tangent, Y the binormal (dP/dv, opposite Blender's bitangent, which
  is why normal maps import with green inverted; samples of those textures invert it back), Z the
  normal. CameraVector, ReflectionVector and LightVector are built in it from Blender's frame.
- World space is UE3's (Blender's with Y negated), positions in UE3 units (cm).
The material's Normal input, a UE3 tangent-space normal, is turned back into Blender's convention
for a Normal Map node.

Approximations: there is no single light. LightVector is a light straight above, and the BioWare
per-light highlight nodes (Phong / Blinn / Aniso spec, which masters add into a colour, as the eyes
add a lens glint to the albedo) give zero: Blender's lights make highlights through the BSDF. Scene
colour and depth reads are constant (black, far); Custom HLSL nodes give zero; vertex shader inputs
(WorldPositionOffset), distortion and the two-sided lighting (transmission) inputs are left out.
Materials record what was left out in "me3_graph_unsupported" and "me3_graph_light_terms".
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Callable, Dict, List, Optional, Sequence, Tuple, Union

import bpy

from ..me3_io.diagnostics import note_issue
from ..me3_io.material import MaterialData, TextureRef
from ..me3_io.material_graph import GraphExport, MaterialGraph
from ..me3_io.properties import parse_export_properties
from ..me3_io.texture import is_normal_map_format, name_suggests_normal_map

UE_UNITS_PER_METRE = 100.0
# Blender's bitangent is BITANGENT_SIGN * cross(N, T) on imported meshes (measured: see
# tests/test_blender_legendary.py, check_graph_frame); UE3's binormal is its negative.
BITANGENT_SIGN = 1.0
# The shared node group whose output is the game's Time (seconds): frame / fps, by a driver.
TIME_GROUP = "ME3 Time"
_TIME_NODE = "Time"

Scalar = Union[float, bpy.types.NodeSocket]


def _param_node_name(param: str) -> str:
    from .material_builder import param_node_name
    return param_node_name(param)


def _is_socket(x) -> bool:
    return isinstance(x, bpy.types.NodeSocket)


class V:
    """A graph value of n = 1..4 components. n == 1: `xyz` is a float socket or a float. n >= 2: `xyz`
    is a vector socket or a 3-tuple (z is 0 for n == 2), and n == 4 adds `w` (a float socket or float).
    Constants stay Python numbers, so constant sub-graphs fold."""

    __slots__ = ("n", "xyz", "w")

    def __init__(self, n: int, xyz, w=None) -> None:
        self.n = n
        self.xyz = xyz
        self.w = w if n == 4 else None

    @property
    def const(self) -> bool:
        return not _is_socket(self.xyz) and (self.n < 4 or not _is_socket(self.w))

    def comps_const(self) -> List[float]:
        if self.n == 1:
            return [float(self.xyz)]
        out = [float(c) for c in self.xyz[: min(self.n, 3)]]
        if self.n == 4:
            out.append(float(self.w))
        return out

    @staticmethod
    def of(values: Sequence[float]) -> "V":
        vals = [float(v) for v in values][:4]
        n = len(vals)
        if n == 1:
            return V(1, vals[0])
        xyz = tuple((vals + [0.0, 0.0])[:3])
        return V(n, xyz, vals[3] if n == 4 else None)


def _zero(n: int) -> V:
    return V.of([0.0] * n)


_SCALAR_OPS: Dict[str, Callable[[float, float], float]] = {
    "ADD": lambda a, b: a + b,
    "SUBTRACT": lambda a, b: a - b,
    "MULTIPLY": lambda a, b: a * b,
    "DIVIDE": lambda a, b: a / b if b != 0 else 0.0,
    "POWER": lambda a, b: (a ** b) if a > 0 or (a == 0 and b > 0) else (0.0 if a == 0 else float("nan")),
    "MINIMUM": min,
    "MAXIMUM": max,
    "MODULO": lambda a, b: math.fmod(a, b) if b != 0 else 0.0,
}
_UNARY: Dict[str, Tuple[str, str, Callable[[float], float]]] = {
    # name: (Math op, Vector Math op, Python)
    "Abs": ("ABSOLUTE", "ABSOLUTE", abs),
    "Floor": ("FLOOR", "FLOOR", math.floor),
    "Ceil": ("CEIL", "CEIL", math.ceil),
    "Frac": ("FRACT", "FRACTION", lambda x: x - math.floor(x)),
    "SquareRoot": ("SQRT", "", lambda x: math.sqrt(x) if x >= 0 else float("nan")),
    "Sine": ("SINE", "SINE", math.sin),
    "Cosine": ("COSINE", "COSINE", math.cos),
}
_MATERIAL_INPUT_DEFAULTS = {
    "DiffuseColor": (0.0, 0.0, 0.0),
    "SpecularColor": (0.0, 0.0, 0.0),
    "SpecularPower": (15.0,),
    "Normal": (0.0, 0.0, 1.0),
    "EmissiveColor": (0.0, 0.0, 0.0),
    "Opacity": (1.0,),
    "OpacityMask": (1.0,),
    "CustomLighting": (0.0, 0.0, 0.0),
    "CustomLightingDiffuse": (0.0, 0.0, 0.0),
}
# BioMaterialExpressionEffectMatBaseProperty: property id -> (components when cast, default when unconnected)
_BASE_PROPERTY = {
    "MP_EmissiveColor": (3, (0, 0, 0)), "MP_Opacity": (1, (1,)), "MP_OpacityMask": (1, (1,)),
    "MP_Distortion": (2, (0, 0)), "MP_TwoSidedLightingMask": (3, (0, 0, 0)), "MP_DiffuseColor": (3, (0, 0, 0)),
    "MP_DiffusePower": (1, (0,)), "MP_SpecularColor": (3, (0, 0, 0)), "MP_SpecularPower": (1, (15,)),
    "MP_Normal": (3, (0, 0, 1)), "MP_CustomLighting": (3, (0, 0, 0)), "MP_CustomLightingDiffuse": (1, (0,)),
    "MP_TMissionMask": (1, (0,)), "MP_TMissionColor": (3, (1, 1, 1)),
}
_BASE_PROPERTY_IDS = [
    "MP_EmissiveColor", "MP_Opacity", "MP_OpacityMask", "MP_Distortion", "MP_TwoSidedLightingMask", "MP_DiffuseColor",
    "MP_DiffusePower", "MP_SpecularColor", "MP_SpecularPower", "MP_Normal", "MP_CustomLighting", "MP_CustomLightingDiffuse",
    "MP_AnisotropicDirection", "MP_WorldPositionOffset", "MP_TMissionMask", "MP_TMissionColor",
]
_CUSTOM_OUTPUT = {"CMOT_Float1": 1, "CMOT_Float2": 2, "CMOT_Float3": 3, "CMOT_Float4": 4}


def time_socket_group() -> bpy.types.ShaderNodeTree:
    """The shared "ME3 Time" node group: one output, the game's Time in seconds (frame / fps, driven)."""
    ng = bpy.data.node_groups.get(TIME_GROUP)
    if ng is not None and ng.bl_idname == "ShaderNodeTree":
        return ng
    ng = bpy.data.node_groups.new(TIME_GROUP, "ShaderNodeTree")
    ng.interface.new_socket("Time", in_out="OUTPUT", socket_type="NodeSocketFloat")
    out = ng.nodes.new("NodeGroupOutput")
    out.location = (200, 0)
    val = ng.nodes.new("ShaderNodeValue")
    val.name = val.label = _TIME_NODE
    ng.links.new(val.outputs[0], out.inputs[0])
    try:
        fcurve = val.outputs[0].driver_add("default_value")
        drv = fcurve.driver
        drv.type = "SCRIPTED"
        var = drv.variables.new()
        var.name = "fps"
        var.type = "SINGLE_PROP"
        var.targets[0].id_type = "SCENE"
        var.targets[0].id = bpy.context.scene
        var.targets[0].data_path = "render.fps"
        drv.expression = "frame / fps"
    except Exception:
        pass  # no scene (background tests without one): Time stays 0
    return ng


class GraphTranslator:
    """Builds one material's graph into `nodes` / `links`, onto the Principled BSDF `bsdf`."""

    def __init__(self, builder, mat: bpy.types.Material, mdata: MaterialData, graph: MaterialGraph, nodes, links, bsdf,
                 out_node, game_key: str) -> None:
        self.b = builder
        self.mat = mat
        self.mdata = mdata
        self.graph = graph
        self.nodes = nodes
        self.links = links
        self.bsdf = bsdf
        self.out_node = out_node
        self.game_key = game_key
        self.memo: Dict[int, V] = {}
        self.active: set = set()
        self.unsupported: Counter = Counter()
        self.light_terms: Counter = Counter()  # per-light terms left out (see _compile)
        self._params: Dict[str, bpy.types.NodeSocket] = {}
        self._seps: Dict[int, bpy.types.Node] = {}
        self._shared: Dict[str, object] = {}
        self._normal: Optional[V] = None
        self._normal_busy = False
        self._scalars = {k.lower(): v for k, v in mdata.scalars.items()}
        self._vectors = {k.lower(): v for k, v in mdata.vectors.items()}
        self._switches = {k.lower(): v for k, v in mdata.static_switches.items()}
        self._tex_params = {k.lower(): v for k, v in mdata.texture_params.items()}
        self._tex_params2d = {k.lower(): v for k, v in mdata.all_textures.items()}
        self.uses_vertex_color = False
        # A terrain layer (see layer_inputs): every TextureCoordinate is the layer's mapping, as
        # FTerrainMaterialCompiler compiles it, and vertex colour is white (no colour stream)
        self.uv_override: Optional[Callable[[int], V]] = None
        self.white_vertex_color = False

    # ---- node helpers -------------------------------------------------------------------------

    def _node(self, kind: str, label: str = ""):
        n = self.nodes.new(kind)
        if label:
            n.label = label
        return n

    def _feed(self, value, sock) -> None:
        if _is_socket(value):
            self.links.new(value, sock)
        elif isinstance(value, (tuple, list)):
            vals = [float(c) for c in value]
            dv = sock.default_value
            n = len(dv) if hasattr(dv, "__len__") else 1
            sock.default_value = tuple((vals + [1.0] * 4)[:n]) if n > 1 else vals[0]
        else:
            dv = sock.default_value
            sock.default_value = (float(value),) * len(dv) if hasattr(dv, "__len__") else float(value)

    def _math(self, op: str, a, b=0.0, c=None):
        if not _is_socket(a) and not _is_socket(b) and op in _SCALAR_OPS and c is None:
            return _SCALAR_OPS[op](float(a), float(b))
        n = self._node("ShaderNodeMath")
        n.operation = op
        self._feed(a, n.inputs[0])
        self._feed(b, n.inputs[1])
        if c is not None:
            self._feed(c, n.inputs[2])
        return n.outputs[0]

    def _vmath(self, op: str, a, b=(0.0, 0.0, 0.0), c=None):
        n = self._node("ShaderNodeVectorMath")
        n.operation = op
        self._feed(a, n.inputs[0])
        self._feed(b, n.inputs["Scale"] if op == "SCALE" else n.inputs[1])
        if c is not None:
            self._feed(c, n.inputs[2])
        return n.outputs["Value" if op in ("DOT_PRODUCT", "LENGTH", "DISTANCE") else "Vector"]

    def _sep(self, sock) -> bpy.types.Node:
        key = sock.as_pointer()
        n = self._seps.get(key)
        if n is None:
            n = self._seps[key] = self._node("ShaderNodeSeparateXYZ")
            self.links.new(sock, n.inputs["Vector"])
        return n

    def comps(self, v: V) -> List[Scalar]:
        if v.const:
            return v.comps_const()
        if v.n == 1:
            return [v.xyz]
        if _is_socket(v.xyz):
            sep = self._sep(v.xyz)
            out: List[Scalar] = [sep.outputs[a] for a in "XYZ"[: min(v.n, 3)]]
        else:
            out = [float(c) for c in v.xyz[: min(v.n, 3)]]
        if v.n == 4:
            out.append(v.w)
        return out

    def join(self, comps: Sequence[Scalar]) -> V:
        comps = list(comps)[:4]
        n = len(comps)
        if not any(_is_socket(c) for c in comps):
            return V.of(comps)
        if n == 1:
            return V(1, comps[0])
        xyz3 = (comps + [0.0, 0.0])[:3]
        if not any(_is_socket(c) for c in xyz3):
            xyz = tuple(float(c) for c in xyz3)
        else:
            # X, Y, Z of one Separate XYZ, in order: its input vector again
            sep = xyz3[0].node if _is_socket(xyz3[0]) else None
            if sep is not None and sep.bl_idname == "ShaderNodeSeparateXYZ" and sep.inputs[0].links and \
                    all(_is_socket(c) and c.node == sep and c.name == a for c, a in zip(xyz3, "XYZ")):
                xyz = sep.inputs[0].links[0].from_socket
            else:
                comb = self._node("ShaderNodeCombineXYZ")
                for c, axis in zip(xyz3, "XYZ"):
                    self._feed(c, comb.inputs[axis])
                xyz = comb.outputs["Vector"]
        return V(n, xyz, comps[3] if n == 4 else None)

    def resize(self, v: V, n: int) -> V:
        """v with n components: a scalar broadcasts, a vector is cut or zero-padded."""
        if v.n == n:
            return v
        if v.n == 1:
            return self.join([v.xyz] * n)
        c = self.comps(v)
        return self.join((c + [0.0] * 4)[:n])

    def _wpart(self, v: V) -> Scalar:
        return v.w if v.n == 4 else (v.xyz if v.n == 1 else 0.0)

    # ---- arithmetic ---------------------------------------------------------------------------

    def arith(self, op: str, a: V, b: V) -> V:
        n = max(a.n, b.n) if (a.n == 1 or b.n == 1) else min(a.n, b.n)
        if a.n > 1 and b.n > 1 and a.n != b.n:
            a, b = self.resize(a, n), self.resize(b, n)
        if a.const and b.const:
            ca, cb = a.comps_const(), b.comps_const()
            ca = ca * n if len(ca) == 1 else ca
            cb = cb * n if len(cb) == 1 else cb
            return V.of([_SCALAR_OPS[op](x, y) for x, y in zip(ca, cb)])
        if n == 1:
            return V(1, self._math(op, a.xyz, b.xyz))
        xyz = self._vmath(op, a.xyz, b.xyz)  # a scalar operand broadcasts by implicit conversion
        w = self._math(op, self._wpart(a), self._wpart(b)) if n == 4 else None
        return V(n, xyz, w)

    def unary(self, name: str, v: V) -> V:
        mop, vop, py = _UNARY[name]
        if v.const:
            return V.of([py(c) for c in v.comps_const()])
        if v.n == 1:
            return V(1, self._math(mop, v.xyz))
        if vop:
            xyz = self._vmath(vop, v.xyz)
        else:  # no vector SQRT: x ^ 0.5
            xyz = self._vmath("POWER", v.xyz, (0.5, 0.5, 0.5))
        w = None
        if v.n == 4:
            w = py(v.w) if not _is_socket(v.w) else self._math(mop, v.w)
        return V(v.n, xyz, w)

    def dot(self, a: V, b: V) -> V:
        if a.n == 1 and b.n == 1:
            return self.arith("MULTIPLY", a, b)
        if a.const and b.const:
            ca, cb = a.comps_const(), b.comps_const()
            ca = ca * len(cb) if len(ca) == 1 else ca
            cb = cb * len(ca) if len(cb) == 1 else cb
            return V(1, sum(x * y for x, y in zip(ca, cb)))
        d = self._vmath("DOT_PRODUCT", a.xyz, b.xyz)
        if a.n == 4 and b.n == 4:
            d = self._math("ADD", d, self._math("MULTIPLY", a.w, b.w))
        return V(1, d)

    def lerp(self, a: V, b: V, t: V) -> V:
        n = max(a.n, b.n)
        a, b = self.resize(a, n), self.resize(b, n)
        if a.const and b.const and t.const:
            ct = t.comps_const()
            ct = ct * n if len(ct) == 1 else ct
            return V.of([x + (y - x) * s for x, y, s in zip(a.comps_const(), b.comps_const(), ct)])
        if t.const and t.n == 1:
            s = float(t.xyz)
            if s == 0.0:
                return a
            if s == 1.0:
                return b
        if n == 1:
            return V(1, self._mix("FLOAT", a.xyz, b.xyz, self.resize(t, 1).xyz))
        tv = t if t.n == 1 else self.resize(t, n)
        xyz = self._mix("VECTOR", a.xyz, b.xyz, tv.xyz, non_uniform=tv.n > 1)
        w = None
        if n == 4:
            tw = tv.xyz if tv.n == 1 else tv.w
            if not any(_is_socket(x) for x in (a.w, b.w, tw)):
                w = a.w + (b.w - a.w) * tw
            else:
                w = self._mix("FLOAT", a.w, b.w, tw)
        return V(n, xyz, w)

    def _mix(self, data_type: str, a, b, t, non_uniform: bool = False):
        n = self._node("ShaderNodeMix")
        n.data_type = data_type
        n.clamp_factor = False
        if data_type == "VECTOR":
            n.factor_mode = "NON_UNIFORM" if non_uniform else "UNIFORM"
        kind = "VALUE" if data_type == "FLOAT" else "VECTOR"
        fac_kind = "VECTOR" if non_uniform else "VALUE"
        ins = {}
        for s in n.inputs:
            ins.setdefault((s.name, s.type), s)
        self._feed(t, ins[("Factor", fac_kind)])
        self._feed(a, ins[("A", kind)])
        self._feed(b, ins[("B", kind)])
        return next(s for s in n.outputs if s.type == kind)

    def clamp(self, v: V, lo: Optional[V], hi: Optional[V]) -> V:
        if lo is not None:
            v = self.arith("MAXIMUM", v, lo)
        if hi is not None:
            v = self.arith("MINIMUM", v, hi)
        return v

    def mask(self, v: V, flags: Sequence[bool]) -> V:
        if not any(flags):
            return v
        if v.n == 4 and all(flags[:4]):
            return v
        c = self.comps(v)
        picked = []
        for i, on in enumerate(flags[:4]):
            if on:
                picked.append(c[i] if i < len(c) else (c[0] if len(c) == 1 else 0.0))
        if v.n >= 3 and len(picked) == 3 and flags[:3] == [True, True, True] and _is_socket(v.xyz):
            return V(3, v.xyz)
        return self.join(picked)

    def normalize(self, v: V) -> V:
        if v.const:
            c = v.comps_const()
            ln = math.sqrt(sum(x * x for x in c)) or 1.0
            return V.of([x / ln for x in c])
        if v.n == 1:
            return V(1, self._math("SIGN", v.xyz))
        return V(3 if v.n == 4 else v.n, self._vmath("NORMALIZE", v.xyz))

    # ---- spaces -------------------------------------------------------------------------------

    def _shared_node(self, key: str, make):
        hit = self._shared.get(key)
        if hit is None:
            hit = self._shared[key] = make()
        return hit

    def _geometry(self):
        return self._shared_node("geo", lambda: self._node("ShaderNodeNewGeometry"))

    def _frame(self):
        """(T, B_ue, N): Blender-world sockets of the tangent, UE3's binormal and the normal."""
        def make():
            geo = self._geometry()
            tan = self._node("ShaderNodeTangent")
            tan.direction_type = "UV_MAP"
            tan.uv_map = "UVMap"
            n = geo.outputs["Normal"]
            # Blender's bitangent is BITANGENT_SIGN * cross(N, T); UE3's binormal is its negative.
            b_ue = self._vmath("CROSS_PRODUCT", tan.outputs["Tangent"], n) if BITANGENT_SIGN > 0 \
                else self._vmath("CROSS_PRODUCT", n, tan.outputs["Tangent"])
            return tan.outputs["Tangent"], b_ue, n
        return self._shared_node("frame", make)

    def to_tangent(self, world_bl) -> V:
        """A Blender-world vector socket in UE3 tangent space."""
        t, b, n = self._frame()
        return self.join([self._vmath("DOT_PRODUCT", world_bl, t), self._vmath("DOT_PRODUCT", world_bl, b),
                          self._vmath("DOT_PRODUCT", world_bl, n)])

    def from_tangent(self, v: V):
        """A UE3 tangent-space value as a Blender-world vector socket."""
        t, b, n = self._frame()
        c = self.comps(self.resize(v, 3))
        # A float socket into a vector input broadcasts (f, f, f)
        out = self._vmath("MULTIPLY", t, c[0])
        out = self._vmath("MULTIPLY_ADD", b, c[1], out)
        return self._vmath("MULTIPLY_ADD", n, c[2], out)

    def bl_to_ue_world(self, sock) -> V:
        return V(3, self._vmath("MULTIPLY", sock, (1.0, -1.0, 1.0)))

    def ue_to_bl_world(self, v: V):
        return self._vmath("MULTIPLY", self.resize(v, 3).xyz, (1.0, -1.0, 1.0))

    def camera_vector(self) -> V:
        return self._shared_node("camvec", lambda: self.to_tangent(self._geometry().outputs["Incoming"]))

    def light_vector(self) -> V:
        """No single light: one straight above (UE3 world +Z), in tangent space."""
        def make():
            # (0, 0, 1) . T etc.: the frame vectors' Z components (UE3 and Blender share +Z)
            t, b, n = self._frame()
            return self.join([self.comps(V(3, t))[2], self.comps(V(3, b))[2], self.comps(V(3, n))[2]])
        return self._shared_node("lightvec", make)

    def normal_tangent(self) -> V:
        """The material's Normal input (UE3 tangent space, normalized), for ReflectionVector."""
        if self._normal is None:
            if self._normal_busy:
                return V.of((0.0, 0.0, 1.0))
            self._normal_busy = True
            v = self.material_input("Normal")
            self._normal = self.normalize(self.resize(v, 3)) if v is not None else V.of((0.0, 0.0, 1.0))
            self._normal_busy = False
        return self._normal

    def reflection_vector(self) -> V:
        def make():
            n = self.normal_tangent()
            c = self.camera_vector()
            two_ndc = self.arith("MULTIPLY", self.dot(n, c), V(1, 2.0))
            return self.arith("SUBTRACT", self.arith("MULTIPLY", n, two_ndc), c)
        return self._shared_node("reflvec", make)

    def time(self) -> V:
        def make():
            grp = self._node("ShaderNodeGroup", "Time")
            grp.node_tree = time_socket_group()
            return V(1, grp.outputs[0])
        return self._shared_node("time", make)

    def uv(self, index: int) -> V:
        """Texture coordinate `index` in the game's UV space (u, 1 - v)."""
        if self.uv_override is not None:
            return self.uv_override(index)

        def make():
            node = self._node("ShaderNodeUVMap")
            node.uv_map = "UVMap" if index == 0 else f"UVMap_{index}"
            return V(2, self._vmath("MULTIPLY_ADD", node.outputs["UV"], (1.0, -1.0, 0.0), (0.0, 1.0, 0.0)))
        return self._shared_node(f"uv{index}", make)

    def _blender_uv(self, coords: V):
        c = self.resize(coords, 2) if coords.n < 2 else coords
        if c.const:
            u, v = c.comps_const()[:2]
            return (u, 1.0 - v, 0.0)
        return self._vmath("MULTIPLY_ADD", c.xyz, (1.0, -1.0, 0.0), (0.0, 1.0, 0.0))

    # ---- parameters ---------------------------------------------------------------------------

    def scalar_param(self, name: str, default: float) -> V:
        key = "s:" + name.lower()
        sock = self._params.get(key)
        if sock is None:
            val = self._scalars.get(name.lower(), default)
            n = self._node("ShaderNodeValue", name)
            n.name = _param_node_name(name)
            n.outputs[0].default_value = float(val)
            sock = self._params[key] = n.outputs[0]
        return V(1, sock)

    def vector_param(self, name: str, default) -> V:
        key = "v:" + name.lower()
        val = self._vectors.get(name.lower(), default)
        sock = self._params.get(key)
        if sock is None:
            n = self._node("ShaderNodeRGB", name)
            n.name = _param_node_name(name)
            n.outputs[0].default_value = (float(val[0]), float(val[1]), float(val[2]), 1.0)
            sock = self._params[key] = n.outputs[0]
        return V(4, sock, float(val[3]) if len(val) > 3 else 1.0)

    def static_switch(self, props: dict) -> bool:
        name = str(props.get("ParameterName", "") or "")
        hit = self._switches.get(name.lower())
        return bool(props.get("DefaultValue", False)) if hit is None else bool(hit)

    # ---- textures -----------------------------------------------------------------------------

    def texture_ref(self, e: GraphExport, props: dict, want_cube: bool) -> Optional[TextureRef]:
        """The texture a sample node reads: the instance chain's parameter value, else its default."""
        pname = str(props.get("ParameterName", "") or "")
        if pname and pname != "None" and "Parameter" in e.cls:
            hit = self._tex_params.get(pname.lower())
            if hit is None and not want_cube:
                hit = self._tex_params2d.get(pname.lower())
            if hit is not None:
                return hit
        ref = props.get("Texture")
        if not ref:
            return None
        return self._resolve_graph_texture(int(ref))

    def _resolve_graph_texture(self, ref: int) -> Optional[TextureRef]:
        pkg = self.graph.package
        path = pkg.import_full_path(ref) if ref < 0 else f"{pkg.source}.{pkg.path(ref)}"
        cls = pkg.class_of(ref) or "Texture2D"
        key = "tex:" + path.lower()
        if key in self._shared:
            return self._shared[key]
        name = path.rsplit(".", 1)[-1].lower()
        md = self.mdata
        hit = None
        # The cooked material's own texture list first: the textures its shaders sample.
        pool = list(md.referenced_textures) + list(md.cube_textures.values()) + list(md.flipbook_textures.values())
        same = [t for t in pool if t.export.object_name.lower() == name]
        hit = next((t for t in same if t.pkg.get_full_object_path(t.export.uindex).lower() == path.lower()), None) or \
            next(iter(same), None)
        if hit is None and self.b.resolver is not None:
            try:
                res = self.b.resolver.resolve_path(path, cls, near=md.root_pkg)
            except Exception as ex:
                note_issue(self.b.resolver, "material graph texture", path, ex)
                res = None
            if res is not None:
                hit = TextureRef(param_name=res[1].object_name, pkg=res[0], export=res[1])
        self._shared[key] = hit
        return hit

    def _texture_props(self, ref: TextureRef) -> dict:
        key = "tprops:" + ref.pkg.canonical_object_key(ref.export.uindex)
        hit = self._shared.get(key)
        if hit is None:
            try:
                props, _ = parse_export_properties(ref.pkg, ref.export)
                hit = {k: props.get(k) for k in ("Format", "CompressionSettings", "UnpackMin", "UnpackMax", "SRGB",
                                                  "HorizontalImages", "VerticalImages")}
            except Exception:
                hit = {}
            self._shared[key] = hit
        return hit

    def sample(self, e: GraphExport, props: dict, coords: Optional[V]) -> V:
        is_cube_node = "Cube" in e.cls
        ref = self.texture_ref(e, props, is_cube_node)
        if ref is None:
            self.unsupported["missing texture"] += 1
            return _zero(4)
        if ref.export.class_name == "TextureCube":
            return self._sample_cube(ref, coords)
        if ref.export.class_name not in ("Texture2D", "TextureFlipBook", "LightMapTexture2D", "ShadowMapTexture2D"):
            self.unsupported[f"texture {ref.export.class_name}"] += 1
            return _zero(4)
        if coords is None:
            coords = self.uv(0)
        if ref.export.class_name == "TextureFlipBook":
            # Frame 0 of the flipbook's grid
            tp = self._texture_props(ref)
            h = float(tp.get("HorizontalImages") or 1) or 1.0
            vv = float(tp.get("VerticalImages") or 1) or 1.0
            coords = self.arith("MULTIPLY", self.resize(coords, 2), V.of((1.0 / h, 1.0 / vv)))
        return self.sample_2d(ref, coords, "Normal" in e.cls)

    def sample_2d(self, ref: TextureRef, coords: V, normal_node: bool = False) -> V:
        tp = self._texture_props(ref)
        compression = str(tp.get("CompressionSettings") or "")
        unpack_normal = compression.startswith("TC_Normalmap") or (normal_node and not compression)
        flipped = self.b._green_flipped(ref)
        img = self.b.get_or_create_image(ref, force_non_color=unpack_normal or flipped)
        if img is None:
            self.unsupported["texture not decoded"] += 1
            return V.of((0.0, 0.0, 0.0, 1.0)) if not unpack_normal else V.of((0.0, 0.0, 1.0, 1.0))
        key = f"img:{img.name}|{coords.xyz if not _is_socket(coords.xyz) else coords.xyz.as_pointer()}"
        hit = self._shared.get(key)
        if hit is not None:
            return hit
        node = self._node("ShaderNodeTexImage", ref.param_name or ref.export.object_name)
        node.image = img
        addr_u, addr_v = self.b._texture_address(ref)
        node.extension = {"TA_Clamp": "EXTEND", "TA_Mirror": "MIRROR"}.get(addr_u, "REPEAT") if addr_u == addr_v else "REPEAT"
        self._feed(self._blender_uv(coords), node.inputs["Vector"])
        col = node.outputs["Color"]
        alpha = node.outputs["Alpha"]
        if unpack_normal:
            # BiasNormalizeNormalMap: rgb * 2 - 1, with the import's green inversion undone
            g = -2.0 if flipped else 2.0
            col = self._vmath("MULTIPLY_ADD", col, (2.0, g, 2.0), (-1.0, 1.0 if flipped else -1.0, -1.0))
        elif flipped:
            col = self._vmath("MULTIPLY_ADD", col, (1.0, -1.0, 1.0), (0.0, 1.0, 0.0))
        fmt = str(tp.get("Format") or "")
        if fmt == "PF_G8" and self.game_key in ("LE1", "LE2"):
            alpha = self.comps(V(3, col))[0]  # sampled .rrrr
        out = V(4, col, alpha)
        self._shared[key] = out
        return out

    def _sample_cube(self, ref: TextureRef, coords: Optional[V]) -> V:
        img = self.b.get_or_create_cube_image(ref)
        if img is None:
            self.unsupported["cube map not decoded"] += 1
            return _zero(4)
        node = self._node("ShaderNodeTexEnvironment", ref.export.object_name)
        node.image = img
        direction = self.ue_to_bl_world(coords) if coords is not None else self.ue_to_bl_world(self.transform_tangent_to_world(self.reflection_vector()))
        self.links.new(direction, node.inputs["Vector"])
        return V(4, node.outputs["Color"], 1.0)

    def transform_tangent_to_world(self, v: V) -> V:
        return self.bl_to_ue_world(self.from_tangent(v))

    # ---- graph walk ---------------------------------------------------------------------------

    def inp(self, props: dict, name: str) -> Optional[V]:
        d = props.get(name)
        if not isinstance(d, dict):
            return None
        if d.get("UseConstant"):
            c = d.get("Constant")
            if isinstance(c, (int, float)):
                return V(1, float(c))
            if isinstance(c, tuple):
                return V.of(c)
        ref = int(d.get("Expression", 0) or 0)
        if ref <= 0:
            return None
        v = self.expr(ref)
        if v is None:
            return None
        if d.get("Mask"):
            v = self.mask(v, [bool(d.get(m)) for m in ("MaskR", "MaskG", "MaskB", "MaskA")])
        return v

    def expr(self, ref: int) -> Optional[V]:
        hit = self.memo.get(ref)
        if hit is not None:
            return hit
        e = self.graph.expression(ref)
        if e is None or e.props is None:
            return None
        if ref in self.active:
            self.unsupported["cycle"] += 1
            return _zero(1)
        self.active.add(ref)
        try:
            v = self._compile(e, e.props)
        except Exception as ex:  # one broken node shouldn't lose the material
            note_issue(self.b.resolver, "material graph node", f"{self.graph.full_path}.{e.obj_name}", ex)
            v = None
        finally:
            self.active.discard(ref)
        if v is None:
            v = _zero(1)
        self.memo[ref] = v
        return v

    def _req(self, props: dict, name: str, default=(0.0,)) -> V:
        v = self.inp(props, name)
        return v if v is not None else V.of(default)

    def _compile(self, e: GraphExport, p: dict) -> Optional[V]:
        cls = e.cls
        short = cls.replace("MaterialExpression", "", 1) if cls.startswith("MaterialExpression") else cls
        if short in ("Add", "Subtract", "Multiply", "Divide"):
            op = {"Add": "ADD", "Subtract": "SUBTRACT", "Multiply": "MULTIPLY", "Divide": "DIVIDE"}[short]
            return self.arith(op, self._req(p, "A"), self._req(p, "B", (1.0,) if short in ("Multiply", "Divide") else (0.0,)))
        if short == "Constant":
            return V(1, float(p.get("R", 0.0)))
        if short == "Constant2Vector":
            return V.of((p.get("R", 0.0), p.get("G", 0.0)))
        if short == "Constant3Vector":
            return V.of((p.get("R", 0.0), p.get("G", 0.0), p.get("B", 0.0)))
        if short == "Constant4Vector":
            return V.of((p.get("R", 0.0), p.get("G", 0.0), p.get("B", 0.0), p.get("A", 0.0)))
        if short == "ScalarParameter":
            return self.scalar_param(str(p.get("ParameterName", "None")), float(p.get("DefaultValue", 0.0)))
        if short == "VectorParameter":
            dv = p.get("DefaultValue")
            if isinstance(dv, dict):
                dv = (dv.get("R", 0.0), dv.get("G", 0.0), dv.get("B", 0.0), dv.get("A", 0.0))
            return self.vector_param(str(p.get("ParameterName", "None")), dv if isinstance(dv, tuple) else (0.0, 0.0, 0.0, 1.0))
        if short == "MeshEmitterVertexColor":
            return self.vector_param("MeshEmitterVertexColor", (1.0, 1.0, 1.0, 1.0))
        if short == "StaticSwitchParameter":
            v = self.inp(p, "A" if self.static_switch(p) else "B")
            return v if v is not None else _zero(1)
        if short in ("TextureSample", "TextureSampleParameter2D", "TextureSampleParameterNormal",
                     "TextureSampleParameterCube", "TextureSampleParameter", "TextureSampleParameterSubUV",
                     "TextureSampleParameterMeshSubUV", "TextureSampleParameterMeshSubUVBlend", "ParticleSubUV",
                     "MeshSubUV", "MeshSubUVBlend", "DepthBiasBlend", "FlipBookSample"):
            return self.sample(e, p, self.inp(p, "Coordinates"))
        if short == "TextureCoordinate":
            uv = self.uv(int(p.get("CoordinateIndex", 0) or 0))
            ut, vt = float(p.get("UTiling", 1.0)), float(p.get("VTiling", 1.0))
            if ut == 1.0 and vt == 1.0:
                return uv
            return self.arith("MULTIPLY", uv, V.of((ut, vt)))
        if short in ("ComponentMask", "StaticComponentMaskParameter"):
            pre = "Default" if short.startswith("Static") else ""
            return self.mask(self._req(p, "Input"), [bool(p.get(pre + c)) for c in "RGBA"])
        if short == "LinearInterpolate":
            return self.lerp(self._req(p, "A"), self._req(p, "B", (1.0,)), self._req(p, "Alpha"))
        if short == "OneMinus":
            return self.arith("SUBTRACT", V(1, 1.0), self._req(p, "Input"))
        if short in ("Sine", "Cosine"):
            return self._sine(p, short == "Cosine")
        if short in _UNARY:
            return self.unary(short, self._req(p, "Input"))
        if short in ("Clamp", "ConstantClamp"):
            x = self._req(p, "Input")
            if short == "ConstantClamp":
                return self.clamp(x, V(1, float(p.get("Min", 0.0))), V(1, float(p.get("Max", 1.0))))
            return self.clamp(x, self.inp(p, "Min"), self.inp(p, "Max"))
        if short == "Power":
            return self.arith("POWER", self._req(p, "Base"), self._req(p, "Exponent", (1.0,)))
        if short == "Fmod":
            return self.arith("MODULO", self._req(p, "A"), self._req(p, "B", (1.0,)))
        if short == "DotProduct":
            return self.dot(self._req(p, "A"), self._req(p, "B"))
        if short == "CrossProduct":
            a, b = self.resize(self._req(p, "A"), 3), self.resize(self._req(p, "B"), 3)
            if a.const and b.const:
                (ax, ay, az), (bx, by, bz) = a.comps_const(), b.comps_const()
                return V.of((ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx))
            return V(3, self._vmath("CROSS_PRODUCT", a.xyz, b.xyz))
        if short == "AppendVector":
            return self.join(self.comps(self._req(p, "A")) + self.comps(self._req(p, "B")))
        if short == "Normalize":
            return self.normalize(self._req(p, "VectorInput", (0.0, 0.0, 1.0)))
        if short == "Distance":
            d = self.arith("SUBTRACT", self._req(p, "A"), self._req(p, "B"))
            return self.unary("SquareRoot", self.dot(d, d))
        if short == "If":
            return self._if(self._req(p, "A"), self._req(p, "B"), self._req(p, "AGreaterThanB"),
                            self._req(p, "AEqualsB"), self._req(p, "ALessThanB"))
        if short == "Desaturation":
            col = self._req(p, "Input")
            lum = p.get("LuminanceFactors")
            w = (lum.get("R", 0.3), lum.get("G", 0.59), lum.get("B", 0.11)) if isinstance(lum, dict) else \
                (tuple(lum[:3]) if isinstance(lum, tuple) else (0.3, 0.59, 0.11))
            grey = self.dot(self.resize(col, 3), V.of(w))
            pct = self.inp(p, "Percent")
            return self.lerp(col, grey, pct) if pct is not None else grey
        if short == "ConstantBiasScale":
            return self.arith("MULTIPLY", self.arith("ADD", V(1, float(p.get("Bias", 1.0))), self._req(p, "Input")),
                              V(1, float(p.get("Scale", 0.5))))
        if short == "SphereMask":
            d = self.arith("SUBTRACT", self._req(p, "A"), self._req(p, "B"))
            dist = self.unary("SquareRoot", self.dot(d, d))
            radius = max(float(p.get("AttenuationRadius", 256.0)), 1e-5)
            hard = max(float(p.get("HardnessPercent", 100.0)) * 0.01, 1e-5)
            shape = self.arith("MULTIPLY", self.arith("SUBTRACT", V(1, 1.0), self.arith("MULTIPLY", dist, V(1, 1.0 / radius))),
                               V(1, 1.0 / hard))
            return self.clamp(shape, V(1, 0.0), V(1, 1.0))
        if short == "DeriveNormalZ":
            xy = self.resize(self._req(p, "InXY"), 2)
            z = self.unary("SquareRoot", self.arith("SUBTRACT", V(1, 1.0), self.dot(xy, xy)))
            return self.join(self.comps(xy) + self.comps(z))
        if short == "Time":
            return self.time()
        if short == "Panner":
            coord = self.inp(p, "Coordinate") or self.uv(0)
            t = self.inp(p, "Time") or self.time()
            off = self.join([self.arith("MULTIPLY", t, V(1, float(p.get("SpeedX", 0.0)))).xyz,
                             self.arith("MULTIPLY", t, V(1, float(p.get("SpeedY", 0.0)))).xyz])
            return self.arith("ADD", off, coord)
        if short == "Rotator":
            return self._rotator(p)
        if short == "BumpOffset":
            coord = self.inp(p, "Coordinate") or self.uv(0)
            ratio = float(p.get("HeightRatio", 0.05))
            plane = float(p.get("ReferencePlane", 0.5))
            h = self.resize(self._req(p, "Height"), 1)
            off = self.arith("ADD", self.arith("MULTIPLY", V(1, ratio), h), V(1, -(plane * ratio)))
            cam = self.resize(self.camera_vector(), 2)
            return self.arith("ADD", self.arith("MULTIPLY", cam, off), coord)
        if short == "Fresnel":
            n = self.inp(p, "Normal") or V.of((0.0, 0.0, 1.0))
            d = self.arith("MAXIMUM", V(1, 0.0), self.dot(self.resize(n, 3), self.camera_vector()))
            return self.arith("POWER", self.arith("SUBTRACT", V(1, 1.0), d), V(1, float(p.get("Exponent", 3.0))))
        if short == "VertexColor":
            return self._vertex_color()
        if short in ("WorldPosition",):
            pos = self.bl_to_ue_world(self._geometry().outputs["Position"])
            return self.arith("MULTIPLY", pos, V(1, UE_UNITS_PER_METRE))
        if short == "ObjectWorldPosition":
            info = self._shared_node("objinfo", lambda: self._node("ShaderNodeObjectInfo"))
            return self.arith("MULTIPLY", self.bl_to_ue_world(info.outputs["Location"]), V(1, UE_UNITS_PER_METRE))
        if short == "CameraWorldPosition":
            cam = self._shared_node("camdata", lambda: self._node("ShaderNodeCameraData"))
            geo = self._geometry()
            pos = self._vmath("MULTIPLY_ADD", geo.outputs["Incoming"], self.join([cam.outputs["View Distance"]] * 3).xyz,
                              geo.outputs["Position"])
            return self.arith("MULTIPLY", self.bl_to_ue_world(pos), V(1, UE_UNITS_PER_METRE))
        if short == "CameraVector":
            return self.camera_vector()
        if short == "ReflectionVector":
            return self.reflection_vector()
        if short == "LightVector":
            return self.light_vector()
        if short == "Transform":
            return self._transform(p)
        if short == "TransformPosition":
            return self._req(p, "Input", (0.0, 0.0, 0.0, 1.0))
        if short in ("PixelDepth",):
            cam = self._shared_node("camdata", lambda: self._node("ShaderNodeCameraData"))
            return V(1, self._math("MULTIPLY", cam.outputs["View Z Depth"], UE_UNITS_PER_METRE))
        if short in ("SceneDepth", "DestDepth"):
            return V(1, 1.0e6)
        if short in ("SceneTexture", "DestColor"):
            self.unsupported[short] += 1
            return V.of((0.0, 0.0, 0.0, 1.0))
        if short == "ScreenPosition":
            return self._screen_position(bool(p.get("ScreenAlign")))
        if short in ("DepthBiasedAlpha",):
            return self._req(p, "Alpha", (1.0,))
        if short in ("DepthBiasedBlend",):
            return self._req(p, "RGB", (0.0, 0.0, 0.0))
        if short == "TwoSidedSign":
            return V(1, self._math("MULTIPLY_ADD", self._geometry().outputs["Backfacing"], -2.0, 1.0))
        if short == "LightmassReplace":
            return self._req(p, "Realtime")
        if short in ("DynamicParameter", "MeshEmitterDynamicParameter"):
            return V.of((1.0, 1.0, 1.0, 1.0))
        if short == "PerInstanceRandom":
            return V(1, 0.0)
        if short in ("LensFlareIntensity", "OcclusionPercentage"):
            return V(1, 1.0)
        if short in ("LensFlareRadialDistance", "LensFlareRayDistance", "LensFlareSourceDistance", "LensFlareOcclusion"):
            return V(1, 0.0)
        if short == "LightmapUVs":
            return self.uv(1)
        if short in ("WindDirectionAndSpeed",):
            return V.of((0.0, 0.0, 0.0, 0.0))
        if short in ("FoliageImpulseDirection", "FoliageNormalizedRotationAxisAndAngle", "WorldNormal"):
            return V.of((0.0, 0.0, 1.0))
        if short == "ObjectRadius":
            return V(1, 100.0)
        if short == "ObjectOrientation":
            return V.of((0.0, 0.0, 1.0))
        if short == "AntialiasedTextureMask":
            s = self.sample(e, p, self.inp(p, "Coordinates"))
            ch = {"TCC_Red": 0, "TCC_Green": 1, "TCC_Blue": 2, "TCC_Alpha": 3}.get(str(p.get("Channel", "TCC_Alpha")), 3)
            return V(1, self.comps(s)[ch]) if not s.const else V(1, s.comps_const()[min(ch, len(s.comps_const()) - 1)])
        if short in ("Custom", "CustomTexture", "FontSample", "FontSampleParameter", "TextureSampleParameterMovie"):
            self.unsupported[short] += 1
            return _zero(_CUSTOM_OUTPUT.get(str(p.get("OutputType", "CMOT_Float3")), 3))
        # BioWare expressions
        if cls == "BioMaterialExpressionEffectMatBaseProperty":
            prop = p.get("BaseProperty", "MP_EmissiveColor")
            if isinstance(prop, int):
                prop = _BASE_PROPERTY_IDS[prop] if 0 <= prop < len(_BASE_PROPERTY_IDS) else "MP_EmissiveColor"
            n_comp, default = _BASE_PROPERTY.get(str(prop), (3, (0, 0, 0)))
            v = self.inp(p, "Input")
            return self.resize(v, n_comp) if v is not None else V.of(default)
        if cls == "BioMaterialExpressionEffectMatFractionEnabled":
            return self.scalar_param("FractionOfEffectEnabled", 0.0)
        if cls == "BioMaterialExpressionSpecPower":
            return self.arith("MULTIPLY", self._req(p, "Input"), V(1, 100.0))
        if cls == "BioMaterialExpressionFresnel":
            n = self.inp(p, "Normal") or V.of((0.0, 0.0, 1.0))
            x = self.clamp(self.dot(self.resize(n, 3), self.camera_vector()), V(1, 0.0), V(1, 1.0))
            if p.get("Inverted"):
                x = self.arith("SUBTRACT", V(1, 1.0), x)
            power = float(p.get("Power", 1.0))
            return x if abs(power - 1.0) <= 1e-4 else self.arith("POWER", x, V(1, power))
        if cls in ("BioMaterialExpressionPhongSpec", "BioMaterialExpressionBlinnSpec", "BioMaterialExpressionAnisoSpec"):
            # A per-light highlight that masters add into a colour (the eyes' lens glint into the
            # albedo). Blender's lights make the highlights through the BSDF; with no light to
            # evaluate it for, it would only bake a made-up light into the albedo.
            self.light_terms[cls.replace("BioMaterialExpression", "")] += 1
            return _zero(3)
        if cls == "BioMaterialExpressionHalfAngle":
            return self._half_angle()
        if cls == "BioMaterialExpressionSineSubtend":
            a, b = self._req(p, "A"), self._req(p, "B")
            d = self.dot(a, b)
            return self.unary("SquareRoot", self.clamp(self.arith("SUBTRACT", V(1, 1.0), self.arith("MULTIPLY", d, d)),
                                                       V(1, 0.0), V(1, 1.0)))
        if cls == "BioMaterialExpressionWound":
            # Its alpha is the distance to the nearest wound, in wound radii: the Reapers' masters cut the
            # mesh away below 1.33 and draw gore up to 2. Nobody imported is wounded
            return V.of((0.0, 0.0, 0.0, 2.0))
        if cls == "BioMaterialExpressionDirt":
            x = self._req(p, "Input")
            scale = self.scalar_param(str(p.get("GrimeScaleParamName", "Scalar__Grime") or "Scalar__Grime"), 0.0)
            if scale.const and float(scale.xyz) == 0.0:
                return self.resize(x, 3)
            tex = self._resolve_graph_texture(int(p.get("GrimeTex", 0) or 0)) if p.get("GrimeTex") else None
            if tex is None:
                return self.resize(x, 3)
            rgb = self.resize(x, 3)
            grime = self.arith("MULTIPLY", rgb, self.resize(self.sample_2d(tex, self.uv(0)), 3))
            return self.lerp(rgb, grime, scale)
        if cls == "BioMaterialExpressionKeyedFlipbook":
            return self._keyed_flipbook(p)
        self.unsupported[cls] += 1
        return None

    def _sine(self, p: dict, cosine: bool) -> V:
        x = self._req(p, "Input")
        period = float(p.get("Period", 1.0))
        if period > 0:
            x = self.arith("MULTIPLY", x, V(1, 2.0 * math.pi / period))
        return self.unary("Cosine" if cosine else "Sine", x)

    def _if(self, a: V, b: V, gt: V, eq: V, lt: V) -> V:
        a, b = self.resize(a, 1), self.resize(b, 1)
        if a.const and b.const:
            x, y = float(a.xyz), float(b.xyz)
            return gt if x > y else (eq if x == y else lt)
        s_gt = V(1, self._math("GREATER_THAN", a.xyz, b.xyz))
        s_lt = V(1, self._math("LESS_THAN", a.xyz, b.xyz))
        return self.lerp(self.lerp(eq, gt, s_gt), lt, s_lt)

    def _rotator(self, p: dict) -> V:
        coord = self.inp(p, "Coordinate") or self.uv(0)
        t = self.inp(p, "Time") or self.time()
        angle = self.arith("MULTIPLY", t, V(1, float(p.get("Speed", 0.25))))
        c, s = self.unary("Cosine", angle), self.unary("Sine", angle)
        cx, cy = float(p.get("CenterX", 0.5)), float(p.get("CenterY", 0.5))
        comps = self.comps(self.resize(coord, max(coord.n, 2)))
        dx = self.arith("SUBTRACT", V(1, comps[0]), V(1, cx))
        dy = self.arith("SUBTRACT", V(1, comps[1]), V(1, cy))
        x = self.arith("SUBTRACT", self.arith("MULTIPLY", c, dx), self.arith("MULTIPLY", s, dy))
        y = self.arith("ADD", self.arith("MULTIPLY", s, dx), self.arith("MULTIPLY", c, dy))
        out = [self.arith("ADD", x, V(1, cx)).xyz, self.arith("ADD", y, V(1, cy)).xyz]
        if coord.n == 3:
            out.append(comps[2])
        return self.join(out)

    def _transform(self, p: dict) -> V:
        v = self.resize(self._req(p, "Input", (0.0, 0.0, 1.0)), 3)
        src = str(p.get("TransformSourceType", "TRANSFORMSOURCE_Tangent"))
        dst = str(p.get("TransformType", "TRANSFORM_World"))
        # To Blender world first
        if src.endswith("Tangent"):
            world = self.from_tangent(v)
        elif src.endswith("Local"):
            vt = self._node("ShaderNodeVectorTransform")
            vt.vector_type = "VECTOR"
            vt.convert_from, vt.convert_to = "OBJECT", "WORLD"
            self.links.new(self.ue_to_bl_world(v) if not v.const else self._vmath("MULTIPLY", v.xyz, (1.0, -1.0, 1.0)), vt.inputs[0])
            world = vt.outputs[0]
        else:
            world = self.ue_to_bl_world(v) if not v.const else self._vmath("MULTIPLY", v.xyz, (1.0, -1.0, 1.0))
        if dst.endswith("World"):
            return self.bl_to_ue_world(world)
        if dst.endswith("Tangent"):
            return self.to_tangent(world)
        vt = self._node("ShaderNodeVectorTransform")
        vt.vector_type = "VECTOR"
        vt.convert_from = "WORLD"
        vt.convert_to = "CAMERA" if dst.endswith("View") else "OBJECT"
        self.links.new(world, vt.inputs[0])
        if dst.endswith("View"):  # Blender camera space looks down -Z; UE3's view space down +Z
            return V(3, self._vmath("MULTIPLY", vt.outputs[0], (1.0, 1.0, -1.0)))
        return self.bl_to_ue_world(vt.outputs[0])

    def _screen_position(self, aligned: bool) -> V:
        tc = self._shared_node("texcoord", lambda: self._node("ShaderNodeTexCoord"))
        win = tc.outputs["Window"]
        if aligned:  # 0..1, v down
            return self.join(self.comps(V(2, self._vmath("MULTIPLY_ADD", win, (1.0, -1.0, 0.0), (0.0, 1.0, 0.0)))) + [1.0, 1.0])
        cam = self._shared_node("camdata", lambda: self._node("ShaderNodeCameraData"))
        depth = self._math("MULTIPLY", cam.outputs["View Z Depth"], UE_UNITS_PER_METRE)
        ndc = self.comps(V(2, self._vmath("MULTIPLY_ADD", win, (2.0, 2.0, 0.0), (-1.0, -1.0, 0.0))))
        return self.join([self._math("MULTIPLY", ndc[0], depth), self._math("MULTIPLY", ndc[1], depth), depth, depth])

    def _vertex_color(self) -> V:
        if self.white_vertex_color:
            return V.of((1.0, 1.0, 1.0, 1.0))

        def make():
            self.uses_vertex_color = True
            node = self._node("ShaderNodeVertexColor")
            node.layer_name = "Color"
            return V(4, node.outputs["Color"], node.outputs["Alpha"])
        return self._shared_node("vcol", make)

    def _half_angle(self) -> V:
        return self._shared_node("halfangle", lambda: self.normalize(self.arith("ADD", self.light_vector(), self.camera_vector())))

    def _keyed_flipbook(self, p: dict) -> V:
        tex = self._resolve_graph_texture(int(p.get("FlipTex", 0) or 0)) if p.get("FlipTex") else None
        if tex is None:
            return _zero(4)
        rows = max(int(p.get("FlipTexRows", 1) or 1), 1)
        cols = max(int(p.get("FlipTexCols", 1) or 1), 1)
        coord = self.resize(self.inp(p, "Coord") or self.uv(0), 2)
        t = self.resize(self._req(p, "Time"), 1)
        index = self.unary("Floor", self.arith("MULTIPLY", V(1, float(rows * cols)), t))
        y = self.unary("Floor", self.arith("DIVIDE", index, V(1, float(cols))))
        x = self.arith("MODULO", index, V(1, float(cols)))
        recip = V.of((1.0 / cols, 1.0 / rows))
        tile = self.join([x.xyz, y.xyz])
        uv = self.arith("ADD", self.arith("MULTIPLY", coord, recip), self.arith("MULTIPLY", recip, tile))
        return self.sample_2d(tex, uv)

    # ---- material ------------------------------------------------------------------------------

    def material_input(self, name: str) -> Optional[V]:
        return self.inp(self.graph.props, name)

    # The inputs a compiled terrain material takes from its layers, blended by weight
    # (FTerrainMaterialResource; LegendaryExplorer's MaterialShaderCompiler TerrainLayerInputs).
    # DiffusePower is left out: no layer of the three games sets it.
    TERRAIN_LAYER_INPUTS = ("Normal", "DiffuseColor", "SpecularColor", "SpecularPower", "EmissiveColor")

    def layer_inputs(self, names: Sequence[str]) -> Dict[str, Optional[V]]:
        """This graph's material inputs as values, without wiring the BSDF (a terrain layer: the
        terrain material blends them). Normal is the raw input, not normalised."""
        return {name: self.material_input(name) for name in names}

    def set_shading_normal(self, normal: Optional[V]) -> None:
        """The normal ReflectionVector reflects about (UE3 tangent space, normalised): a terrain
        layer's is the terrain's blended normal, as the game computes the material's normal
        before its other inputs."""
        self._normal = normal

    def record_left_out(self, mat: Optional[bpy.types.Material] = None) -> None:
        """Write what this graph left out onto `mat` (default this translator's), adding to
        what is there already: for materials built from several graphs."""
        mat = mat if mat is not None else self.mat
        for prop, counts in (("me3_graph_unsupported", self.unsupported), ("me3_graph_light_terms", self.light_terms)):
            if not counts:
                continue
            old = str(mat.get(prop, ""))
            new = ", ".join(f"{k} x{v}" for k, v in sorted(counts.items()))
            mat[prop] = f"{old}; {new}" if old else new

    def build(self) -> None:
        props = self.graph.props
        md = self.mdata
        lighting = str(props.get("LightingModel", "MLM_Phong") or "MLM_Phong")
        unlit = md.unlit or lighting == "MLM_Unlit"
        blend = md.blend_mode
        bsdf, links = self.bsdf, self.links

        emissive = self.material_input("EmissiveColor")
        if blend in ("BLEND_Additive", "BLEND_Modulate"):
            self._build_additive(blend, emissive)
            self._finish()
            return

        if not unlit:
            if lighting == "MLM_Custom":
                diffuse = self.material_input("CustomLightingDiffuse") or self.material_input("CustomLighting")
            else:
                diffuse = self.material_input("DiffuseColor")
            self._set(bsdf.inputs["Base Color"], diffuse, (0.0, 0.0, 0.0))
            spec = self.material_input("SpecularColor")
            self._set(bsdf.inputs["Specular Tint"], spec, (0.0, 0.0, 0.0))
            power = self.material_input("SpecularPower")
            p1 = self.resize(power, 1) if power is not None else V(1, 15.0)
            if p1.const:
                bsdf.inputs["Roughness"].default_value = max(0.08, min(0.92, math.sqrt(2.0 / (max(float(p1.xyz), 1.0) + 2.0))))
            else:
                from .material_builder import _power_to_roughness
                links.new(_power_to_roughness(self.nodes, links, p1.xyz, (0, 0)), bsdf.inputs["Roughness"])
            normal = self.normal_tangent() if self.material_input("Normal") is not None else None
            if normal is not None and not normal.const:
                # UE3 tangent space -> the Normal Map node's colour (Blender's binormal is UE3's negated)
                col = self._vmath("MULTIPLY_ADD", normal.xyz, (0.5, -0.5, 0.5), (0.5, 0.5, 0.5))
                nmap = self._node("ShaderNodeNormalMap")
                links.new(col, nmap.inputs["Color"])
                links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        else:
            bsdf.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
            bsdf.inputs["Roughness"].default_value = 1.0
            bsdf.inputs["Specular IOR Level"].default_value = 0.0

        if emissive is not None and not (emissive.const and max(self.resize(emissive, 3).comps_const()) <= 0.0):
            self._set(bsdf.inputs["Emission Color"], emissive, (0.0, 0.0, 0.0))
            bsdf.inputs["Emission Strength"].default_value = 1.0

        if blend == "BLEND_Masked":
            m = self.material_input("OpacityMask")
            if m is not None:
                m1 = self.resize(m, 1)
                clip = md.opacity_mask_clip
                if m1.const:
                    bsdf.inputs["Alpha"].default_value = 1.0 if float(m1.xyz) >= clip else 0.0
                else:
                    links.new(self._math("GREATER_THAN", m1.xyz, clip - 1e-6), bsdf.inputs["Alpha"])
            self.mat.surface_render_method = "DITHERED"
        elif blend in ("BLEND_Translucent", "BLEND_AlphaComposite"):
            o = self.material_input("Opacity")
            if o is not None:
                self._set(bsdf.inputs["Alpha"], self.resize(o, 1), (1.0,))
            self.mat.surface_render_method = "BLENDED"
        self._finish()

    def _build_additive(self, blend: str, emissive: Optional[V]) -> None:
        """Additive: the emissive added over what is behind. Modulate: what is behind times it."""
        transp = self._node("ShaderNodeBsdfTransparent")
        if blend == "BLEND_Modulate":
            self._set(transp.inputs["Color"], emissive, (1.0, 1.0, 1.0))
            self.links.new(transp.outputs["BSDF"], self.out_node.inputs["Surface"])
        else:
            emis = self._node("ShaderNodeEmission")
            emis.inputs["Strength"].default_value = 1.0
            self._set(emis.inputs["Color"], emissive, (0.0, 0.0, 0.0))
            add = self._node("ShaderNodeAddShader")
            self.links.new(transp.outputs["BSDF"], add.inputs[0])
            self.links.new(emis.outputs["Emission"], add.inputs[1])
            self.links.new(add.outputs["Shader"], self.out_node.inputs["Surface"])
        self.mat.surface_render_method = "BLENDED"

    def _set(self, sock, v: Optional[V], default) -> None:
        if v is None:
            self._feed(tuple(default) + (1.0,) if len(default) == 3 else default[0], sock)
            return
        n = 1 if sock.type == "VALUE" else 3
        v = self.resize(v, n)
        if v.const:
            c = v.comps_const()
            self._feed(tuple(c) + (1.0,) if n == 3 else c[0], sock)
        else:
            self.links.new(v.xyz, sock)

    def _finish(self) -> None:
        if self.unsupported:
            self.mat["me3_graph_unsupported"] = ", ".join(f"{k} x{v}" for k, v in sorted(self.unsupported.items()))
        if self.light_terms:
            self.mat["me3_graph_light_terms"] = ", ".join(f"{k} x{v}" for k, v in sorted(self.light_terms.items()))
        if self.uses_vertex_color:
            self.mat["me3_uses_vertex_color"] = True
        _layout(self.nodes, self.out_node)


def _layout(nodes, out_node) -> None:
    """Columns by distance from the output, so the graph reads left to right."""
    # Upstream nodes read once from the tree's links: a socket's `links` walks every link of
    # the tree, which made big graphs (a terrain's blended layers) quadratic.
    upstream: Dict[int, list] = {}
    for link in nodes.id_data.links:
        upstream.setdefault(link.to_node.as_pointer(), []).append(link.from_node)
    depth: Dict[int, int] = {out_node.as_pointer(): 0}
    order = [out_node]
    i = 0
    while i < len(order):
        n = order[i]
        d = depth[n.as_pointer()]
        for src in upstream.get(n.as_pointer(), ()):
            key = src.as_pointer()
            if depth.get(key, -1) < d + 1:
                depth[key] = d + 1
                order.append(src)
        i += 1
        if i > 20000:
            break
    columns: Dict[int, int] = {}
    x0, y0 = out_node.location.x, out_node.location.y
    loose = max(depth.values(), default=0) + 1
    for n in nodes:
        d = depth.get(n.as_pointer())
        if d is None:
            d = loose
        row = columns.get(d, 0)
        columns[d] = row + 1
        if n is not out_node:
            n.location = (x0 - 260 * d, y0 - 180 * row)
