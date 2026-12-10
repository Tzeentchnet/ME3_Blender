"""Baked lighting: show the game's light-maps on imported level meshes.

Each light-mapped instance gets material variants that add `Emission(base colour x
irradiance)` to the material's BSDF, the way UE3 multiplies a light-map into the diffuse
colour. Lights baked into a light-map are light-linked away from light-mapped objects,
so they light only what the game lights dynamically (characters, movers).

- Vertex light-maps (types 1, 3, 5) are decoded in Python to per-vertex irradiance, which
  reaches the instance's shared mesh as the `me3_lightmap` colour attribute through a
  vertex-data modifier (see vertex_data.py).
- Texture light-maps (types 2, 4, 6) are decoded in the shader. The atlas images go in
  the material variant; the instance's place in the atlas and its decode scale/bias are
  object custom properties read by Attribute nodes, so instances sharing an atlas share
  one variant.

Normal maps don't modulate the light-maps yet: every type is shaded for the surface's own
normal. Type 4 uses its colour atlas alone (as if N . L = 1). Its world-space direction
atlas agrees with mesh normals on average, but about half the texels sampled are black,
which decodes to (-1, -1, -1) and would leave those surfaces unlit.

All variants feed one node group, "ME3 Baked Light", whose Strength scales every
light-map in the file at once.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Set, Tuple

import bpy
import numpy as np

from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.diagnostics import note_issue
from ..me3_io.level import StaticMeshInstance
from ..me3_io.lightmap import LMT_SIMPLE_TEXTURE, LMT_VECTOR_TEXTURE, LightMap, vertex_irradiance
from ..me3_io.material import TextureRef
from .material_builder import MaterialBuilder
from .reuse import ME3_KEY, DatablockIndex
from .vertex_data import VertexDataStore

LIGHTMAP_UV_PROP = "me3_lightmap_uv"  # on meshes: the UV channel index the light-map uses
VERTEX_ATTR = "me3_lightmap"
GROUP_NAME = "ME3 Baked Light"
GROUP_KEY = "me3_baked_light_group_v1"

# Object custom properties read by the texture variants
_P_UV_SCALE = "me3_lm_uv_scale"
_P_UV_BIAS = "me3_lm_uv_bias"
_P_SCALE = ("me3_lm_scale0", "me3_lm_scale1")
_P_BIAS = ("me3_lm_bias0", "me3_lm_bias1")


def lightmap_uv_name(mesh: bpy.types.Mesh) -> Optional[str]:
    idx = mesh.get(LIGHTMAP_UV_PROP)
    if not isinstance(idx, int):
        idx = 1  # meshes built before the index was recorded; ME3 meshes use channel 1
    name = "UVMap" if idx == 0 else f"UVMap_{idx}"
    return name if mesh.uv_layers.get(name) is not None else None


def blender_atlas_transform(lm: LightMap) -> Tuple[Tuple[float, float, float], Tuple[float, float, float]]:
    """UV scale and bias in Blender's flipped-V convention.

    UE3 samples the atlas at uv * CoordinateScale + CoordinateBias. Blender UVs and images
    have V flipped (v_bl = 1 - v), so v'_bl = v_bl * sy + (1 - sy - by).
    """
    sx, sy = lm.coordinate_scale
    bx, by = lm.coordinate_bias
    return (sx, sy, 0.0), (bx, 1.0 - sy - by, 0.0)


def _socket_source(nt: bpy.types.NodeTree, sock: bpy.types.NodeSocket):
    """The output socket linked into `sock`, or None."""
    for link in nt.links:
        if link.to_socket == sock:
            return link.from_socket
    return None


class LightMapBuilder:
    def __init__(self, resolver: Optional[AssetResolver], mat_builder: Optional[MaterialBuilder]) -> None:
        self.resolver = resolver
        self.mat_builder = mat_builder
        self._variants: Dict[str, bpy.types.Material] = {}
        self._existing_variants = DatablockIndex("materials")
        self._group: Optional[bpy.types.ShaderNodeTree] = None
        self.baked_light_guids: Set[bytes] = set()
        self.lit_objects: List[bpy.types.Object] = []

    # ---- per instance ----

    def apply(self, obj: bpy.types.Object, inst: StaticMeshInstance, vertex_data: Optional[VertexDataStore]) -> bool:
        """Light `obj` with its instance's light-map. Vertex light-maps go through `vertex_data`."""
        lm = inst.light_map
        if lm is None or not obj.material_slots:
            return False
        mesh = obj.data
        if lm.is_vertex:
            if vertex_data is None:
                return False
            irr = vertex_irradiance(lm)
            if irr is None or len(irr) != len(mesh.vertices):
                return False
            rgba = np.ones((len(irr), 4), dtype=np.float32)
            rgba[:, :3] = irr
            vertex_data.add(obj, VERTEX_ATTR, rgba)
            variant_args = (lm.kind, (), None)
        else:
            uv_name = lightmap_uv_name(mesh)
            images = self._atlas_images(inst)
            if uv_name is None or images is None:
                return False
            uv_scale, uv_bias = blender_atlas_transform(lm)
            obj[_P_UV_SCALE] = uv_scale
            obj[_P_UV_BIAS] = uv_bias
            for i in range(len(images)):
                obj[_P_SCALE[i]] = tuple(lm.scales[i])
                obj[_P_BIAS[i]] = tuple(lm.biases[i])
            variant_args = (lm.kind, images, uv_name)

        for slot in obj.material_slots:
            base = slot.material
            if base is None or base.get("me3_unlit"):
                continue  # unlit materials ignore light, baked or not
            variant = self._variant(base, *variant_args)
            slot.link = "OBJECT"
            slot.material = variant
        self.baked_light_guids.update(lm.light_guids)
        self.lit_objects.append(obj)
        return True

    def _atlas_images(self, inst: StaticMeshInstance) -> Optional[Tuple[bpy.types.Image, ...]]:
        lm, pkg = inst.light_map, inst.light_map_pkg
        if self.mat_builder is None or pkg is None:
            return None
        images = []
        # Type 4: colour only (see the module notes on its direction atlas)
        used = lm.used_textures()[:1] if lm.kind == LMT_VECTOR_TEXTURE else lm.used_textures()
        for uid in used:
            if uid == 0:
                return None
            res = self.resolver.resolve_object(pkg, uid) if self.resolver else ((pkg, pkg.get_export(uid)) if uid > 0 else None)
            if res is None or res[1] is None:
                return None
            img = self.mat_builder.get_or_create_image(TextureRef("LightMap", res[0], res[1]))
            if img is None:
                return None
            images.append(img)
        return tuple(images)

    # ---- materials ----

    def _variant(
        self,
        base: bpy.types.Material,
        kind: int,
        images: Sequence[bpy.types.Image],
        uv_name: Optional[str],
    ) -> bpy.types.Material:
        base_key = base.get(ME3_KEY) if isinstance(base.get(ME3_KEY), str) else f"name:{base.name}"
        mode = "vertex" if not images else f"tex{kind}"
        img_keys = ",".join(str(img.get(ME3_KEY, img.name)) for img in images)
        key = f"{base_key}|lm:{mode}|{uv_name or ''}|{img_keys}"
        hit = self._variants.get(key) or self._existing_variants.get(key)
        if hit is not None:
            self._variants[key] = hit
            return hit

        mat = base.copy()
        mat.name = f"{base.name}_LM"
        self._existing_variants.add(key, mat)
        mat["me3_lightmap_base"] = base.name
        try:
            self._add_baked_light(mat, kind, images, uv_name)
        except Exception as ex:
            note_issue(self.resolver, "light-map material", mat.name, ex)
        self._variants[key] = mat
        return mat

    def _add_baked_light(
        self,
        mat: bpy.types.Material,
        kind: int,
        images: Sequence[bpy.types.Image],
        uv_name: Optional[str],
    ) -> None:
        nt = mat.node_tree
        if nt is None:
            return
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            return
        nodes, links = nt.nodes, nt.links
        x0, y0 = bsdf.location.x - 200, bsdf.location.y - 700
        if images and uv_name is None:
            return

        if not images:
            attr = nodes.new("ShaderNodeAttribute")
            attr.attribute_type = "GEOMETRY"
            attr.attribute_name = VERTEX_ATTR
            attr.location = (x0, y0)
            irradiance = attr.outputs["Color"]
        else:
            irradiance = self._texture_irradiance(nt, kind, images, uv_name, x0 - 1000, y0)

        group = nodes.new("ShaderNodeGroup")
        group.node_tree = self._baked_light_group()
        group.location = (bsdf.location.x + 100, bsdf.location.y - 450)
        base_src = _socket_source(nt, bsdf.inputs["Base Color"])
        alpha_in = bsdf.inputs["Alpha"]
        alpha_src = _socket_source(nt, alpha_in)
        if alpha_src is not None or alpha_in.default_value < 1.0:
            # Alpha fades only the BSDF; the added light must fade with it, or see-through
            # parts of the surface glow (translucent smoke, masked cut-outs).
            fade = nodes.new("ShaderNodeMix")
            fade.data_type = "RGBA"
            fade.blend_type = "MULTIPLY"
            fade.inputs["Factor"].default_value = 1.0
            fade.location = (group.location.x - 220, group.location.y)
            fade_a = next(s for s in fade.inputs if s.name == "A" and s.type == "RGBA")
            fade_b = next(s for s in fade.inputs if s.name == "B" and s.type == "RGBA")
            if base_src is not None:
                links.new(base_src, fade_a)
            else:
                fade_a.default_value = bsdf.inputs["Base Color"].default_value
            if alpha_src is not None:
                links.new(alpha_src, fade_b)
            else:
                fade_b.default_value = (alpha_in.default_value,) * 3 + (1.0,)
            base_src = next(s for s in fade.outputs if s.name == "Result" and s.type == "RGBA")
        if base_src is not None:
            links.new(base_src, group.inputs["Base Color"])
        else:
            group.inputs["Base Color"].default_value = bsdf.inputs["Base Color"].default_value
        links.new(irradiance, group.inputs["Irradiance"])

        # Add the baked light to the BSDF wherever the BSDF goes (output, or a transparency mix).
        bsdf_out = bsdf.outputs["BSDF"]
        for link in [l for l in links if l.from_socket == bsdf_out]:
            to_sock = link.to_socket
            links.remove(link)
            add = nodes.new("ShaderNodeAddShader")
            add.location = (to_sock.node.location.x - 180, to_sock.node.location.y - 120)
            links.new(bsdf_out, add.inputs[0])
            links.new(group.outputs["Emission"], add.inputs[1])
            links.new(add.outputs["Shader"], to_sock)

    def _texture_irradiance(self, nt, kind: int, images, uv_name: str, x: float, y: float):
        nodes, links = nt.nodes, nt.links

        def obj_attr(name: str, loc) -> bpy.types.NodeSocket:
            a = nodes.new("ShaderNodeAttribute")
            a.attribute_type = "OBJECT"
            a.attribute_name = name
            a.location = loc
            return a.outputs["Vector"]

        def vmath(op: str, loc, *inputs):
            n = nodes.new("ShaderNodeVectorMath")
            n.operation = op
            n.location = loc
            for i, v in enumerate(inputs):
                if isinstance(v, bpy.types.NodeSocket):
                    links.new(v, n.inputs[i])
                else:
                    n.inputs[i].default_value = v
            return n

        uv = nodes.new("ShaderNodeUVMap")
        uv.uv_map = uv_name
        uv.location = (x, y)
        coord = vmath(
            "MULTIPLY_ADD", (x + 200, y),
            uv.outputs["UV"], obj_attr(_P_UV_SCALE, (x, y - 120)), obj_attr(_P_UV_BIAS, (x, y - 240)),
        ).outputs["Vector"]

        texels = []
        for i, img in enumerate(images):
            t = nodes.new("ShaderNodeTexImage")
            t.image = img
            t.extension = "EXTEND"
            t.interpolation = "Linear"
            t.location = (x + 400, y - 300 * i)
            t.label = ("Light-map colour", "Light-map max components")[i]
            links.new(coord, t.inputs["Vector"])
            texels.append(t.outputs["Color"])

        def decoded(i: int, loc):
            return vmath(
                "MULTIPLY_ADD", loc, texels[i], obj_attr(_P_SCALE[i], (loc[0] - 200, loc[1] - 160)),
                obj_attr(_P_BIAS[i], (loc[0] - 200, loc[1] - 280)),
            ).outputs["Vector"]

        colour = decoded(0, (x + 800, y))
        if kind == LMT_VECTOR_TEXTURE:
            return colour
        if kind == LMT_SIMPLE_TEXTURE:
            a = vmath("ABSOLUTE", (x + 1000, y), colour).outputs["Vector"]
            return vmath("MAXIMUM", (x + 1200, y), a, (1e-4, 1e-4, 1e-4)).outputs["Vector"]
        # Type 2, flat normal: colour * mean(max components), the HL2 basis weights being 1/3 each
        second = decoded(1, (x + 800, y - 400))
        weight = vmath("DOT_PRODUCT", (x + 1000, y - 400), second, (1 / 3, 1 / 3, 1 / 3)).outputs["Value"]
        scale = vmath("SCALE", (x + 1200, y), colour)
        links.new(weight, scale.inputs["Scale"])
        return scale.outputs["Vector"]

    def _baked_light_group(self) -> bpy.types.ShaderNodeTree:
        if self._group is not None:
            return self._group
        for ng in bpy.data.node_groups:
            if ng.get(ME3_KEY) == GROUP_KEY and ng.library is None:
                _no_diffuse_bounce(ng)  # groups from older imports get it too
                self._group = ng
                return ng
        ng = bpy.data.node_groups.new(GROUP_NAME, "ShaderNodeTree")
        ng[ME3_KEY] = GROUP_KEY
        iface = ng.interface
        iface.new_socket("Base Color", in_out="INPUT", socket_type="NodeSocketColor")
        iface.new_socket("Irradiance", in_out="INPUT", socket_type="NodeSocketColor")
        iface.new_socket("Emission", in_out="OUTPUT", socket_type="NodeSocketShader")
        n_in = ng.nodes.new("NodeGroupInput")
        n_in.location = (-500, 0)
        n_out = ng.nodes.new("NodeGroupOutput")
        n_out.location = (400, 0)
        mul = ng.nodes.new("ShaderNodeMix")
        mul.data_type = "RGBA"
        mul.blend_type = "MULTIPLY"
        mul.inputs["Factor"].default_value = 1.0
        mul.location = (-250, 0)
        strength = ng.nodes.new("ShaderNodeValue")
        strength.name = strength.label = "Strength"
        strength.outputs[0].default_value = 1.0
        strength.location = (-250, -220)
        emis = ng.nodes.new("ShaderNodeEmission")
        emis.location = (100, 0)
        ng.links.new(n_in.outputs["Base Color"], mul.inputs["A"])
        ng.links.new(n_in.outputs["Irradiance"], mul.inputs["B"])
        ng.links.new(mul.outputs["Result"], emis.inputs["Color"])
        ng.links.new(strength.outputs[0], emis.inputs["Strength"])
        ng.links.new(emis.outputs["Emission"], n_out.inputs["Emission"])
        _no_diffuse_bounce(ng)
        self._group = ng
        return ng


