"""Baked lighting: show the game's light-maps on imported level meshes.

Each light-mapped instance gets material variants that add `Emission(base colour x
irradiance)` to the material's BSDF, the way UE3 multiplies a light-map into the diffuse
colour. Lights baked into a light-map are light-linked away from light-mapped objects,
so they light only what the game lights dynamically (characters, movers).

- Vertex light-maps (types 1, 3, 5) are decoded in Python. Their colour reaches the
  instance's shared mesh as the `me3_lightmap` colour attribute through a vertex-data
  modifier (see vertex_data.py), and their second coefficient (type 1's max components,
  type 3's tangent-space light direction) as `me3_lightmap_dir`.
- Texture light-maps (types 2, 4, 6) are decoded in the shader. The atlas images go in
  the material variant; the instance's place in the atlas and its decode scale/bias are
  object custom properties read by Attribute nodes, so instances sharing an atlas share
  one variant.

The shading follows the game's base-pass shaders (see me3_io/lightmap.py), normal maps
included. Types 1-3 work in tangent space: the normal is rebuilt from the material's normal
map texel as the game does (xy from the texel, green back to Direct3D's sign, z from
x^2 + y^2 <= 1), so no tangent frame is needed. Type 4's direction is in world space and is
dotted with the material's own world-space normal (its Normal Map node's output). Without
a normal map, every type uses the surface's normal.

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
from ..me3_io.lightmap import (
    HL2_BASIS,
    LMT_1D,
    LMT_2D,
    LMT_SIMPLE_TEXTURE,
    LMT_SIMPLE_VERTEX,
    LMT_VECTOR_TEXTURE,
    LMT_VECTOR_VERTEX,
    LightMap,
    vertex_coefficients,
)
from ..me3_io.material import TextureRef
from .material_builder import MaterialBuilder
from .reuse import ME3_KEY, DatablockIndex
from .vertex_data import VertexDataStore

LIGHTMAP_UV_PROP = "me3_lightmap_uv"  # on meshes: the UV channel index the light-map uses
VERTEX_ATTR = "me3_lightmap"  # vertex light-map colour
VERTEX_DIR_ATTR = "me3_lightmap_dir"  # type 1: HL2 max components; type 3: tangent-space direction
# Bumped when the variants' shading changes, so a file's older variants are not reused
_VARIANT_VERSION = "lm2"
_IMAGE_NODE = "ME3 Light-Map Image "  # + index: the atlas texture nodes, whose images a copied variant swaps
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
        # (base, mode, uv, image count) -> a variant built this session: another variant of the
        # same base differs only in its images, so it is a copy with them swapped (a terrain's
        # material has a slot per atlas, each rebuilding hundreds of nodes otherwise).
        self._templates: Dict[tuple, bpy.types.Material] = {}
        self._group: Optional[bpy.types.ShaderNodeTree] = None
        self.baked_light_guids: Set[bytes] = set()
        self.lit_objects: List[bpy.types.Object] = []

    # ---- per instance ----

    def apply(
        self,
        obj: bpy.types.Object,
        inst: StaticMeshInstance,
        vertex_data: Optional[VertexDataStore],
        coefficients: Optional[Tuple[np.ndarray, Optional[np.ndarray]]] = None,
    ) -> bool:
        """Light `obj` with its instance's light-map. Vertex light-maps go through `vertex_data`.
        `inst` needs only `light_map` and `light_map_pkg`. `coefficients` replaces a vertex
        light-map's decoded samples (a decal's, interpolated where its triangles were clipped)."""
        lm = inst.light_map
        if lm is None or not obj.material_slots:
            return False
        mesh = obj.data
        if lm.is_vertex:
            if vertex_data is None:
                return False
            coeffs = coefficients if coefficients is not None else vertex_coefficients(lm)
            if coeffs is None or len(coeffs[0]) != len(mesh.vertices):
                return False
            for attr, values in zip((VERTEX_ATTR, VERTEX_DIR_ATTR), coeffs):
                if values is not None:
                    rgba = np.ones((len(values), 4), dtype=np.float32)
                    rgba[:, :3] = values
                    vertex_data.add(obj, attr, rgba)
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
                scale, bias = tuple(lm.scales[i]), tuple(lm.biases[i])
                if lm.kind == LMT_VECTOR_TEXTURE and i == 1:
                    # The direction is a UE3 world vector: Blender's world flips Y
                    scale, bias = (scale[0], -scale[1], scale[2]), (bias[0], -bias[1], bias[2])
                obj[_P_SCALE[i]] = scale
                obj[_P_BIAS[i]] = bias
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
        if pkg is None:
            return None
        return self._images(pkg, lm.used_textures())

    def _images(self, pkg, uids: Sequence[int]) -> Optional[Tuple[bpy.types.Image, ...]]:
        if self.mat_builder is None:
            return None
        images = []
        for uid in uids:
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

    def apply_terrain(self, obj: bpy.types.Object, sections) -> bool:
        """Light a terrain with its sections' light-maps (terrain_builder lays them out: a material
        slot per atlas, named by the mesh's TERRAIN_LM_SLOTS, atlas UVs in TerrainLightMap and each
        face's decode scale and bias as face attributes). `sections`: the terrain's TerrainSections
        (their light-maps' light GUIDs and packages), or empty for a reused mesh, whose packages
        are then found by name."""
        from .terrain_builder import TERRAIN_LIGHTMAP_UV, TERRAIN_LM_SLOTS

        mesh = obj.data
        slots = list(mesh.get(TERRAIN_LM_SLOTS, []) or [])
        if not slots or mesh.uv_layers.get(TERRAIN_LIGHTMAP_UV) is None:
            return False
        pkgs = {s.pkg.name: s.pkg for s in sections if s.pkg is not None}
        done = False
        for i, key in enumerate(slots):
            if not key or i >= len(obj.material_slots):
                continue
            kind_s, pkg_name, uids_s = str(key).split("|")
            pkg = pkgs.get(pkg_name)
            if pkg is None and self.resolver is not None:
                try:
                    pkg = self.resolver.get_package(pkg_name)
                except Exception:
                    pkg = None
            if pkg is None:
                continue
            images = self._images(pkg, [int(u) for u in uids_s.split(",") if u])
            base = obj.material_slots[i].material
            if images is None or base is None or base.get("me3_unlit"):
                continue
            variant = self._variant(base, int(kind_s), images, TERRAIN_LIGHTMAP_UV, per_face=True)
            obj.material_slots[i].link = "OBJECT"
            obj.material_slots[i].material = variant
            done = True
        if not done:
            return False
        for s in sections:
            if s.light_map is not None:
                self.baked_light_guids.update(s.light_map.light_guids)
        self.lit_objects.append(obj)
        return True

    # ---- materials ----

    def _variant(
        self,
        base: bpy.types.Material,
        kind: int,
        images: Sequence[bpy.types.Image],
        uv_name: Optional[str],
        per_face: bool = False,
    ) -> bpy.types.Material:
        """`per_face`: the UVs are already in the atlas and the decode scale and bias are face
        attributes (a terrain's sections), not the object's properties."""
        base_key = base.get(ME3_KEY) if isinstance(base.get(ME3_KEY), str) else f"name:{base.name}"
        mode = f"vertex{kind}" if not images else (f"facetex{kind}" if per_face else f"tex{kind}")
        img_keys = ",".join(str(img.get(ME3_KEY, img.name)) for img in images)
        key = f"{base_key}|{_VARIANT_VERSION}:{mode}|{uv_name or ''}|{img_keys}"
        hit = self._variants.get(key) or self._existing_variants.get(key)
        if hit is not None:
            self._variants[key] = hit
            return hit

        t_key = (base.as_pointer(), mode, uv_name, len(images))
        template = self._templates.get(t_key)
        if template is not None and images:
            mat = template.copy()
            mat.name = f"{base.name}_LM"
            self._existing_variants.add(key, mat)
            for i, img in enumerate(images[:2]):
                node = mat.node_tree.nodes.get(f"{_IMAGE_NODE}{i}")
                if node is not None:
                    node.image = img
            self._variants[key] = mat
            return mat

        mat = base.copy()
        mat.name = f"{base.name}_LM"
        self._existing_variants.add(key, mat)
        mat["me3_lightmap_base"] = base.name
        try:
            self._add_baked_light(mat, kind, images, uv_name, per_face)
        except Exception as ex:
            note_issue(self.resolver, "light-map material", mat.name, ex)
        else:
            if images and all(mat.node_tree.nodes.get(f"{_IMAGE_NODE}{i}") is not None for i in range(min(2, len(images)))):
                self._templates[t_key] = mat
        self._variants[key] = mat
        return mat

    def _add_baked_light(
        self,
        mat: bpy.types.Material,
        kind: int,
        images: Sequence[bpy.types.Image],
        uv_name: Optional[str],
        per_face: bool = False,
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

        irradiance = _Irradiance(nt, bsdf, x0 - 1400, y0, per_face).build(kind, images, uv_name)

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


class _Irradiance:
    """Builds a light-map variant's irradiance, a vector socket, in a material's node tree."""

    def __init__(self, nt: bpy.types.ShaderNodeTree, bsdf: bpy.types.Node, x: float, y: float, per_face: bool = False) -> None:
        self.nt, self.bsdf = nt, bsdf
        self.per_face = per_face
        self.nodes, self.links = nt.nodes, nt.links
        self.x, self.y = x, y
        self._tangent_normal: Optional[bpy.types.NodeSocket] = None
        self._tangent_done = False

    # ---- node helpers ----

    def _set(self, sock: bpy.types.NodeSocket, v) -> None:
        if isinstance(v, bpy.types.NodeSocket):
            self.links.new(v, sock)
        else:
            sock.default_value = v

    def _node(self, kind: str, col: int, row: int) -> bpy.types.Node:
        n = self.nodes.new(kind)
        n.location = (self.x + 200 * col, self.y - 160 * row)
        return n

    def vmath(self, op: str, col: int, row: int, *inputs) -> bpy.types.Node:
        n = self._node("ShaderNodeVectorMath", col, row)
        n.operation = op
        for i, v in enumerate(inputs):
            self._set(n.inputs[i], v)
        return n

    def math(self, op: str, col: int, row: int, *inputs, clamp: bool = False) -> bpy.types.NodeSocket:
        n = self._node("ShaderNodeMath", col, row)
        n.operation = op
        n.use_clamp = clamp
        for i, v in enumerate(inputs):
            self._set(n.inputs[i], v)
        return n.outputs[0]

    def attr(self, kind: str, name: str, col: int, row: int) -> bpy.types.NodeSocket:
        a = self._node("ShaderNodeAttribute", col, row)
        a.attribute_type = kind
        a.attribute_name = name
        return a.outputs["Vector"]

    def combine(self, col: int, row: int, x, y, z) -> bpy.types.NodeSocket:
        c = self._node("ShaderNodeCombineXYZ", col, row)
        for sock, v in zip(c.inputs, (x, y, z)):
            self._set(sock, v)
        return c.outputs["Vector"]

    # ---- normals ----

    def world_normal(self) -> bpy.types.NodeSocket:
        """The material's shading normal in Blender world space (its normal map's, if any)."""
        src = _socket_source(self.nt, self.bsdf.inputs["Normal"])
        if src is not None:
            return src
        return self._node("ShaderNodeNewGeometry", 8, 10).outputs["Normal"]

    def tangent_normal(self) -> Optional[bpy.types.NodeSocket]:
        """The shading normal in UE3's tangent space, rebuilt from the normal map's texel as the
        game's shaders do; None when the material has no tangent-space normal map."""
        if self._tangent_done:
            return self._tangent_normal
        self._tangent_done = True
        src = _socket_source(self.nt, self.bsdf.inputs["Normal"])
        nmap = src.node if src is not None else None
        if nmap is None or nmap.type != "NORMAL_MAP" or nmap.space != "TANGENT":
            return None
        texel = _socket_source(self.nt, nmap.inputs["Color"])
        if texel is None:
            return None
        strength = nmap.inputs["Strength"]
        s = 1.0 if strength.is_linked else float(strength.default_value)
        # xy = texel * 2 - 1, scaled by the node's strength; green flipped back to Direct3D's sign
        xy = self.vmath("MULTIPLY_ADD", 0, 12, texel, (2 * s, -2 * s, 0.0), (-s, s, 0.0)).outputs["Vector"]
        len2 = self.vmath("DOT_PRODUCT", 1, 12, xy, xy).outputs["Value"]
        z = self.math("SQRT", 3, 12, self.math("MAXIMUM", 2, 12, self.math("SUBTRACT", 2, 13, 1.0, len2), 0.0))
        n = self.vmath("ADD", 4, 12, xy, self.combine(3, 13, 0.0, 0.0, z)).outputs["Vector"]
        self._tangent_normal = self.vmath("NORMALIZE", 5, 12, n).outputs["Vector"]
        return self._tangent_normal

    # ---- irradiance ----

    def hl2_weight(self, max_components: bpy.types.NodeSocket) -> bpy.types.NodeSocket:
        """sum_i M_i * max(1e-6, saturate(n . B_i)^2); 1/3 each for the flat normal."""
        n = self.tangent_normal()
        if n is None:
            return self.vmath("DOT_PRODUCT", 6, 4, max_components, (1 / 3, 1 / 3, 1 / 3)).outputs["Value"]
        w = []
        for i, basis in enumerate(HL2_BASIS):
            d = self.vmath("DOT_PRODUCT", 6, 8 + i, n, tuple(float(c) for c in basis)).outputs["Value"]
            m = self.math("MAXIMUM", 7, 8 + i, d, 0.0)
            w.append(self.math("MAXIMUM", 9, 8 + i, self.math("MULTIPLY", 8, 8 + i, m, m), 1e-6))
        return self.vmath("DOT_PRODUCT", 10, 4, max_components, self.combine(10, 8, *w)).outputs["Value"]

    def build(self, kind: int, images: Sequence[bpy.types.Image], uv_name: Optional[str]) -> bpy.types.NodeSocket:
        if not images:
            colour = self.attr("GEOMETRY", VERTEX_ATTR, 4, 0)
            second = self.attr("GEOMETRY", VERTEX_DIR_ATTR, 4, 4) if kind in (LMT_1D, LMT_VECTOR_VERTEX) else None
        else:
            colour, second = self._texels(kind, images, uv_name)

        if kind == LMT_SIMPLE_VERTEX:
            return colour
        if kind == LMT_SIMPLE_TEXTURE:
            a = self.vmath("ABSOLUTE", 6, 0, colour).outputs["Vector"]
            return self.vmath("MAXIMUM", 7, 0, a, (1e-6, 1e-6, 1e-6)).outputs["Vector"]
        if second is None:
            return colour
        if kind in (LMT_1D, LMT_2D):
            weight = self.hl2_weight(second)
        elif kind == LMT_VECTOR_VERTEX:
            # Interpolated across the triangle, then normalised, as in the game
            light = self.vmath("NORMALIZE", 6, 4, second).outputs["Vector"]
            n = self.tangent_normal()
            dot = self.vmath("DOT_PRODUCT", 7, 4, n if n is not None else (0.0, 0.0, 1.0), light).outputs["Value"]
            weight = self.math("ADD", 8, 4, dot, 0.0, clamp=True)
        else:  # type 4: a world-space direction, not normalised
            dot = self.vmath("DOT_PRODUCT", 9, 4, self.world_normal(), second).outputs["Value"]
            weight = self.math("ADD", 10, 4, dot, 0.0, clamp=True)
        scale = self.vmath("SCALE", 11, 0, colour)
        self.links.new(weight, scale.inputs["Scale"])
        return scale.outputs["Vector"]

    def _texels(self, kind: int, images, uv_name: str):
        """Decoded atlas coefficients: (colour, second or None)."""
        uv = self._node("ShaderNodeUVMap", 0, 0)
        uv.uv_map = uv_name
        if self.per_face:
            coord = uv.outputs["UV"]  # already in the atlas
        else:
            coord = self.vmath(
                "MULTIPLY_ADD", 1, 0, uv.outputs["UV"],
                self.attr("OBJECT", _P_UV_SCALE, 0, 1), self.attr("OBJECT", _P_UV_BIAS, 0, 2),
            ).outputs["Vector"]
        decode = "GEOMETRY" if self.per_face else "OBJECT"  # the face's section's, or the object's
        second_label = "Light-map direction" if kind == LMT_VECTOR_TEXTURE else "Light-map max components"
        out = []
        for i, img in enumerate(images[:2]):
            t = self._node("ShaderNodeTexImage", 2, 2 * i)
            t.name = f"{_IMAGE_NODE}{i}"
            t.image = img
            t.extension = "EXTEND"
            t.interpolation = "Linear"
            t.label = ("Light-map colour", second_label)[i]
            self.links.new(coord, t.inputs["Vector"])
            out.append(self.vmath(
                "MULTIPLY_ADD", 4, 2 * i, t.outputs["Color"],
                self.attr(decode, _P_SCALE[i], 3, 2 * i + 1), self.attr(decode, _P_BIAS[i], 3, 2 * i + 2),
            ).outputs["Vector"])
        return out[0], (out[1] if len(out) > 1 else None)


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