_BOUNCE_NODE = "No Diffuse Bounce"


def _no_diffuse_bounce(ng: bpy.types.ShaderNodeTree) -> None:
    """Light-maps already hold the bounced light: keep their emission out of diffuse rays, so
    Cycles (and EEVEE ray tracing) doesn't bounce it onto other surfaces a second time.
    Camera and glossy rays still see it."""
    if ng.nodes.get(_BOUNCE_NODE) is not None:
        return
    strength = ng.nodes.get("Strength")
    emis = next((n for n in ng.nodes if n.type == "EMISSION"), None)
    if strength is None or emis is None:
        return
    path = ng.nodes.new("ShaderNodeLightPath")
    path.location = (-500, -320)
    gate = ng.nodes.new("ShaderNodeMath")
    gate.name = gate.label = _BOUNCE_NODE
    gate.operation = "MULTIPLY"
    gate.location = (-80, -260)
    inv = ng.nodes.new("ShaderNodeMath")
    inv.operation = "SUBTRACT"
    inv.inputs[0].default_value = 1.0
    inv.location = (-250, -380)
    ng.links.new(path.outputs["Is Diffuse Ray"], inv.inputs[1])
    ng.links.new(strength.outputs[0], gate.inputs[0])
    ng.links.new(inv.outputs[0], gate.inputs[1])
    ng.links.new(gate.outputs[0], emis.inputs["Strength"])


def exclude_from_light(light_obj: bpy.types.Object, receivers: bpy.types.Collection) -> None:
    """Light linking: `light_obj` stops lighting the objects in `receivers` (built EXCLUDE)."""
    light_obj.light_linking.receiver_collection = receivers
